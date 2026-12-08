#!/usr/bin/env python3
"""Tests for cc2530_target.py.  No hardware: S51Target uses the s51 simulator, ProbeTarget a stub worker.

    python3 tools/test_cc2530_target.py [-v] [--fixture DIR]

The fixture is the globals fixture (build_cc2530_globals_fixture.py); if DIR (default
/tmp/cc2530-globals-fixture) is missing, the same 6-line HEX is written to a temp dir.
Layout: 0000 LJMP 0100; 0100 value(XDATA 0x100)=1 at 0x105..0x10b, =2 at 0x10c..0x112,
0113 SJMP $ (infinite loop).
"""
import json
import os
import random
import signal
import socket
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cc2530_target as ct  # noqa: E402
from cc2530_target import BackendError, ProbeTarget, S51Target, TargetTimeout  # noqa: E402

HEX = (':020000040000FA\n:03000000020100FA\n:1001000074F81202007A01900100EAF07A0290017C\n'
       ':0501100000EAF080FE92\n:0102000022DB\n:00000001FF\n')
FIXTURE = Path('/tmp/cc2530-globals-fixture')
TMP = tempfile.TemporaryDirectory()
ihx_path = None


def image():
    global ihx_path
    if ihx_path is None:
        cand = FIXTURE / 'main.ihx'
        if cand.is_file() and cand.read_text() == HEX:
            ihx_path = cand
        else:
            ihx_path = Path(TMP.name) / 'main.ihx'
            ihx_path.write_text(HEX)
    return ihx_path


def pgroup_alive(pid):
    try:
        os.killpg(pid, 0)
        return True
    except ProcessLookupError:
        return False


def wait_gone(pid, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not pgroup_alive(pid):
            return True
        time.sleep(0.05)
    return False


class S51Tests(unittest.TestCase):
    def setUp(self):
        self.t = S51Target(image(), timeout=10).open()
        self.pid = self.t._proc.pid
        self.addCleanup(self.cleanup)

    def cleanup(self):
        self.t.close()
        self.assertTrue(wait_gone(self.pid), 'orphan s51 process group')

    def test_free_port_not_9756(self):
        self.assertNotEqual(self.t.port, 9756)
        self.assertEqual(self.t.status().state, 'halted')
        self.assertEqual(self.t.pc(), 0)

    def test_breakpoint_run_step_registers(self):
        self.assertEqual(self.t.set_breakpoint(0x10c), 1)
        self.assertEqual(self.t.set_breakpoint(0x10c), 1)   # idempotent
        r = self.t.run()
        self.assertEqual((r.reason, r.pc), ('breakpoint', 0x10c))
        regs = self.t.registers()
        self.assertEqual((regs['ACC'], regs['R2'], regs['DPTR'], regs['SP'], regs['PC']), (1, 1, 0x100, 7, 0x10c))
        self.assertEqual(regs['register_bank'], 0)
        self.assertEqual(self.t.read('xdata', 0x100, 1), b'\x01')
        s = self.t.step()
        self.assertEqual((s.reason, s.pc), ('step', 0x10e))
        self.assertEqual(self.t.registers()['R2'], 2)
        self.assertEqual(self.t.step().pc, 0x111)
        # run from here: no breakpoint at PC, loop at 0x113 never stops by itself
        self.t.clear_breakpoint(0x10c)
        with self.assertRaises(BackendError):
            self.t.clear_breakpoint(0x10c)
        with self.assertRaises(TargetTimeout) as cm:
            self.t.run(timeout=0.3)
        self.assertTrue(cm.exception.stopped)
        self.assertEqual(self.t.read('xdata', 0x100, 1), b'\x02')
        # breakpoint at the starting PC is stepped over (hit again only after a full pass)
        self.t.reset()
        self.assertEqual(self.t.pc(), 0)
        self.t.set_breakpoint(0x105)
        self.assertEqual(self.t.run().pc, 0x105)
        self.t.set_breakpoint(0x10c)
        self.assertEqual(self.t.run().pc, 0x10c)

    def test_max_breakpoints(self):
        t = S51Target(image(), max_breakpoints=4).open()
        try:
            for a in (0x100, 0x105, 0x10c, 0x10e):
                t.set_breakpoint(a)
            with self.assertRaises(BackendError):
                t.set_breakpoint(0x111)
            self.assertEqual(len(t.breakpoints()), 4)
            t.clear_breakpoint(0x100)
            t.set_breakpoint(0x111)
        finally:
            t.close()

    def test_memory_spaces(self):
        t = self.t
        t.write('idata', 0x30, b'\x11\x22\x33')
        self.assertEqual(t.read('idata', 0x30, 3), b'\x11\x22\x33')
        self.assertEqual(t.read('data', 0x31, 1), b'\x22')
        t.write('data', 0x7f, b'\xa5')
        self.assertEqual(t.read('idata', 0x7f, 1), b'\xa5')
        t.write('idata', 0xf0, bytes(range(16)))                 # upper IRAM (indirect)
        self.assertEqual(t.read('idata', 0xf0, 16), bytes(range(16)))
        t.write('xdata', 0x200, bytes(range(256)) * 2)           # > one chunk, > one command
        self.assertEqual(t.read('xdata', 0x200, 512), bytes(range(256)) * 2)
        t.write('xdata', 0xfff0, b'\x01\x02')
        self.assertEqual(t.read('xdata', 0xfff0, 2), b'\x01\x02')
        t.write('sfr', 0x90, b'\x12')
        self.assertEqual(t.read('sfr', 0x90, 1), b'\x12')
        self.assertEqual(t.read('sfr', 0x80, 16)[1], 7)          # SP after reset
        code = t.read('code', 0, 3)
        self.assertEqual(code, b'\x02\x01\x00')
        self.assertEqual(t.read('code', 0x100, 21).hex(), '74f81202007a01900100eaf07a02900100eaf080fe')
        # register bank selection through PSW
        t.write('sfr', 0xd0, b'\x08')
        t.write('idata', 8, b'\x99')
        regs = t.registers()
        self.assertEqual((regs['register_bank'], regs['R0']), (1, 0x99))
        t.write('sfr', 0xd0, b'\x00')

    def test_invalid_access(self):
        t = self.t
        for call in (lambda: t.read('foo', 0, 1), lambda: t.read('data', 0x80, 1), lambda: t.read('idata', 0xff, 2),
                     lambda: t.read('sfr', 0x7f, 1), lambda: t.read('xdata', 0xffff, 2), lambda: t.read('code', 0x10000, 1),
                     lambda: t.read('xdata', 0, 0), lambda: t.write('code', 0x1000, b'\x00'),
                     lambda: t.write('xdata', 0, b''), lambda: t.write('sfr', 0x7f, b'\x00'),
                     lambda: t.set_breakpoint(0x10000), lambda: t.set_breakpoint(-1)):
            with self.assertRaises(BackendError):
                call()
        self.assertEqual(t.pc(), 0)   # still alive and synchronised

    def test_stop_infinite_loop_repeated(self):
        """`stop` is reliable on s51: any line sent during a run interrupts it. 30 repetitions."""
        rnd = random.Random(1)
        for i in range(30):
            self.t.reset()
            th = threading.Thread(target=self._stop_after, args=(rnd.choice((0, 0.001, 0.02, 0.1, 0.3)),))
            th.start()
            r = self.t.run(timeout=10)
            th.join()
            self.assertEqual(r.reason, 'stopped', (i, r))
            self.assertIn(r.pc, range(0, 0x114))
            # target stays synchronised after every stop
            self.assertEqual(self.t.pc(), r.pc)
            self.assertEqual(self.t.status().state, 'halted')
        # and finally it can still reach a breakpoint
        self.t.reset()
        self.t.set_breakpoint(0x10c)
        self.assertEqual(self.t.run().reason, 'breakpoint')

    def test_stop_races_breakpoint(self):
        """A stop that arrives after the run already ended must not desynchronise the session."""
        self.t.set_breakpoint(0x105)
        for i in range(40):
            self.t.reset()
            th = threading.Thread(target=self._stop_after_quiet, args=(0.0005 * (i % 8),))
            th.start()
            r = self.t.run(timeout=10)
            th.join()
            self.assertIn(r.reason, ('breakpoint', 'stopped'))
            self.assertEqual(self.t.pc(), r.pc)

    def _stop_after(self, delay):
        """Stop once the run is in progress (a stop before `run` is an error, not a race)."""
        while not self.t._running:
            time.sleep(0.0002)
        time.sleep(delay)
        self.t.stop()

    def _stop_after_quiet(self, delay):
        while not self.t._running:
            time.sleep(0.0002)
        time.sleep(delay)
        try:
            self.t.stop()
        except BackendError:     # the run already ended: the stale stop must be absorbed
            pass

    def test_timeout_keeps_target_usable(self):
        self.t.reset()
        t0 = time.monotonic()
        with self.assertRaises(TargetTimeout) as cm:
            self.t.run(timeout=0.4)
        self.assertLess(time.monotonic() - t0, 3)
        self.assertTrue(cm.exception.stopped)
        self.assertEqual(cm.exception.pc, 0x113)
        self.assertEqual(self.t.pc(), 0x113)
        self.assertEqual(self.t.step().pc, 0x113)

    def test_fail_fast_while_running_and_stop_when_idle(self):
        with self.assertRaises(BackendError):
            self.t.stop()    # nothing running
        self.t.reset()
        out = {}
        th = threading.Thread(target=lambda: out.update(r=self.t.run(timeout=10)))
        th.start()
        time.sleep(0.3)
        self.assertEqual(self.t.status().state, 'running')
        for call in (self.t.pc, self.t.registers, lambda: self.t.read('idata', 0, 1), self.t.step, self.t.reset,
                     lambda: self.t.set_breakpoint(0x105), self.t.run):
            with self.assertRaises(BackendError):
                call()
        self.t.stop()
        th.join(10)
        self.assertEqual(out['r'].reason, 'stopped')
        self.assertEqual(self.t.pc(), 0x113)

    def test_close_while_running(self):
        t = S51Target(image()).open()
        pid = t._proc.pid
        t.reset()
        out = {}
        th = threading.Thread(target=lambda: out.update(r=t.run(timeout=30)))
        th.start()
        time.sleep(0.3)
        res = t.close()
        th.join(10)
        self.assertFalse(th.is_alive())
        self.assertTrue(wait_gone(pid))
        self.assertTrue(res.ok, res)
        with self.assertRaises(BackendError):
            t.pc()
        self.assertEqual(t.status().state, 'closed')
        self.assertIs(t.close(), res)    # idempotent

    def test_close_result_and_no_orphans(self):
        t = S51Target(image()).open()
        pid = t._proc.pid
        res = t.close()
        self.assertTrue(res.ok)
        self.assertEqual(res.exit_code, 0)
        self.assertFalse(res.forced)
        self.assertTrue(wait_gone(pid))

    def test_s51_killed_externally(self):
        t = S51Target(image()).open()
        pid = t._proc.pid
        t.reset()
        out = {}

        def body():
            try:
                t.run(timeout=30)
            except BackendError as exc:
                out['e'] = exc
        th = threading.Thread(target=body)
        th.start()
        time.sleep(0.3)
        os.killpg(pid, signal.SIGKILL)
        th.join(10)
        self.assertFalse(th.is_alive())
        self.assertIn('e', out)
        self.assertEqual(t.status().state, 'closed')
        self.assertFalse(t.close().ok is None)
        self.assertTrue(wait_gone(pid))

    def test_two_instances_on_different_ports(self):
        other = S51Target(image()).open()
        try:
            self.assertNotEqual(other.port, self.t.port)
            self.assertNotEqual(other._proc.pid, self.t._proc.pid)
            self.t.set_breakpoint(0x10c)
            self.assertEqual(self.t.run().pc, 0x10c)
            other.write('xdata', 0x100, b'\x77')
            self.assertEqual(self.t.read('xdata', 0x100, 1), b'\x01')    # independent memory
            self.assertEqual(other.read('xdata', 0x100, 1), b'\x77')
            self.assertEqual(other.pc(), 0)
            th = threading.Timer(0.2, other.stop)
            th.start()
            self.assertEqual(other.run().reason, 'stopped')
            th.join()
            self.assertEqual(self.t.pc(), 0x10c)
        finally:
            pid = other._proc.pid
            other.close()
            self.assertTrue(wait_gone(pid))

    def test_taken_port_race_is_retried(self):
        """If the chosen port is stolen before s51 binds, open retries with another port."""
        taken = socket.socket()
        taken.bind(('127.0.0.1', 0))
        taken.listen(1)
        real = socket.socket.getsockname
        calls = []

        class Fake(S51Target):
            def _launch(self, exe):
                if not calls:
                    calls.append(1)
                    # emulate losing the race: s51 gets a port that is already in use
                    orig = subprocess.Popen
                    port = taken.getsockname()[1]
                    self.port = port
                    self._log = tempfile.TemporaryFile()
                    self._proc = orig([exe, '-P', '-b', '-r', str(port), str(self.image)], stdin=subprocess.DEVNULL,
                                      stdout=self._log, stderr=subprocess.STDOUT, start_new_session=True)
                    # our own listener answers, but s51 itself dies: must be rejected
                    deadline = time.monotonic() + 5
                    while self._proc.poll() is None and time.monotonic() < deadline:
                        time.sleep(0.05)
                    raise ct._PortRace('simulated')
                return super()._launch(exe)
        try:
            t = Fake(image()).open()
            self.assertNotEqual(t.port, taken.getsockname()[1])
            self.assertEqual(t.pc(), 0)
            t.close()
        finally:
            taken.close()

    def test_missing_inputs(self):
        with self.assertRaises(BackendError):
            S51Target('/nonexistent/x.ihx').open()
        with self.assertRaises(BackendError):
            S51Target(image(), s51='/nonexistent/s51').open()
        bad = Path(TMP.name) / 'bad.ihx'
        bad.write_text(':00000001FF\n')   # empty image
        with self.assertRaises(BackendError):
            S51Target(bad).open()


# ------------------------------------------------------------------ probe stub

STUB = textwrap.dedent('''
    import json, os, subprocess, sys, time
    sys.path.insert(0, %(tools)r)
    import cc2530_target as ct
    from cc2530_probe_io import BackendError, parse_hex_bytes
    MODE = sys.argv[1] if len(sys.argv) > 1 else 'ok'
    LOG = os.environ.get('STUB_LOG')
    IMAGE = parse_hex_bytes(open(os.environ['STUB_IMAGE'], 'rb').read())

    def log(*a):
        if LOG:
            with open(LOG, 'a') as f:
                f.write(json.dumps(a) + '\\n')

    class FakeProbe:
        def __init__(self, library):
            self.pc_, self.halted, self.polls, self.bps, self.opened = 0, True, 0, {}, False
            self.iram, self.xram, self.sfr = bytearray(256), bytearray(0x2000), bytearray(256)
            self.sfr[0x81 - 0x80] = 7
            self.bank = 0
        def open(self):
            log('open')
            if MODE == 'hang_open':
                subprocess.Popen(['sleep', '300'])   # grandchild in the same group
                time.sleep(300)
            if MODE == 'open_fail':
                raise BackendError('impossibile aprire la sonda')
            self.opened = True
        def close(self):
            log('close')
            if self.opened:
                self.opened = False
                if MODE == 'close_fail':
                    print('Reset finale fallito: LIBUSB_ERROR_IO', file=sys.stderr)
                    raise BackendError('reset finale fallito')
                if MODE != 'no_reset_msg':
                    print('Target riavviato con reset normale.', file=sys.stderr)
        def command(self, v):
            log('command', v)
            if v == 0x44 and MODE != 'ignore_halt':
                self.halted = True
            elif v == 0x4c:
                self.halted, self.polls = False, 0
            elif v == 0x5c:
                self.pc_ += 3
            return 0
        def status(self):
            log('status')
            if MODE == 'hang_status' and not self.halted:
                subprocess.Popen(['sleep', '300'])
                time.sleep(300)
            if not self.halted and MODE != 'ignore_halt':
                self.polls += 1
                if self.polls > 3 and any(e for e in self.bps.values()):
                    self.pc_ = min(a for a, e in self.bps.items() if e)
                    self.halted = True
            return 0x20 if self.halted else 0x00
        def pc(self):
            return self.pc_ if self.pc_ < 0x8000 else 0x8000 | (self.pc_ & 0x7fff)
        def physical_pc(self):
            if MODE == 'crash_pc' and self.pc_ >= 0x8000:
                os._exit(3)
            return self.pc_
        def reset(self):
            log('reset')
            self.pc_, self.halted = 0, True
        def breakpoint(self, slot, address, enable):
            log('breakpoint', slot, address, enable)
            self.bps[address] = enable
            if MODE == 'bp_ack_lost' and enable:
                raise BackendError('response lost after command')
            if MODE == 'disable_fail' and slot == 0 and not enable:
                raise BackendError('disable failed')
        def read(self, space, address, count):
            log('read', space, address, count)
            mem = {'iram': self.iram, 'xram': self.xram, 'sfr': self.sfr}[space]
            base = 0x80 if space == 'sfr' else 0
            return bytes(mem[address - base:address - base + count])
        def write(self, space, address, data):
            log('write', space, address, len(data))
            if space not in ('iram', 'xram'):
                raise BackendError('scrittura RAM non valida')
            mem = self.iram if space == 'iram' else self.xram
            mem[address:address + len(data)] = data
        def flash(self, address, count):
            log('flash', address, count)
            if address >> 15 != (address + count - 1) >> 15:
                raise BackendError('lettura flash attraversa il banco')
            data = bytes(IMAGE.get(a, 0xff) for a in range(address, address + count))
            return bytes(b ^ 1 for b in data) if MODE == 'verify_mismatch' else data

    sys.exit(ct.worker_main(lambda library: FakeProbe(library)))
''')

BANKED_HEX_BODY = None


def banked_hex(path):
    """HEX with bytes in bank 5 (0x2991d) and low flash, to test linear addressing."""
    def rec(addr, kind, data):
        raw = bytes([len(data), addr >> 8, addr & 0xff, kind]) + data
        return ':' + (raw + bytes([(-sum(raw)) & 0xff])).hex().upper()
    lines = [rec(0, 4, b'\x00\x00'), rec(0, 0, bytes(range(1, 17))), rec(0, 4, b'\x00\x02'),
             rec(0x991d, 0, b'\xaa\xbb'), rec(0, 1, b'')]
    path.write_text('\n'.join(lines) + '\n')


class ProbeTests(unittest.TestCase):
    def setUp(self):
        d = Path(TMP.name)
        self.stub = d / 'stub_worker.py'
        self.stub.write_text(STUB % {'tools': str(Path(__file__).resolve().parent)})
        self.img = d / 'banked.ihx'
        banked_hex(self.img)
        self.log = d / f'log-{self.id()}.jsonl'
        self.log.unlink(missing_ok=True)
        os.environ['STUB_LOG'], os.environ['STUB_IMAGE'] = str(self.log), str(self.img)
        self.targets = []

    def tearDown(self):
        for t in self.targets:
            t.close()
            if t._proc is not None:
                self.assertTrue(wait_gone(t._proc.pid), 'orphan worker group')

    def make(self, mode='ok', **kw):
        kw.setdefault('rpc_timeout', 3)
        kw.setdefault('timeout', 5)
        t = ProbeTarget(None, self.img, worker_cmd=[sys.executable, str(self.stub), mode], **kw)
        self.targets.append(t)
        return t

    def calls(self, name=None):
        if not self.log.exists():
            return []
        rows = [json.loads(l) for l in self.log.read_text().splitlines()]
        return [r for r in rows if name is None or r[0] == name]

    def test_open_verifies_hex_and_halts(self):
        t = self.make().open()
        self.assertEqual(t.verified_bytes, 18)
        self.assertTrue(t.halted)
        self.assertEqual(t.pc(), 0)
        flash = self.calls('flash')
        self.assertTrue(flash)
        self.assertTrue(all(c[2] <= 64 for c in flash))
        # nothing but reads of flash/status happened: no command at all
        self.assertEqual(self.calls('command'), [])

    def test_verify_mismatch_fails_and_resets(self):
        t = self.make('verify_mismatch')
        with self.assertRaisesRegex(BackendError, 'diversa dalla flash'):
            t.open()
        self.assertEqual(t.status().state, 'closed')
        self.assertTrue(wait_gone(t._proc.pid))
        self.assertEqual(len(self.calls('close')), 1)    # probe closed (normal reset) before exit
        self.assertEqual(t._proc.returncode, 0)

    def test_bad_hex_never_starts_worker(self):
        bad = Path(TMP.name) / 'bad.hex'
        bad.write_text(':10000000FF\n')
        t = ProbeTarget(None, bad, worker_cmd=[sys.executable, str(self.stub)])
        self.targets.append(t)
        with self.assertRaises(BackendError):
            t.open()
        self.assertIsNone(t._proc)
        self.assertEqual(self.calls(), [])
        missing = ProbeTarget(None, Path(TMP.name) / 'nope.hex')
        with self.assertRaises(BackendError):
            missing.open()
        nolib = ProbeTarget(Path(TMP.name) / 'nolib.so', self.img)
        with self.assertRaisesRegex(BackendError, 'library'):
            nolib.open()

    def test_default_worker_with_unloadable_library(self):
        lib = Path(TMP.name) / 'fake.so'
        lib.write_bytes(b'not an elf')
        t = ProbeTarget(lib, self.img, rpc_timeout=5)
        with self.assertRaisesRegex(BackendError, 'cannot load probe library'):
            t.open()
        self.assertTrue(wait_gone(t._proc.pid))

    def test_open_failure_and_hang_are_cleaned(self):
        t = self.make('open_fail')
        with self.assertRaises(BackendError):
            t.open()
        self.assertTrue(wait_gone(t._proc.pid))
        t = self.make('hang_open', startup_timeout=1)
        t0 = time.monotonic()
        with self.assertRaisesRegex(BackendError, 'did not answer'):
            t.open()
        self.assertLess(time.monotonic() - t0, 8)
        self.assertTrue(wait_gone(t._proc.pid), 'grandchild sleep not killed with the group')

    def test_breakpoint_slots(self):
        t = self.make().open()
        slots = [t.set_breakpoint(a) for a in (0x100, 0x2991d, 0x105, 0x3ffff)]
        self.assertEqual(sorted(slots), [0, 1, 2, 3])
        n = len(self.calls('breakpoint'))
        with self.assertRaisesRegex(BackendError, 'slot'):
            t.set_breakpoint(0x200)
        self.assertEqual(len(self.calls('breakpoint')), n)          # no hardware call for the 5th
        self.assertEqual(t.set_breakpoint(0x105), slots[2])         # duplicate: same slot, no call
        self.assertEqual(len(self.calls('breakpoint')), n)
        t.clear_breakpoint(0x105)
        self.assertEqual(t.set_breakpoint(0x200), slots[2])         # slot reused
        with self.assertRaises(BackendError):
            t.clear_breakpoint(0x999)
        for bad in (-1, 0x40000):
            with self.assertRaises(BackendError):
                t.set_breakpoint(bad)

    def test_uncertain_breakpoint_is_disabled_at_close(self):
        t = self.make('bp_ack_lost').open()
        with self.assertRaisesRegex(BackendError, 'response lost'):
            t.set_breakpoint(0x100)
        self.assertEqual(t.breakpoints(), {0x100: 0})          # slot kept: the hardware state is unknown
        res = t.close()
        self.assertTrue(res.ok, res)
        self.assertIn(['breakpoint', 0, 0x100, False], self.calls('breakpoint'))

    def test_close_attempts_remaining_slots_after_a_failure(self):
        t = self.make('disable_fail').open()
        t.set_breakpoint(0x100)
        t.set_breakpoint(0x200)
        res = t.close()
        self.assertFalse(res.ok)
        self.assertIn('may remain enabled', ' '.join(res.errors))
        self.assertIn(['breakpoint', 1, 0x200, False], self.calls('breakpoint'))
        self.assertEqual(t.breakpoints(), {0x100: 0})

    def test_run_step_pc_banked(self):
        t = self.make().open()
        t.set_breakpoint(0x2991d)
        r = t.run()
        self.assertEqual((r.reason, r.pc), ('breakpoint', 0x2991d))
        self.assertEqual(t.pc_banked(), (5, 0x991d))
        self.assertEqual(ct.ProbeTarget.split_pc(0x1234), (None, 0x1234))
        self.assertEqual(ct.ProbeTarget.split_pc(0x8000), (1, 0x8000))
        self.assertEqual(ct.S51Target.split_pc(0x9000), (None, 0x9000))
        s = t.step()
        self.assertEqual(s.reason, 'step')
        self.assertEqual(s.pc, 0x2991d + 3)
        t.reset()
        self.assertEqual(t.pc(), 0)
        # breakpoint survived reset: re-armed on the hardware
        self.assertEqual(self.calls('breakpoint')[-1], ['breakpoint', 0, 0x2991d, True])

    def test_run_steps_over_breakpoint_at_pc(self):
        t = self.make().open()
        t.set_breakpoint(0)
        t.set_breakpoint(0x40)
        r = t.run()
        self.assertEqual(r.pc, 0)    # fake probe: lowest enabled breakpoint
        cmds = [c[1] for c in self.calls('command')]
        self.assertEqual(cmds[:2], [0x5c, 0x4c])   # step first, then go

    def test_memory(self):
        t = self.make().open()
        t.write('idata', 0x20, b'\x01\x02')
        self.assertEqual(t.read('idata', 0x20, 2), b'\x01\x02')
        t.write('xdata', 0x10, bytes(range(200)))
        self.assertEqual(t.read('xdata', 0x10, 200), bytes(range(200)))
        self.assertEqual(t.read('sfr', 0x81, 1), b'\x07')
        # code: linear flash, split at 64 bytes and at bank boundaries
        self.assertEqual(t.read('code', 0, 16), bytes(range(1, 17)))
        self.assertEqual(t.read('code', 0x2991d, 2), b'\xaa\xbb')
        self.assertEqual(t.read('code', 0x7ff8, 16), b'\xff' * 16)   # crosses a 32 KiB bank
        regs = t.registers()
        self.assertEqual((regs['SP'], regs['PC'], regs['R0']), (7, 0, 0))
        for call in (lambda: t.write('sfr', 0x90, b'\x01'), lambda: t.write('code', 0, b'\x00'),
                     lambda: t.write('xdata', 0x1fff, b'\x00\x00'), lambda: t.write('xdata', 0x2000, b'\x00'),
                     lambda: t.write('idata', 0xff, b'\x00\x00'), lambda: t.read('code', 0x3ffff, 2),
                     lambda: t.read('sfr', 0x10, 1)):
            with self.assertRaises(BackendError):
                call()
        self.assertFalse(any(c[1] == 'sfr' for c in self.calls('write')))

    def test_no_flash_programming_surface(self):
        t = self.make().open()
        for name in dir(t):
            self.assertNotRegex(name, r'(?i)(program|erase|burn|flash_write)')
        for value in (0x14, 0x10, 0x24, 0x00, 0xff):
            with self.assertRaisesRegex(BackendError, 'not allowed'):
                t._rpc('command', value=value)
        with self.assertRaisesRegex(BackendError, 'unknown operation'):
            t._rpc('flash_write', address=0, data='00')
        self.assertEqual(self.calls('command'), [])
        self.assertEqual(t.pc(), 0)    # worker still fine after rejected requests

    def test_stop_during_run(self):
        t = self.make().open()
        out = {}
        th = threading.Thread(target=lambda: out.update(r=t.run(timeout=10)))
        th.start()
        time.sleep(0.3)
        self.assertEqual(t.status().state, 'running')
        with self.assertRaisesRegex(BackendError, 'in progress'):
            t.step()
        t.stop()
        th.join(5)
        self.assertEqual(out['r'].reason, 'stopped')
        self.assertTrue(t.halted)
        with self.assertRaisesRegex(BackendError, 'no execution'):
            t.stop()

    def test_timeout_halts_and_reports(self):
        t = self.make().open()
        t0 = time.monotonic()
        with self.assertRaises(TargetTimeout) as cm:
            t.run(timeout=0.4)
        self.assertLess(time.monotonic() - t0, 3)
        self.assertTrue(cm.exception.stopped)
        self.assertTrue(t.halted)

    def test_timeout_when_cpu_does_not_halt(self):
        t = self.make('ignore_halt').open()
        with self.assertRaises(TargetTimeout) as cm:
            t.run(timeout=0.3)
        self.assertFalse(cm.exception.stopped)     # honest: halt not verified
        self.assertFalse(t.halted)

    def test_worker_hang_during_run_kills_group(self):
        t = self.make('hang_status', rpc_timeout=1)
        t.open()
        t0 = time.monotonic()
        with self.assertRaisesRegex(BackendError, 'did not answer'):
            t.run(timeout=10)
        self.assertLess(time.monotonic() - t0, 8)
        self.assertEqual(t.status().state, 'closed')
        self.assertTrue(wait_gone(t._proc.pid))
        with self.assertRaises(BackendError):
            t.pc()

    def test_worker_crash(self):
        t = self.make('crash_pc').open()
        t.set_breakpoint(0x2991d)
        with self.assertRaisesRegex(BackendError, 'exited|not running'):
            t.run()
        self.assertEqual(t.status().state, 'closed')
        res = t.close()
        self.assertFalse(res.ok)
        self.assertEqual(res.exit_code, 3)
        self.assertFalse(res.reset_confirmed)

    def test_close_reports_reset_and_disables_breakpoints(self):
        t = self.make().open()
        t.set_breakpoint(0x100)
        t.set_breakpoint(0x2991d)
        res = t.close()
        self.assertTrue(res.ok, res)
        self.assertEqual(res.exit_code, 0)
        self.assertTrue(res.reset_confirmed)
        self.assertIn('riavviato con reset normale', res.output)
        disabled = [c for c in self.calls('breakpoint') if c[3] is False]
        self.assertEqual(sorted(c[2] for c in disabled), [0x100, 0x2991d])
        order = [c[0] for c in self.calls()]
        self.assertLess(max(i for i, n in enumerate(order) if n == 'breakpoint'), order.index('close'))
        self.assertIs(t.close(), res)
        self.assertEqual(t.status().state, 'closed')
        with self.assertRaises(BackendError):
            t.pc()

    def test_close_failure_is_reported(self):
        t = self.make('close_fail').open()
        res = t.close()
        self.assertFalse(res.ok)
        self.assertEqual(res.exit_code, 1)
        self.assertFalse(res.reset_confirmed)
        self.assertIn('Reset finale fallito', res.output)

    def test_close_without_reset_message_is_not_confirmed(self):
        t = self.make('no_reset_msg').open()
        res = t.close()
        self.assertEqual(res.exit_code, 0)
        self.assertFalse(res.reset_confirmed)
        self.assertFalse(res.ok)

    def test_close_while_running(self):
        t = self.make().open()
        out = {}
        th = threading.Thread(target=lambda: out.update(r=t.run(timeout=20)))
        th.start()
        time.sleep(0.3)
        res = t.close()
        th.join(10)
        self.assertFalse(th.is_alive())
        self.assertTrue(res.ok, res)

    def test_close_with_unhaltable_cpu_still_exits(self):
        t = self.make('ignore_halt', close_timeout=3).open()
        t.set_breakpoint(0x100)
        with self.assertRaises(TargetTimeout):
            t.run(timeout=0.2)
        res = t.close()
        self.assertFalse(res.ok)       # breakpoints could not be proven disabled
        self.assertTrue(wait_gone(t._proc.pid))

    def test_thread_safety_status_during_run(self):
        t = self.make().open()
        th = threading.Thread(target=lambda: t.run(timeout=10))
        th.start()
        time.sleep(0.2)
        states = set()
        errs = []

        def poll():
            for _ in range(30):
                try:
                    states.add(t.status().state)
                except Exception as exc:    # noqa: BLE001
                    errs.append(exc)
        ts = [threading.Thread(target=poll) for _ in range(4)]
        [x.start() for x in ts]
        [x.join() for x in ts]
        t.stop()
        th.join(5)
        self.assertEqual(errs, [])
        self.assertEqual(states, {'running'})


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if a != '--fixture']
    if '--fixture' in sys.argv:
        FIXTURE = Path(sys.argv[sys.argv.index('--fixture') + 1])
        args = [a for a in args if a != str(FIXTURE)]
    unittest.main(argv=[sys.argv[0]] + args, verbosity=2)
