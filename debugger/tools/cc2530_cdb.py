#!/usr/bin/env python3
"""Offline interpreter of the CDB files produced by ``xlink --cdb`` (xlink/app/src/cdb.rs).

Standard library only: no process, no port, no target.  Typical use::

    from cc2530_cdb import load_cdb
    cdb = load_cdb('GenericApp.cdb')               # strict: corrupt records raise CdbSyntaxError
    f = cdb.function('osalInitTasks')              # Function(entry, exit, lines, ...)
    cdb.function_at(0x35A00)                       # address -> function
    cdb.line_containing(0x35A00)                   # address -> LineEntry (file, line, address)
    cdb.resolve_line('OSAL_GenericApp.c', 120)     # file:line -> one address (explicit choice)
    v = cdb.variable('tasksEvents')                # Variable(space='XDATA', address, type=PointerType)
    cdb.locals_at(0x35A00)                         # locals/parameters valid at a PC

What the CDB contains (record semantics follow sdcdb's symbol/cdb parser, without its
behaviour of arming breakpoints):

``M:<module>``
    Starts a module; the following records belong to it.
``F:<scope>$<name>$0_0$0({2}DF,SV:S),C,0,0,<interrupt>,<intno>,<bank>`` and the twin ``S:`` record
    A function.  Scope ``G`` is public, ``F<module>`` is file-static.  The type is always the
    generic ``void`` signature: return and parameter types are NOT in the CDB.
``S:<scope>$<name>$0_0$0({<size>}<type>),<space>,0,0`` + ``L:<scope>$<name>$0_0$0:<hex>``
    A global (``G``) or file-static (``F<module>``) variable and its linked address.  Spaces:
    ``E`` DATA, ``G`` IDATA, ``F`` XDATA, ``C`` CODE.  Types are a comma separated chain:
    ``SC|SI|SL:S|U`` integers of 1/2/4 bytes, ``SF:S`` float, ``DA<n>d,...`` arrays (up to four
    dimensions, outermost first), ``DD|DI|DX|DG`` pointers (DATA, IDATA, XDATA, generic with a
    three byte layout low, high, tag) and ``ST<tag>:S`` structures (``T:`` records).
``T:F<module>$<tag>[({<offset>}S:S$<field>$0_0$0({<size>}<int type>),Z,0,0)...]``
    Structure layout; contiguous integer fields only.
``L:G$<f>$0$0:<hex>`` / ``L:F<module>$<f>$0$0:<hex>`` function entry (linear flash address, banked
    code is above 0x8000, see :func:`linear_to_pc`); ``L:X<scope>$<f>$0$0:<hex>`` the single exit
    address (address of the last return or of the last line, whichever is later: the CDB does NOT
    list every return instruction); ``L:C$<file>$<line>$<level>_<sub>$<block>:<hex>`` one C line.
``#ICC8051-LOCAL <module> <function> <name> <type> <vreg-address> <from> <until>``
    A local or parameter in consecutive IDATA/DATA virtual registers, valid for
    ``from <= PC < until``.  ``#ICC8051-LOCAL-XSTACK ... <xsp-address> <offset> <from> <until>``:
    the object lives in XDATA at ``(little-endian 16 bit value at IDATA xsp-address) + offset``;
    ``requires_source_point`` is set because the frame is consistent only at mapped line starts.
    The CDB does not distinguish locals from parameters.

Not in the CDB (so not exposed): function definition line, return/parameter types, every return
address, register variables, bit/SFR/bank variables.  ``Function.first_line`` is the first mapped
line, a best-effort stand-in for the definition line.

Corruption versus lack of support.  A record that violates the grammar or is inconsistent
(bad hex, size not matching its type, address outside its space, duplicate, orphan, function
without exit, line outside its function, ...) is *corrupt*: ``load_cdb(strict=True)`` raises
:class:`CdbSyntaxError` with the line number; ``strict=False`` omits it and lists it in
``cdb.problems``.  A well formed record the model cannot represent (pointer to struct, code
pointer, float array, SFR/bit space, local scope ...) is *unsupported*: it is always listed in
``cdb.problems`` and looking the symbol up raises :class:`UnsupportedSymbol`.
"""
import bisect
import dataclasses
import hashlib
import math
import re
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path

__all__ = [
    'Cdb', 'load_cdb', 'parse_cdb', 'CdbError', 'CdbSyntaxError', 'UnsupportedSymbol', 'SymbolNotFound',
    'AmbiguousSymbol', 'AmbiguousLine', 'LineNotFound', 'LocalUnavailable', 'Problem', 'IntType', 'FloatType',
    'ArrayType', 'PointerType', 'PointerTarget', 'StructType', 'StructField', 'Variable', 'Function',
    'LineEntry', 'Local', 'Module', 'linear_to_pc', 'pc_to_linear',
]

SPACES = {'E': 'DATA', 'G': 'IDATA', 'F': 'XDATA', 'C': 'CODE'}
SPACE_LIMIT = {'DATA': 0x80, 'IDATA': 0x100, 'XDATA': 0x10000, 'CODE': 0x40000}
MAX_ARRAY_DIM = 4096          # same bound as the generator
MAX_ARRAY_RANK = 4
MAX_FILE_BYTES = 64 << 20


# ---------------------------------------------------------------- errors

class CdbError(Exception):
    """Base class of every error raised by this module."""


class CdbSyntaxError(CdbError):
    """Corrupt or inconsistent CDB record (``lineno`` is 1-based, 0 for whole-file problems)."""

    def __init__(self, lineno, text, reason):
        super().__init__(f'CDB line {lineno}: {reason}: {text[:160]!r}' if lineno else f'CDB: {reason}')
        self.lineno, self.text, self.reason = lineno, text, reason


class UnsupportedSymbol(CdbError):
    """The symbol exists but its record cannot be represented."""


class SymbolNotFound(CdbError, LookupError):
    pass


class AmbiguousSymbol(CdbError, LookupError):
    pass


class LineNotFound(CdbError, LookupError):
    """No code for ``file:line``; ``next_line`` is the next mapped line of the file, if any."""

    def __init__(self, message, next_line=None):
        super().__init__(message)
        self.next_line = next_line


class AmbiguousLine(CdbError, LookupError):
    """``file:line`` maps to several addresses and no explicit choice was given."""

    def __init__(self, file, line, entries):
        super().__init__(f'{file}:{line} maps to {len(entries)} addresses '
                         + ', '.join(f'0x{e.address:X}' for e in entries)
                         + "; choose 'lowest', 'highest', 'first', 'last' or an explicit address")
        self.entries = tuple(entries)


class LocalUnavailable(CdbError, LookupError):
    pass


@dataclass(frozen=True)
class Problem:
    kind: str          # 'corrupt' (only with strict=False) or 'unsupported'
    lineno: int
    text: str
    reason: str


# ---------------------------------------------------------------- types

@dataclass(frozen=True)
class IntType:
    size: int          # 1, 2 or 4
    signed: bool

    @property
    def minimum(self):
        return -(1 << (self.size * 8 - 1)) if self.signed else 0

    @property
    def maximum(self):
        return (1 << (self.size * 8 - (1 if self.signed else 0))) - 1

    @property
    def c_name(self):
        return ('signed ' if self.signed else 'unsigned ') + {1: 'char', 2: 'int', 4: 'long'}[self.size]

    def decode(self, data):
        if len(data) != self.size:
            raise ValueError(f'expected {self.size} bytes, got {len(data)}')
        return int.from_bytes(bytes(data), 'little', signed=self.signed)

    def encode(self, value):
        if isinstance(value, bool) or not isinstance(value, int) or not self.minimum <= value <= self.maximum:
            raise ValueError(f'value outside the range of {self.c_name}')
        return value.to_bytes(self.size, 'little', signed=self.signed)


@dataclass(frozen=True)
class FloatType:
    size: int = 4
    c_name = 'float'

    def decode(self, data):
        if len(data) != 4:
            raise ValueError('expected 4 bytes')
        return struct.unpack('<f', bytes(data))[0]


@dataclass(frozen=True)
class ArrayType:
    dims: tuple        # outermost first, 1..4 entries
    element: IntType

    @property
    def count(self):
        return math.prod(self.dims)

    @property
    def size(self):
        return self.count * self.element.size

    @property
    def is_opaque_bytes(self):
        """``unsigned char[n]``: how the generator describes objects it cannot type."""
        return len(self.dims) == 1 and self.element == IntType(1, False)

    def flat_index(self, indices):
        """Row-major flat element index; one in-range index per dimension is required."""
        if len(indices) != len(self.dims) or any(isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < n
                                                 for i, n in zip(indices, self.dims)):
            raise ValueError('need one in-range index per dimension')
        flat = 0
        for index, dim in zip(indices, self.dims):
            flat = flat * dim + index
        return flat

    def element_offset(self, indices):
        return self.flat_index(indices) * self.element.size


@dataclass(frozen=True)
class PointerTarget:
    space: str         # DATA, IDATA or XDATA
    address: int
    is_null: bool


@dataclass(frozen=True)
class PointerType:
    kind: str          # 'D' DATA, 'I' IDATA, 'X' XDATA, 'G' generic (low, high, tag)
    target: IntType

    _SIZE = {'D': 1, 'I': 1, 'X': 2, 'G': 3}
    GENERIC_TAGS = {0: 'XDATA', 1: 'IDATA'}      # the only tags verified on the CC2530 fixtures

    @property
    def size(self):
        return self._SIZE[self.kind]

    def resolve(self, raw):
        """Decode the pointer bytes read from the target into (space, address).

        A generic pointer with a tag other than 0 (XDATA) or 1 (IDATA) raises
        :class:`UnsupportedSymbol` (the tag of CODE/DATA generic pointers is not verified).
        """
        if len(raw) != self.size:
            raise ValueError(f'expected {self.size} bytes, got {len(raw)}')
        raw = bytes(raw)
        if self.kind == 'G':
            space = self.GENERIC_TAGS.get(raw[2])
            if space is None:
                raise UnsupportedSymbol(f'generic pointer tag 0x{raw[2]:02X} does not identify supported RAM')
            address = int.from_bytes(raw[:2], 'little')
        else:
            space = {'D': 'DATA', 'I': 'IDATA', 'X': 'XDATA'}[self.kind]
            address = int.from_bytes(raw, 'little')
        if address >= SPACE_LIMIT[space]:
            raise ValueError(f'pointer 0x{address:X} outside {space}')
        return PointerTarget(space, address, address == 0)


@dataclass(frozen=True)
class StructField:
    name: str
    offset: int
    type: IntType


@dataclass(frozen=True)
class StructType:
    tag: str
    module: str
    size: int
    fields: tuple

    def field(self, name):
        for item in self.fields:
            if item.name == name:
                return item
        raise SymbolNotFound(f'struct {self.tag} has no field {name!r}')


# ---------------------------------------------------------------- model

@dataclass(frozen=True)
class LineEntry:
    address: int       # linear CODE address
    file: str          # basename, as in the CDB (may be a header)
    line: int
    module: str
    function: str
    level: int
    block: int
    order: int = field(default=0, compare=False, repr=False)   # position among the CDB line records


@dataclass(frozen=True)
class Function:
    name: str
    module: str
    is_static: bool
    entry: int
    exit: int                  # address of the (last) return; the only exit the CDB records.
                               # Older CDBs may set it to the next function's entry.
    interrupt: int
    interrupt_number: int
    bank: int
    lines: tuple               # LineEntry sorted by address, then file order

    @property
    def interval(self):
        """Inclusive ``(entry, exit)``; the instruction at ``exit`` is part of the function."""
        return self.entry, self.exit

    @property
    def exits(self):
        return (self.exit,)

    @property
    def first_line(self):
        """First mapped line (lowest address).  The real definition line is not in the CDB."""
        return self.lines[0] if self.lines else None

    def contains(self, address, tail=0):
        return self.entry <= address <= self.exit + tail


@dataclass(frozen=True)
class Variable:
    name: str
    module: str
    is_static: bool
    type: object
    size: int
    space: str                 # DATA, IDATA, XDATA, CODE
    address: int

    @property
    def end(self):
        return self.address + self.size


@dataclass(frozen=True)
class Local:
    module: str
    function: str
    name: str
    type: IntType
    kind: str                  # 'vreg' (consecutive virtual registers) or 'xstack' (?XSP frame)
    valid_from: int            # valid for valid_from <= pc < valid_until
    valid_until: int
    address: int               # vreg: IDATA/DATA address; xstack: IDATA address of ?XSP (16 bit LE)
    offset: int = 0            # xstack: frame offset added to ?XSP

    @property
    def space(self):
        return 'DATA' if self.kind == 'vreg' else 'XDATA'

    @property
    def requires_source_point(self):
        return self.kind == 'xstack'

    def valid_at(self, pc):
        return self.valid_from <= pc < self.valid_until


@dataclass
class Module:
    name: str
    functions: list = field(default_factory=list)
    variables: list = field(default_factory=list)
    files: set = field(default_factory=set)      # files of its line records (sources and headers)

    @property
    def main_source(self):
        name = self.name + '.c'
        return name if name in self.files else None


# ---------------------------------------------------------------- banked addresses

def linear_to_pc(address):
    """Linear flash address -> ``(bank, pc)``; bank is None below 0x8000 (common area)."""
    if not 0 <= address < SPACE_LIMIT['CODE']:
        raise ValueError('address outside CODE')
    if address < 0x8000:
        return None, address
    return address >> 15, 0x8000 | (address & 0x7FFF)


def pc_to_linear(pc, bank=None):
    """Inverse of :func:`linear_to_pc`; a PC at or above 0x8000 needs its bank (1..7)."""
    if not 0 <= pc < 0x10000:
        raise ValueError('PC outside 16 bits')
    if pc < 0x8000:
        return pc
    if bank is None or not 1 <= bank <= 7:
        raise ValueError('bank 1..7 required for a PC in the banked window')
    return (bank << 15) | (pc & 0x7FFF)


# ---------------------------------------------------------------- parser

_IDENT = r'[A-Za-z_]\w*'
_SCOPE = r'(?:G|F[A-Za-z_]\w*)'
_HEX = r'[0-9A-Fa-f]{1,8}'
_MODULE = re.compile(rf'M:({_IDENT})')
_FUNC = re.compile(rf'F:({_SCOPE})\$({_IDENT})\$0_0\$0\(\{{(\d+)\}}DF,S[A-Z]:[SU]\),C,0,0,(\d+),(\d+),(\d+)')
_SYM = re.compile(rf'S:({_SCOPE})\$({_IDENT})\$(\d+)_(\d+)\$(\d+)\(\{{(\d+)\}}([^()]*)\),([A-Z]),(\d+),(-?\d+)')
_STRUCT_HEAD = re.compile(rf'T:F({_IDENT})\$({_IDENT})\[(.*)\]')
_STRUCT_FIELD = re.compile(rf'\(\{{(\d+)\}}S:S\$({_IDENT})\$0_0\$0\(\{{(\d+)\}}(S[CIL]:[SU])\),Z,0,0\)')
_LINE = re.compile(rf'L:C\$([\w.+\- ]+)\$(\d+)\$(\d+)(?:_(\d+))?\$(\d+):({_HEX})')
_EXIT = re.compile(rf'L:X({_SCOPE})\${_IDENT}\$\d+\$\d+:({_HEX})')
_LINK = re.compile(rf'L:({_SCOPE})\$({_IDENT})\$(\d+(?:_\d+)?)\$(\d+):({_HEX})')
_LOCAL = re.compile(rf'#ICC8051-LOCAL ({_IDENT}) ({_IDENT}) ({_IDENT}) (S[CIL]:[SU]) ({_HEX}) ({_HEX}) ({_HEX})')
_XLOCAL = re.compile(rf'#ICC8051-LOCAL-XSTACK ({_IDENT}) ({_IDENT}) ({_IDENT}) (S[CIL]:[SU]) ({_HEX}) ({_HEX}) ({_HEX}) ({_HEX})')
_DECL = re.compile(r'D(?:[FGCXDIP]|A\d+d)$')
_SPEC = re.compile(r'S(?:[CILSVFX]|T[A-Za-z_]\w*|B\d+\$\d+):[SU]$')
_SCALAR = {'SC': 1, 'SI': 2, 'SL': 4}


class _Unsupported(Exception):
    pass


class _Corrupt(Exception):
    pass


def _scope_module(scope, current):
    return current if scope == 'G' else scope[1:]


def _int_type(token):
    match = re.fullmatch(r'S([CIL]):([SU])', token)
    if not match:
        return None
    return IntType({'C': 1, 'I': 2, 'L': 4}[match.group(1)], match.group(2) == 'S')


def _parse_type(text, size, module, structs):
    """Type chain + declared size -> type object, or _Corrupt / _Unsupported."""
    tokens = text.split(',')
    if size < 1:
        raise _Corrupt('zero size')
    for index, token in enumerate(tokens):
        last = index == len(tokens) - 1
        if not (_SPEC.fullmatch(token) if last else _DECL.fullmatch(token)):
            raise _Corrupt(f'malformed type token {token!r}')
    spec, decls = tokens[-1], tokens[:-1]
    scalar = _int_type(spec)
    if not decls:
        if scalar:
            result = scalar
        elif spec == 'SF:S':
            result = FloatType()
        elif spec.startswith('ST') and spec.endswith(':S'):
            struct_type = structs.get((module, spec[2:-2]))
            if struct_type is None:
                raise _Corrupt(f'structure {spec[2:-2]!r} has no T record in module {module}')
            result = struct_type
        else:
            raise _Unsupported(f'unsupported specifier {spec}')
    elif all(d.startswith('DA') for d in decls):
        dims = tuple(int(d[2:-1]) for d in decls)
        if 0 in dims:
            raise _Corrupt('array dimension 0')
        if len(dims) > MAX_ARRAY_RANK:
            raise _Unsupported('more than four array dimensions')
        if max(dims) > MAX_ARRAY_DIM:
            raise _Unsupported(f'array dimension above {MAX_ARRAY_DIM}')
        if not scalar:
            raise _Unsupported('array of non-integer elements')
        result = ArrayType(dims, scalar)
    elif len(decls) == 1 and decls[0] in ('DD', 'DI', 'DX', 'DG'):
        if not scalar:
            raise _Unsupported('pointer to a non-integer type')
        result = PointerType(decls[0][1], scalar)
    else:
        raise _Unsupported('unsupported declarator chain ' + ','.join(decls))
    if getattr(result, 'size') != size:
        raise _Corrupt(f'declared size {size} does not match the type ({result.size})')
    return result


class Cdb:
    """A parsed CDB; build it with :func:`load_cdb` or :func:`parse_cdb`."""

    def __init__(self):
        self.sha256 = None
        self.path = None
        self.line_count = 0
        self.load_seconds = 0.0
        self.problems = []
        self.modules = {}              # name -> Module, in file order
        self.functions = []            # file order
        self.variables = []            # globals and file statics, file order
        self.locals = []
        self.structs = {}              # (module, tag) -> StructType
        self._funcs = {}               # (module or None for public, name) -> Function
        self._vars = {}                # same key -> Variable
        self._bad_vars = {}            # same key -> reason
        self._sorted_funcs = []
        self._starts = []
        self._lines = []               # every LineEntry sorted by address
        self._line_addrs = []
        self._by_file = {}             # file -> {line: [LineEntry sorted by address]}
        self._source_points = frozenset()

    # ---- problems
    def _problem(self, kind, lineno, text, reason, strict):
        if kind == 'corrupt' and strict:
            raise CdbSyntaxError(lineno, text, reason)
        self.problems.append(Problem(kind, lineno, text, reason))

    @property
    def unsupported(self):
        return [p for p in self.problems if p.kind == 'unsupported']

    @property
    def corrupt(self):
        return [p for p in self.problems if p.kind == 'corrupt']

    # ---- functions
    def function(self, name, module=None):
        """A public function, or with ``module`` that module's function (static included)."""
        if module is not None:
            for key in ((module, name), (None, name)):
                found = self._funcs.get(key)
                if found is not None and found.module == module:
                    return found
            raise SymbolNotFound(f'no function {name!r} in module {module!r}')
        found = self._funcs.get((None, name))
        if found is not None:
            return found
        statics = [f for f in self.functions if f.name == name]
        if len(statics) == 1:
            return statics[0]
        if statics:
            raise AmbiguousSymbol(f'static function {name!r} exists in modules: '
                                  + ', '.join(f.module for f in statics))
        raise SymbolNotFound(f'no function {name!r}')

    def function_at(self, address, tail=0):
        """Function whose ``[entry, exit + tail]`` contains the linear address, else None.

        ``tail`` lets the caller include the bytes of the final return instruction.
        """
        i = bisect.bisect_right(self._starts, address) - 1
        if i >= 0 and self._sorted_funcs[i].contains(address, tail):
            return self._sorted_funcs[i]
        return None

    def function_by_entry(self, address):
        i = bisect.bisect_left(self._starts, address)
        if i < len(self._starts) and self._starts[i] == address:
            return self._sorted_funcs[i]
        return None

    # ---- lines
    def files(self):
        return sorted(self._by_file)

    def _file(self, file):
        name = str(file).replace('\\', '/').rsplit('/', 1)[-1]
        if name not in self._by_file:
            raise SymbolNotFound(f'no code mapped for file {name!r}')
        return name

    def mapped_lines(self, file):
        return sorted(self._by_file[self._file(file)])

    def lines_at(self, address):
        """All line records exactly at ``address`` (file order is preserved)."""
        i = bisect.bisect_left(self._line_addrs, address)
        out = []
        while i < len(self._lines) and self._lines[i].address == address:
            out.append(self._lines[i])
            i += 1
        return out

    def is_source_point(self, address):
        """True if a line record starts exactly at ``address`` (where XSTACK locals are valid)."""
        return address in self._source_points

    def line_containing(self, address, tail=0):
        """Line record in force at ``address``: the last record at or below it in the same function.

        None when the address is outside every function or precedes its first line.  If several
        records share the greatest address, the last one in file order is returned; use
        :meth:`lines_at` for the complete list.
        """
        function = self.function_at(address, tail)
        if function is None or not function.lines:
            return None
        addrs = [e.address for e in function.lines]
        i = bisect.bisect_right(addrs, address) - 1
        return function.lines[i] if i >= 0 else None

    def addresses_for_line(self, file, line):
        """Every entry mapped to ``file:line``, sorted by address (empty if the line has no code)."""
        return list(self._by_file[self._file(file)].get(line, ()))

    def resolve_line(self, file, line, choose='unique', on_missing='error'):
        """One address for ``file:line``.

        ``choose`` applies when the line maps to several addresses: ``'unique'`` (default) raises
        :class:`AmbiguousLine`; ``'lowest'``/``'highest'`` pick by address; ``'first'``/``'last'`` by
        CDB order; an ``int`` must be one of the candidate addresses.  ``on_missing='next'`` moves
        to the next mapped line of the file instead of raising :class:`LineNotFound`.  Returns the
        :class:`LineEntry`.
        """
        name = self._file(file)
        table = self._by_file[name]
        if line not in table:
            later = sorted(n for n in table if n > line)
            if on_missing == 'next' and later:
                line = later[0]
            else:
                raise LineNotFound(f'{name}:{line} has no code', later[0] if later else None)
        entries = table[line]
        if len(entries) == 1 and (choose in ('unique', 'lowest', 'highest', 'first', 'last') or isinstance(choose, int)):
            if isinstance(choose, int) and choose != entries[0].address:
                raise ValueError(f'0x{choose:X} is not an address of {name}:{line}')
            return entries[0]
        if isinstance(choose, int) and not isinstance(choose, bool):
            for entry in entries:
                if entry.address == choose:
                    return entry
            raise ValueError(f'0x{choose:X} is not an address of {name}:{line}')
        if choose == 'lowest':
            return entries[0]
        if choose == 'highest':
            return entries[-1]
        if choose in ('first', 'last'):
            ordered = sorted(entries, key=lambda e: e.order)
            return ordered[0] if choose == 'first' else ordered[-1]
        if choose == 'unique':
            raise AmbiguousLine(name, line, entries)
        raise ValueError(f'invalid choice {choose!r}')

    # ---- variables
    def variable(self, name, module=None):
        """Public variable ``name``; with ``module``, that module's static or public variable.

        Raises :class:`UnsupportedSymbol` for a recorded but unrepresentable variable,
        :class:`AmbiguousSymbol` when several modules have a static of that name.
        """
        def fetch(key):
            if key in self._bad_vars:
                raise UnsupportedSymbol(f'{name}: {self._bad_vars[key][1]}')
            return self._vars.get(key)
        if module is not None:
            if (module, name) in self._bad_vars or (module, name) in self._vars:
                return fetch((module, name))
            public = (None, name)
            if public in self._bad_vars and self._bad_vars[public][0] == module:
                return fetch(public)
            found = self._vars.get(public)
            if found is not None and found.module == module:
                return found
            raise SymbolNotFound(f'no variable {name!r} in module {module!r}')
        found = fetch((None, name))
        if found is not None:
            return found
        statics = sorted(k for k in set(self._vars) | set(self._bad_vars) if k[0] is not None and k[1] == name)
        if len(statics) == 1:
            return fetch(statics[0])
        if statics:
            raise AmbiguousSymbol(f'static variable {name!r} exists in modules: ' + ', '.join(k[0] for k in statics))
        raise SymbolNotFound(f'no variable {name!r}')

    # ---- locals
    def locals_at(self, pc, name=None, function=None):
        """Locals/parameters whose PC interval contains ``pc`` (optionally by name or function)."""
        return [loc for loc in self.locals if loc.valid_at(pc)
                and (name is None or loc.name == name) and (function is None or loc.function == function)]

    def local(self, name, pc):
        """The single local ``name`` valid at ``pc``; raises when none or several apply."""
        found = self.locals_at(pc, name)
        if len(found) == 1:
            return found[0]
        if not found:
            raise LocalUnavailable(f'local {name!r} unavailable at PC 0x{pc:X} '
                                   '(scope, initialization or location not represented)')
        raise AmbiguousSymbol(f'local {name!r} matches {len(found)} records at PC 0x{pc:X}')

    def summary(self):
        lines = [e for e in self._lines]
        return {'modules': len(self.modules), 'functions': len(self.functions),
                'public_functions': sum(not f.is_static for f in self.functions),
                'line_records': len(lines), 'files': len(self._by_file),
                'public_variables': sum(not v.is_static for v in self.variables),
                'static_variables': sum(v.is_static for v in self.variables),
                'locals': len(self.locals), 'problems': len(self.problems)}


def _parse(text, strict, cdb):
    lines = text.split('\n')
    if lines and lines[-1] == '':
        lines.pop()
    cdb.line_count = len(lines)
    if not lines:
        raise CdbSyntaxError(0, '', 'empty CDB')
    module = None
    raw_funcs = {}     # key -> (lineno, text, module, scope, name, interrupt, intno, bank)
    raw_syms = {}      # key -> (lineno, text, module, scope, name, size, type_text, space, onstack, offset)
    func_marks = set() # keys of S records of type DF
    raw_links = []     # (lineno, text, kind, ...) in file order
    raw_locals = []
    struct_defs = []
    sequence = 0

    def bad(lineno, text, reason):
        cdb._problem('corrupt', lineno, text, reason, strict)

    def unsupported(lineno, text, reason):
        cdb._problem('unsupported', lineno, text, reason, strict)

    for lineno, raw in enumerate(lines, 1):
        text_line = raw[:-1] if raw.endswith('\r') else raw
        if not text_line.strip():
            continue
        if text_line != text_line.strip() or '\r' in text_line:
            bad(lineno, text_line, 'stray whitespace')
            continue
        head = text_line[:2]
        if text_line.startswith('#'):
            if text_line.startswith('#ICC8051-LOCAL-XSTACK '):
                match = _XLOCAL.fullmatch(text_line)
                (raw_locals.append((lineno, text_line, 'xstack', match.groups())) if match
                 else bad(lineno, text_line, 'malformed #ICC8051-LOCAL-XSTACK record'))
            elif text_line.startswith('#ICC8051-LOCAL '):
                match = _LOCAL.fullmatch(text_line)
                (raw_locals.append((lineno, text_line, 'vreg', match.groups())) if match
                 else bad(lineno, text_line, 'malformed #ICC8051-LOCAL record'))
            elif re.match(r'#ICC8051-[A-Z][A-Z-]*( |$)', text_line):
                unsupported(lineno, text_line, 'unknown ICC8051 extension record')
            else:
                bad(lineno, text_line, 'unknown # record (the linker emits only #ICC8051- extensions)')
            continue
        if head == 'M:':
            match = _MODULE.fullmatch(text_line)
            if not match:
                bad(lineno, text_line, 'malformed module record')
                continue
            module = match.group(1)
            if module in cdb.modules:
                bad(lineno, text_line, 'duplicate module')
                continue
            cdb.modules[module] = Module(module)
            continue
        if module is None:
            bad(lineno, text_line, 'record before the first M: record')
            continue
        if head == 'F:':
            match = _FUNC.fullmatch(text_line)
            if not match:
                bad(lineno, text_line, 'malformed function record')
                continue
            scope, name, _size, interrupt, number, bank = match.groups()
            key = (None if scope == 'G' else scope[1:], name)
            if key[0] is not None and key[0] != module:
                bad(lineno, text_line, 'static function scoped to another module')
                continue
            if key in raw_funcs:
                bad(lineno, text_line, 'duplicate function record')
                continue
            if int(bank) > 7:
                bad(lineno, text_line, 'invalid bank')
                continue
            raw_funcs[key] = (lineno, text_line, _scope_module(scope, module), name, int(interrupt), int(number), int(bank))
        elif head == 'S:':
            match = _SYM.fullmatch(text_line)
            if not match:
                bad(lineno, text_line, 'malformed symbol record')
                continue
            scope, name, lvl, sub, blk, size, type_text, space, onstack, offset = match.groups()
            key = (None if scope == 'G' else scope[1:], name)
            if key[0] is not None and key[0] != module:
                bad(lineno, text_line, 'static symbol scoped to another module')
                continue
            if type_text.startswith('DF,'):
                func_marks.add((key, lineno, text_line))
                continue
            if key in raw_syms:
                bad(lineno, text_line, 'duplicate symbol record')
                continue
            raw_syms[key] = (lineno, text_line, _scope_module(scope, module), name, int(size), type_text, space,
                             onstack, offset, (lvl, sub, blk))
        elif head == 'T:':
            match = _STRUCT_HEAD.fullmatch(text_line)
            if not match:
                bad(lineno, text_line, 'malformed structure record')
                continue
            struct_defs.append((lineno, text_line, *match.groups()))
        elif head == 'L:':
            if text_line.startswith('L:C$'):
                match = _LINE.fullmatch(text_line)
                if not match:
                    bad(lineno, text_line, 'malformed line record')
                    continue
                file, number, level, sub, block, addr = match.groups()
                if int(number) < 1 or int(addr, 16) >= SPACE_LIMIT['CODE']:
                    bad(lineno, text_line, 'line number or address out of range')
                    continue
                sequence += 1
                raw_links.append(('line', lineno, text_line, module, file, int(number), int(level), int(block),
                                  int(addr, 16), sequence))
            elif text_line.startswith('L:X'):
                match = _EXIT.fullmatch(text_line)
                if not match:
                    bad(lineno, text_line, 'malformed function exit record')
                    continue
                scope = match.group(1)
                name = re.match(rf'L:X{_SCOPE}\$({_IDENT})\$', text_line).group(1)
                raw_links.append(('exit', lineno, text_line, module, (None if scope == 'G' else scope[1:], name),
                                  int(match.group(2), 16)))
            elif text_line.startswith(('L:A$', 'L:L')):
                unsupported(lineno, text_line, 'assembler/local-scope link records are not produced by xlink')
            else:
                match = _LINK.fullmatch(text_line)
                if not match:
                    bad(lineno, text_line, 'malformed link record')
                    continue
                scope, name, _level, _block, addr = match.groups()
                raw_links.append(('sym', lineno, text_line, module, (None if scope == 'G' else scope[1:], name),
                                  int(addr, 16)))
        else:
            bad(lineno, text_line, 'unknown record type')

    # ---- structures
    for lineno, text_line, owner, tag, body in struct_defs:
        key = (owner, tag)
        if key in cdb.structs:
            bad(lineno, text_line, 'duplicate structure definition')
            continue
        position, fields, expected, ok = 0, [], 0, True
        for match in _STRUCT_FIELD.finditer(body):
            if match.start() != position or len(fields) == 16:
                ok = False
                break
            position = match.end()
            offset, fname, fsize, ftype = int(match.group(1)), match.group(2), int(match.group(3)), match.group(4)
            itype = _int_type(ftype)
            if offset != expected or fsize != itype.size or any(f.name == fname for f in fields):
                ok = False
                break
            fields.append(StructField(fname, offset, itype))
            expected += itype.size
        if not ok or position != len(body) or not fields or not 1 <= expected <= 64:
            bad(lineno, text_line, 'structure fields are empty, noncontiguous, duplicated or too large')
            continue
        cdb.structs[key] = StructType(tag, owner, expected, tuple(fields))

    # ---- link addresses per symbol
    sym_addr, func_entry, func_exit = {}, {}, {}
    for item in raw_links:
        if item[0] == 'sym':
            _, lineno, text_line, mod, key, addr = item
            target = func_entry if key in raw_funcs else sym_addr
            if key in target:
                bad(lineno, text_line, 'duplicate link record')
            else:
                target[key] = (lineno, text_line, addr)
        elif item[0] == 'exit':
            _, lineno, text_line, mod, key, addr = item
            if key not in raw_funcs:
                bad(lineno, text_line, 'exit record for an unknown function')
            elif key in func_exit:
                bad(lineno, text_line, 'duplicate exit record')
            else:
                func_exit[key] = (lineno, text_line, addr)

    # ---- functions
    for key, (lineno, text_line, fmodule, name, interrupt, number, bank) in raw_funcs.items():
        if key not in func_entry:
            bad(lineno, text_line, 'function without entry link record')
            continue
        if key not in func_exit:
            bad(lineno, text_line, 'function without exit record')
            continue
        entry, exit_ = func_entry[key][2], func_exit[key][2]
        if func_entry[key][2] >= SPACE_LIMIT['CODE'] or exit_ >= SPACE_LIMIT['CODE'] or exit_ < entry:
            bad(lineno, text_line, 'function entry/exit out of range or inverted')
            continue
        cdb._funcs[key] = Function(name, fmodule, key[0] is not None, entry, exit_, interrupt, number, bank, ())
    for key, lineno, text_line in func_marks:
        if key not in raw_funcs:
            bad(lineno, text_line, 'function symbol without F record')

    # ---- lines attach to the function whose entry record precedes them
    entries_by_addr = {}
    for key, function in cdb._funcs.items():
        entries_by_addr.setdefault(function.entry, []).append(key)
    current = None
    line_lists = {key: [] for key in cdb._funcs}
    all_lines = []
    entry_events = {(func_entry[k][0]): k for k in cdb._funcs}
    for item in raw_links:
        if item[0] == 'sym' and item[1] in entry_events:
            current = entry_events[item[1]]
        elif item[0] == 'line':
            _, lineno, text_line, mod, file, number, level, block, addr, seq = item
            function = cdb._funcs.get(current)
            if function is None or function.module != mod:
                bad(lineno, text_line, 'line record outside any function of its module')
                continue
            if not function.entry <= addr <= function.exit:
                bad(lineno, text_line, f'line address outside function {function.name}')
                continue
            entry = LineEntry(addr, file, number, mod, function.name, level, block, seq)
            line_lists[current].append((addr, seq, entry))
            all_lines.append((addr, seq, entry))
    for key, items in line_lists.items():
        items.sort(key=lambda t: (t[0], t[1]))
        function = dataclasses.replace(cdb._funcs[key], lines=tuple(e for _, _, e in items))
        cdb._funcs[key] = function
    ordered_funcs = sorted(cdb._funcs.values(), key=lambda f: (f.entry, f.exit))
    for a, b in zip(ordered_funcs, ordered_funcs[1:]):
        # An exit equal to the next entry is tolerated (older generators end a non-returning
        # function there); function_at() then gives the address to the function that starts there.
        if b.entry < a.exit or b.entry == a.entry:
            bad(0, f'{a.name} / {b.name}', 'overlapping function intervals')
    cdb._sorted_funcs = ordered_funcs
    cdb._starts = [f.entry for f in ordered_funcs]
    cdb.functions = [cdb._funcs[key] for key in raw_funcs if key in cdb._funcs]
    for function in cdb.functions:
        mod = cdb.modules[function.module]
        mod.functions.append(function)
        mod.files.update(e.file for e in function.lines)
    all_lines.sort(key=lambda t: (t[0], t[1]))
    cdb._lines = [e for _, _, e in all_lines]
    cdb._line_addrs = [e.address for e in cdb._lines]
    cdb._source_points = frozenset(cdb._line_addrs)
    by_file = {}
    for entry in cdb._lines:
        by_file.setdefault(entry.file, {}).setdefault(entry.line, []).append(entry)
    cdb._by_file = by_file

    # ---- variables
    for key, (lineno, text_line, vmodule, name, size, type_text, space_char, onstack, offset, _lvl) in raw_syms.items():
        if key not in sym_addr:
            bad(lineno, text_line, 'symbol without link address record')
            continue
        if onstack != '0' or offset != '0':
            cdb._bad_vars[key] = (vmodule, 'stack-resident or offset symbol')
            unsupported(lineno, text_line, 'stack-resident or offset symbol')
            continue
        if space_char not in SPACES:
            cdb._bad_vars[key] = (vmodule, f'address space {space_char!r} not supported')
            unsupported(lineno, text_line, f'address space {space_char!r} not supported')
            continue
        space = SPACES[space_char]
        try:
            vtype = _parse_type(type_text, size, vmodule, cdb.structs)
        except _Corrupt as exc:
            bad(lineno, text_line, str(exc))
            continue
        except _Unsupported as exc:
            cdb._bad_vars[key] = (vmodule, str(exc))
            unsupported(lineno, text_line, str(exc))
            continue
        address = sym_addr[key][2]
        if address + size > SPACE_LIMIT[space]:
            bad(lineno, text_line, f'object lies outside {space}')
            continue
        variable = Variable(name, vmodule, key[0] is not None, vtype, size, space, address)
        cdb._vars[key] = variable
        cdb.variables.append(variable)
        cdb.modules[vmodule].variables.append(variable)
    for key in set(sym_addr) - set(raw_syms):
        lineno, text_line, _addr = sym_addr[key]
        bad(lineno, text_line, 'link address record without symbol record')

    # ---- locals
    seen = set()
    for lineno, text_line, kind, groups in raw_locals:
        lmodule, fname, name, type_text = groups[:4]
        function = cdb._funcs.get((lmodule, fname)) or cdb._funcs.get((None, fname))
        if function is None or function.module != lmodule:
            bad(lineno, text_line, 'local of an unknown function')
            continue
        itype = _int_type(type_text)
        numbers = [int(g, 16) for g in groups[4:]]
        if kind == 'vreg':
            address, start, until = numbers
            offset = 0
            if address + itype.size > SPACE_LIMIT['DATA']:
                bad(lineno, text_line, 'virtual register range outside DATA')
                continue
        else:
            address, offset, start, until = numbers
            if address + 2 > SPACE_LIMIT['DATA'] or offset > 0xFF:
                bad(lineno, text_line, 'XSTACK pointer or offset out of range')
                continue
        if not function.entry <= start < until <= function.exit:
            bad(lineno, text_line, 'local interval is empty or outside its function')
            continue
        ident = (lmodule, fname, name, start, until)
        if ident in seen:
            bad(lineno, text_line, 'duplicate local record')
            continue
        seen.add(ident)
        cdb.locals.append(Local(lmodule, fname, name, itype, kind, start, until, address, offset))


def parse_cdb(text, strict=True, sha256=None):
    """Parse CDB text (see the module docstring); ``strict=False`` collects corrupt records."""
    started = time.perf_counter()
    cdb = Cdb()
    cdb.sha256 = sha256 or hashlib.sha256(text.encode('ascii')).hexdigest()
    _parse(text, strict, cdb)
    cdb.load_seconds = time.perf_counter() - started
    return cdb


def load_cdb(path, strict=True):
    """Read and parse a ``.cdb`` file (ASCII, at most 64 MiB)."""
    path = Path(path)
    data = path.read_bytes()
    if len(data) > MAX_FILE_BYTES:
        raise CdbSyntaxError(0, '', 'CDB larger than 64 MiB')
    try:
        text = data.decode('ascii')
    except UnicodeDecodeError as exc:
        raise CdbSyntaxError(0, '', f'CDB is not ASCII ({exc})') from exc
    started = time.perf_counter()
    cdb = Cdb()
    cdb.path = path
    cdb.sha256 = hashlib.sha256(data).hexdigest()
    _parse(text, strict, cdb)
    cdb.load_seconds = time.perf_counter() - started
    return cdb
