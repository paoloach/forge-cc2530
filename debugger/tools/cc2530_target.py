#!/usr/bin/env python3
"""Backends for debugging a CC2530 target.

Common interface (class `Target`): status/halted, run(timeout), step, stop, reset,
pc / pc_banked, registers, read/write per space, set/clear breakpoints, close.
Two implementations:

* `S51Target`: starts `s51 -P -b -r <free port>` and speaks its text protocol
  (NUL-terminated replies) directly over TCP.
* `ProbeTarget`: drives the SmartRF04EB probe through `Probe` and `verify_image`
  from cc2530_probe_io.py, inside a worker process (own process group, stderr
  captured) so that timeouts, crashes and the final reset can be handled and
  reported.  The flash is never written.

Address conventions: `pc` is a linear address (flash-linear for the probe, plain
16-bit for s51).  Spaces are 'code', 'data' (IDATA 0..0x7f), 'idata' (0..0xff),
'xdata' and 'sfr' (absolute addresses 0x80..0xff).  Errors are `BackendError`; a run that exceeds its timeout raises
`TargetTimeout` after trying to stop the CPU.
"""
import atexit
import contextlib
import json
import os
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import weakref
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cc2530_probe_io import BackendError, Probe, parse_hex_bytes, verify_image  # noqa: E402

SPACES = ('code', 'data', 'idata', 'xdata', 'sfr')
RESET_MESSAGE = 'Target riavviato con reset normale.'
# Hardware debug commands the probe worker accepts: HALT, GO, STEP.  Anything else
# (erase, flash write, config writes...) is rejected by the worker.
PROBE_COMMANDS = {0x44, 0x4c, 0x5c}
STATUS_HALTED = 0x20

_LIVE = weakref.WeakSet()


class TargetTimeout(BackendError):
    """A run did not stop in time. `stopped` tells whether the CPU is verified halted."""

    def __init__(self, message, stopped, pc=None):
        super().__init__(message)
        self.stopped, self.pc = stopped, pc


class RunResult:
    """reason: breakpoint | stopped | step | other.  pc is linear."""

    def __init__(self, reason, pc, detail=''):
        self.reason, self.pc, self.detail = reason, pc, detail

    def __repr__(self):
        return f'RunResult({self.reason!r}, pc=0x{self.pc:x}, {self.detail!r})'


class TargetStatus:
    def __init__(self, state, pc=None):
        self.state, self.pc = state, pc  # state: halted | running | closed

    @property
    def halted(self):
        return self.state == 'halted'

    def __repr__(self):
        return f'TargetStatus({self.state!r}, pc={self.pc})'


class CloseResult:
    """Outcome of close().  ok is False if any cleanup step failed.

    reset_confirmed: probe only, the normal reset message was seen and the worker
    exited 0 (None for s51).  forced: a process had to be signalled.
    """

    def __init__(self, ok, exit_code, reset_confirmed=None, forced=False, output='', errors=()):
        self.ok, self.exit_code, self.reset_confirmed = ok, exit_code, reset_confirmed
        self.forced, self.output, self.errors = forced, output, list(errors)

    def __repr__(self):
        return (f'CloseResult(ok={self.ok}, exit_code={self.exit_code}, reset_confirmed='
                f'{self.reset_confirmed}, forced={self.forced}, errors={self.errors})')


# ---------------------------------------------------------------- processes

def _killpg(proc, sig):
    try:
        os.killpg(proc.pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def _terminate(proc, grace=3.0):
    """TERM then KILL the whole process group; always reaps. True if signals were needed."""
    forced = False
    if proc.poll() is None:
        forced = True
        _killpg(proc, signal.SIGTERM)
        try:
            proc.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            _killpg(proc, signal.SIGKILL)
            proc.wait()
    # Leader gone: remove any member that outlived it.
    _killpg(proc, signal.SIGKILL)
    return forced


def _kill_all_live():
    for target in list(_LIVE):
        with contextlib.suppress(Exception):
            target.kill_now()


atexit.register(_kill_all_live)


def _check_range(space, address, count, limits, write):
    if space not in SPACES:
        raise BackendError(f'unknown space {space!r}')
    if not isinstance(address, int) or not isinstance(count, int) or count < 1:
        raise BackendError('invalid address or length')
    low = 0x80 if space == 'sfr' else 0
    if address < low or address + count - 1 > limits[space]:
        raise BackendError(f'{space} range 0x{address:x}+{count} outside 0x{low:x}..0x{limits[space]:x}')


class Target:
    """Common backend.  Subclasses implement the underscore primitives."""

    LIMITS = {'code': 0xffff, 'data': 0x7f, 'idata': 0xff, 'xdata': 0xffff, 'sfr': 0xff}
    WRITE_LIMITS = {'data': 0x7f, 'idata': 0xff, 'xdata': 0xffff, 'sfr': 0xff}
    MAX_CHUNK = 256

    def __init__(self, timeout=30.0):
        self.timeout = timeout
        self._lock = threading.RLock()        # serialises transactions
        self._state_lock = threading.Lock()   # protects _running / stop requests
        self._running = False
        self._opened = False
        self._closed = False
        self._bps = {}                        # linear address -> slot
        self._close_result = None
        _LIVE.add(self)

    # ---- locking
    @contextlib.contextmanager
    def _exclusive(self):
        """Take the transaction lock; fail fast if a run holds it."""
        while not self._lock.acquire(timeout=0.05):
            if self._running:
                raise BackendError('execution in progress; call stop first')
        try:
            if self._closed or not self._opened:
                raise BackendError('target is not open')
            yield
        finally:
            self._lock.release()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ---- public API
    @property
    def halted(self):
        return self.status().halted

    def status(self):
        if self._closed or not self._opened:
            return TargetStatus('closed')
        while not self._lock.acquire(timeout=0.05):
            if self._running:
                return TargetStatus('running')
        try:
            return TargetStatus('closed') if self._closed else self._status()
        finally:
            self._lock.release()

    def pc(self):
        with self._exclusive():
            self._need_halted()
            return self._pc()

    def pc_banked(self):
        """(bank, pc16): for the probe the CODE-window view of the linear PC; bank is None below 0x8000."""
        return self.split_pc(self.pc())

    BANKED = True

    @classmethod
    def split_pc(cls, linear):
        if cls.BANKED and linear >= 0x8000:
            return linear >> 15, 0x8000 | (linear & 0x7fff)
        return None, linear

    def run(self, timeout=None):
        """Resume from the current PC (a breakpoint at the current PC is stepped over)."""
        with self._exclusive():
            self._need_halted()
            return self._run(self.timeout if timeout is None else timeout)

    def step(self):
        with self._exclusive():
            self._need_halted()
            return self._step()

    def stop(self):
        """Halt a run in progress from another thread. Raises if nothing is running."""
        if self._closed or not self._opened:
            raise BackendError('target is not open')
        self._stop()

    def reset(self):
        with self._exclusive():
            self._need_halted()
            self._reset()

    def registers(self):
        with self._exclusive():
            self._need_halted()
            psw = self._rd('sfr', 0xd0, 1)[0]
            rbank = (psw >> 3) & 3
            r = self._rd('idata', rbank * 8, 8)
            acc, b, sp, dpl, dph = (self._rd('sfr', a, 1)[0] for a in (0xe0, 0xf0, 0x81, 0x82, 0x83))
            regs = {f'R{i}': r[i] for i in range(8)}
            regs.update(ACC=acc, B=b, SP=sp, PSW=psw, DPL=dpl, DPH=dph, DPTR=(dph << 8) | dpl,
                        register_bank=rbank, PC=self._pc())
            return regs

    def read(self, space, address, count=1):
        _check_range(space, address, count, self.LIMITS, False)
        with self._exclusive():
            self._need_halted()
            return self._rd(space, address, count)

    def write(self, space, address, data):
        data = bytes(data)
        if space not in self.WRITE_LIMITS:
            raise BackendError(f'writes to {space!r} are not supported')
        _check_range(space, address, len(data) or 0, self.WRITE_LIMITS, True)
        with self._exclusive():
            self._need_halted()
            self._wr(space, address, data)

    def set_breakpoint(self, address):
        """Install a breakpoint (idempotent); returns its slot/number."""
        with self._exclusive():
            self._need_halted()
            self._check_bp_address(address)
            if address in self._bps:
                return self._bps[address]
            return self._set_bp(address)

    def clear_breakpoint(self, address):
        with self._exclusive():
            self._need_halted()
            if address not in self._bps:
                raise BackendError(f'no active breakpoint at 0x{address:x}')
            self._clear_bp(address)

    def breakpoints(self):
        return dict(self._bps)

    def close(self):
        raise NotImplementedError

    def kill_now(self):
        raise NotImplementedError

    def _need_halted(self):
        if not self._status().halted:
            raise BackendError('CPU not halted')


# ------------------------------------------------------------------- s51

class _ReplyTimeout(Exception):
    pass


STOP_RE = re.compile(r'Stop at 0x([0-9a-fA-F]+): \((\d+)\)\s*(.*)')
S51_REASONS = {'104': 'breakpoint', '105': 'stopped', '109': 'step'}


class S51Target(Target):
    """s51 simulator, driven directly over its TCP console.

    Verified s51 0.9.9 facts: replies end with NUL and start with the echoed
    command; while a `run` is active ANY line sent (stop, empty line, even `pc`)
    is consumed as the interrupt and the run reply then ends with
    "(105) User stopped"; SIGINT kills s51 (it does not interrupt); closing the
    socket neither stops the run nor ends s51; `kill` ends s51 (exit 0) only when idle.
    """

    BANKED = False   # the simulator has a flat 64 KiB code space

    def __init__(self, image, *, s51=None, timeout=30.0, startup_timeout=10.0,
                 max_breakpoints=None, stop_timeout=5.0):
        super().__init__(timeout)
        self.image = Path(image)
        self.s51 = s51
        self.startup_timeout = startup_timeout
        self.stop_timeout = stop_timeout
        self.max_breakpoints = max_breakpoints
        self.port = self._proc = self._sock = self._log = None
        self._buf = bytearray()
        self._started = threading.Event()
        self._stop_sent = False
        self._sync_n = 0

    # ---- lifecycle
    def open(self):
        with self._lock:
            if self._opened or self._closed:
                raise BackendError('target already opened')
            exe = self.s51 or shutil.which('s51') or ('/usr/sbin/s51' if os.access('/usr/sbin/s51', os.X_OK) else None)
            if not exe:
                raise BackendError('s51 not found')
            if not self.image.is_file():
                raise BackendError(f'missing image: {self.image}')
            last = None
            for _ in range(5):
                try:
                    self._launch(exe)
                    break
                except _PortRace as exc:
                    last = exc
                    self._teardown()
                except BaseException:
                    self._teardown()
                    raise
            else:
                raise BackendError(f'could not start s51 on a free port: {last}')
            self._opened = True
            try:
                self._verify_loaded()
            except BaseException:
                self._opened = False
                self._teardown()
                raise
            return self

    def _verify_loaded(self):
        """s51 buffers its log, so check the load by reading the code bytes back."""
        image = parse_hex_bytes(self.image.read_bytes())
        if max(image) > 0xffff:
            raise BackendError('image does not fit the s51 64 KiB code space')
        addresses = sorted(image)
        i = 0
        while i < len(addresses):
            j = i + 1
            while j < len(addresses) and addresses[j] == addresses[j - 1] + 1 and j - i < self.MAX_CHUNK:
                j += 1
            if self._rd('code', addresses[i], j - i) != bytes(image[a] for a in addresses[i:j]):
                raise BackendError(f's51 code memory differs from the image at 0x{addresses[i]:x}')
            i = j

    def _launch(self, exe):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            self.port = probe.getsockname()[1]
        self._log = tempfile.TemporaryFile()
        try:
            self._proc = subprocess.Popen([exe, '-P', '-b', '-r', str(self.port), str(self.image)],
                                          stdin=subprocess.DEVNULL, stdout=self._log, stderr=subprocess.STDOUT,
                                          start_new_session=True)
        except OSError as exc:
            raise BackendError(f'cannot start s51: {exc}')
        deadline = time.monotonic() + self.startup_timeout
        while True:
            if self._proc.poll() is not None:
                raise _PortRace(f'exit {self._proc.returncode}: {self._log_text()[-300:]}')
            try:
                self._sock = socket.create_connection(('127.0.0.1', self.port), timeout=0.5)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise BackendError('s51 did not open its port')
                time.sleep(0.03)
        self._sock.settimeout(None)
        self._buf = bytearray()
        try:
            self._recv_reply(max(0.5, deadline - time.monotonic()))   # telnet negotiation
            self._recv_reply(max(0.5, deadline - time.monotonic()))   # banner
        except _ReplyTimeout:
            raise BackendError('s51 sent no banner')
        if self._proc.poll() is not None:
            raise _PortRace('s51 exited after connect (port taken by another process?)')

    def _log_text(self):
        if self._log is None:
            return ''
        self._log.seek(0)
        return self._log.read().decode('utf-8', 'replace')

    def _teardown(self):
        forced = False
        if self._sock is not None:
            with contextlib.suppress(OSError):
                self._sock.close()
            self._sock = None
        if self._proc is not None:
            forced = _terminate(self._proc, grace=2.0)
        return forced

    def kill_now(self):
        if self._proc is not None:
            _killpg(self._proc, signal.SIGKILL)

    def close(self):
        """Stop (if running), end s51 and reap it. Idempotent; never leaves processes."""
        if self._close_result is not None:
            return self._close_result
        self._closed = True
        errors = []
        if self._running:
            with contextlib.suppress(BackendError):
                self._stop()
            if not self._lock.acquire(timeout=self.stop_timeout + 2):
                errors.append('run thread did not finish; killed')
        else:
            self._lock.acquire()
        try:
            graceful = False
            if self._sock is not None and self._proc is not None and self._proc.poll() is None and not self._running:
                # `kill` ends s51 without a reply (the connection just closes).
                with contextlib.suppress(OSError):
                    self._sock.sendall(b'kill\n')
                with contextlib.suppress(subprocess.TimeoutExpired):
                    self._proc.wait(timeout=2)
                graceful = self._proc.poll() == 0
            proc = self._proc
            forced = self._teardown()
            code = proc.returncode if proc is not None else None
            if proc is not None and not graceful and not forced:
                errors.append(f's51 exited with {code}')
            output = self._log_text()[-2000:]
            if self._log is not None:
                self._log.close()
                self._log = None
            self._proc = None
            self._bps.clear()
            self._close_result = CloseResult(not errors, code, None, forced, output, errors)
            return self._close_result
        finally:
            self._lock.release()

    # ---- protocol
    def _fail(self, message):
        """Unrecoverable protocol/process failure: kill everything, report."""
        proc = self._proc
        self._teardown()
        self._opened = False
        self._closed = True
        raise BackendError(f'{message}; session closed (s51 exit={proc.returncode if proc else None})')

    def _recv_reply(self, timeout, hook=None):
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            i = self._buf.find(b'\0')
            if i >= 0:
                data = bytes(self._buf[:i])
                del self._buf[:i + 1]
                return data.decode('utf-8', 'replace').replace('\r', '')
            wait = 0.25
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise _ReplyTimeout()
                wait = min(wait, remaining)
            sock = self._sock
            if sock is None:
                raise BackendError('connection closed')
            ready, _, _ = select.select([sock], [], [], wait)
            if not ready:
                if self._proc is not None and self._proc.poll() is not None:
                    self._fail('s51 exited unexpectedly')
                continue
            try:
                chunk = sock.recv(65536)
            except OSError:
                chunk = b''
            if not chunk:
                self._fail('s51 closed the connection')
            self._buf += chunk
            if len(self._buf) > 4 * 1024 * 1024:
                self._fail('s51 output exceeded 4 MiB')
            if hook:
                hook()

    def _send(self, text):
        try:
            self._sock.sendall(text.encode('ascii') + b'\n')
        except (OSError, AttributeError):
            self._fail('cannot send to s51')

    def _cmd(self, line, timeout=10.0):
        self._send(line)
        try:
            reply = self._recv_reply(timeout)
        except _ReplyTimeout:
            self._fail(f's51 did not answer {line!r}')
        first, _, rest = reply.partition('\n')
        if first.strip() != line.strip():
            self._fail(f'unexpected reply to {line!r}: {reply[:200]!r}')
        if rest.startswith('Parser error') or rest.startswith('Error'):
            raise BackendError(f's51 rejected {line!r}: {rest.strip()}')
        return rest

    def _sync(self):
        """Discard any stale reply (e.g. to a stop that arrived after the run ended)."""
        self._sync_n += 1
        marker = f'@@sync{self._sync_n}'
        self._send(f'echo {marker}')
        while True:
            try:
                reply = self._recv_reply(self.stop_timeout)
            except _ReplyTimeout:
                self._fail('s51 did not resynchronise')
            if reply.startswith(f'echo {marker}'):
                return

    # ---- primitives
    def _status(self):
        if self._proc is None or self._proc.poll() is not None:
            return TargetStatus('closed')
        return TargetStatus('halted', self._pc())

    def _need_halted(self):
        if self._proc is None or self._proc.poll() is not None:
            raise BackendError('s51 is not running')

    def _pc(self):
        m = re.match(r'0x([0-9a-fA-F]+)', self._cmd('pc').lstrip())
        if not m:
            raise BackendError('unrecognised pc reply')
        return int(m.group(1), 16)

    def _parse_stop(self, reply):
        m = STOP_RE.search(reply)
        if not m:
            raise BackendError(f'no stop message in s51 reply: {reply[:200]!r}')
        return RunResult(S51_REASONS.get(m.group(2), 'other'), int(m.group(1), 16),
                         f'({m.group(2)}) {m.group(3).strip()}')

    def _run(self, timeout):
        self._started.clear()
        self._stop_sent = False
        with self._state_lock:
            self._running = True
        timed_out = False
        try:
            self._send('run')
            hook = lambda: self._started.set() if b'Simulation started' in self._buf else None  # noqa: E731
            try:
                reply = self._recv_reply(timeout, hook)
            except _ReplyTimeout:
                timed_out = True
                try:
                    self._stop()
                    reply = self._recv_reply(self.stop_timeout)
                except _ReplyTimeout:
                    self._fail('s51 did not stop after a stop request')
        finally:
            with self._state_lock:
                self._running = False
            self._started.set()
        if self._stop_sent:
            self._sync()
        result = self._parse_stop(reply)
        if result.reason == 'stopped':
            # s51 prints the address of the last instruction fetched, not the PC the CPU halts at
            # (observed 1-2 bytes lower on a multi-instruction loop): the PC command is authoritative.
            result.pc = self._pc()
        if timed_out and result.reason == 'stopped':
            raise TargetTimeout(f'run exceeded {timeout}s; CPU stopped at 0x{result.pc:x}', True, result.pc)
        return result

    def _step(self):
        self._send('step')
        try:
            reply = self._recv_reply(10.0)
        except _ReplyTimeout:
            self._fail('s51 step did not complete')
        return self._parse_stop(reply)

    def _stop(self):
        # Wait for the simulation to be really started: before that, "stop" would be
        # queued as an ordinary command and not interrupt anything.
        if self._running:
            self._started.wait(2.0)
        with self._state_lock:
            if not self._running:
                raise BackendError('no execution in progress')
            try:
                self._sock.sendall(b'stop\n')
            except (OSError, AttributeError):
                raise BackendError('cannot send stop to s51')
            self._stop_sent = True

    def _reset(self):
        self._cmd('reset')

    _READ_CMD = {'code': ('dch', 4), 'data': ('di', 2), 'idata': ('di', 2), 'xdata': ('dx', 4), 'sfr': ('ds', 2)}
    _SET_SPACE = {'data': 'iram', 'idata': 'iram', 'xdata': 'xram', 'sfr': 'sfr'}

    def _rd(self, space, address, count):
        out = bytearray()
        cmd = self._READ_CMD[space][0]
        while count:
            n = min(count, self.MAX_CHUNK)
            body = self._cmd(f'{cmd} 0x{address:x} 0x{address + n - 1:x}')
            got = bytearray()
            for line in body.splitlines():
                tokens = line.split()
                if not tokens or not tokens[0].startswith('0x'):
                    continue
                if int(tokens[0], 16) != address + len(got):
                    raise BackendError(f'unexpected dump line {line!r}')
                k = min(8, n - len(got))
                try:
                    got += bytes(int(t, 16) for t in tokens[1:1 + k] if len(t) == 2)
                except ValueError:
                    raise BackendError(f'unparsable dump line {line!r}')
            if len(got) != n:
                raise BackendError(f's51 returned {len(got)} of {n} bytes at {space} 0x{address:x}')
            out += got
            address += n
            count -= n
        return bytes(out)

    def _wr(self, space, address, data):
        kind = self._SET_SPACE[space]
        for i in range(0, len(data), 32):
            piece = data[i:i + 32]
            self._cmd(f'set memory {kind} 0x{address + i:x} ' + ' '.join(f'0x{b:02x}' for b in piece))

    def _check_bp_address(self, address):
        if not isinstance(address, int) or not 0 <= address <= 0xffff:
            raise BackendError('breakpoint address outside s51 code space')

    def _set_bp(self, address):
        if self.max_breakpoints is not None and len(self._bps) >= self.max_breakpoints:
            raise BackendError('no breakpoint slot available')
        body = self._cmd(f'break 0x{address:x}')
        m = re.search(r'Breakpoint (\d+) at 0x([0-9a-fA-F]+)', body)
        if not m or int(m.group(2), 16) != address:
            raise BackendError(f'breakpoint not confirmed by s51: {body.strip()[:200]!r}')
        self._bps[address] = int(m.group(1))
        return self._bps[address]

    def _clear_bp(self, address):
        body = self._cmd(f'clear 0x{address:x}')
        if 'No breakpoint' in body:
            raise BackendError(f's51 has no breakpoint at 0x{address:x}')
        del self._bps[address]


class _PortRace(Exception):
    pass


# ------------------------------------------------------------ probe worker

def worker_main(probe_factory, stdin=None):
    """Serve JSON-line requests, owning one Probe.  Used by the real worker and by test stubs.

    Only these operations exist; there is deliberately no way to program, erase or
    write configuration/flash, and `command` accepts only HALT/GO/STEP.
    """
    out = os.fdopen(os.dup(1), 'w', buffering=1)
    os.dup2(2, 1)   # stray prints from native code must not corrupt the protocol
    stdin = stdin or sys.stdin
    state = {'probe': None, 'failed': False}

    def terminate(_sig, _frame):
        raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM, terminate)

    def reply(**kw):
        out.write(json.dumps(kw) + '\n')

    def handle(req):
        op, p = req['op'], state['probe']
        if op == 'open':
            if p is not None:
                raise BackendError('already open')
            image = parse_hex_bytes(req['hex'].encode('ascii'))
            state['probe'] = probe = probe_factory(req.get('library'))
            probe.open()
            verify_image(probe, image)
            return {'verified': len(image)}
        if p is None:
            raise BackendError('probe not open')
        if op == 'status':
            return p.status()
        if op == 'pc':
            return p.pc()
        if op == 'physical_pc':
            return p.physical_pc()
        if op == 'reset':
            p.reset()
            return None
        if op == 'command':
            if req['value'] not in PROBE_COMMANDS:
                raise BackendError(f'probe command 0x{req["value"]:02x} is not allowed')
            return p.command(req['value'])
        if op == 'breakpoint':
            p.breakpoint(req['slot'], req['address'], bool(req['enable']))
            return None
        if op == 'read':
            return p.read(req['space'], req['address'], req['count']).hex()
        if op == 'write':
            p.write(req['space'], req['address'], bytes.fromhex(req['data']))
            return None
        if op == 'flash':
            return p.flash(req['address'], req['count']).hex()
        if op == 'close':
            raise EOFError
        raise BackendError(f'unknown operation {op!r}')

    try:
        for line in stdin:
            rid = None
            try:
                req = json.loads(line)
                rid = req.get('id')
                reply(id=rid, ok=True, result=handle(req))
            except EOFError:
                break
            except (BackendError, OSError, ValueError, KeyError, TypeError, UnicodeError) as exc:
                reply(id=rid, ok=False, error=f'{type(exc).__name__}: {exc}')
                if state['probe'] is None:
                    state['failed'] = True
                    break
    except KeyboardInterrupt:
        print('Worker: terminated by signal', file=sys.stderr)
        state['failed'] = True
    finally:
        p = state['probe']
        if p is not None:
            try:
                p.close()
            except (BackendError, OSError) as exc:
                print(f'Worker: {exc}', file=sys.stderr)
                state['failed'] = True
        try:
            reply(id=None, ok=not state['failed'], closed=True)
        except (OSError, ValueError):
            pass
    return 1 if state['failed'] else 0


def _real_probe(library):
    if not library:
        raise BackendError('no probe library given')
    try:
        return Probe(Path(library).resolve(strict=True), auto_open=False)
    except OSError as exc:
        raise BackendError(f'cannot load probe library: {exc}')


class ProbeTarget(Target):
    """SmartRF04EB/CC2530 through a worker process that owns `Probe`.

    The HEX must already be in the flash: it is parsed before anything is started and
    compared with `verify_image` at open (only bytes present in the HEX).  The flash is
    never written.  4 hardware breakpoint slots.  `stop` uses the hardware HALT command
    and checks the status bit; its reliability on real silicon is not proven here.
    """

    LIMITS = {'code': 0x3ffff, 'data': 0x7f, 'idata': 0xff, 'xdata': 0xffff, 'sfr': 0xff}
    WRITE_LIMITS = {'data': 0x7f, 'idata': 0xff, 'xdata': 0x1fff}   # Probe.write: IRAM and SRAM only
    SLOTS = 4
    MAX_CHUNK = 64

    def __init__(self, library, image, *, worker_cmd=None, timeout=30.0, rpc_timeout=20.0,
                 startup_timeout=600.0, close_timeout=10.0, poll_interval=0.02):
        super().__init__(timeout)
        self.library, self.image = Path(library) if library else None, Path(image)
        self.worker_cmd = worker_cmd
        self.rpc_timeout, self.startup_timeout = rpc_timeout, startup_timeout
        self.close_timeout, self.poll_interval = close_timeout, poll_interval
        self._proc = self._log = None
        self._rpc_lock = threading.Lock()
        self._rbuf = b''
        self._rid = 0
        self._stop_req = False
        self.verified_bytes = None

    # ---- lifecycle
    def open(self):
        with self._lock:
            if self._opened or self._closed:
                raise BackendError('target already opened')
            try:
                content = self.image.read_bytes()
                parse_hex_bytes(content)          # reject bad HEX before touching anything
            except OSError as exc:
                raise BackendError(f'cannot read image: {exc}')
            cmd = self.worker_cmd
            if cmd is None:
                if self.library is None or not self.library.is_file():
                    raise BackendError('missing probe shared library')
                cmd = [sys.executable, str(Path(__file__).resolve()), '--probe-worker']
            self._log = tempfile.TemporaryFile()
            self._proc = subprocess.Popen(list(cmd), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                          stderr=self._log, start_new_session=True, bufsize=0)
            self._opened = True
            try:
                res = self._rpc('open', timeout=self.startup_timeout, hex=content.decode('ascii'),
                                library=str(self.library) if self.library else None)
                self.verified_bytes = res['verified']
                if not self._rpc('status') & STATUS_HALTED:
                    raise BackendError('CPU not halted after open')
            except BaseException:
                self._opened = False
                self._closed = True
                self._teardown_worker(self.close_timeout)
                raise
            return self

    def _teardown_worker(self, graceful_wait=0.0):
        """Close the worker's stdin (EOF makes it reset and exit); wait, then kill the group."""
        proc = self._proc
        forced = False
        if proc is not None:
            with contextlib.suppress(OSError, ValueError):
                proc.stdin.close()
            if graceful_wait and proc.poll() is None:
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=graceful_wait)
            forced = _terminate(proc, grace=2.0)
            with contextlib.suppress(OSError):
                proc.stdout.close()
        return forced

    def _log_text(self):
        if self._log is None:
            return ''
        self._log.seek(0)
        return self._log.read().decode('utf-8', 'replace')

    def kill_now(self):
        if self._proc is not None:
            _killpg(self._proc, signal.SIGKILL)

    # ---- worker RPC
    def _dead(self, message):
        """Worker unusable: kill the group and report with what we know."""
        proc = self._proc
        self._teardown_worker()
        self._opened = False
        self._closed = True
        raise BackendError(f'{message}; session closed (worker exit={proc.returncode if proc else None}) '
                           f'{self._log_text()[-400:].strip()}')

    def _rpc(self, op, timeout=None, **args):
        with self._rpc_lock:
            return self._rpc_unlocked(op, timeout, **args)

    def _rpc_unlocked(self, op, timeout, **args):
        proc = self._proc
        if proc is None or proc.poll() is not None:
            self._dead('probe worker is not running')
        self._rid += 1
        rid = self._rid
        try:
            proc.stdin.write((json.dumps(dict(args, op=op, id=rid)) + '\n').encode('ascii'))
        except (OSError, ValueError):
            self._dead('cannot talk to the probe worker')
        deadline = time.monotonic() + (self.rpc_timeout if timeout is None else timeout)
        while True:
            i = self._rbuf.find(b'\n')
            if i >= 0:
                line, self._rbuf = self._rbuf[:i], self._rbuf[i + 1:]
                try:
                    msg = json.loads(line)
                except ValueError:
                    self._dead('malformed reply from the probe worker')
                if msg.get('closed') or msg.get('id') != rid:
                    self._dead('probe worker stopped or desynchronised')
                if msg.get('ok'):
                    return msg.get('result')
                raise BackendError(msg.get('error', 'probe worker error'))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._dead(f'probe worker did not answer {op!r} within the timeout')
            ready, _, _ = select.select([proc.stdout], [], [], min(remaining, 0.25))
            if ready:
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    proc.wait()
                    self._dead('probe worker exited')
                self._rbuf += chunk
            elif proc.poll() is not None and not self._rbuf:
                self._dead('probe worker exited')

    # ---- primitives
    def _hw_status(self):
        return self._rpc('status')

    def _status(self):
        st = self._hw_status()
        if st & STATUS_HALTED:
            return TargetStatus('halted', self._rpc('physical_pc'))
        return TargetStatus('running')

    def status(self):
        if self._closed or not self._opened:
            return TargetStatus('closed')
        if self._running:
            # Allowed during a run: a plain status poll does not disturb the CPU.
            return TargetStatus('halted' if self._hw_status() & STATUS_HALTED else 'running')
        return super().status()

    def _need_halted(self):
        if not self._hw_status() & STATUS_HALTED:
            raise BackendError('CPU not halted')

    def _pc(self):
        return self._rpc('physical_pc')

    def _halt_checked(self):
        self._rpc('command', value=0x44)
        if not self._hw_status() & STATUS_HALTED:
            raise BackendError('CPU not halted after HALT')

    def _step(self):
        self._rpc('command', value=0x5c)
        self._need_halted()
        return RunResult('step', self._rpc('physical_pc'))

    def _run(self, timeout):
        self._stop_req = False
        pc = self._rpc('physical_pc')
        if pc in self._bps:
            self._rpc('command', value=0x5c)   # step over a breakpoint at the current PC
            self._need_halted()
        with self._state_lock:
            self._running = True
        try:
            self._rpc('command', value=0x4c)
            deadline = time.monotonic() + timeout
            while True:
                if self._hw_status() & STATUS_HALTED:
                    break
                if time.monotonic() >= deadline:
                    stopped, pc = False, None
                    try:
                        self._halt_checked()
                        stopped, pc = True, self._rpc('physical_pc')
                    except BackendError:
                        pass
                    raise TargetTimeout(f'run exceeded {timeout}s; CPU '
                                        + ('halted' if stopped else 'NOT verified halted'), stopped, pc)
                time.sleep(self.poll_interval)
        finally:
            with self._state_lock:
                self._running = False
        pc = self._rpc('physical_pc')
        reason = 'stopped' if self._stop_req else ('breakpoint' if pc in self._bps else 'other')
        return RunResult(reason, pc)

    def _stop(self):
        with self._state_lock:
            if not self._running:
                raise BackendError('no execution in progress')
            self._stop_req = True
        self._halt_checked()

    def _reset(self):
        self._rpc('reset')
        for address, slot in self._bps.items():
            self._rpc('breakpoint', slot=slot, address=address, enable=True)

    def _check_bp_address(self, address):
        if not isinstance(address, int) or not 0 <= address < 0x40000:
            raise BackendError('breakpoint outside the CC2530F256 flash')

    def _set_bp(self, address):
        free = set(range(self.SLOTS)) - set(self._bps.values())
        if not free:
            raise BackendError('no hardware breakpoint slot available')
        slot = min(free)
        # Mark first: after a failure the hardware state is uncertain and close()
        # must still try to disable the slot.
        self._bps[address] = slot
        self._rpc('breakpoint', slot=slot, address=address, enable=True)
        return slot

    def _clear_bp(self, address):
        self._rpc('breakpoint', slot=self._bps[address], address=address, enable=False)
        del self._bps[address]

    def _rd(self, space, address, count):
        out = b''
        while count:
            if space == 'code':
                n = min(count, self.MAX_CHUNK, 0x8000 - (address & 0x7fff))
                out += bytes.fromhex(self._rpc('flash', address=address, count=n))
            else:
                n = min(count, self.MAX_CHUNK)
                kind = {'data': 'iram', 'idata': 'iram', 'sfr': 'sfr', 'xdata': 'xram'}[space]
                out += bytes.fromhex(self._rpc('read', space=kind, address=address, count=n))
            address += n
            count -= n
        return out

    def _wr(self, space, address, data):
        kind = {'data': 'iram', 'idata': 'iram', 'xdata': 'xram'}[space]
        for i in range(0, len(data), 256):
            self._rpc('write', space=kind, address=address + i, data=data[i:i + 256].hex())

    def close(self):
        """Disable breakpoints, ask the worker to close the probe (normal reset), report its outcome."""
        if self._close_result is not None:
            return self._close_result
        errors = []
        was_running = self._running
        if was_running:
            with contextlib.suppress(BackendError):
                self._stop()
        if not self._lock.acquire(timeout=self.close_timeout):
            errors.append('run thread did not finish')
        try:
            if self._proc is None:
                self._closed = True
                self._close_result = CloseResult(not errors, None, None, False, '', errors)
                return self._close_result
            if self._opened and not self._closed:
                try:
                    if self._bps:
                        self._halt_checked()
                        for address, slot in list(self._bps.items()):
                            try:
                                self._rpc('breakpoint', slot=slot, address=address, enable=False)
                                del self._bps[address]
                            except BackendError as exc:
                                errors.append(f'breakpoint 0x{address:x}: {exc}')
                        if self._bps:
                            errors.append('breakpoints may remain enabled in hardware')
                    with self._rpc_lock:
                        with contextlib.suppress(OSError, ValueError):
                            self._proc.stdin.write(b'{"op": "close", "id": 0}\n')
                except BackendError as exc:
                    errors.append(str(exc))
            self._closed = True
            self._opened = False
            proc = self._proc
            forced = False
            try:
                proc.wait(timeout=self.close_timeout)
            except subprocess.TimeoutExpired:
                forced = True
                errors.append('worker did not exit in time; killed')
            forced = self._teardown_worker() or forced
            log = self._log_text()
            self._log.close()
            self._log = None
            confirmed = proc.returncode == 0 and RESET_MESSAGE in log
            if not confirmed:
                errors.append('normal reset not confirmed')
            self._close_result = CloseResult(not errors, proc.returncode, confirmed, forced, log[-4000:], errors)
            return self._close_result
        finally:
            self._lock.release()


def main():
    if '--probe-worker' in sys.argv:
        return worker_main(_real_probe)
    print(__doc__)
    return 0


if __name__ == '__main__':
    sys.exit(main())
