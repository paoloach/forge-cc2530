#!/usr/bin/env python3
"""Tests for cc2530_engine.py (phase C).  No hardware.

    python3 tools/test_cc2530_engine.py [-v] [TestClass[.test]]

Fixtures are built with the project toolchain into a temporary directory:
fixtures/cc2530_engine_smoke (banked, -On, build_cc2530_engine_fixture.py) in two variants,
fixtures/cc2530_optimized_smoke (-Ohz with inlining), and a hand-assembled program with a
function that has two RET instructions.  Execution tests use s51 on a free port (S51Target); the
fifth-breakpoint test uses the ProbeTarget stub of test_cc2530_target.py.  Banked addresses above
64 KiB cannot run in s51 (flat 64 KiB, no banking): the translation and the stack analysis for them
are tested with a fake target on the full GenericApp CDB (built or taken from $GENERICAPP_FULL_BUILD,
see test_cc2530_cdb.full_build_dir).
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import cc2530_test_env as test_env  # noqa: E402
from test_cc2530_cdb import full_cdb  # noqa: E402
from cc2530_cdb import AmbiguousLine, LineNotFound, load_cdb, parse_cdb  # noqa: E402
from cc2530_engine import (NO_SOURCE, Engine, EngineError, EngineTimeout, SlotsExhausted)  # noqa: E402
from cc2530_target import BackendError, ProbeTarget, S51Target, Target  # noqa: E402

SCRATCH = Path(tempfile.mkdtemp(prefix='cc2530-engine-test-'))
_cache = {}


def cached(key, build):
    if key not in _cache:
        try:
            _cache[key] = build()
        except unittest.SkipTest as exc:
            _cache[key] = exc
    if isinstance(_cache[key], unittest.SkipTest):
        raise _cache[key]
    return _cache[key]


def need_toolchain():
    test_env.require_tools()
    test_env.zstack_projects()
    if not (shutil.which('s51') or os.access('/usr/sbin/s51', os.X_OK)):
        raise unittest.SkipTest('s51 not found')


def engine_fixture(name, **kw):
    def build():
        need_toolchain()
        out = SCRATCH / name
        cmd = [sys.executable, str(HERE / 'build_cc2530_engine_fixture.py'), str(out),
               '--zstack-projects', str(test_env.zstack_projects()), '--opt', kw.get('opt', 'n')]
        if kw.get('inline'):
            cmd.append('--inline')
        subprocess.run(cmd, check=True, capture_output=True, timeout=300, env=test_env.build_env())
        return out
    return cached(name, build)


def optimized_fixture():
    def build():
        need_toolchain()
        out = SCRATCH / 'optimized'
        subprocess.run([sys.executable, str(HERE / 'build_cc2530_optimized_fixture.py'), str(out),
                        '--zstack-projects', str(test_env.zstack_projects())],
                       check=True, capture_output=True, timeout=300, env=test_env.build_env())
        return out
    return cached('optimized', build)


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


def map_symbol(directory, name):
    for line in (Path(directory) / 'main.map').read_text(errors='replace').splitlines():
        m = re.match(rf'\s+{re.escape(name)}\s+([0-9A-F]{{8}})\b', line)
        if m:
            return int(m.group(1), 16)
    raise KeyError(name)


def make_hex(chunks):
    """Intel HEX (16 bit addresses) from {address: bytes}."""
    lines = []
    for address, data in sorted(chunks.items()):
        raw = bytes([len(data), address >> 8, address & 0xFF, 0]) + data
        lines.append(':' + (raw + bytes([(-sum(raw)) & 0xFF])).hex().upper())
    lines.append(':00000001FF')
    return '\n'.join(lines) + '\n'


class S51Case(unittest.TestCase):
    """Starts s51 engines and checks that no process outlives the test."""

    def open(self, directory, timeout=20, **engine_kw):
        directory = Path(directory)
        target = S51Target(directory / 'main.ihx', timeout=timeout).open()
        pid = target._proc.pid

        def cleanup():
            target.close()
            self.assertTrue(wait_gone(pid), 'orphan s51 process group')
        self.addCleanup(cleanup)
        cdb = load_cdb(directory / 'main.cdb')
        engine = Engine(cdb, target, **engine_kw)
        return engine, target

    def at_function(self, directory, name, **kw):
        engine, target = self.open(directory, **kw)
        engine.break_function(name)
        ev = engine.run()
        self.assertEqual((ev.reason, ev.position.function), ('breakpoint', name))
        return engine, target, ev

    def line(self, ev):
        return ev.position.function, ev.position.line


# ------------------------------------------------------------------------ positions, no target

class FakeTarget(Target):
    """Duck-typed halted target backed by dictionaries (banked, 18 bit linear code)."""

    BANKED = True

    def __init__(self):
        super().__init__(5)
        self._opened = True
        self.code, self.idata, self.sfr, self.xdata = {}, bytearray(256), bytearray(256), bytearray(0x10000)
        self.pcv = 0
        self.sfr[0x81 - 0x80] = 0x3F

    def pc(self):
        return self.pcv

    def breakpoints(self):
        return {}

    def read(self, space, address, count=1):
        if space == 'code':
            return bytes(self.code.get(address + i, 0xFF) for i in range(count))
        if space == 'idata':
            return bytes(self.idata[address:address + count])
        if space == 'sfr':
            return bytes(self.sfr[address - 0x80:address - 0x80 + count])
        if space == 'xdata':
            return bytes(self.xdata[address:address + count])
        raise BackendError(space)

    def put(self, address, data):
        for i, b in enumerate(data):
            self.code[address + i] = b


class PositionTests(unittest.TestCase):
    def test_locate_on_real_cdb(self):
        directory = engine_fixture('eb')
        cdb = load_cdb(directory / 'main.cdb')
        eng = Engine(cdb, FakeTarget())
        leaf = cdb.function('leaf')
        first = leaf.first_line
        p = eng.locate(first.address)
        self.assertEqual((p.function, p.file, p.line, p.source_point, p.bank), ('leaf', 'main.c', 31, True, None))
        self.assertIn('leaf () at main.c:31', p.text)
        mid = eng.locate(first.address + 1)
        self.assertFalse(mid.source_point)
        self.assertIn('mid-line', mid.text)
        pro = eng.locate(leaf.entry)                          # prologue: function known, no line yet
        self.assertEqual((pro.function, pro.line), ('leaf', None))
        self.assertIn(NO_SOURCE, pro.text)
        relay = eng.locate(map_symbol(directory, 'leaf::?relay'))   # relay has no CDB record
        self.assertIsNone(relay.function)
        self.assertIn(NO_SOURCE, relay.text)
        self.assertEqual(eng.locate(0x60).function, None)

    def test_bank_translation_on_genericapp(self):
        cdb = full_cdb()
        eng = Engine(cdb, FakeTarget())
        f = cdb.function('osalInitTasks')
        self.assertGreaterEqual(f.entry, 0x8000)
        p = eng.locate(f.entry)
        bank, pc16 = f.entry >> 15, 0x8000 | (f.entry & 0x7FFF)
        self.assertEqual((p.function, p.bank, p.pc, p.address), ('osalInitTasks', bank, pc16, f.entry))


# ------------------------------------------------------------------------ stack analysis, banked > 64 KiB

class BankedAnalysisTests(unittest.TestCase):
    """Return-address analysis on real GenericApp functions with a synthetic stack (no hardware)."""

    @classmethod
    def setUpClass(cls):
        cls.cdb = full_cdb()
        banked = [f for f in cls.cdb.functions if f.lines and f.entry >> 15 >= 4]
        cls.callee, cls.caller = banked[0], banked[1]
        cls.near = next(f for f in cls.cdb.functions if f.lines and f.entry < 0x7000)
        # return address inside the caller, at an address in its bank window
        cls.ret = cls.caller.entry + 0x10
        cls.ret16 = 0x8000 | (cls.ret & 0x7FFF)
        cls.bank = cls.ret >> 15

    def setUp(self):
        self.t = FakeTarget()
        self.eng = Engine(self.cdb, self.t)
        self.relay, self.disp = 0x7000, 0x0100
        self.t.put(self.disp, bytes.fromhex('d083d082c09fe493'))
        e = self.callee.entry
        self.t.put(self.relay, bytes([0x12, self.disp >> 8, self.disp & 0xFF, e & 0xFF, 0x80 | ((e >> 8) & 0x7F), e >> 15]))

    def stack(self, record, sp=0x50):
        self.t.sfr[0x81 - 0x80] = sp
        for i, b in enumerate(reversed(record)):          # last byte of the record is on top
            self.t.idata[sp - i] = b

    def test_banked_relay_from_hardware_stack(self):
        self.t.pcv = self.callee.entry
        self.t.put(self.ret - 3, bytes([0x12, self.relay >> 8, self.relay & 0xFF]))
        self.stack([self.ret16 & 0xFF, self.ret16 >> 8, self.bank])
        info = self.eng.return_info()
        self.assertEqual((info.address, info.layout, info.call_kind, info.where, info.call_address),
                         (self.ret, 'banked', 'relay', 'idata', self.ret - 3))
        self.assertGreater(info.address, 0xFFFF)
        self.assertEqual(info.caller.function, self.caller.name)
        self.assertEqual((info.caller.bank, info.caller.pc), (self.bank, self.ret16))
        # frame popped when SP is below the record; not while it is still there
        self.t.sfr[0x81 - 0x80] = 0x50
        self.assertFalse(info.condition())
        self.t.sfr[0x81 - 0x80] = 0x4D
        self.assertTrue(info.condition())

    def test_banked_record_in_xdata_frame_with_pushes(self):
        self.t.pcv = self.callee.entry + 8                       # inside the body
        self.t.put(self.ret - 3, bytes([0x12, self.relay >> 8, self.relay & 0xFF]))
        xsp = 0x0300
        self.t.idata[0x18], self.t.idata[0x19] = xsp & 0xFF, xsp >> 8
        self.t.xdata[xsp:xsp + 14] = bytes.fromhex('0102030405') + bytes([0x11, 0x22, 0x33]) \
            + bytes([self.ret16 & 0xFF, self.ret16 >> 8, self.bank, 0x04, 0x02])
        eng = Engine(self.cdb, self.t, xsp_address=0x18)
        info = eng.return_info()
        self.assertEqual((info.address, info.where, info.location, info.call_kind), (self.ret, 'xstack', xsp + 8, 'relay'))
        self.t.idata[0x18], self.t.idata[0x19] = (xsp + 11) & 0xFF, (xsp + 11) >> 8   # frame popped
        self.assertTrue(info.condition())
        self.t.idata[0x18], self.t.idata[0x19] = (xsp - 9) & 0xFF, (xsp - 9) >> 8     # deeper recursion level
        self.assertFalse(info.condition())

    def test_near_callee_called_from_banked_code_uses_cbank(self):
        self.t.pcv = self.near.entry
        self.t.put(self.ret - 3, bytes([0x12, self.near.entry >> 8, self.near.entry & 0xFF]))
        self.t.sfr[0x9F - 0x80] = self.bank                    # ?CBANK unchanged by a near call
        self.stack([self.ret16 & 0xFF, self.ret16 >> 8])
        info = Engine(self.cdb, self.t).return_info()
        self.assertEqual((info.address, info.layout, info.call_kind), (self.ret, 'near', 'direct'))

    def test_bcall_trampoline_indirect_call(self):
        self.t.pcv = self.callee.entry
        bcall = 0x01A9
        self.t.put(bcall, bytes.fromhex('c09ff59fe473'))
        self.t.put(self.ret - 3, bytes([0x12, bcall >> 8, bcall & 0xFF]))
        self.stack([self.ret16 & 0xFF, self.ret16 >> 8, self.bank])
        info = self.eng.return_info()
        self.assertEqual((info.address, info.call_kind), (self.ret, 'bcall'))

    def test_rejections_never_guess(self):
        self.t.pcv = self.callee.entry
        # relay of ANOTHER function; bank 0 with a banked-window address; no call before the record
        other = self.caller.entry
        self.t.put(self.relay, bytes([0x12, self.disp >> 8, self.disp & 0xFF, other & 0xFF, 0x80 | ((other >> 8) & 0x7F), other >> 15]))
        self.t.put(self.ret - 3, bytes([0x12, self.relay >> 8, self.relay & 0xFF]))
        self.stack([self.ret16 & 0xFF, self.ret16 >> 8, self.bank])
        with self.assertRaisesRegex(EngineError, 'no return address found'):
            self.eng.return_info()
        self.t.put(self.relay, bytes([0x12, self.disp >> 8, self.disp & 0xFF, self.callee.entry & 0xFF,
                                      0x80 | ((self.callee.entry >> 8) & 0x7F), self.callee.entry >> 15]))
        self.stack([self.ret16 & 0xFF, self.ret16 >> 8, 0])    # bank 0 cannot hold a banked-window address
        with self.assertRaises(EngineError):
            self.eng.return_info()
        self.t.put(self.ret - 3, b'\x00\x00\x00')
        self.stack([self.ret16 & 0xFF, self.ret16 >> 8, self.bank])
        with self.assertRaises(EngineError):
            self.eng.return_info()
        self.t.pcv = 0x60                                      # not inside any function
        with self.assertRaisesRegex(EngineError, NO_SOURCE):
            self.eng.return_info()


# ------------------------------------------------------------------------ breakpoints (s51)

class BreakpointTests(S51Case):
    def test_function_body_entry_and_header_function(self):
        d = engine_fixture('eb')
        eng, target = self.open(d)
        cdb = eng.cdb
        body = eng.break_function('leaf')
        entry = eng.break_function('leaf', at='entry')
        self.assertEqual(body.addresses, (cdb.function('leaf').first_line.address,))
        self.assertEqual(entry.addresses, (cdb.function('leaf').entry,))
        self.assertIn('after the prologue', body.note)
        self.assertEqual(sorted(target.breakpoints()), sorted(body.addresses + entry.addresses))
        hdr = eng.break_function('hdr_inc', module='main')
        self.assertEqual((hdr.positions[0].file, hdr.positions[0].line), ('defs.h', 7))
        with self.assertRaises(EngineError):
            eng.break_function('leaf', at='middle')
        ev = eng.run()
        self.assertEqual((ev.reason, ev.breakpoints, ev.position.function), ('breakpoint', (entry.id,), 'leaf'))
        self.assertEqual(ev.position.line, None)               # entry: before the first line
        self.assertEqual(entry.hits, 1)
        ev = eng.cont()                                        # body breakpoint of the same call
        self.assertEqual((ev.breakpoints, ev.position.line), ((body.id,), 31))
        ev = eng.cont()
        self.assertEqual((ev.reason, ev.position.file, ev.position.line, ev.breakpoints), ('breakpoint', 'defs.h', 7, (hdr.id,)))

    def test_line_breakpoints_header_missing_and_ambiguous_lines_optimized(self):
        d = optimized_fixture()
        eng, target = self.open(d)
        # defs.h:7 exists once; a line with two addresses (loop header, main.c:28) needs a choice
        h = eng.break_line('defs.h', 7)
        self.assertEqual((h.positions[0].file, h.positions[0].line, h.moved), ('defs.h', 7, False))
        with self.assertRaises(AmbiguousLine) as cm:
            eng.break_line('main.c', 28)
        addresses = sorted(e.address for e in cm.exception.entries)
        self.assertEqual(len(addresses), 2)
        self.assertEqual(len(eng.breakpoints()), 1)            # the failed request left nothing behind
        lo = eng.break_line('main.c', 28, choose='lowest')
        hi = eng.break_line('main.c', 28, choose='highest')
        self.assertEqual((lo.addresses, hi.addresses), ((addresses[0],), (addresses[1],)))
        self.assertIn('chose', lo.note)
        explicit = eng.break_line('main.c', 28, choose=addresses[1])
        self.assertEqual(explicit.addresses, hi.addresses)
        self.assertEqual(len(target.breakpoints()), 3)         # the shared address uses ONE slot
        both = eng.break_line('main.c', 28, choose='all')
        self.assertEqual(both.addresses, tuple(addresses))
        # a line without code moves to the next line that has code, and says so
        moved = eng.break_line('main.c', 24)
        self.assertTrue(moved.moved)
        self.assertEqual((moved.requested_line, moved.line, moved.positions[0].line), (24, 25, 25))
        self.assertIn('moved to line 25', moved.note)
        with self.assertRaises(LineNotFound) as cm:
            eng.break_line('main.c', 24, on_missing='error')
        self.assertEqual(cm.exception.next_line, 25)
        with self.assertRaises(LineNotFound):
            eng.break_line('main.c', 999)                      # nothing after it
        with self.assertRaises(EngineError):
            eng.break_line('main.c', 24, on_missing='sometimes')
        # execution honours them: lowest address first, then the other
        eng.remove_all()
        self.assertEqual(target.breakpoints(), {})
        both = eng.break_line('main.c', 28, choose='all')
        ev = eng.run()
        self.assertEqual((ev.reason, ev.position.address), ('breakpoint', addresses[0]))
        ev = eng.cont()
        self.assertEqual(ev.position.address, addresses[1])
        self.assertEqual(both.hits, 2)

    def test_listing_removal_and_slot_sharing(self):
        d = engine_fixture('eb')
        eng, target = self.open(d)
        a = eng.break_function('outer')
        b = eng.break_function('outer')                         # same address, two breakpoints, one slot
        self.assertEqual(len(target.breakpoints()), 1)
        self.assertEqual([x.id for x in eng.breakpoints()], [a.id, b.id])
        ev = eng.run()
        self.assertEqual(ev.breakpoints, (a.id, b.id))
        eng.remove(a.id)
        self.assertEqual(len(target.breakpoints()), 1)          # b still needs it
        with self.assertRaises(EngineError):
            eng.remove(a.id)
        eng.remove(b.id)
        self.assertEqual(target.breakpoints(), {})              # last user gone: slot released
        c = eng.break_function('main')
        d2 = eng.break_line('main.c', 71)
        eng.remove_all()
        self.assertEqual((target.breakpoints(), eng.breakpoints()), ({}, []))
        with self.assertRaises(EngineError):
            eng.break_address(-1)
        self.assertTrue(a.id < b.id < c.id < d2.id)

    def test_no_rehit_at_current_pc_and_hit_counts(self):
        d = engine_fixture('eb')
        eng, target, ev = self.at_function(d, 'leaf')
        bp = eng.breakpoints()[0]
        self.assertEqual(bp.hits, 1)
        again = eng.break_address(ev.position.address)          # at the current PC
        gtick = map_symbol(d, 'gtick')
        ev = eng.cont(timeout=10)                               # next stop: leaf called again through fp(1) in main
        self.assertEqual((ev.position.function, ev.breakpoints), ('leaf', (bp.id, again.id)))
        self.assertEqual((bp.hits, again.hits), (2, 1))
        self.assertEqual(target.read('xdata', gtick, 1)[0], 3)  # leaf once, nearleaf +2: it did not stop at once

    def test_reset_keeps_breakpoints_and_run_restarts(self):
        d = engine_fixture('eb')
        eng, target, ev = self.at_function(d, 'main')
        bp = eng.breakpoints()[0]
        ev = eng.reset()
        self.assertEqual((ev.reason, ev.position.address), ('reset', 0))
        self.assertEqual(list(target.breakpoints()), list(bp.addresses))
        ev = eng.run()
        self.assertEqual((ev.reason, ev.position.function, bp.hits), ('breakpoint', 'main', 2))


# ------------------------------------------------------------------------ execution (s51)

class ExecutionTests(S51Case):
    def test_step_instruction_and_status(self):
        d = engine_fixture('eb')
        eng, target, ev = self.at_function(d, 'leaf')
        st = eng.status()
        self.assertEqual((st.state, st.position.function, st.user_breakpoints), ('halted', 'leaf', 1))
        pc = ev.position.address
        ev = eng.step_instruction()
        self.assertEqual((ev.op, ev.reason), ('stepi', 'step'))
        self.assertGreater(ev.position.address, pc)
        self.assertEqual(eng.position().address, ev.position.address)

    def test_step_into_relay_near_function_pointer_and_over_assembly(self):
        d = engine_fixture('eb')
        eng, target = self.open(d)
        eng.break_line('main.c', 62)
        eng.run()
        ev = eng.step()                       # line 62 calls outer through its ::?relay
        self.assertEqual((ev.reason, ev.entered, self.line(ev)), ('step', 'outer', ('outer', 44)))
        ev = eng.step()                       # line 44 calls leaf through a relay
        self.assertEqual((ev.entered, self.line(ev)), ('leaf', ('leaf', 31)))
        self.assertEqual(eng.step().position.line, 32)
        ev = eng.step()                       # leaves leaf through the shared epilogue, lands on outer:45
        self.assertEqual((ev.reason, self.line(ev), ev.entered), ('step', ('outer', 45), None))
        ev = eng.step()                       # near function, plain LCALL
        self.assertEqual((ev.entered, self.line(ev)), ('nearleaf', ('nearleaf', 37)))
        eng.remove_all()
        ev = eng.finish()
        self.assertEqual((ev.reason, ev.from_function, ev.position.function, ev.mid_line), ('finish', 'nearleaf', 'outer', True))

    def test_step_over_function_without_lines_and_through_pointer(self):
        d = engine_fixture('eb')
        eng, target = self.open(d)
        eng.break_line('main.c', 65)
        eng.run()
        ev = eng.step()
        self.assertEqual((ev.reason, ev.entered, self.line(ev)), ('step', 'fact', ('fact', 13)))   # fact() has lines
        eng2, t2 = self.open(d)
        eng2.break_line('main.c', 66)                                              # gval += asmfn(2)
        ev = eng2.run()
        ev = eng2.step()                                                           # asmfn has no CDB record
        self.assertEqual((ev.reason, ev.entered, self.line(ev)), ('step', None, ('main', 67)))
        self.assertEqual(t2.read('xdata', 0x405, 1)[0] != 0, True)
        ev = eng2.step()                                                           # fp(1): ?BCALL trampoline
        self.assertEqual((ev.entered, self.line(ev)), ('leaf', ('leaf', 31)))

    def test_next_steps_over_calls_and_stops_in_callee_breakpoint(self):
        d = engine_fixture('eb')
        eng, target = self.open(d)
        eng.break_line('main.c', 62)
        eng.run()
        ev = eng.next()                                        # outer() runs at full speed
        self.assertEqual((ev.reason, ev.entered, self.line(ev)), ('step', None, ('main', 64)))
        self.assertEqual(target.read('xdata', map_symbol(d, 'gval'), 1)[0], 11)   # outer(3) = 4 + 6 + 1
        self.assertEqual(set(target.breakpoints()), {eng.breakpoints()[0].addresses[0]})
        # same call with a breakpoint inside the callee: next reports it and abandons the step
        eng.reset()
        eng.run()
        leaf = eng.break_function('leaf')
        ev = eng.next()
        self.assertEqual((ev.reason, ev.position.function, ev.breakpoints), ('breakpoint', 'leaf', (leaf.id,)))
        self.assertEqual(set(target.breakpoints()), {b.addresses[0] for b in eng.breakpoints()})

    def test_next_over_recursion_uses_frame_signature(self):
        d = engine_fixture('eb')
        eng, target, ev = self.at_function(d, 'fact')
        eng.remove_all()
        self.assertEqual(self.line(eng.next()), ('fact', 15))   # n=4: `return 1` (line 14) is skipped
        ev = eng.next()                                       # fact(3..1) all return to the same address
        gfact = map_symbol(d, 'gfact')
        self.assertEqual((ev.reason, self.line(ev)), ('step', ('main', 66)))
        self.assertEqual(int.from_bytes(target.read('xdata', gfact, 2), 'little'), 24)
        self.assertEqual(eng.xsp_address(), map_symbol(d, '?XSP'))

    def test_finish_from_every_function_banked_relay_near_and_pointer(self):
        d = engine_fixture('eb')
        cases = [('leaf', 'outer', 44), ('nearleaf', 'outer', 45), ('outer', 'main', 62), ('classify', 'main', 64),
                 ('hdr_inc', 'outer', 46)]
        for name, caller, line in cases:
            with self.subTest(function=name):
                eng, target, ev = self.at_function(d, name)
                info = eng.return_info()
                self.assertEqual(info.where, 'xstack')
                ev = eng.finish()
                self.assertEqual((ev.reason, ev.from_function, ev.method), ('finish', name, 'stack'))
                self.assertEqual((ev.position.function, ev.position.line, ev.mid_line), (caller, line, True))
                self.assertEqual(ev.position.address, info.address)
                self.assertEqual(info.call_kind, 'direct' if name == 'nearleaf' else 'relay')
                self.assertEqual(target.breakpoints().keys(), {eng.breakpoints()[0].addresses[0]})   # temporaries removed
        # called through a function pointer: ?BCALL
        eng, target = self.open(d)
        eng.break_line('main.c', 67)
        eng.run()
        eng.step()
        info = eng.return_info()
        self.assertEqual((info.call_kind, info.layout, info.caller.function), ('indirect', 'banked', 'main'))
        ev = eng.finish()
        self.assertEqual((ev.position.function, ev.position.line), ('main', 67))

    def test_finish_at_entry_uses_hardware_stack_and_from_main_leaves_to_startup(self):
        d = engine_fixture('eb')
        eng, target = self.open(d)
        eng.break_function('leaf', at='entry')
        eng.run()
        info = eng.return_info()
        self.assertEqual((info.where, info.depth, info.call_kind), ('idata', 0, 'relay'))
        ev = eng.finish()
        self.assertEqual((ev.position.function, ev.position.line), ('outer', 44))
        eng.remove_all()
        eng.break_function('main')
        eng.reset()
        eng.run()
        info = eng.return_info()                  # main is called by the startup through ?BCALL: no source there
        self.assertEqual((info.call_kind, info.layout, info.caller.function), ('bcall', 'banked', None))
        self.assertIn(NO_SOURCE, info.caller.text)
        with self.assertRaises(EngineTimeout) as cm:      # and it never returns (ends in spin())
            eng.finish(timeout=1)
        self.assertTrue(cm.exception.stopped)

    def test_finish_recursion_stops_at_the_right_frame(self):
        d = engine_fixture('eb')
        eng, target, ev = self.at_function(d, 'fact')
        xsp = eng.xsp_address()
        levels = []
        for n in range(4):
            levels.append(int.from_bytes(target.read('idata', xsp, 2), 'little'))
            if n < 3:
                ev = eng.cont(timeout=10)
                self.assertEqual(ev.position.function, 'fact')
        self.assertEqual(levels, sorted(levels, reverse=True))
        self.assertEqual(len(set(levels)), 4)
        # now in the 4th (deepest) body.  finish must return into level 3, not to main
        ev = eng.finish()
        self.assertEqual((ev.position.function, ev.position.line, ev.mid_line), ('fact', 15, True))
        self.assertEqual(int.from_bytes(target.read('idata', xsp, 2), 'little'), levels[2])
        eng.remove_all()
        ev = eng.finish()
        self.assertEqual(int.from_bytes(target.read('idata', xsp, 2), 'little'), levels[1])
        ev = eng.finish()
        self.assertEqual(int.from_bytes(target.read('idata', xsp, 2), 'little'), levels[0])
        ev = eng.finish()
        self.assertEqual((ev.position.function, ev.position.line), ('main', 65))

    def test_finish_error_cases(self):
        d = engine_fixture('eb')
        eng, target = self.open(d)
        with self.assertRaisesRegex(EngineError, NO_SOURCE):
            eng.finish()                                       # PC 0: startup
        with self.assertRaises(EngineError):
            eng.step()                                         # no source here
        with self.assertRaises(EngineError):
            eng.finish(method='sometimes')
        eng.break_function('spin')
        eng.run()
        eng.remove_all()

    def test_optimized_with_inlining_and_outlined_epilogues(self):
        d = engine_fixture('eh', opt='hz', inline=True)
        expected = {'fact': ('main', 65), 'classify': ('main', 64), 'leaf': ('outer', 44), 'outer': ('main', 62),
                    'nearleaf': ('outer', 45)}
        for name, where in expected.items():
            with self.subTest(function=name):
                eng, target, ev = self.at_function(d, name, timeout=10)
                eng.remove_all()                                # fact would stop at its own breakpoint
                ev = eng.finish(timeout=10)                     # epilogues are shared (?ICC_LEAVE, ?ICC_POPDPTR)
                self.assertEqual((ev.reason, ev.from_function, (ev.position.function, ev.position.line), ev.mid_line),
                                 ('finish', name, where, True))
        eng, target, ev = self.at_function(d, 'main', timeout=10)
        with self.assertRaises(Exception) as cm:                # fully inlined away: no entry point to break on
            eng.break_function('hdr_inc')
        self.assertEqual(type(cm.exception).__name__, 'SymbolNotFound')
        lines = []
        for _ in range(4):
            ev = eng.next(timeout=10)
            self.assertEqual((ev.reason, ev.position.function), ('step', 'main'))
            lines.append(ev.position.line)
        self.assertEqual(lines, [62, 64, 65, 66])

    def test_optimized_smoke_fixture_steps_and_finish(self):
        d = optimized_fixture()
        eng, target = self.open(d)
        eng.break_function('work')
        ev = eng.run()
        self.assertEqual((self.line(ev)), ('work', 25))
        seen = [ev.position.line]
        for _ in range(6):
            seen.append(eng.next().position.line)
        self.assertTrue(set(seen) <= {25, 26, 28, 29, 31, 32})
        ev = eng.finish()
        self.assertEqual((ev.reason, ev.position.function, ev.position.line), ('finish', 'main', 36))


# ------------------------------------------------------------------------ interrupt, timeout, threads

class InterruptTests(S51Case):
    def test_interrupt_infinite_loop_then_timeout_then_resume(self):
        d = engine_fixture('eb')
        eng, target = self.open(d)
        eng.break_function('main')
        eng.run()
        eng.remove_all()
        out = {}
        th = threading.Thread(target=lambda: out.update(ev=eng.cont(timeout=30)))
        th.start()
        end = time.monotonic() + 5
        while eng.status().state != 'running' and time.monotonic() < end:
            time.sleep(0.02)
        self.assertEqual(eng.status().state, 'running')
        time.sleep(0.3)
        with self.assertRaisesRegex(EngineError, 'running'):
            eng.cont()                                         # fail fast, no queueing
        with self.assertRaises(EngineError):
            eng.break_function('leaf')
        eng.interrupt()
        th.join(10)
        self.assertFalse(th.is_alive())
        ev = out['ev']
        self.assertEqual(ev.reason, 'interrupted')
        self.assertEqual(ev.position.function, 'spin')         # gstage==2 then the endless loop
        self.assertEqual(eng.status().state, 'halted')
        self.assertEqual(eng.last_stop.reason, 'interrupted')
        with self.assertRaisesRegex(EngineError, 'nothing is running'):
            eng.interrupt()
        # timeout: CPU verified halted, temporaries gone, the engine resumes normally
        with self.assertRaises(EngineTimeout) as cm:
            eng.cont(timeout=0.4)
        self.assertTrue(cm.exception.stopped)
        self.assertEqual(cm.exception.event.reason, 'timeout')
        self.assertEqual(cm.exception.event.position.function, 'spin')
        self.assertEqual(target.breakpoints(), {})
        before = target.read('xdata', map_symbol(d, 'gtick'), 1)
        with self.assertRaises(EngineTimeout):
            eng.cont(timeout=0.3)
        out.clear()
        th = threading.Thread(target=lambda: out.update(ev=eng.cont(timeout=30)))
        th.start()
        time.sleep(0.3)
        eng.interrupt()
        th.join(10)
        self.assertEqual(out['ev'].reason, 'interrupted')
        self.assertEqual(before is not None, True)

    def test_next_and_finish_timeouts_leave_no_temporary_breakpoints(self):
        d = engine_fixture('eb')
        # Supply ?XSP so the first _sig() does not spend the 0.6 s budget on the cold
        # prologue scan before the timed run starts.
        eng, target = self.open(d, xsp_address=map_symbol(d, '?XSP'))
        eng.break_line('main.c', 71)                           # spin();
        eng.run()
        with self.assertRaises(EngineTimeout) as cm:
            eng.next(timeout=0.6)                              # spin never returns
        self.assertTrue(cm.exception.stopped)
        self.assertEqual(set(target.breakpoints()), {eng.breakpoints()[0].addresses[0]})
        self.assertEqual(eng.position().function, 'spin')
        with self.assertRaises(EngineTimeout):
            eng.finish(timeout=0.5)
        self.assertEqual(len(target.breakpoints()), 1)

    def test_interrupt_during_line_step_of_endless_line(self):
        d = engine_fixture('eb')
        eng, target = self.open(d)
        eng.break_function('spin')
        eng.run()
        eng.remove_all()
        out = {}
        th = threading.Thread(target=lambda: out.update(ev=eng.next(timeout=30)))   # the loop line never ends
        th.start()
        time.sleep(0.5)
        eng.interrupt()
        th.join(10)
        self.assertEqual(out['ev'].reason, 'interrupted')
        self.assertEqual(out['ev'].position.function, 'spin')

    def test_unstoppable_timeout_marks_engine_lost(self):
        eng = Engine(load_cdb(engine_fixture('eb') / 'main.cdb'), FakeTarget())

        class Hung(FakeTarget):
            def run(self, timeout=None):
                from cc2530_target import TargetTimeout
                raise TargetTimeout('CPU NOT verified halted', False, None)
            def breakpoints(self):
                return {}
        eng = Engine(eng.cdb, Hung())
        with self.assertRaises(EngineTimeout) as cm:
            eng.cont(timeout=1)
        self.assertFalse(cm.exception.stopped)
        self.assertEqual(eng.status().state, 'lost')
        with self.assertRaisesRegex(EngineError, 'unknown'):
            eng.cont()


# ------------------------------------------------------------------------ several RET instructions

MULTI_CODE = {
    0x0000: bytes.fromhex('75813f 7400 120020 7405 120020 1120 80fe'),
    0x0020: bytes.fromhex('600a c0e0 04 00 d0e0 04 22 0000 7407 c0e0 d0e0 22'),
}
MULTI_CDB = '''M:multi
F:G$multi$0_0$0({2}DF,SV:S),C,0,0,0,0,0
S:G$multi$0_0$0({2}DF,SV:S),C,0,0
L:G$multi$0$0:20
L:C$multi.c$1$1_0$2:20
L:C$multi.c$2$1_0$2:22
L:C$multi.c$3$1_0$2:25
L:C$multi.c$4$1_0$2:28
L:C$multi.c$5$1_0$2:2C
L:C$multi.c$6$1_0$2:2E
L:C$multi.c$7$1_0$2:32
L:XG$multi$0$0:32
'''


class MultiExitTests(unittest.TestCase):
    """multi() returns at 0x29 or at 0x32; the CDB records only 0x32 as exit."""

    def setUp(self):
        path = SCRATCH / f'multi-{self.id().split(".")[-1]}.ihx'
        path.write_text(make_hex({a: bytes(b) for a, b in MULTI_CODE.items()}))
        if not shutil.which('s51') and not os.access('/usr/sbin/s51', os.X_OK):
            self.skipTest('s51 not found')
        self.target = S51Target(path, timeout=10).open()
        pid = self.target._proc.pid
        self.cdb = parse_cdb(MULTI_CDB)
        self.eng = Engine(self.cdb, self.target)

        def cleanup():
            self.target.close()
            self.assertTrue(wait_gone(pid), 'orphan s51')
        self.addCleanup(cleanup)

    def test_cdb_has_one_exit_but_the_code_has_two(self):
        f = self.cdb.function('multi')
        self.assertEqual(f.exits, (0x32,))
        self.assertEqual(self.target.read('code', 0x29, 1), b'\x22')   # the RET the CDB does not know

    def test_finish_from_each_path_and_depth_and_acall(self):
        eng = self.eng
        eng.break_function('multi', at='entry')
        ev = eng.run()
        self.assertEqual(ev.position.address, 0x20)
        info = eng.return_info()
        self.assertEqual((info.address, info.where, info.layout, info.depth, info.call_kind), (0x08, 'idata', 'near', 0, 'direct'))
        ev = eng.finish()                                      # A=0: second RET (0x32); caller has no source
        self.assertEqual((ev.reason, ev.position.address), ('finish', 0x08))
        self.assertIn(NO_SOURCE, ev.position.text)
        ev = eng.cont()
        self.assertEqual(ev.position.address, 0x20)           # second call, A=5: first RET (0x29)
        for _ in range(2):
            eng.step_instruction()                            # JZ, PUSH ACC
        self.assertEqual(eng.position().address, 0x24)
        info = eng.return_info()
        self.assertEqual((info.depth, info.address), (1, 0x0D))   # one byte pushed above the record
        ev = eng.finish()
        self.assertEqual(ev.position.address, 0x0D)
        ev = eng.cont()                                       # ACALL 0x0020 (page form)
        self.assertEqual(ev.position.address, 0x20)
        self.assertEqual(eng.return_info().address, 0x0F)
        ev = eng.finish()
        self.assertEqual(ev.position.address, 0x0F)

    def test_exits_method_is_only_as_complete_as_the_cdb(self):
        eng = self.eng
        eng.break_function('multi', at='entry')
        eng.run()
        ev = eng.finish(method='exits')                       # A=0 path ends at the recorded exit: works
        self.assertEqual((ev.reason, ev.method, ev.position.address), ('finish', 'exits', 0x08))
        ev = eng.cont()                                       # A=5: returns at 0x29, never reaching 0x32
        self.assertEqual(ev.position.address, 0x20)
        eng.remove_all()                                      # the third call would stop at the entry breakpoint
        with self.assertRaises(EngineTimeout):
            eng.finish(method='exits', timeout=0.5)           # runs on into the endless loop
        self.assertEqual(self.target.breakpoints(), {})
        # the stack method has no such blind spot
        eng.reset()
        eng.break_function('multi', at='entry')
        eng.run()
        eng.cont()
        eng.remove_all()
        self.assertEqual(eng.finish().position.address, 0x0D)

    def test_line_step_out_of_function_with_two_returns(self):
        eng = self.eng
        eng.break_line('multi.c', 4)                          # only the second call (A=5) executes line 4
        eng.run()
        ev = eng.next()                                       # line 4: INC A; RET -> caller without source
        self.assertEqual(ev.reason, 'no-source')
        self.assertEqual(ev.position.address, 0x0D)


# ------------------------------------------------------------------------ slots on the probe stub

class ProbeSlotTests(unittest.TestCase):
    def setUp(self):
        import test_cc2530_target as tt
        d = Path(tempfile.mkdtemp(dir=SCRATCH))
        self.stub = d / 'stub_worker.py'
        self.stub.write_text(tt.STUB % {'tools': str(HERE)})
        self.img = d / 'image.ihx'
        self.img.write_text(make_hex({0x30: bytes.fromhex('120040 00 00 00 22'), 0x40: b'\x22'}))
        self.log = d / 'log.jsonl'
        os.environ['STUB_LOG'], os.environ['STUB_IMAGE'] = str(self.log), str(self.img)
        self.cdb = parse_cdb('''M:m
F:G$f$0_0$0({2}DF,SV:S),C,0,0,0,0,0
S:G$f$0_0$0({2}DF,SV:S),C,0,0
L:G$f$0$0:30
L:C$m.c$1$1_0$2:30
L:C$m.c$2$1_0$2:33
L:C$m.c$3$1_0$2:36
L:XG$f$0$0:36
''')

    def make(self, **kw):
        t = ProbeTarget(None, self.img, worker_cmd=[sys.executable, str(self.stub), 'ok'], rpc_timeout=3, timeout=5).open()
        self.addCleanup(lambda: (t.close(), wait_gone(t._proc.pid)))
        return Engine(self.cdb, t, **kw), t

    def calls(self, name):
        import json
        if not self.log.exists():
            return []
        return [r for r in (json.loads(l) for l in self.log.read_text().splitlines()) if r[0] == name]

    def test_fifth_breakpoint_refused_without_touching_the_probe(self):
        eng, t = self.make()
        ids = [eng.break_address(a).id for a in (0x30, 0x33, 0x40, 0x2991d)]
        before = len(self.calls('breakpoint'))
        with self.assertRaisesRegex(SlotsExhausted, '4 of 4'):
            eng.break_address(0x50)
        with self.assertRaises(SlotsExhausted):
            eng.break_line('m.c', 3)
        self.assertEqual(len(self.calls('breakpoint')), before)
        self.assertEqual([b.id for b in eng.breakpoints()], ids)
        eng.break_address(0x30)                                # the same address reuses its slot
        eng.remove(ids[1])
        eng.break_address(0x50)                                # a slot was freed
        self.assertEqual(len(t.breakpoints()), 4)

    def test_temporary_breakpoint_needs_a_slot_and_reserve_keeps_one(self):
        eng, t = self.make()
        for a in (0x30, 0x34, 0x38, 0x3c):
            eng.break_address(a)
        eng.run()
        self.assertEqual(eng.position().address, 0x30)
        commands = len(self.calls('command'))
        with self.assertRaisesRegex(SlotsExhausted, 'temporary'):
            eng.next()                                         # LCALL 0x40 needs a return-address breakpoint
        self.assertEqual(len(self.calls('command')), commands)   # refused before the CPU moved
        eng2, t2 = self.make(reserve_slots=1)
        for a in (0x30, 0x34, 0x38):
            eng2.break_address(a)
        with self.assertRaisesRegex(SlotsExhausted, '1 reserved'):
            eng2.break_address(0x3c)
        eng2.run()
        eng2.next()                                            # a slot is available for the temporary
        self.assertLessEqual(len(t2.breakpoints()), 3)


# ------------------------------------------------------------------------ reference sequences

class ReferenceSequenceTests(unittest.TestCase):
    """Fixed command sequences on the engine fixture: stop positions (source lines of the fixture)."""

    def engine(self):
        directory = engine_fixture('eb')
        target = S51Target(directory / 'main.ihx', timeout=20).open()
        self.addCleanup(target.close)
        return directory, Engine(load_cdb(directory / 'main.cdb'), target)

    def test_breakpoints_run_next_and_step(self):
        directory, eng = self.engine()
        records = (directory / 'main.cdb').read_text()

        def record(file, line):       # address of the line, read from the CDB text
            found = re.findall(rf'(?m)^L:C\${re.escape(file)}\${line}\$[^:]*:([0-9A-F]+)$', records)
            self.assertEqual(len(found), 1, (file, line, found))
            return (int(found[0], 16),)
        addresses = [eng.break_function('outer').addresses, eng.break_line('main.c', 64).addresses,
                     eng.break_function('classify').addresses, eng.break_line('defs.h', 7).addresses]
        self.assertEqual(addresses, [record('main.c', 44), record('main.c', 64), record('main.c', 20),
                                     record('defs.h', 7)])
        ev = eng.run()
        stops = [(ev.position.function, ev.position.line)]
        for _ in range(4):
            ev = eng.next()
            stops.append((ev.position.function, ev.position.line))
        self.assertEqual(stops, [('outer', 44), ('outer', 45), ('outer', 46), ('hdr_inc', 7), ('hdr_inc', 8)])
        ev = eng.cont()
        self.assertEqual((ev.position.function, ev.position.line), ('main', 64))
        steps = []
        for _ in range(3):
            ev = eng.step()
            steps.append((ev.position.function, ev.position.line))
        self.assertEqual(steps, [('classify', 20), ('classify', 22), ('classify', 24)])

    def test_finish_returns_to_the_caller_and_step_enters_at_the_first_line(self):
        _, eng = self.engine()
        eng.break_function('leaf')
        eng.run()
        ev = eng.finish()
        self.assertEqual((ev.position.function, ev.position.line, ev.mid_line), ('outer', 44, True))
        ev = eng.step()
        self.assertEqual((ev.position.function, ev.position.line), ('outer', 45))
        ev = eng.step()
        self.assertEqual((ev.entered, ev.position.line), ('nearleaf', 37))


if __name__ == '__main__':
    try:
        unittest.main()
    finally:
        shutil.rmtree(SCRATCH, ignore_errors=True)
