#!/usr/bin/env python3
"""Debug engine for the CC2530 on top of a CDB (cc2530_cdb) and a Target (cc2530_target).

No sdcdb.  The engine owns no process and no port: it drives a ``Target`` (``S51Target`` or
``ProbeTarget``) that is already open, and interprets addresses with a ``Cdb``.  Typical use::

    cdb = load_cdb('main.cdb')
    with S51Target('main.ihx').open() as target:
        eng = Engine(cdb, target)
        eng.break_function('work')                      # after the prologue (see below)
        eng.break_line('defs.h', 7, choose='lowest')
        ev = eng.run()                                  # reset + go; ev.reason == 'breakpoint'
        print(ev.position.text)                         # work () at main.c:25 [0x00014A]
        eng.next(); eng.step(); eng.finish(); eng.cont(timeout=5)

API (every method that touches the target fails fast with ``EngineError`` while another
operation, e.g. a ``cont``, is running; only ``interrupt``, ``status`` and the read-only
getters ``breakpoints``/``locate`` are usable meanwhile):

* ``position()`` / ``locate(address)`` -> :class:`Position`: linear PC, PC/bank, function, file:line,
  ``source_point`` (a CDB line starts exactly there), ``text`` ("senza sorgente" when the address
  is not mapped, or the function has no line yet = prologue).
* ``status()`` -> :class:`EngineStatus`; ``registers()``; ``reset()``.
* ``break_address(addr)``, ``break_function(name, module=None, at='body'|'entry')``,
  ``break_line(file, line, choose='unique', on_missing='next')`` -> :class:`Breakpoint`;
  ``breakpoints()``, ``remove(id)``, ``remove_all()``.
* ``run(timeout)`` (reset then go), ``cont(timeout)``, ``step_instruction()``, ``step(timeout)``
  (source line, step-in), ``next(timeout)`` (source line, step-over), ``finish(timeout, method)``
  -> :class:`StopEvent`; ``interrupt()`` from another thread; ``return_info()``.

Errors: :class:`EngineError` (and :class:`SlotsExhausted`, :class:`EngineTimeout`); lookups in
the CDB raise the ``cc2530_cdb`` exceptions unchanged (``SymbolNotFound``, ``AmbiguousLine``,
``LineNotFound``...); target failures are wrapped in ``EngineError`` with the ``BackendError`` as cause.

Breakpoints
-----------
* Only user breakpoints plus the temporary ones of ``next``/``step``/``finish`` are armed in the
  target (never one per function).  A temporary breakpoint is removed when its operation ends,
  also on timeout, interrupt or error.  Several user breakpoints at one address share one slot.
* Capacity: ``SLOTS`` of the target (hardware 4) or ``max_breakpoints`` (s51: unlimited).  The
  fifth user breakpoint on hardware raises :class:`SlotsExhausted` without touching the target.
  A temporary breakpoint needs a free slot too: with every slot used by user breakpoints,
  ``next`` over a call, ``step`` into a call and ``finish`` raise :class:`SlotsExhausted` before
  the CPU moves (a temporary at an address that already has a user breakpoint costs nothing).
  ``Engine(..., reserve_slots=1)`` keeps one slot free for them at the price of one user breakpoint.
* ``break_function(at='body')`` (default) is the address of the function's first mapped source
  line, i.e. after the prologue; a function without lines, or whose first line is the entry,
  gets its entry (``note`` says so).  ``at='entry'`` is the exact entry address.  In optimised
  code the lowest-addressed line need not be the first one executed: a loop head placed there
  is hit at every iteration.
* ``break_line``: a line with several addresses (loop headers, inlined header code) raises
  ``AmbiguousLine`` listing them unless ``choose`` is ``'lowest'``, ``'highest'``, ``'first'``,
  ``'last'`` (CDB order), an explicit address, or ``'all'`` (one breakpoint, one slot per address).
  A line without code moves to the next line of the file that has code (``on_missing='next'``,
  the default) and the breakpoint records it (``moved``, ``requested_line``, ``note``); with
  ``on_missing='error'`` it raises ``LineNotFound``.  The next line may be in another function.
* ``break_address`` does not check that the address is an instruction boundary.
* A breakpoint at the current PC is not hit again by ``cont``/``step``/``next``/``finish``: the
  engine single-steps off it first (and reports a breakpoint reached by that step).

Execution
---------
* ``cont``/``run``: ``timeout`` (default: the target's) raises :class:`EngineTimeout` with the
  CPU verified halted (``.event`` has the position; the engine stays usable and a further ``cont``
  resumes).  If the target cannot confirm the halt, the engine is marked lost and refuses to run
  until the session is closed.  ``interrupt()`` makes the running call return
  ``StopEvent(reason='interrupted')``.
* ``step_instruction``: one machine instruction (calls are entered).
* ``step``/``next``: single-step instructions until a CDB line record starts at the PC and
  differs from the starting (file, line), or the frame changed (returned, or entered).
  Calls are recognised from the opcode (LCALL ``12``, ACALL ``x1``).  ``next`` runs a call at full
  speed with a temporary breakpoint at the return address, accepted only when (SP, ?XSP) equal
  the values before the call (recursion safe also with ``xdata_reentrant``, where SP alone does
  not change between recursion levels).  ``step`` enters a callee that has line records and stops
  at its first line: direct callees, banked callees through a ``::?relay`` (recognised from its
  code: ``LCALL ?BDISPATCH`` + 24 bit address, no CDB record needed) and callees reached through
  ``?BCALL`` or the ``CLR A; JMP @A+DPTR`` thunk (function pointers: the trampoline is single-stepped
  up to the callee or its relay); every other callee (no lines, library,
  assembly) is stepped over.  Reaching an address without CDB function keeps stepping (at most
  ``max_unknown_steps``, e.g. the shared outliner epilogue) and then stops with
  ``reason='no-source'``; returning into code without source stops at once.  An interrupt taken
  while stepping is followed like any code.  Speed: one target command per instruction; s51
  answers in ~40 ms each.
* ``finish`` leaves the function containing the PC and stops at the instruction after the call,
  normally in the middle of the caller's line (``event.mid_line``).  Approach (``method='stack'``,
  default).  The CDB gives a single exit per function (the last return or last line): the real
  RET is often in shared code (``?ICC_LEAVE``, ``?BANKED_LEAVE_XDATA``, ``?BRET``) with no record,
  and hand-written functions may have several, so exits cannot be trusted to catch every return.
  The engine instead finds the caller's *return record* and puts one temporary breakpoint on it:
  ``return_info()`` searches (1) the hardware stack from SP downwards (``max_scan`` bytes; where the
  record lives at function entry, in leaf/assembly functions and in the prologue) and (2) the XDATA
  frame stack from ``?XSP`` upwards (``max_xscan`` bytes; with ``xdata_reentrant``, the code
  generated by this project, ``?BANKED_ENTER_XDATA`` copies the record from the hardware stack into
  the frame, followed by the caller's DPTR, so in a body SP is the caller's).  ``?XSP`` is the
  ``xsp_address`` argument or is inferred from the prologues (``MOV A,#-n; LCALL enter`` whose
  first instruction is ``ADD A,<?XSP>``); without it only the hardware stack is searched.  Layouts
  tried at each position: banked (low, high, bank: ``?BCALL``/relay) and near (low, high).  A
  candidate is accepted only if the instruction before it is an ``LCALL``/``ACALL`` whose target is
  this function (near), a relay whose code is ``LCALL ?BDISPATCH`` + 24 bit address equal to this
  function's entry, the ``?BCALL`` trampoline, or the ``CLR A; JMP @A+DPTR`` thunk (calls through a
  function pointer, which points to the relay: the callee is then not verifiable, only the call).  Candidates must first lie inside a CDB function (caller with source); only if none
  does, a second pass accepts callers without source (e.g. ``main`` called by the startup) within a
  bounded number of code reads.  The return linear address uses the bank on the stack (banked) or
  the current ``?CBANK`` SFR (near callee reached from banked code).  The stop is exact for
  recursion because the breakpoint is honoured only when the frame is popped: ``SP`` below the
  record (hardware stack) or ``XSP`` above it (frame stack); deeper recursion levels returning to the
  same address are resumed silently.  If no candidate validates, ``finish`` raises ``EngineError``
  (it never guesses).  ``method='exits'`` (the default for interrupt functions, where no call
  precedes the return address): temporary breakpoints on the CDB exits, then single-step to the
  executed RET/RETI.  It is only as complete as the CDB exits, and with recursion it may stop at a
  deeper frame; it is an explicit fallback.  ``finish`` reports no return value: the CDB does not
  describe return types.
* ``reset`` keeps the user breakpoints (the target re-arms them) and stops at PC 0.

Threads: operations are serialised by a non-blocking lock (the same fail-fast policy as
``Target``); ``interrupt`` and ``status`` take no lock.  Not provided here (later phases): symbolic
variables, locals, memory by name.
"""
import contextlib
import dataclasses
import threading
import time
from dataclasses import dataclass, field

from cc2530_cdb import AmbiguousLine, CdbError, LineNotFound, linear_to_pc, pc_to_linear  # noqa: F401
from cc2530_target import BackendError, TargetTimeout

__all__ = ['Engine', 'EngineError', 'EngineTimeout', 'SlotsExhausted', 'Position', 'Breakpoint', 'StopEvent',
           'EngineStatus', 'ReturnInfo', 'NO_SOURCE']

NO_SOURCE = 'senza sorgente'
SP_SFR = 0x81
CBANK_SFR = 0x9F
_DISPATCH_HEAD = bytes.fromhex('d083d082')          # POP DPH; POP DPL ... (start of ?BDISPATCH)
_BLOCK = 64


class EngineError(Exception):
    """Operation refused or failed; nothing was invented."""


class SlotsExhausted(EngineError):
    """No free breakpoint slot in the target."""


class EngineTimeout(EngineError):
    """A run exceeded its timeout.  ``stopped``: the CPU is verified halted; ``event``: where."""

    def __init__(self, message, stopped, event=None):
        super().__init__(message)
        self.stopped, self.event = stopped, event


@dataclass(frozen=True)
class Position:
    address: int               # linear CODE address (flash-linear on the probe)
    pc: int                    # 16 bit PC
    bank: object               # code bank 1..7 when pc is in the banked window, else None
    function: object           # name or None
    module: object
    file: object
    line: object
    source_point: bool         # a CDB line record starts exactly at ``address``
    offset: object             # bytes from the function entry (None without function)

    @property
    def has_source(self):
        return self.function is not None and self.line is not None

    @property
    def text(self):
        where = f'0x{self.address:06X}'
        if self.has_source:
            return f'{self.function} () at {self.file}:{self.line} [{where}{"" if self.source_point else ", mid-line"}]'
        if self.function is not None:
            return f'{self.function} () +0x{self.offset:X} {NO_SOURCE} (before the first line) [{where}]'
        return f'{where} {NO_SOURCE}'


@dataclass
class Breakpoint:
    id: int
    kind: str                  # 'address' | 'function' | 'line'
    spec: str
    addresses: tuple
    positions: tuple
    note: str = ''
    requested_line: object = None
    line: object = None
    moved: bool = False        # the requested line had no code
    hits: int = 0


@dataclass(frozen=True)
class StopEvent:
    op: str                    # run, continue, stepi, step, next, finish, reset
    reason: str                # breakpoint, step, finish, interrupted, no-source, reset, other
    position: Position
    breakpoints: tuple = ()    # ids of the user breakpoints at the stop address
    detail: str = ''
    entered: object = None     # step: function entered
    from_function: object = None   # finish: function left
    mid_line: bool = False     # stopped inside a source line (finish, return into the caller)
    method: str = ''


@dataclass(frozen=True)
class EngineStatus:
    state: str                 # halted | running | closed | lost
    position: object
    last_stop: object
    user_breakpoints: int
    slots_used: int
    slots_capacity: object     # None = unlimited


@dataclass(frozen=True)
class ReturnInfo:
    address: int               # linear return address (instruction after the call)
    layout: str                # 'banked' (low, high, bank) or 'near' (low, high)
    call_kind: str             # 'direct' | 'relay' | 'bcall' | 'indirect' (the last two: callee not verifiable)
    call_address: int
    where: str                 # 'idata' (hardware stack: prologue, leaf, assembly) or 'xstack' (xdata_reentrant frame)
    location: int              # address of the lowest byte of the record
    condition: object          # callable(): True when the frame has been popped (used with the breakpoint)
    condition_text: str
    depth: int                 # bytes between the stack top and the record
    caller: Position


class Engine:
    def __init__(self, cdb, target, *, reserve_slots=0, max_scan=48, max_unknown_steps=200, max_exit_steps=64,
                 max_xscan=512, xsp_address=None, cbank_sfr=CBANK_SFR):
        self.cdb, self.target = cdb, target
        self.reserve_slots, self.max_scan = reserve_slots, max_scan
        self.max_unknown_steps, self.max_exit_steps, self.cbank_sfr = max_unknown_steps, max_exit_steps, cbank_sfr
        self._lock = threading.Lock()
        self._int_lock = threading.Lock()
        self._busy = False
        self._interrupt_req = False
        self._lost = None
        self._bps = {}                     # id -> Breakpoint
        self._by_addr = {}                 # address -> [ids]
        self._next_id = 1
        self._temp_added = []              # addresses armed only for the running operation
        self._code_cache = {}
        self.last_stop = None
        self.cleanup_errors = []
        self.max_xscan = max_xscan
        self._xsp_addr = xsp_address if xsp_address is not None else False
        self._cbank = None

    # ------------------------------------------------------------ infrastructure
    @contextlib.contextmanager
    def _op(self, name):
        if not self._lock.acquire(blocking=False):
            raise EngineError(f'{name}: another operation is running (use interrupt())')
        try:
            if self._lost:
                raise EngineError(f'{name}: target state unknown ({self._lost}); close the session')
            with self._int_lock:
                self._interrupt_req = False
                self._busy = True
            try:
                yield
            finally:
                with self._int_lock:
                    self._busy = False
                    self._interrupt_req = False
                self._disarm_temps()
        finally:
            self._lock.release()

    def _wrap(self, exc, what):
        return EngineError(f'{what}: {exc}')

    def _halted_pc(self):
        try:
            return self.target.pc()
        except BackendError as exc:
            raise EngineError(f'target not available: {exc}') from exc

    def _capacity(self):
        return getattr(self.target, 'SLOTS', None) or getattr(self.target, 'max_breakpoints', None)

    def _arm(self, addresses, user):
        t = self.target
        armed = t.breakpoints()
        new = [a for a in dict.fromkeys(addresses) if a not in armed]
        cap = self._capacity()
        if cap is not None:
            limit = cap - (self.reserve_slots if user else 0)
            if len(armed) + len(new) > limit:
                kind = 'user breakpoint' if user else 'temporary breakpoint (next/step/finish)'
                raise SlotsExhausted(f'no free slot for a {kind}: {len(armed)} of {cap} slots in use'
                                     + (f' ({self.reserve_slots} reserved)' if user and self.reserve_slots else '')
                                     + '; remove a breakpoint first')
        done = []
        try:
            for a in new:
                t.set_breakpoint(a)
                done.append(a)
        except BackendError as exc:
            for a in done:
                with contextlib.suppress(BackendError):
                    t.clear_breakpoint(a)
            cls = SlotsExhausted if 'slot' in str(exc) else EngineError
            raise cls(f'cannot arm breakpoint at 0x{a:X}: {exc}') from exc
        if not user:
            self._temp_added += done
        return done

    def _disarm_temps(self):
        added, self._temp_added = self._temp_added, []
        for a in added:
            if a in self._by_addr:
                continue
            try:
                self.target.clear_breakpoint(a)
            except BackendError as exc:
                self.cleanup_errors.append(f'0x{a:X}: {exc}')

    def _split(self, address):
        return self.target.split_pc(address)

    def _lin(self, pc16, bank):
        """Linear address of a 16 bit code address given the bank; None if it cannot be resolved."""
        if not self.target.BANKED or pc16 < 0x8000:
            return pc16
        if bank is None or not 1 <= bank <= 7:
            return None
        return pc_to_linear(pc16, bank)

    def _bank_of(self, linear):
        return linear >> 15 if self.target.BANKED and linear >= 0x8000 else None

    def _code(self, address, count):
        out = bytearray()
        while count > 0:
            block = address // _BLOCK
            data = self._code_cache.get(block)
            if data is None:
                try:
                    data = self.target.read('code', block * _BLOCK, _BLOCK)
                except BackendError:
                    try:
                        data = self.target.read('code', address, count)     # near the end of the space
                    except BackendError as exc:
                        raise EngineError(f'cannot read CODE at 0x{address:X}: {exc}') from exc
                    return bytes(out) + data
                self._code_cache[block] = data
            start = address - block * _BLOCK
            piece = data[start:start + count]
            out += piece
            address += len(piece)
            count -= len(piece)
        return bytes(out)

    def invalidate_code_cache(self):
        self._code_cache.clear()

    def _sp(self):
        try:
            return self.target.read('sfr', SP_SFR, 1)[0]
        except BackendError as exc:
            raise EngineError(f'cannot read SP: {exc}') from exc

    # ------------------------------------------------------------ positions and status
    def locate(self, address):
        cdb = self.cdb
        f = cdb.function_at(address)
        le = cdb.line_containing(address) if f is not None else None
        bank, pc = self._split(address)
        return Position(address, pc, bank, f.name if f else None, f.module if f else None,
                        le.file if le else None, le.line if le else None,
                        bool(le) and cdb.is_source_point(address), address - f.entry if f else None)

    def position(self):
        with self._op('position'):
            return self.locate(self._halted_pc())

    def status(self):
        if self._lost:
            return EngineStatus('lost', None, self.last_stop, len(self._bps), len(self.target.breakpoints()),
                                self._capacity())
        st = self.target.status()
        pos = None
        if st.halted:
            pc = st.pc
            if pc is None:
                with contextlib.suppress(BackendError):
                    pc = self.target.pc()
            pos = self.locate(pc) if pc is not None else None
        return EngineStatus(st.state, pos, self.last_stop, len(self._bps), len(self.target.breakpoints()),
                            self._capacity())

    def registers(self):
        with self._op('registers'):
            try:
                return self.target.registers()
            except BackendError as exc:
                raise self._wrap(exc, 'registers') from exc

    # ------------------------------------------------------------ breakpoints
    def _add(self, kind, spec, addresses, **kw):
        with self._op('breakpoint'):
            self._arm(addresses, user=True)
            bp = Breakpoint(self._next_id, kind, spec, tuple(addresses), tuple(self.locate(a) for a in addresses), **kw)
            self._next_id += 1
            self._bps[bp.id] = bp
            for a in bp.addresses:
                self._by_addr.setdefault(a, []).append(bp.id)
            return bp

    def break_address(self, address):
        if not isinstance(address, int) or isinstance(address, bool) or address < 0:
            raise EngineError('invalid address')
        return self._add('address', f'*0x{address:X}', [address])

    def break_function(self, name, module=None, at='body'):
        if at not in ('body', 'entry'):
            raise EngineError("at must be 'body' or 'entry'")
        f = self.cdb.function(name, module)
        note = ''
        address = f.entry
        if at == 'body':
            first = f.first_line
            if first is None:
                note = 'function has no line records: breakpoint at the entry'
            elif first.address == f.entry:
                note = 'first line is at the entry (no prologue)'
            else:
                address = first.address
                note = f'after the prologue, at the first mapped line ({first.file}:{first.line})'
        return self._add('function', name if module is None else f'{module}:{name}', [address], note=note,
                         line=self.cdb.line_containing(address).line if self.cdb.line_containing(address) else None)

    def break_line(self, file, line, choose='unique', on_missing='next'):
        if on_missing not in ('next', 'error'):
            raise EngineError("on_missing must be 'next' or 'error'")
        cdb = self.cdb
        wanted, notes, moved = line, [], False
        actual = line
        if not cdb.addresses_for_line(file, line):
            if on_missing == 'error':
                raise LineNotFound(f'{file}:{line} has no code',
                                   next((n for n in cdb.mapped_lines(file) if n > line), None))
            later = [n for n in cdb.mapped_lines(file) if n > line]
            if not later:
                raise LineNotFound(f'{file}:{line} has no code and no later line has code', None)
            actual, moved = later[0], True
            notes.append(f'line {line} has no code: moved to line {actual}')
        entries = cdb.addresses_for_line(file, actual)
        if choose == 'all':
            addresses = [e.address for e in entries]
            if len(addresses) > 1:
                notes.append('all %d addresses armed: %s' % (len(addresses), ', '.join(f'0x{a:X}' for a in addresses)))
        else:
            entry = cdb.resolve_line(file, actual, choose=choose)
            addresses = [entry.address]
            if len(entries) > 1:
                notes.append(f'{len(entries)} addresses for the line, chose 0x{entry.address:X} ({choose})')
        name = cdb._file(file)
        return self._add('line', f'{name}:{line}', addresses, note='; '.join(notes), requested_line=wanted,
                         line=actual, moved=moved)

    def breakpoints(self):
        return sorted(self._bps.values(), key=lambda b: b.id)

    def remove(self, bp_id):
        with self._op('remove'):
            bp = self._bps.get(bp_id)
            if bp is None:
                raise EngineError(f'no breakpoint {bp_id}')
            for a in list(bp.addresses):
                ids = self._by_addr[a]
                if ids == [bp_id]:
                    try:
                        self.target.clear_breakpoint(a)
                    except BackendError as exc:
                        raise self._wrap(exc, f'cannot clear breakpoint at 0x{a:X}; breakpoint {bp_id} kept '
                                              f'on {len(bp.addresses)} address(es)') from exc
                    del self._by_addr[a]
                else:
                    ids.remove(bp_id)
                bp.addresses = tuple(x for x in bp.addresses if x != a)
            del self._bps[bp_id]

    def remove_all(self):
        for bp in self.breakpoints():
            self.remove(bp.id)

    def close(self):
        """Remove the user breakpoints from the target (best effort).  The target is not closed."""
        if self._lost:
            return
        with contextlib.suppress(EngineError):
            self.remove_all()

    # ------------------------------------------------------------ interrupt
    def interrupt(self):
        """Stop a run in progress (any thread).  The interrupted call returns reason 'interrupted'."""
        with self._int_lock:
            if not self._busy:
                raise EngineError('nothing is running')
            self._interrupt_req = True
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            with self._int_lock:
                if not self._busy or not self._interrupt_req:
                    return
            try:
                self.target.stop()
                return
            except BackendError:
                time.sleep(0.005)       # between runs: the engine loops check the flag
        raise EngineError('interrupt was not honoured within 3 s')

    # ------------------------------------------------------------ run primitives
    def _timeout_error(self, exc, op):
        if exc.stopped:
            pos = self.locate(exc.pc) if exc.pc is not None else None
            ev = StopEvent(op, 'timeout', pos, tuple(self._by_addr.get(exc.pc, ())), str(exc)) if pos else None
            return EngineTimeout(f'{op}: {exc}', True, ev)
        self._lost = 'CPU not verified halted after a timeout'
        return EngineTimeout(f'{op}: {exc}', False)

    def _deadline(self, timeout):
        timeout = self.target.timeout if timeout is None else timeout
        if not timeout > 0:
            raise EngineError('timeout must be positive')
        return time.monotonic() + timeout

    def _check(self, deadline, op, pc=None):
        """Raise on timeout; True if an interrupt was requested."""
        if self._interrupt_req:
            return True
        if time.monotonic() >= deadline:
            pc = self._halted_pc() if pc is None else pc
            raise EngineTimeout(f'{op}: timeout; CPU halted at 0x{pc:X}', True,
                                StopEvent(op, 'timeout', self.locate(pc), tuple(self._by_addr.get(pc, ()))))
        return False

    def _hit(self, pc):
        ids = tuple(self._by_addr.get(pc, ()))
        for i in ids:
            self._bps[i].hits += 1
        return ids

    def _step_hw(self):
        try:
            return self.target.step()
        except BackendError as exc:
            raise self._wrap(exc, 'step failed') from exc

    def _go(self, deadline, temps, op):
        """Resume until a user breakpoint, a satisfied temporary one, an interrupt or the timeout.

        ``temps`` maps address -> None or a callable (extra condition, evaluated when halted
        there).  Returns (kind, pc, ids, temp_hit), kind in breakpoint | temp | interrupted | other.
        """
        t = self.target
        self._arm(list(temps), user=False)
        while True:
            if self._interrupt_req:
                return 'interrupted', t.pc(), (), False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._check(deadline, op)
            pc = t.pc()
            armed = t.breakpoints()
            try:
                r = t.step() if pc in armed else t.run(timeout=remaining)
            except TargetTimeout as exc:
                raise self._timeout_error(exc, op) from exc
            except BackendError as exc:
                raise self._wrap(exc, f'{op}: target error') from exc
            pc = r.pc
            if r.reason == 'stopped':
                return ('interrupted' if self._interrupt_req else 'other'), pc, (), False
            if pc not in armed:
                if r.reason in ('step',):
                    continue
                return 'other', pc, (), False
            temp_hit = pc in temps and (temps[pc] is None or temps[pc]())
            ids = self._hit(pc)
            if ids:
                return 'breakpoint', pc, ids, temp_hit
            if temp_hit:
                return 'temp', pc, (), True

    def _event(self, op, reason, pc, ids=(), **kw):
        ev = StopEvent(op, reason, self.locate(pc), tuple(ids), **kw)
        self.last_stop = ev
        return ev

    def _from_go(self, op, res, completed_reason, **kw):
        kind, pc, ids, temp_hit = res
        if kind == 'breakpoint':
            return self._event(op, 'breakpoint', pc, ids, detail='finished too' if temp_hit else '', **kw)
        if kind == 'temp':
            return self._event(op, completed_reason, pc, **kw)
        if kind == 'interrupted':
            return self._event(op, 'interrupted', pc)
        return self._event(op, 'other', pc, detail='target stopped for an unknown reason')

    # ------------------------------------------------------------ continue / run / reset
    def cont(self, timeout=None):
        with self._op('continue'):
            deadline = self._deadline(timeout)
            return self._from_go('continue', self._go(deadline, {}, 'continue'), 'step')

    continue_ = cont

    def run(self, timeout=None):
        """Restart from the reset vector and run (breakpoints are kept)."""
        with self._op('run'):
            deadline = self._deadline(timeout)
            self._reset_target()
            pc = self._halted_pc()
            if pc in self._by_addr:
                return self._event('run', 'breakpoint', pc, self._hit(pc), detail='breakpoint at the reset vector')
            return self._from_go('run', self._go(deadline, {}, 'run'), 'step')

    def _reset_target(self):
        try:
            self.target.reset()
        except BackendError as exc:
            raise self._wrap(exc, 'reset failed') from exc

    def reset(self):
        with self._op('reset'):
            self._reset_target()
            return self._event('reset', 'reset', self._halted_pc())

    # ------------------------------------------------------------ decoding helpers
    @staticmethod
    def _is_call(op):
        return op == 0x12 or (op & 0x1F) == 0x11

    @staticmethod
    def _is_return(op):
        return op in (0x22, 0x32)

    def _resolve_callee(self, target_addr):
        """('direct', entry) | ('relay', entry) | ('bcall', None) | ('thunk', None) | ('unknown', None).

        ``bcall``: the ?BCALL trampoline (A:DPTR holds a 24 bit address); ``thunk``: ``CLR A; JMP @A+DPTR``
        (pointer to a function or to its relay).  Neither names its callee statically."""
        if self.cdb.function_by_entry(target_addr) is not None:
            return 'direct', target_addr
        try:
            code = self._code(target_addr, 6)
        except EngineError:
            return 'unknown', None
        if len(code) == 6 and code[0] == 0x12:
            dispatch = (code[1] << 8) | code[2]
            try:
                if self._code(dispatch, 4) == _DISPATCH_HEAD:
                    entry = self._lin((code[4] << 8) | code[3], code[5])
                    if entry is not None:
                        return 'relay', entry
            except EngineError:
                pass
        if len(code) == 6 and code[0] == 0xC0 and code[2] == 0xF5 and code[1] == code[3] == self.cbank_sfr \
                and code[4:] == b'\xe4\x73':
            return 'bcall', None
        if len(code) >= 2 and code[0] == 0xE4 and code[1] == 0x73:      # CLR A; JMP @A+DPTR (call through a pointer)
            return 'thunk', None
        return 'unknown', None

    def _call_target(self, pc, opcode):
        code = self._code(pc, 3 if opcode == 0x12 else 2)
        if opcode == 0x12:
            return self._lin((code[1] << 8) | code[2], self._bank_of(pc)), 3
        _, pc16 = self._split(pc + 2)
        return self._lin((pc16 & 0xF800) | ((opcode >> 5) << 8) | code[1], self._bank_of(pc)), 2

    def _body_address(self, f):
        first = f.first_line
        return first.address if first is not None else None

    # ------------------------------------------------------------ stepping
    def step_instruction(self):
        with self._op('stepi'):
            self._halted_pc()
            r = self._step_hw()
            ids = self._hit(r.pc)
            return self._event('stepi', 'breakpoint' if ids else 'step', r.pc, ids)

    def step(self, timeout=None):
        return self._line_step('step', True, timeout)

    def next(self, timeout=None):
        return self._line_step('next', False, timeout)

    def _over(self, ret, sig, deadline, op):
        """Run until the call returns to ``ret`` with the frame signature it had before the call."""
        return self._go(deadline, {ret: (lambda: self._sig() == sig)}, op)

    def _line_step(self, op, into, timeout):
        with self._op(op):
            deadline = self._deadline(timeout)
            pc = self._halted_pc()
            start = self.locate(pc)
            if start.function is None:
                raise EngineError(f'{op}: PC 0x{pc:X} has {NO_SOURCE}; use step_instruction(), finish() or cont()')
            key, fn = (start.file, start.line), start.function
            start_fn = self.cdb.function_at(pc)
            returned, unknown, shortcut_tried = False, 0, False
            while True:
                if self._check(deadline, op, pc):
                    return self._event(op, 'interrupted', pc)
                opcode = self._code(pc, 1)[0]
                if self._is_call(opcode):
                    sig = self._sig()
                    target_addr, length = self._call_target(pc, opcode)
                    outcome = self._call(op, into, pc + length, sig, target_addr, deadline)
                    if outcome[0] == 'event':
                        return outcome[1]
                    pc = outcome[1]
                else:
                    if self._is_return(opcode):
                        returned = True
                    pc = self._step_hw().pc
                    ids = self._hit(pc)
                    if ids:
                        return self._event(op, 'breakpoint', pc, ids)
                here = self.locate(pc)
                if here.function is None and not returned and not shortcut_tried:
                    # Shared epilogue (outlined leave routine, ?BRET...): do not single-step all of it,
                    # run to the caller using the return address found while the frame is still intact.
                    shortcut_tried = True
                    res = self._leave_shortcut(start_fn, pc, deadline, op)
                    if res is not None:
                        if res[0] != 'temp':
                            return self._from_go(op, res, 'step')
                        pc, returned = res[1], True
                        here = self.locate(pc)
                if here.function is None:
                    if returned:
                        return self._event(op, 'no-source', pc, detail='returned into code without source')
                    unknown += 1
                    if unknown > self.max_unknown_steps:
                        return self._event(op, 'no-source', pc, detail=f'{unknown} instructions without source')
                    continue
                if here.source_point and here.line is not None and ((here.file, here.line) != key
                                                                    or here.function != fn or returned):
                    return self._event(op, 'step', pc, entered=None)

    def _leave_shortcut(self, f, pc, deadline, op):
        """Run to the return address of ``f`` if it can be found now; None when it cannot."""
        if f is None or f.interrupt:
            return None
        try:
            info = self._return_info(pc, f)
        except EngineError:
            return None
        return self._go(deadline, {info.address: info.condition}, op)

    def _call(self, op, into, ret, sig, target_addr, deadline):
        """Execute the call just before ``ret``.  Returns ('event', StopEvent) or ('pc', address after it)."""
        if into and target_addr is not None:
            kind, entry = self._resolve_callee(target_addr)
            here = None
            if kind in ('bcall', 'thunk'):
                here = self._through_trampoline(target_addr, 6 if kind == 'bcall' else 2)
                entry = None
                if here is not None:
                    kind2, entry = self._resolve_callee(here)          # the callee, or its relay
                    if kind2 not in ('direct', 'relay'):
                        entry = None
            f = self.cdb.function_by_entry(entry) if entry is not None else None
            if f is not None and f.lines:
                body = self._body_address(f)
                if here == body:
                    return 'event', self._event(op, 'step', body, entered=f.name)
                res = self._go(deadline, {body: None}, op)
                if res[0] == 'temp':
                    return 'event', self._event(op, 'step', res[1], entered=f.name)
                return 'event', self._from_go(op, res, 'step', entered=f.name if res[1] == body else None)
        res = self._over(ret, sig, deadline, op)
        if res[0] == 'temp':
            return 'pc', res[1]
        return 'event', self._from_go(op, res, 'step')

    def _through_trampoline(self, trampoline, length):
        """Single-step the call and an indirect-call trampoline; the PC where it lands (None: not followed)."""
        pc = self._step_hw().pc                       # the call itself: PC = trampoline
        for _ in range(8):
            if not trampoline <= pc < trampoline + length:
                return pc
            pc = self._step_hw().pc
        return None

    # ------------------------------------------------------------ finish
    def xsp_address(self):
        """IDATA/DATA address of ?XSP (little endian 16 bit): the constructor value, else inferred from
        the function prologues (``MOV A,#-n; LCALL enter`` where ``enter`` starts with ``ADD A,<?XSP>``),
        else None (the XDATA frame is then not searched and recursion cannot be told apart by XSP)."""
        if self._xsp_addr is False:
            found = set()
            for f in self.cdb.functions[:64]:
                try:
                    code = self._code(f.entry, 5)
                    if len(code) == 5 and code[0] == 0x74 and code[2] == 0x12:
                        enter = self._lin((code[3] << 8) | code[4], self._bank_of(f.entry))
                        if enter is not None:
                            head = self._code(enter, 2)
                            if head[0] == 0x25:
                                found.add(head[1])
                except EngineError:
                    continue
                if len(found) > 1:
                    break
            self._xsp_addr = found.pop() if len(found) == 1 else None
        return self._xsp_addr

    def _sig(self):
        """Frame signature: (SP, XSP or None).  Equal before a call and after its return."""
        sp = self._sp()
        x = self.xsp_address()
        return sp, (self._xsp_value(x) if x is not None else None)

    def _xsp_value(self, address):
        try:
            raw = self.target.read('idata', address, 2)
        except BackendError as exc:
            raise EngineError(f'cannot read ?XSP: {exc}') from exc
        return raw[0] | (raw[1] << 8)

    def return_info(self):
        with self._op('return_info'):
            return self._return_info(self._halted_pc())

    def _record(self, f, lo, hi, bank, layout, strict):
        """Validate a candidate return record (bytes low, high[, bank]); (ret, call_pc, kind) or None."""
        pc16 = (hi << 8) | lo
        if self.target.BANKED and pc16 >= 0x8000:
            if layout == 'near':
                if self._cbank is None:
                    self._cbank = self.target.read('sfr', self.cbank_sfr, 1)[0]
                bank = self._cbank
            ret = self._lin(pc16, bank)
            if ret is None:
                return None
        else:
            ret = pc16
        if strict and self.cdb.function_at(ret) is None:
            return None
        found = self._validate_call(f, ret, layout)
        return (ret, *found) if found else None

    def _return_info(self, pc, f=None):
        f = f or self.cdb.function_at(pc)
        if f is None:
            raise EngineError(f'PC 0x{pc:X} has {NO_SOURCE}: no CDB function to leave')
        sp = self._sp()
        lo = max(0, sp - self.max_scan - 3)
        stack = self.target.read('idata', lo, sp - lo + 1)
        xsp_addr = self.xsp_address()
        xsp = self._xsp_value(xsp_addr) if xsp_addr is not None else None
        xs = b''
        if xsp is not None:
            n = min(self.max_xscan, 0x10000 - xsp)
            xs = self.target.read('xdata', xsp, n) if n > 0 else b''
        self._cbank = None
        for strict in (True, False):
            blocks = len(self._code_cache)       # second pass: at most 64 new code blocks per search area
            # 1. hardware stack, nearest to SP first: bytes ascending are low, high[, bank]
            for d in range(0, self.max_scan + 1):
                top = sp - d
                for layout, need in (('banked', 3), ('near', 2)):
                    base = top - need + 1
                    if base < lo:
                        continue
                    rec = stack[base - lo:top - lo + 1]
                    got = self._record(f, rec[0], rec[1], rec[2] if need == 3 else None, layout, strict)
                    if got:
                        ret, call_pc, kind = got
                        return ReturnInfo(ret, layout, kind, call_pc, 'idata', base,
                                          lambda base=base: self._sp() < base,
                                          f'SP < 0x{base:02X}', d, self.locate(ret))
                if not strict and len(self._code_cache) - blocks > 64:
                    break
            blocks = len(self._code_cache)
            # 2. XDATA frame stack (xdata_reentrant: the prologue moves the record there), nearest to XSP first
            for k in range(0, len(xs) - 1):
                for layout, need in (('banked', 3), ('near', 2)):
                    if k + need > len(xs):
                        continue
                    got = self._record(f, xs[k], xs[k + 1], xs[k + 2] if need == 3 else None, layout, strict)
                    if got:
                        ret, call_pc, kind = got
                        where = xsp + k
                        return ReturnInfo(ret, layout, kind, call_pc, 'xstack', where,
                                          lambda w=where, a=xsp_addr: self._xsp_value(a) > w,
                                          f'XSP > 0x{where:04X}', k, self.locate(ret))
                if not strict and len(self._code_cache) - blocks > 64:
                    break
        raise EngineError(f'finish: no return address found for {f.name} (SP=0x{sp:02X}'
                          + (f', XSP=0x{xsp:04X}' if xsp is not None else ', ?XSP unknown')
                          + '): not entered by a call this engine recognises (interrupt, jump, unusual stack); '
                          'use method="exits" or a breakpoint')

    def _validate_call(self, f, ret, layout):
        """(call address, kind) if the instruction before ``ret`` is a call that enters ``f``."""
        if ret < 3:
            return None
        try:
            code = self._code(ret - 3, 3)
        except EngineError:
            return None
        if len(code) < 3:
            return None
        bank = self._bank_of(ret - 1)
        if code[0] == 0x12:
            callee = self._lin((code[1] << 8) | code[2], bank)
            call_pc = ret - 3
        elif (code[1] & 0x1F) == 0x11:
            _, ret16 = self._split(ret)
            callee = self._lin((ret16 & 0xF800) | ((code[1] >> 5) << 8) | code[2], bank)
            call_pc = ret - 2
        else:
            return None
        if callee is None:
            return None
        if layout == 'near':
            if callee == f.entry:
                return call_pc, 'direct'
            return (call_pc, 'indirect') if self._resolve_callee(callee)[0] == 'thunk' else None
        kind, entry = self._resolve_callee(callee)
        if kind == 'relay' and entry == f.entry:
            return call_pc, 'relay'
        if kind == 'bcall':
            return call_pc, 'bcall'
        if kind == 'thunk':
            return call_pc, 'indirect'
        return None

    def finish(self, timeout=None, method=None):
        if method not in (None, 'stack', 'exits'):
            raise EngineError("method must be 'stack' or 'exits'")
        with self._op('finish'):
            deadline = self._deadline(timeout)
            pc = self._halted_pc()
            f = self.cdb.function_at(pc)
            if f is None:
                raise EngineError(f'finish: PC 0x{pc:X} has {NO_SOURCE}: no CDB function to leave')
            if method is None:
                method = 'exits' if f.interrupt else 'stack'
            if method == 'stack':
                info = self._return_info(pc)
                res = self._go(deadline, {info.address: info.condition}, 'finish')
                ev = self._from_go('finish', res, 'finish', from_function=f.name, method='stack')
            else:
                ev = self._finish_exits(f, deadline)
            if ev.reason == 'finish':
                ev = dataclasses.replace(ev, mid_line=not ev.position.source_point)
                self.last_stop = ev
            return ev

    def _finish_exits(self, f, deadline):
        temps = {a: None for a in f.exits}
        res = self._go(deadline, temps, 'finish')
        if res[0] != 'temp':
            return self._from_go('finish', res, 'finish', from_function=f.name, method='exits')
        pc = res[1]
        for _ in range(self.max_exit_steps):
            if self._check(deadline, 'finish', pc):
                return self._event('finish', 'interrupted', pc)
            opcode = self._code(pc, 1)[0]
            if self._is_call(opcode):
                sig = self._sig()
                _, length = self._call_target(pc, opcode)
                res = self._over(pc + length, sig, deadline, 'finish')
                if res[0] != 'temp':
                    return self._from_go('finish', res, 'finish', from_function=f.name, method='exits')
                pc = res[1]
                continue
            was_return = self._is_return(opcode)
            pc = self._step_hw().pc
            ids = self._hit(pc)
            if ids:
                return self._event('finish', 'breakpoint', pc, ids, from_function=f.name, method='exits')
            if was_return:
                return self._event('finish', 'finish', pc, from_function=f.name, method='exits')
        raise EngineError(f'finish: no return executed within {self.max_exit_steps} instructions after the exit')
