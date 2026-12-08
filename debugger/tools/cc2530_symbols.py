#!/usr/bin/env python3
"""Symbolic layer of the CC2530 debugger: names -> RAM, using only a CDB (cc2530_cdb) and an Engine.

No sdcdb, no sdcdb cache, no patch marker: every address comes from the CDB, every byte from the
target behind the engine (``S51Target`` or ``ProbeTarget``).  Typical use::

    cdb = load_cdb('main.cdb')
    with S51Target('main.ihx').open() as target:
        engine = Engine(cdb, target)
        sym = Symbols(cdb, engine)
        engine.break_line('main.c', 9); engine.run()
        sym.read_variable('counter').value                  # int
        sym.read_array('matrix', indices=[1, 2]).value      # one element
        sym.read_pointer('ptr', index=1, count=2).value     # [34, 51]
        sym.read_local('negative').value                    # -3  (needs the CPU halted in scope)
        sym.write_variable('counter', 7)                    # write + reread, returns the new value

Every call returns an :class:`Access` (value, raw bytes, address, space, type, position; for writes
also ``previous_value``, ``changed``, ``verified``) and ``Access.to_dict()`` gives a plain, stable
dictionary (the shape the MCP tools return).  ``Access.text`` is the stable one-line rendering.

Operations
----------
* ``read_variable(name, module=None)`` -- a global or file-static of any supported type: integer
  (8/16/32 bit, signed or unsigned), array (whole, at most ``max_bytes``), pointer (the pointer
  value, not dereferenced) or structure of integers.  ``module`` disambiguates statics.
* ``write_variable(name, value, module=None)`` -- integer scalars only.
* ``read_array`` / ``write_array`` -- one element (``indices``: one in-range index per dimension)
  or a flat slice (``start``/``count``, never combined with ``indices``), up to four dimensions.
* ``read_pointer`` / ``write_pointer`` -- dereference a DATA, IDATA, XDATA or generic integer
  pointer.  Generic pointers are (low, high, tag): tag 0 = XDATA, 1 = IDATA; any other tag (CODE
  ``0x80`` included) is refused.  A null pointer is refused.  The pointed object's size is not
  known, so only the RAM limits of the space apply to ``index`` and ``count``.
* ``read_struct`` / ``write_struct_field`` -- structures of integers (contiguous fields).
* ``read_local`` / ``write_local`` -- locals and parameters at the *current PC* (the CPU must be
  halted): virtual registers (IDATA) or the XDATA frame ``?XSP + offset``.  The CDB interval is
  the scope: before initialisation, after the last source point, in another function, or for an
  unused parameter the local is unavailable; frame locals also need the PC on a mapped source point
  (``Local.requires_source_point``).
* ``read_memory(space, address, length)`` -- raw RAM (``data``, ``idata``, ``xdata``; XDATA only the
  SRAM below ``xdata_ram``); ``read_registers()`` -- the target registers plus the position.

Rules (a refusal is an exception, never a guessed value)
--------------------------------------------------------
* RAM only: DATA ``0..0x7f``, IDATA ``0..0xff``, SRAM XDATA ``0..xdata_ram-1`` (default 0x2000).
  SFR/peripheral XDATA, flash and CODE variables are refused for reading and writing.  The
  object must lie entirely inside the space its CDB record declares.
* Writes: signed/unsigned 8/16/32-bit integers in that RAM, little endian, value range checked
  first, the old value read first, the bytes written, then reread; a mismatch raises
  :class:`WriteMismatch`.  A write of the value already there is not issued (``changed`` False).
* At most ``max_bytes`` (64) bytes per access.
* Floats, pointers to structs/code, arrays of non-integers, struct fields that are not integers
  are not in the CDB model (:class:`cc2530_cdb.UnsupportedSymbol`) or not proven here
  (:class:`UnsupportedAccess`).

Errors: :class:`SymbolError` (a ``ValueError``) with :class:`UnsupportedAccess`, :class:`OutOfRange`,
:class:`ScopeError`, :class:`NullPointer`; :class:`WriteMismatch` and :class:`TargetError` are also
``RuntimeError``.  CDB lookups raise the ``cc2530_cdb`` exceptions unchanged (``SymbolNotFound``,
``AmbiguousSymbol``, ``UnsupportedSymbol``, ``LocalUnavailable``).
"""
import re
from dataclasses import dataclass, field

from cc2530_cdb import (AmbiguousSymbol, ArrayType, CdbError, FloatType, IntType, LocalUnavailable,  # noqa: F401
                        PointerType, StructType, SymbolNotFound, UnsupportedSymbol)
from cc2530_engine import EngineError
from cc2530_target import BackendError

__all__ = ['Symbols', 'Access', 'SymbolError', 'UnsupportedAccess', 'OutOfRange', 'ScopeError', 'NullPointer',
           'WriteMismatch', 'TargetError', 'format_value', 'type_name']

IDENT = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
# logical CDB space -> (backend space, exclusive limit); XDATA limit is the instance's ``xdata_ram``
_BACKEND = {'DATA': 'idata', 'IDATA': 'idata', 'XDATA': 'xdata'}
_LOGICAL = {'data': 'DATA', 'idata': 'IDATA', 'xdata': 'XDATA'}


# ---------------------------------------------------------------- errors

class SymbolError(ValueError):
    """The request is refused; nothing was written and no value was invented."""


class UnsupportedAccess(SymbolError):
    """Type, space or location is not representable or not proven."""


class OutOfRange(SymbolError):
    """Index, count, value or address outside what the CDB or the RAM allows."""


class ScopeError(SymbolError):
    """A local is not available at the current PC (or the CPU is not stopped)."""


class NullPointer(SymbolError):
    """The pointer is null."""


class WriteMismatch(SymbolError, RuntimeError):
    """The bytes read back differ from the bytes written; RAM may have been modified."""


class TargetError(SymbolError, RuntimeError):
    """Backend/engine failure (CPU running, link lost, ...)."""


# ---------------------------------------------------------------- formatting

def type_name(t):
    """Stable C-like name of a CDB type."""
    if isinstance(t, IntType):
        return t.c_name
    if isinstance(t, ArrayType):
        return t.element.c_name + ''.join(f'[{n}]' for n in t.dims)
    if isinstance(t, PointerType):
        return t.target.c_name + ' ' + {'D': '__data', 'I': '__idata', 'X': '__xdata', 'G': '__generic'}[t.kind] + ' *'
    if isinstance(t, StructType):
        return 'struct ' + t.tag
    return getattr(t, 'c_name', type(t).__name__)


def format_value(t, value):
    """Stable text of a value.  Unsigned 8-bit values are hex (``0x2a``), other integers decimal,
    arrays ``{a, b}`` (nested per dimension), pointers hex of the address, structs ``{f = v, ...}``."""
    if isinstance(t, IntType):
        if isinstance(value, list):                       # a slice of elements
            return '{' + ', '.join(format_value(t, v) for v in value) + '}'
        return f'0x{value:02x}' if (t.size == 1 and not t.signed) else str(value)
    if isinstance(t, ArrayType):
        dims = t.dims

        def build(level, items):
            if level == len(dims) - 1:
                return '{' + ', '.join(format_value(t.element, v) for v in items) + '}'
            step = len(items) // dims[level]
            return '{' + ', '.join(build(level + 1, items[i * step:(i + 1) * step]) for i in range(dims[level])) + '}'
        return build(0, list(value))
    if isinstance(t, PointerType):
        return f'0x{value:0{t.size * 2}x}'
    if isinstance(t, StructType):
        return '{' + ', '.join(f'{f.name} = {format_value(f.type, value[f.name])}' for f in t.fields) + '}'
    return str(value)


@dataclass(frozen=True)
class Access:
    """Outcome of one symbolic read or write.

    ``value``: int for a scalar or a single element, list of ints for a slice, dict for a struct;
    for a pointer variable the pointer value.  ``raw``/``address``/``space`` describe the bytes
    actually read (after the write for writes): ``space`` is the logical space of the bytes
    (``data``, ``idata``, ``xdata``); ``memory_space`` the backend space used (DATA reads are IDATA).
    """
    kind: str                  # variable | array | pointer | struct | local | memory
    name: str
    value: object
    raw: bytes
    address: int
    space: str
    type: str
    position: object = None    # cc2530_engine.Position of the PC at the access
    details: dict = field(default_factory=dict)
    previous_value: object = None
    changed: object = None     # writes only
    verified: object = None    # writes only: True after the reread matched
    ctype: object = field(default=None, compare=False, repr=False)

    @property
    def memory_space(self):
        return 'idata' if self.space in ('data', 'idata') else self.space

    @property
    def text(self):
        shown = format_value(self.ctype, self.value) if self.ctype is not None else str(self.value)
        base = f'{self.name} = {shown}  ({self.type}, {self.space} 0x{self.address:04X}, {self.raw.hex()})'
        if self.changed is not None:
            base += f'  [was {format_value(self.ctype, self.previous_value) if self.ctype is not None else self.previous_value}' \
                    f', {"changed" if self.changed else "unchanged"}, {"verified" if self.verified else "NOT verified"}]'
        return base

    def to_dict(self):
        pos = self.position
        out = {'kind': self.kind, 'name': self.name, 'value': self.value, 'type': self.type, 'space': self.space,
               'address': self.address, 'bytes': list(self.raw),
               'memory': {'space': self.memory_space, 'address': self.address, 'bytes': list(self.raw)},
               'position': None if pos is None else {
                   'address': pos.address, 'pc': pos.pc, 'bank': pos.bank, 'function': pos.function,
                   'module': pos.module, 'file': pos.file, 'line': pos.line, 'source_point': pos.source_point}}
        out.update(self.details)
        if 'values' not in out and isinstance(self.value, list):
            out['values'] = list(self.value)
        if self.changed is not None:
            out.update(previous_value=self.previous_value, changed=self.changed, verified=self.verified)
        return out


# ---------------------------------------------------------------- the layer

class Symbols:
    """Symbolic access on top of a parsed ``Cdb`` and an ``Engine`` (whose ``target`` is used for memory).

    ``xdata_ram``: exclusive end of the XDATA SRAM that may be read and written (CC2530: 0x2000;
    above it XDATA is peripheral registers and flash).  ``max_bytes``: bytes per access.
    """

    def __init__(self, cdb, engine, *, xdata_ram=0x2000, max_bytes=64):
        if not 1 <= xdata_ram <= 0x10000 or not 1 <= max_bytes <= 256:
            raise ValueError('invalid xdata_ram or max_bytes')
        self.cdb, self.engine, self.target = cdb, engine, engine.target
        self.xdata_ram, self.max_bytes = xdata_ram, max_bytes

    # ------------------------------------------------------------ infrastructure
    def _limit(self, logical):
        return {'DATA': 0x80, 'IDATA': 0x100, 'XDATA': self.xdata_ram}[logical]

    @staticmethod
    def _ident(name, what='symbol'):
        if not isinstance(name, str) or not IDENT.fullmatch(name):
            raise SymbolError(f'expected a simple C identifier as {what}')
        return name

    @staticmethod
    def _integer(value, what='value'):
        if isinstance(value, bool) or not isinstance(value, int):
            raise SymbolError(f'{what} must be an integer')
        return value

    def _position(self):
        """Current position; the CPU must be halted."""
        try:
            return self.engine.position()
        except (EngineError, BackendError) as exc:
            raise TargetError(f'target position unavailable: {exc}') from exc

    def _check_ram(self, logical, address, size, limit_bytes=True):
        if logical not in _BACKEND:
            raise UnsupportedAccess(f'{logical} is not readable/writable RAM')
        if address < 0 or size < 1 or address + size > self._limit(logical):
            raise OutOfRange(f'0x{address:X}+{size} lies outside {logical} RAM (limit 0x{self._limit(logical):X})')
        if limit_bytes and size > self.max_bytes:
            raise OutOfRange(f'{size} bytes exceed the limit of {self.max_bytes} per access')

    def _read(self, logical, address, size):
        self._check_ram(logical, address, size)
        try:
            data = bytes(self.target.read(_BACKEND[logical], address, size))
        except (BackendError, EngineError) as exc:
            raise TargetError(f'read of {logical} 0x{address:X}+{size} failed: {exc}') from exc
        if len(data) != size:
            raise TargetError(f'short read: {len(data)} of {size} bytes')
        return data

    def _write_checked(self, logical, address, data):
        """Write RAM and reread; returns the reread bytes."""
        self._check_ram(logical, address, len(data))
        try:
            self.target.write(_BACKEND[logical], address, bytes(data))
        except (BackendError, EngineError) as exc:
            raise TargetError(f'write of {logical} 0x{address:X}+{len(data)} failed: {exc}') from exc
        after = self._read(logical, address, len(data))
        if after != bytes(data):
            raise WriteMismatch(f'write readback mismatch at {logical} 0x{address:X}: wrote {bytes(data).hex()}, '
                                f'read {after.hex()}; RAM may have been modified')
        return after

    def _variable(self, name, module):
        self._ident(name)
        if module is not None:
            self._ident(module, 'module')
        var = self.cdb.variable(name, module)
        if var.space == 'CODE':
            raise UnsupportedAccess(f'{name} is in CODE space; only RAM variables are accessible')
        if isinstance(var.type, FloatType):
            raise UnsupportedAccess(f'{name} is a float; floating point layout is not proven')
        self._check_ram(var.space, var.address, var.size, limit_bytes=False)
        return var

    @staticmethod
    def _values(raw, itype):
        return [itype.decode(raw[i:i + itype.size]) for i in range(0, len(raw), itype.size)]

    def _access(self, kind, name, value, raw, address, logical, ctype, position, details=None, **write):
        return Access(kind, name, value, bytes(raw), address, logical.lower(), type_name(ctype), position,
                      details or {}, ctype=ctype, **write)

    def _scalar_write(self, kind, name, itype, logical, address, new_value, position, details, previous_raw):
        try:
            data = itype.encode(self._integer(new_value))     # range checked before touching the target
        except ValueError as exc:
            if isinstance(exc, SymbolError):
                raise
            raise OutOfRange(str(exc)) from exc
        previous = itype.decode(previous_raw)
        if previous_raw == data:
            return self._access(kind, name, previous, previous_raw, address, logical, itype, position, details,
                                previous_value=previous, changed=False, verified=True)
        after = self._write_checked(logical, address, data)
        return self._access(kind, name, itype.decode(after), after, address, logical, itype, position, details,
                            previous_value=previous, changed=True, verified=True)

    # ------------------------------------------------------------ globals and statics
    def read_variable(self, name, module=None):
        """Read a global/static: integer, whole array, pointer value (not dereferenced) or struct."""
        var = self._variable(name, module)
        t, position = var.type, self._position()
        raw = self._read(var.space, var.address, var.size)
        details = {'module': var.module, 'static': var.is_static}
        if isinstance(t, IntType):
            value = t.decode(raw)
        elif isinstance(t, ArrayType):
            value = self._values(raw, t.element)
            details.update(dimensions=list(t.dims), length=t.count)
        elif isinstance(t, PointerType):
            value = int.from_bytes(raw[:2] if t.kind == 'G' else raw, 'little')
            if t.kind == 'G':
                tag = raw[2]
                details.update(tag=tag, tag_space=PointerType.GENERIC_TAGS.get(tag))
        elif isinstance(t, StructType):
            value = {f.name: f.type.decode(raw[f.offset:f.offset + f.type.size]) for f in t.fields}
            details['fields'] = [{'name': f.name, 'offset': f.offset, 'type': type_name(f.type)} for f in t.fields]
        else:
            raise UnsupportedAccess(f'{name}: type {type_name(t)} is not readable')
        kind = {IntType: 'variable', ArrayType: 'array', PointerType: 'pointer', StructType: 'struct'}[type(t)]
        return self._access(kind, name, value, raw, var.address, var.space, t, position, details)

    def write_variable(self, name, value, module=None):
        """Write an integer scalar global/static (signed or unsigned, 8/16/32 bit) and reread it."""
        var = self._variable(name, module)
        if not isinstance(var.type, IntType):
            raise UnsupportedAccess(f'{name} is {type_name(var.type)}; only integer scalars can be written by name')
        position = self._position()
        details = {'module': var.module, 'static': var.is_static}
        return self._scalar_write('variable', name, var.type, var.space, var.address, value, position, details,
                                  self._read(var.space, var.address, var.size))

    # ------------------------------------------------------------ arrays
    def _array(self, name, module):
        var = self._variable(name, module)
        if not isinstance(var.type, ArrayType):
            raise UnsupportedAccess(f'{name} is {type_name(var.type)}, not an integer array')
        return var, var.type

    def _array_slice(self, array, indices, start, count):
        if indices is not None:
            if start != 0 or count != 1:
                raise OutOfRange('indices must specify one in-range index per dimension; do not combine with start/count')
            try:
                start, count = array.flat_index(list(indices)), 1
            except (TypeError, ValueError) as exc:
                raise OutOfRange('indices must specify one in-range index per dimension') from exc
        for number in (start, count):
            self._integer(number, 'start/count')
        if start < 0 or count < 1 or start + count > array.count:
            raise OutOfRange(f'array range [{start}, {start + count}) outside 0..{array.count}')
        if count * array.element.size > self.max_bytes:
            raise OutOfRange(f'{count * array.element.size} bytes exceed the limit of {self.max_bytes} per access')
        return start, count

    def read_array(self, name, indices=None, start=0, count=1, module=None):
        """One element (``indices``) or a flat slice (``start``/``count``) of an integer array."""
        var, array = self._array(name, module)
        start, count = self._array_slice(array, indices, start, count)
        width = array.element.size
        position = self._position()
        raw = self._read(var.space, var.address + start * width, count * width)
        values = self._values(raw, array.element)
        details = {'module': var.module, 'start': start, 'count': count, 'length': array.count,
                   'dimensions': list(array.dims), 'values': values}
        if indices is not None:
            details['indices'] = list(indices)
        return self._access('array', name, values[0] if indices is not None else values, raw,
                            var.address + start * width, var.space, array.element, position, details)

    def write_array(self, name, indices, value, module=None):
        """Write one element of an integer array (one in-range index per dimension) and reread it."""
        if indices is None:
            raise OutOfRange('indices are required')
        var, array = self._array(name, module)
        start, _ = self._array_slice(array, indices, 0, 1)
        width = array.element.size
        address = var.address + start * width
        position = self._position()
        details = {'module': var.module, 'indices': list(indices), 'start': start, 'length': array.count,
                   'dimensions': list(array.dims)}
        return self._scalar_write('array', name, array.element, var.space, address, value, position, details,
                                  self._read(var.space, address, width))

    # ------------------------------------------------------------ pointers
    def _pointer(self, name, module):
        var = self._variable(name, module)
        if not isinstance(var.type, PointerType):
            raise UnsupportedAccess(f'{name} is {type_name(var.type)}, not a data pointer')
        return var, var.type

    def _target(self, var, ptr, index, count):
        """Read the pointer; return (pointer bytes, pointer value, logical space, effective address, size)."""
        raw = self._read(var.space, var.address, ptr.size)
        try:
            target = ptr.resolve(raw)
        except UnsupportedSymbol as exc:
            raise UnsupportedAccess(f'{var.name}: {exc}') from exc
        except ValueError as exc:
            raise OutOfRange(f'{var.name}: {exc}') from exc
        if target.is_null:
            raise NullPointer(f'{var.name}: null pointer cannot be dereferenced')
        for number in (index, count):
            self._integer(number, 'index/count')
        if index < 0 or count < 1:
            raise OutOfRange('index must be >= 0 and count >= 1')
        width = ptr.target.size
        effective = target.address + index * width
        if effective + count * width > self._limit(target.space):
            raise OutOfRange(f'{var.name}: pointer target 0x{effective:X}+{count * width} outside {target.space} RAM')
        return raw, target, effective, count * width

    def _pointer_details(self, var, raw, target, index, count):
        details = {'module': var.module, 'pointer': target.address, 'pointer_space': target.space.lower(),
                   'pointer_address': var.address, 'pointer_bytes': list(raw), 'index': index, 'count': count}
        return details

    def read_pointer(self, name, index=0, count=1, module=None):
        """Dereference an integer pointer: ``count`` elements starting at element ``index``."""
        var, ptr = self._pointer(name, module)
        position = self._position()
        raw, target, effective, size = self._target(var, ptr, index, count)
        data = self._read(target.space, effective, size)
        values = self._values(data, ptr.target)
        details = self._pointer_details(var, raw, target, index, count)
        details['values'] = values
        return self._access('pointer', name, values, data, effective, target.space, ptr.target, position, details)

    def write_pointer(self, name, index, value, module=None):
        """Write one integer through a pointer (element ``index``) and reread it."""
        var, ptr = self._pointer(name, module)
        position = self._position()
        raw, target, effective, size = self._target(var, ptr, index, 1)
        details = self._pointer_details(var, raw, target, index, 1)
        return self._scalar_write('pointer', name, ptr.target, target.space, effective, value, position, details,
                                  self._read(target.space, effective, size))

    # ------------------------------------------------------------ structures
    def _struct(self, name, module):
        var = self._variable(name, module)
        if not isinstance(var.type, StructType):
            raise UnsupportedAccess(f'{name} is {type_name(var.type)}, not a structure of integers')
        return var, var.type

    def read_struct(self, name, module=None):
        return self.read_variable(self._struct(name, module)[0].name, module)

    def write_struct_field(self, name, field_name, value, module=None):
        """Write one integer field of a structure and reread it."""
        var, struct = self._struct(name, module)
        member = struct.field(self._ident(field_name, 'field'))
        address = var.address + member.offset
        position = self._position()
        details = {'module': var.module, 'field': field_name, 'offset': member.offset}
        return self._scalar_write('struct', f'{name}.{field_name}', member.type, var.space, address, value, position,
                                  details, self._read(var.space, address, member.type.size))

    # ------------------------------------------------------------ locals and parameters
    def read_local(self, name):
        """Local or parameter ``name`` valid at the current PC (CPU halted)."""
        self._ident(name)
        position = self._position()
        pc = position.address
        try:
            local = self.cdb.local(name, pc)
        except LocalUnavailable as exc:
            raise ScopeError(str(exc)) from exc
        details = {'module': local.module, 'function': local.function, 'pc': pc, 'location': local.kind,
                   'valid_from': local.valid_from, 'valid_until': local.valid_until}
        if local.requires_source_point:
            if not position.source_point:
                raise ScopeError(f'{name}: the XDATA frame local is available only at a mapped source point '
                                 f'(PC 0x{pc:X} is mid-line)')
            xsp = int.from_bytes(self._read('IDATA', local.address, 2), 'little')
            address, logical = xsp + local.offset, 'XDATA'
            details.update(xsp=xsp, frame_offset=local.offset)
        else:
            address, logical = local.address, 'IDATA'
        raw = self._read(logical, address, local.type.size)
        return self._access('local', name, local.type.decode(raw), raw, address, logical, local.type, position, details)

    def write_local(self, name, value):
        """Write a local/parameter at the current PC and reread it."""
        before = self.read_local(name)
        logical = _LOGICAL[before.space]
        return self._scalar_write('local', name, before.ctype, logical, before.address, value, before.position,
                                  dict(before.details), before.raw)

    # ------------------------------------------------------------ raw RAM and registers
    def read_memory(self, space, address, length):
        """Raw RAM: ``data`` (0..0x7f), ``idata`` (0..0xff) or SRAM ``xdata``; at most ``max_bytes``."""
        if space not in _LOGICAL:
            raise UnsupportedAccess("space must be 'data', 'idata' or 'xdata' (RAM only)")
        self._integer(address, 'address')
        self._integer(length, 'length')
        position = self._position()
        raw = self._read(_LOGICAL[space], address, length)
        return Access('memory', f'{space}[0x{address:X}]', list(raw), raw, address, space, f'{length} bytes', position, {})

    def read_registers(self):
        """Registers of the stopped target (R0-R7, ACC, B, SP, PSW, DPL/DPH/DPTR, PC, bank) and the position."""
        try:
            registers = self.engine.registers()
        except (EngineError, BackendError) as exc:
            raise TargetError(f'registers unavailable: {exc}') from exc
        return {'registers': dict(registers), 'position': self._position()}
