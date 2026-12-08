#!/usr/bin/env python3
"""Local MCP server for one CC2530 debug session plus explicit flash-maintenance tools.

The debugger opens one `S51Target` (s51 simulator on a free port) or one `ProbeTarget` (SmartRF04EB probe:
the HEX is verified against the flash, never programmed implicitly), reads the CDB once and builds an `Engine`
and a `Symbols` layer on top. Flash programming/erasure occurs only through the separate, confirmation-gated
flash tools. No other debugger is started.
"""
import argparse
import atexit
import contextlib
import fcntl
import hashlib
import json
import os
import re
import signal
import sys
import threading
import time
from pathlib import Path

import anyio
from mcp.server.fastmcp import FastMCP

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cc2530_cdb import parse_cdb  # noqa: E402
from cc2530_engine import Engine, EngineError, EngineTimeout  # noqa: E402
from cc2530_symbols import Symbols, format_value  # noqa: E402
from cc2530_target import ProbeTarget, S51Target  # noqa: E402
from cc2530_session_store import SessionStore  # noqa: E402
from cc2530_flash import FlashOperations  # noqa: E402

IDENT = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
LINE_LOCATION = re.compile(r'^([A-Za-z0-9_.-]+\.[ch]):([1-9][0-9]*)$')
PROBE_LOCK = '/tmp/cc2530-mcp-probe.lock'
CHOICES = ('unique', 'lowest', 'highest', 'first', 'last', 'all')


def position_dict(pos):
    if pos is None:
        return None
    return {'address': pos.address, 'pc': pos.pc, 'bank': pos.bank, 'function': pos.function,
            'module': pos.module, 'file': pos.file, 'line': pos.line, 'source_point': pos.source_point,
            'text': pos.text}


def source_of(pos):
    return {'file': pos.file, 'line': pos.line} if pos is not None and pos.has_source else None


class DebugSession:
    def __init__(self, config):
        self.config = config
        self.hardware = config.backend == 'hardware'
        self.target = self.engine = self.symbols = self.cdb = None
        self.lockfile = None
        self.state = 'closed'
        self.mutex = threading.RLock()
        self.initialized = False
        self.executing = False
        self.close_notes = []

    # ------------------------------------------------------------------ locking and process safety
    @contextlib.contextmanager
    def _try_lock(self):
        # A blocking run/continue holds the mutex in a worker thread; other tools must fail fast.
        if not self.mutex.acquire(blocking=False):
            raise RuntimeError('execution in progress; call interrupt first')
        try:
            yield
        finally:
            self.mutex.release()

    def kill_now(self):
        """Exit path: kill the backend process group without taking the mutex (a run may hold it)."""
        if self.target is not None:
            with contextlib.suppress(Exception):
                self.target.kill_now()

    def _acquire_probe_lock(self):
        path = getattr(self.config, 'probe_lock', None) or PROBE_LOCK
        lockfile = open(path, 'a+')
        try:
            fcntl.flock(lockfile.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            lockfile.close()
            raise RuntimeError('the probe is already owned by another MCP session (exclusive lock '
                               + path + ')')
        self.lockfile = lockfile

    def _release_probe_lock(self):
        if self.lockfile:
            with contextlib.suppress(OSError):
                fcntl.flock(self.lockfile.fileno(), fcntl.LOCK_UN)
            self.lockfile.close()
            self.lockfile = None

    # ------------------------------------------------------------------ open / close
    def open(self):
        with self._try_lock():
            if self.state != 'closed':
                raise RuntimeError('a session is already open')
            cfg = self.config
            ihx = getattr(cfg, 'ihx_path', None)
            cdb_path = getattr(cfg, 'cdb_path', None)
            if ihx is None or cdb_path is None:
                base = cfg.program.resolve(strict=True) if cfg.program.exists() else cfg.program.absolute()
                ihx, cdb_path = Path(str(base) + '.ihx'), Path(str(base) + '.cdb')
            for path in (ihx, cdb_path):
                if not path.is_file():
                    raise ValueError(f'missing file: {path}')
            worker = getattr(cfg, 'probe_worker_cmd', None)
            if self.hardware and not worker and not cfg.library.is_file():
                raise ValueError('missing probe shared library')
            try:
                cdb_bytes = cdb_path.read_bytes()
                ihx_bytes = ihx.read_bytes()
                try:
                    cdb_text = cdb_bytes.decode('ascii')
                except UnicodeDecodeError as exc:
                    raise ValueError(f'CDB is not ASCII: {exc}')
                self.cdb = parse_cdb(cdb_text, strict=True, sha256=hashlib.sha256(cdb_bytes).hexdigest())
                if self.hardware:
                    self._acquire_probe_lock()
                    self.target = ProbeTarget(cfg.library, ihx, worker_cmd=worker, timeout=cfg.timeout,
                                              startup_timeout=cfg.startup_timeout)
                else:
                    self.target = S51Target(ihx, timeout=cfg.timeout, startup_timeout=min(cfg.startup_timeout, 60))
                self.target.open()
                if cdb_path.read_bytes() != cdb_bytes:
                    raise RuntimeError('CDB changed while the debugger was starting')
                if ihx.read_bytes() != ihx_bytes:
                    raise RuntimeError('HEX image changed while the debugger was starting')
                reserve = getattr(cfg, 'reserve_slots', None)
                if reserve is None:
                    reserve = 1 if self.hardware else 0
                self.engine = Engine(self.cdb, self.target, reserve_slots=reserve)
                self.symbols = Symbols(self.cdb, self.engine)
                self.state = 'ready'
                summary = self.cdb.summary()
                result = {'state': self.state, 'backend': cfg.backend,
                          'image_sha256': hashlib.sha256(ihx_bytes).hexdigest(),
                          'cdb_sha256': self.cdb.sha256,
                          'verification': 'probe verifies the HEX bytes only' if self.hardware else 'simulator',
                          'cdb': {key: summary[key] for key in ('modules', 'functions', 'line_records', 'files')},
                          'cdb_unsupported_records': len(self.cdb.unsupported),
                          'breakpoint_slots_reserved': reserve,
                          'output': f'{cfg.backend} target open; {summary["functions"]} functions, '
                                    f'{summary["line_records"]} line records'}
                if self.hardware:
                    result['verified_bytes'] = self.target.verified_bytes
                return result
            except BaseException:
                self._close_locked()
                raise

    def _close_locked(self):
        """Tear everything down; the mutex is held by the caller. Never raises for a dead target."""
        target, engine = self.target, self.engine
        result = {}
        if target is not None:
            if engine is not None:
                with contextlib.suppress(Exception):
                    engine.close()
            try:
                cr = target.close()
            except Exception as exc:  # defensive: the backend must not leave processes behind
                target.kill_now()
                cr = None
                result['errors'] = [f'close failed: {exc}']
            if cr is not None:
                result.update(target_exit=cr.exit_code, close_ok=cr.ok, forced=cr.forced, errors=cr.errors)
                if self.hardware:
                    result.update(adapter_exit=cr.exit_code, target_reset_confirmed=bool(cr.reset_confirmed),
                                  adapter_output=cr.output[-4000:])
                else:
                    result['output'] = cr.output[-1000:]
        self.target = self.engine = self.symbols = self.cdb = None
        self._release_probe_lock()
        self.initialized = False
        self.executing = False
        self.state = 'closed'
        result['state'] = self.state
        return result

    def close(self, wait=True):
        if not self.mutex.acquire(blocking=wait):
            raise RuntimeError('execution in progress; call interrupt first')
        try:
            return self._close_locked()
        finally:
            self.mutex.release()

    def _fatal(self):
        """After an error: if the backend is dead or in an unknown state, close the session."""
        if self.engine is None:
            return False
        try:
            dead = self.engine.status().state in ('closed', 'lost')
        except Exception:
            dead = True
        if dead:
            self.close_notes.append(self._close_locked())
        return dead

    def _need_open(self):
        if self.state != 'ready' or self.engine is None:
            raise RuntimeError('open a session first')

    @contextlib.contextmanager
    def request(self):
        """Fail-fast access for a short operation on an open session; closes it if the backend died."""
        with self._try_lock():
            self._need_open()
            try:
                yield
            except BaseException:
                self._fatal()
                raise

    # ------------------------------------------------------------------ status
    def status(self):
        if not self.mutex.acquire(blocking=False):
            return {'state': 'running', 'debugger_alive': True, 'backend': self.config.backend, 'started': True}
        try:
            result = {'state': self.state, 'debugger_alive': False, 'backend': self.config.backend,
                      'started': self.initialized}
            if self.engine is None:
                return result
            st = self.engine.status()
            if st.state in ('closed', 'lost'):
                result['closed_reason'] = f'target {st.state}'
                self._close_locked()
                result.update(state='closed', started=False)
                return result
            result['debugger_alive'] = True
            result['target_state'] = st.state
            result['position'] = position_dict(st.position)
            if st.position is not None:
                p = st.position
                result.update(address=p.address, pc=p.pc, bank=p.bank, function=p.function,
                              source=source_of(p))
            result.update(breakpoints=st.user_breakpoints, slots_used=st.slots_used,
                          slots_capacity=st.slots_capacity)
            if st.last_stop is not None:
                result['last_stop'] = {'op': st.last_stop.op, 'reason': st.last_stop.reason}
            return result
        finally:
            self.mutex.release()

    # ------------------------------------------------------------------ execution
    def _stop_result(self, ev, interrupted=None):
        pos = ev.position
        reason = ev.reason
        text = f'{reason}: {pos.text}'
        if ev.breakpoints:
            text = f'breakpoint {", ".join(map(str, ev.breakpoints))}: {pos.text}'
        result = {'state': self.state, 'op': ev.op, 'reason': reason, 'output': text,
                  'address': pos.address,
                  'address_kind': 'linear_flash' if self.hardware else 'simulator',
                  'pc': pos.pc, 'bank': pos.bank, 'function': pos.function, 'position': position_dict(pos),
                  'breakpoints': list(ev.breakpoints), 'mid_line': ev.mid_line}
        src = source_of(pos)
        if src:
            result['source'] = src
        if ev.detail:
            result['detail'] = ev.detail
        if ev.entered:
            result['entered'] = ev.entered
        if ev.from_function:
            result['from_function'] = ev.from_function
            result['return_value'] = None
            result['return_value_note'] = 'the CDB does not describe return types: no value is reported'
        if ev.method:
            result['method'] = ev.method
        if interrupted:
            result['interrupted'] = interrupted
        return result

    def execute(self, op, **kwargs):
        with self._try_lock():
            self._need_open()
            if op != 'run' and not self.initialized:
                raise RuntimeError('run the program before stepping or continuing')
            call = {'run': self.engine.run, 'continue': self.engine.cont, 'step': self.engine.step,
                    'next': self.engine.next, 'finish': self.engine.finish,
                    'stepi': lambda: self.engine.step_instruction()}[op]
            interrupted = None
            self.executing = True
            try:
                try:
                    ev = call(**kwargs)
                except EngineTimeout as exc:
                    if (exc.stopped and exc.event is not None and not self.hardware
                            and getattr(self.config, 'interrupt_on_timeout', False)):
                        ev, interrupted = exc.event, 'timeout'
                    else:
                        self._close_locked()
                        raise RuntimeError(f'{op} exceeded the timeout of {self.config.timeout}s; '
                                           f'session closed ({exc})')
                except BaseException:
                    self._fatal()
                    raise
            finally:
                self.executing = False
            if op == 'run':
                self.initialized = True
            if ev.reason == 'interrupted':
                interrupted = 'interrupt'
            return self._stop_result(ev, interrupted)

    def interrupt(self):
        """Stop a running execution via Target.stop; never takes the mutex."""
        if self.hardware:
            raise RuntimeError('interrupt is verified only with the s51 simulator; hardware is not supported')
        engine = self.engine
        if not self.executing or engine is None:
            raise RuntimeError('no execution in progress')
        deadline = time.monotonic() + 1.0
        while True:
            try:
                engine.interrupt()
                break
            except EngineError as exc:
                # the call may not have entered the engine yet (a few microseconds after `executing`)
                if 'nothing is running' in str(exc) and self.executing and time.monotonic() < deadline:
                    time.sleep(0.01)
                    continue
                raise RuntimeError(f'interrupt failed: {exc}')
        return {'state': 'running', 'signal_sent': True}

    # ------------------------------------------------------------------ breakpoints
    def breakpoint_result(self, bp):
        first = bp.positions[0] if bp.positions else None
        where = f'0x{bp.addresses[0]:04X}' if bp.addresses else '?'
        text = f'Breakpoint {bp.id} at {where}'
        if first is not None and first.has_source:
            text += f': file {first.file}, line {first.line}.'
        return {'state': self.state, 'breakpoint': bp.id, 'kind': bp.kind, 'spec': bp.spec,
                'addresses': list(bp.addresses), 'positions': [position_dict(p) for p in bp.positions],
                'note': bp.note, 'moved': bp.moved, 'requested_line': bp.requested_line, 'line': bp.line,
                'hits': bp.hits, 'output': text}

    def set_breakpoint(self, location, choose, on_missing, module, at):
        if isinstance(choose, str):
            if choose not in CHOICES:
                raise ValueError(f'choose must be one of {CHOICES} or an address')
        elif isinstance(choose, bool) or not isinstance(choose, int):
            raise ValueError('choose must be a keyword or an integer address')
        if on_missing not in ('next', 'error'):
            raise ValueError("on_missing must be 'next' or 'error'")
        if at not in ('body', 'entry'):
            raise ValueError("at must be 'body' or 'entry'")
        if module is not None and not IDENT.fullmatch(module):
            raise ValueError('module must be a simple identifier')
        with self.request():
            line = LINE_LOCATION.fullmatch(location)
            if IDENT.fullmatch(location):
                bp = self.engine.break_function(location, module=module, at=at)
            elif line:
                bp = self.engine.break_line(line.group(1), int(line.group(2)), choose=choose, on_missing=on_missing)
            else:
                raise ValueError('location must be a function name or file.c:line')
            return self.breakpoint_result(bp)

    def list_breakpoints(self):
        with self.request():
            st = self.engine.status()
            return {'state': self.state,
                    'breakpoints': [{k: v for k, v in self.breakpoint_result(bp).items() if k not in ('state', 'output')}
                                    for bp in self.engine.breakpoints()],
                    'slots_used': st.slots_used, 'slots_capacity': st.slots_capacity}

    def remove_breakpoint(self, number):
        with self.request():
            self.engine.remove(number)
            return {'state': self.state, 'output': f'Deleted breakpoint {number}', 'removed': number}

    # ------------------------------------------------------------------ registers and symbols
    def registers(self):
        with self.request():
            data = self.symbols.read_registers()
        regs = data['registers']
        low = {name.lower(): value for name, value in regs.items() if name not in ('PC', 'register_bank')}
        low['ip'] = regs['PC']
        low['pc'] = regs['PC']
        low['register_bank'] = regs['register_bank']
        pos = data['position']
        text = (f'IP: 0x{regs["PC"]:04x}  ACC: 0x{regs["ACC"]:02x}  B: 0x{regs["B"]:02x}  '
                f'DPTR: 0x{regs["DPTR"]:04x}  SP: 0x{regs["SP"]:02x}  PSW: 0x{regs["PSW"]:02x}\n'
                f'RegisterBank {regs["register_bank"]}\n'
                'R0-7: ' + ' '.join(f'0x{regs[f"R{i}"]:02x}' for i in range(8)))
        return {'state': self.state, 'registers': low, 'position': position_dict(pos), 'output': text}

    def read_variable(self, name, module, struct=False):
        with self.request():
            access = (self.symbols.read_struct if struct else self.symbols.read_variable)(name, module)
            result = {'state': self.state, **access.to_dict()}
            result['typed_value'] = access.value
            result['value'] = format_value(access.ctype, access.value)
            result['output'] = access.text
            if access.kind == 'struct':
                result['values'] = access.value
                for item in result['fields']:
                    item['value'] = access.value[item['name']]
                result['size'] = len(access.raw)
            return result

    def access(self, method, *args, **kwargs):
        """Run a Symbols operation and return its Access as the MCP result."""
        with self.request():
            access = getattr(self.symbols, method)(*args, **kwargs)
            result = {'state': self.state, **access.to_dict(), 'output': access.text}
            if access.kind == 'memory':
                result['space'], result['address'], result['bytes'] = access.space, access.address, list(access.raw)
            return result

    def write_struct_field(self, name, field, value, module):
        with self.request():
            access = self.symbols.write_struct_field(name, field, value, module)
            result = {'state': self.state, **access.to_dict(), 'output': access.text}
            result.update(name=name, field=field)
            return result


class SessionManager:
    def __init__(self, config, session):
        self.default_config = config
        self.session = session
        self.store = SessionStore(config.session_store)
        self.active_id = None
        self.mutex = threading.RLock()

    @contextlib.contextmanager
    def _operation(self):
        if not self.mutex.acquire(blocking=False):
            # Still refused either way; during an execution say how to get the session back.
            if self.session.executing:
                raise RuntimeError('execution in progress; call interrupt first')
            raise RuntimeError('another session operation is in progress')
        try:
            yield
        finally:
            self.mutex.release()

    @staticmethod
    def _result(record):
        result = dict(record)
        session_id = result.pop('id', result.get('session_id'))
        result['session_id'] = session_id
        return result

    def _select(self, session_id):
        if session_id is None:
            if self.default_config.program is None:
                raise RuntimeError('session_id is required when the server has no --program default')
            if self.active_id is not None:
                if self.session.state != 'closed':
                    raise RuntimeError(f'session {self.active_id} is open; close it before selecting the default')
                self.session.config = self.default_config
                self.session.hardware = self.default_config.backend == 'hardware'
                self.active_id = None
            return self.session
        if self.active_id == session_id:
            return self.session
        if self.session.state != 'closed':
            raise RuntimeError(f'session {self.active_id or "default"} is open; close it before selecting another session')
        record = self.store.get(session_id)
        paths = self.store.paths(session_id)
        cfg = argparse.Namespace(**vars(self.default_config))
        cfg.backend = record['backend']
        cfg.program = None
        cfg.ihx_path = Path(paths['ihx'])
        cfg.cdb_path = Path(paths['cdb'])
        self.session.config = cfg
        self.session.hardware = cfg.backend == 'hardware'
        self.active_id = session_id
        return self.session

    def call(self, session_id, method, *args, **kwargs):
        with self._operation():
            session = self._select(session_id)
            result = getattr(session, method)(*args, **kwargs)
            if method == 'open':
                result['session_id'] = self.active_id
            return result

    def _is_current(self, session_id):
        if session_id is None:
            return self.active_id is None and self.default_config.program is not None
        return self.active_id == session_id

    def _concurrent_call(self, session_id, method):
        if self.mutex.acquire(blocking=False):
            try:
                return getattr(self._select(session_id), method)()
            finally:
                self.mutex.release()
        if not self._is_current(session_id):
            raise RuntimeError('another session operation is in progress')
        return getattr(self.session, method)()

    def status(self, session_id):
        return self._concurrent_call(session_id, 'status')

    def interrupt(self, session_id):
        return self._concurrent_call(session_id, 'interrupt')

    def create(self, **kwargs):
        kwargs.setdefault('backend', self.default_config.backend)
        return self._result(self.store.create(**kwargs))

    def flash(self, session_id, operation, **kwargs):
        with self._operation():
            session = self._select(session_id)
            self._need_not_open()
            cfg = session.config
            if cfg.backend != 'hardware':
                raise RuntimeError('flash operations require a hardware session/backend')
            ihx_path = getattr(cfg, 'ihx_path', None)
            if ihx_path is None:
                base = cfg.program.resolve(strict=True) if cfg.program.exists() else cfg.program.absolute()
                ihx_path = Path(str(base) + '.ihx')
            result = getattr(FlashOperations(cfg, ihx_path), operation)(**kwargs)
            result['session_id'] = self.active_id
            return result

    def get(self, session_id):
        return self._result(self.store.get(session_id))

    def list(self):
        return {'sessions': [self._result(record) for record in self.store.list()]}

    def _need_not_open(self):
        if self.session.state != 'closed':
            raise RuntimeError('close the current debug session before modifying or deleting firmware files')

    def update(self, session_id, **kwargs):
        with self._operation():
            self._need_not_open()
            return self._result(self.store.update(session_id, **kwargs))

    def delete(self, session_id):
        with self._operation():
            self._need_not_open()
            self.store.delete(session_id)
            if self.active_id == session_id:
                self.active_id = None
                self.session.config = self.default_config
                self.session.hardware = self.default_config.backend == 'hardware'
            return {'deleted': True, 'session_id': session_id}


class RemovedOption(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        parser.error('--sdcdb was removed: the server no longer starts or uses sdcdb or its adapter '
                     '(it opens s51 or the probe directly). Remove the option from the client configuration.')


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument('--sdcdb', action=RemovedOption, nargs='*', help=argparse.SUPPRESS)
    p.add_argument('--program', type=Path, default=None,
                   help='legacy default path without .ihx/.cdb extension; omit to require create_session/session_id')
    p.add_argument('--session-store', type=Path,
                   default=Path.home() / '.local' / 'share' / 'cc2530-mcp' / 'sessions',
                   help='persistent UUID firmware sessions (default: ~/.local/share/cc2530-mcp/sessions)')
    p.add_argument('--directory', default=None,
                   help='accepted for compatibility (colon-separated source directories); not used: no source is read')
    p.add_argument('--backend', choices=['simulator', 'hardware'], default='simulator')
    p.add_argument('--library', type=Path, default=Path('/tmp/libcc2530_probe.so'))
    p.add_argument('--cc-tool', default='cc-tool', help='cc-tool executable used for full programming and flash reads')
    p.add_argument('--timeout', type=float, default=30)
    p.add_argument('--interrupt-on-timeout', action='store_true',
                   help='simulator only: on run/continue/step/next/finish timeout stop the CPU and keep the session')
    p.add_argument('--startup-timeout', type=float, default=600)
    p.add_argument('--reserve-slots', type=int, default=None,
                   help='breakpoint slots kept free for next/step/finish (default 1 on hardware, 0 on s51)')
    p.add_argument('--probe-worker-cmd', default=None, help=argparse.SUPPRESS)   # test hook: JSON list
    p.add_argument('--flash-worker-cmd', default=None, help=argparse.SUPPRESS)   # test hook: JSON list
    p.add_argument('--probe-lock', default=None, help=argparse.SUPPRESS)         # test hook: lock file
    args = p.parse_args(argv)
    if not (0 < args.timeout <= 600 and 0 < args.startup_timeout <= 1800):
        p.error('invalid timeout')
    if args.reserve_slots is not None and not 0 <= args.reserve_slots <= 3:
        p.error('invalid --reserve-slots')
    if args.probe_worker_cmd is not None:
        try:
            args.probe_worker_cmd = json.loads(args.probe_worker_cmd)
            assert isinstance(args.probe_worker_cmd, list) and all(isinstance(x, str) for x in args.probe_worker_cmd)
        except (ValueError, AssertionError):
            p.error('--probe-worker-cmd must be a JSON list of strings')
    if args.flash_worker_cmd is not None:
        try:
            args.flash_worker_cmd = json.loads(args.flash_worker_cmd)
            assert isinstance(args.flash_worker_cmd, list) and all(isinstance(x, str) for x in args.flash_worker_cmd)
        except (ValueError, AssertionError):
            p.error('--flash-worker-cmd must be a JSON list of strings')
    if args.backend == 'hardware' and args.interrupt_on_timeout:
        print('warning: --interrupt-on-timeout is ignored with the hardware backend (timeout closes the session)',
              file=sys.stderr)
    return args


def main():
    args = parse_args()
    session = DebugSession(args)
    manager = SessionManager(args, session)

    def at_exit():
        if session.mutex.acquire(blocking=False):
            session.mutex.release()
            session.close()
        else:
            session.kill_now()
    atexit.register(at_exit)

    def on_term(*_):
        # A worker thread may be blocked in run/continue: do not wait for it.
        session.kill_now()
        os._exit(143)
    signal.signal(signal.SIGTERM, on_term)
    mcp = FastMCP('CC2530 debugger')

    @mcp.tool()
    def create_session(ihx_path: str | None = None, cdb_path: str | None = None,
                       ihx_content: str | None = None, cdb_content: str | None = None,
                       backend: str | None = None) -> dict[str, object]:
        """Store an IHX/CDB pair and return its persistent UUID; use either paths or ASCII contents for each file."""
        kwargs = {key: value for key, value in {
            'ihx_path': ihx_path, 'cdb_path': cdb_path,
            'ihx_content': ihx_content, 'cdb_content': cdb_content,
            'backend': backend,
        }.items() if value is not None}
        return manager.create(**kwargs)

    @mcp.tool()
    def get_session(session_id: str) -> dict[str, object]:
        """Return metadata and managed artifact paths for a stored firmware session."""
        return manager.get(session_id)

    @mcp.tool()
    def list_sessions() -> dict[str, object]:
        """List all persistent firmware sessions available to this server."""
        return manager.list()

    @mcp.tool()
    def update_session_files(session_id: str, ihx_path: str | None = None, cdb_path: str | None = None,
                             ihx_content: str | None = None, cdb_content: str | None = None) -> dict[str, object]:
        """Atomically replace one or both stored artifacts after validating the resulting IHX/CDB pair."""
        kwargs = {key: value for key, value in {
            'ihx_path': ihx_path, 'cdb_path': cdb_path,
            'ihx_content': ihx_content, 'cdb_content': cdb_content,
        }.items() if value is not None}
        return manager.update(session_id, **kwargs)

    @mcp.tool()
    def delete_session(session_id: str) -> dict[str, object]:
        """Delete a stored firmware session and its managed artifacts; an open debug session must be closed first."""
        return manager.delete(session_id)

    @mcp.tool()
    async def open_session(session_id: str | None = None) -> dict[str, object]:
        """Open a stored UUID or the legacy --program session; hardware HEX is verified, never programmed."""
        return await anyio.to_thread.run_sync(lambda: manager.call(session_id, 'open'))

    @mcp.tool()
    def close_session(session_id: str | None = None) -> dict[str, object]:
        """Close the selected target and report the outcome; interrupt a running simulator first."""
        return manager.call(session_id, 'close', wait=False)

    @mcp.tool()
    async def interrupt(session_id: str | None = None) -> dict[str, object]:
        """Stop a running execution (simulator only) and keep the selected session open."""
        return await anyio.to_thread.run_sync(lambda: manager.interrupt(session_id))

    @mcp.tool()
    def status(session_id: str | None = None) -> dict[str, object]:
        """Return selected session state, position and breakpoint slots without waiting for execution."""
        return manager.status(session_id)

    @mcp.tool()
    async def program_flash(confirm: bool = False, preserve_mac: bool = True,
                            session_id: str | None = None) -> dict[str, object]:
        """ERASE THE ENTIRE FLASH and program the session IHX with cc-tool, then verify by readback; requires confirm=true."""
        return await anyio.to_thread.run_sync(lambda: manager.flash(
            session_id, 'program', confirm=confirm, preserve_mac=preserve_mac))

    @mcp.tool()
    async def update_firmware(confirm: bool = False, dry_run: bool = False,
                              session_id: str | None = None) -> dict[str, object]:
        """Selectively update only differing 2 KiB pages from the session IHX, preserving gaps and other pages. Requires confirm=true unless dry_run=true."""
        return await anyio.to_thread.run_sync(lambda: manager.flash(
            session_id, 'update', confirm=confirm, dry_run=dry_run))

    @mcp.tool()
    async def erase_flash(confirm: bool = False, session_id: str | None = None) -> dict[str, object]:
        """ERASE THE ENTIRE FLASH, including NVM and secondary MAC, then verify every byte is 0xff; requires confirm=true."""
        return await anyio.to_thread.run_sync(lambda: manager.flash(
            session_id, 'erase', confirm=confirm))

    @mcp.tool()
    async def read_flash(address: int, length: int, output_path: str | None = None,
                         session_id: str | None = None) -> dict[str, object]:
        """Read CC2530F256 flash; inline up to 64 KiB as data_hex, or write any range to output_path. Does not erase."""
        return await anyio.to_thread.run_sync(lambda: manager.flash(
            session_id, 'read', address=address, length=length, output_path=output_path))

    @mcp.tool()
    async def write_flash(address: int, data_hex: str, confirm: bool = False,
                          expected_sha256: str | None = None,
                          session_id: str | None = None) -> dict[str, object]:
        """Write bytes by read-modify-erase-write of only affected 2 KiB pages; requires confirm=true and verifies readback."""
        return await anyio.to_thread.run_sync(lambda: manager.flash(
            session_id, 'write', address=address, data_hex=data_hex,
            confirm=confirm, expected_sha256=expected_sha256))

    @mcp.tool()
    def set_breakpoint(location: str, choose: str | int = 'unique', on_missing: str = 'next',
                       module: str | None = None, at: str = 'body',
                       session_id: str | None = None) -> dict[str, object]:
        """Set a breakpoint at a C function (after the prologue; at='entry' for the entry) or file.c:line.
        A line with several addresses needs choose: lowest, highest, first, last, all or an address. A line
        without code moves to the next line with code (on_missing='error' refuses). Hardware has four shared slots."""
        return manager.call(session_id, 'set_breakpoint', location, choose, on_missing, module, at)

    @mcp.tool()
    def list_breakpoints(session_id: str | None = None) -> dict[str, object]:
        """List the user breakpoints with their addresses, positions and hit counts, and the slot usage."""
        return manager.call(session_id, 'list_breakpoints')

    @mcp.tool()
    def remove_breakpoint(number: int, session_id: str | None = None) -> dict[str, object]:
        """Remove a previously created user breakpoint by its number."""
        if not 1 <= number <= 100000:
            raise ValueError('invalid breakpoint number')
        return manager.call(session_id, 'remove_breakpoint', number)

    @mcp.tool()
    async def run(session_id: str | None = None) -> dict[str, object]:
        """Reset and start; wait for a stop. Use interrupt to stop it (simulator only). Without a working interrupt, timeout closes the session."""
        return await anyio.to_thread.run_sync(lambda: manager.call(session_id, 'execute', 'run'))

    @mcp.tool()
    async def continue_execution(session_id: str | None = None) -> dict[str, object]:
        """Continue until a stop; use interrupt to stop it (simulator only). Without a working interrupt, timeout closes the session."""
        return await anyio.to_thread.run_sync(lambda: manager.call(session_id, 'execute', 'continue'))

    @mcp.tool()
    async def step(session_id: str | None = None) -> dict[str, object]:
        """Advance one C source line, entering calls that have source; use interrupt to stop it (simulator only)."""
        return await anyio.to_thread.run_sync(lambda: manager.call(session_id, 'execute', 'step'))

    @mcp.tool(name='next')
    async def next_line(session_id: str | None = None) -> dict[str, object]:
        """Advance one C source line, running calls at full speed (step over); use interrupt to stop it (simulator only)."""
        return await anyio.to_thread.run_sync(lambda: manager.call(session_id, 'execute', 'next'))

    @mcp.tool()
    async def finish(session_id: str | None = None) -> dict[str, object]:
        """Run until the current function returns to its caller (stops mid-line); no return value is reported."""
        return await anyio.to_thread.run_sync(lambda: manager.call(session_id, 'execute', 'finish'))

    @mcp.tool()
    async def step_instruction(session_id: str | None = None) -> dict[str, object]:
        """Execute one machine instruction (calls are entered)."""
        return await anyio.to_thread.run_sync(lambda: manager.call(session_id, 'execute', 'stepi'))

    @mcp.tool()
    def registers(session_id: str | None = None) -> dict[str, object]:
        """Read R0-R7, ACC, B, SP, PSW, DPTR, PC and the register bank of the stopped target."""
        return manager.call(session_id, 'registers')

    @mcp.tool()
    def read_variable(name: str, module: str | None = None,
                      session_id: str | None = None) -> dict[str, object]:
        """Read a supported C global or file-static (integer, array, pointer value, struct of integers); value is text, typed_value the number."""
        return manager.call(session_id, 'read_variable', name, module)

    @mcp.tool()
    def write_variable(name: str, value: int, module: str | None = None,
                       session_id: str | None = None) -> dict[str, object]:
        """Write and reread a signed or unsigned 8/16/32-bit integer scalar in supported RAM."""
        return manager.call(session_id, 'access', 'write_variable', name, value, module)

    @mcp.tool()
    def read_memory(space: str, address: int, length: int,
                    session_id: str | None = None) -> dict[str, object]:
        """Read at most 64 bytes from data, idata or SRAM xdata (0..0x1fff); peripheral reads are refused."""
        return manager.call(session_id, 'access', 'read_memory', space, address, length)

    @mcp.tool()
    def read_array(name: str, start: int = 0, count: int = 1, indices: list[int] | None = None,
                   module: str | None = None, session_id: str | None = None) -> dict[str, object]:
        """Read a flattened slice or indexed element of an integer array in RAM."""
        return manager.call(session_id, 'access', 'read_array', name,
                            indices=indices, start=start, count=count, module=module)

    @mcp.tool()
    def read_struct(name: str, module: str | None = None,
                    session_id: str | None = None) -> dict[str, object]:
        """Read all integer fields of a supported structure in RAM."""
        return manager.call(session_id, 'read_variable', name, module, struct=True)

    @mcp.tool()
    def write_struct_field(name: str, field: str, value: int, module: str | None = None,
                           session_id: str | None = None) -> dict[str, object]:
        """Write one integer field of a supported RAM structure, with readback."""
        return manager.call(session_id, 'write_struct_field', name, field, value, module)

    @mcp.tool()
    def read_pointer(name: str, index: int = 0, count: int = 1, module: str | None = None,
                     session_id: str | None = None) -> dict[str, object]:
        """Read through a DATA, IDATA, XDATA or generic integer pointer to RAM (generic tag 0 XDATA, 1 IDATA)."""
        return manager.call(session_id, 'access', 'read_pointer', name, index, count, module)

    @mcp.tool()
    def write_array(name: str, indices: list[int], value: int, module: str | None = None,
                    session_id: str | None = None) -> dict[str, object]:
        """Write one integer element of a RAM array, with readback."""
        return manager.call(session_id, 'access', 'write_array', name, indices, value, module)

    @mcp.tool()
    def write_pointer(name: str, index: int, value: int, module: str | None = None,
                      session_id: str | None = None) -> dict[str, object]:
        """Write one integer through a RAM pointer, with readback."""
        return manager.call(session_id, 'access', 'write_pointer', name, index, value, module)

    @mcp.tool()
    def read_local(name: str, session_id: str | None = None) -> dict[str, object]:
        """Read a local or parameter valid at the current PC (virtual registers or XDATA frame)."""
        return manager.call(session_id, 'access', 'read_local', name)

    @mcp.tool()
    def write_local(name: str, value: int, session_id: str | None = None) -> dict[str, object]:
        """Write a local or parameter valid at the current PC, with readback."""
        return manager.call(session_id, 'access', 'write_local', name, value)

    try:
        mcp.run(transport='stdio')
    finally:
        at_exit()


if __name__ == '__main__':
    main()
