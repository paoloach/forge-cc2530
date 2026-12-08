#!/usr/bin/env python3
"""MCP server without sdcdb: option rejection, lock/exclusivity, errors, cleanup, ProbeTarget through MCP.

No hardware: the probe is the stub worker of test_cc2530_target.py (a fake `Probe` behind the real
`ProbeTarget`).  The simulator parts use s51 on free ports.  Run:  python3 tools/test_mcp_cc2530_failures.py
(the MCP-client part needs the venv with the `mcp` package, e.g. .venv-mcp/bin/python).
"""
import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cc2530_target as ct  # noqa: E402
import mcp_cc2530  # noqa: E402
from mcp_cc2530 import DebugSession  # noqa: E402
from test_cc2530_target import HEX, STUB  # noqa: E402

CDB = '''M:main
F:G$main$0_0$0({2}DF,SV:S),C,0,0,0,0,0
S:G$main$0_0$0({2}DF,SV:S),C,0,0
S:G$value$0_0$0({1}SC:U),F,0,0
L:G$value$0_0$0:100
L:G$main$0$0:100
L:C$main.c$3$1_0$2:105
L:C$main.c$4$1_0$2:10C
L:C$main.c$5$1_0$2:113
L:XG$main$0$0:115
'''
TMP = tempfile.TemporaryDirectory(prefix='mcp-failures-')
ROOT = Path(TMP.name)


STUB_PATH = ROOT / 'stub_worker.py'
STUB_PATH.write_text(STUB % {'tools': str(HERE)})


def make_program(name, cdb=CDB):
    d = ROOT / name
    d.mkdir()
    (d / 'main.ihx').write_text(HEX)
    (d / 'main.cdb').write_text(cdb)
    return d


def alive(pattern):
    out = subprocess.run(['ps', '-eo', 'pid,args'], capture_output=True, text=True).stdout
    return [l for l in out.splitlines() if pattern in l and 'ps -eo' not in l]


def wait_none(pattern, seconds=8):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not alive(pattern):
            return True
        time.sleep(0.1)
    return False


def config(program, backend='simulator', **kw):
    values = dict(program=program / 'main', directory=None, backend=backend, library=ROOT / 'nolib.so',
                  timeout=5, startup_timeout=20, interrupt_on_timeout=False, reserve_slots=None,
                  probe_worker_cmd=None, probe_lock=str(ROOT / 'probe.lock'))
    values.update(kw)
    return argparse.Namespace(**values)


class StubCase(unittest.TestCase):
    """Probe stub plumbing."""

    stub = STUB_PATH

    def setUp(self):
        self.program = make_program(self.id().split('.')[-1])
        self.log = ROOT / (self.id() + '.jsonl')
        os.environ['STUB_LOG'], os.environ['STUB_IMAGE'] = str(self.log), str(self.program / 'main.ihx')
        self.sessions = []

    def tearDown(self):
        for s in self.sessions:
            s.close()

    def hw(self, mode='ok', **kw):
        cmd = [sys.executable, str(self.stub), mode]
        s = DebugSession(config(self.program, 'hardware', probe_worker_cmd=cmd, **kw))
        self.sessions.append(s)
        return s

    def calls(self, name=None):
        if not self.log.exists():
            return []
        rows = [json.loads(l) for l in self.log.read_text().splitlines()]
        return [r for r in rows if name is None or r[0] == name]


class ProbeStubTests(StubCase):
    def test_probe_session_open_run_close_with_reset_confirmed(self):
        s = self.hw()
        opened = s.open()
        self.assertEqual((opened['state'], opened['backend']), ('ready', 'hardware'))
        self.assertGreater(opened['verified_bytes'], 0)
        self.assertEqual(self.calls('command'), [])           # opening never starts or steps the CPU
        self.assertFalse([c for c in self.calls() if c[0] in ('write', 'erase')])
        bp = s.set_breakpoint('main', 'unique', 'next', None, 'body')
        self.assertEqual((bp['kind'], bp['addresses']), ('function', [0x105]))
        stop = s.execute('run')
        self.assertEqual((stop['reason'], stop['address'], stop['function']), ('breakpoint', 0x105, 'main'))
        self.assertEqual(stop['address_kind'], 'linear_flash')
        self.assertEqual(stop['source'], {'file': 'main.c', 'line': 3})
        st = s.status()
        self.assertEqual((st['state'], st['function'], st['slots_capacity']), ('ready', 'main', 4))
        with self.assertRaisesRegex(RuntimeError, 'simulator'):
            s.interrupt()
        closed = s.close()
        self.assertEqual((closed['state'], closed['adapter_exit'], closed['target_reset_confirmed']), ('closed', 0, True))
        self.assertTrue(closed['close_ok'])
        self.assertEqual(len(self.calls('close')), 1)

    def test_probe_lock_is_exclusive_and_released(self):
        first, second = self.hw(), self.hw()
        first.open()
        pid = first.target._proc.pid
        with self.assertRaisesRegex(RuntimeError, 'already owned'):
            second.open()
        self.assertEqual(second.state, 'closed')
        self.assertEqual(len(self.calls('open')), 1)           # the refused session never touched the probe
        first.close()
        self.assertTrue(wait_none(f' {pid} '))
        second.open()
        self.assertEqual(second.state, 'ready')
        second.close()

    def test_second_session_after_failed_open_is_possible(self):
        bad = self.hw('open_fail')
        with self.assertRaises(Exception):
            bad.open()
        self.assertEqual(bad.state, 'closed')
        good = self.hw()
        good.open()
        good.close()

    def test_hardware_timeout_closes_session_and_worker(self):
        s = self.hw(timeout=0.6)
        s.open()
        pid = s.target._proc.pid
        s.initialized = False
        with self.assertRaisesRegex(RuntimeError, 'timeout'):
            s.execute('run')                                    # no breakpoint: the stub never halts by itself
        self.assertEqual(s.state, 'closed')
        self.assertTrue(wait_none(f' {pid} '))
        self.assertIsNone(s.lockfile)
        again = self.hw()
        again.open()                                            # lock was released
        again.close()

    def test_hardware_ignores_interrupt_on_timeout(self):
        s = self.hw(timeout=0.6, interrupt_on_timeout=True)
        s.open()
        with self.assertRaisesRegex(RuntimeError, 'session closed'):
            s.execute('run')
        self.assertEqual(s.state, 'closed')

    def test_fifth_breakpoint_and_reserved_slot(self):
        s = self.hw()
        s.open()
        for line in (3, 4, 5):
            s.set_breakpoint(f'main.c:{line}', 'unique', 'next', None, 'body')   # 1 slot reserved for next/step/finish
        with self.assertRaisesRegex(Exception, 'slot'):
            s.set_breakpoint('main', 'unique', 'next', None, 'entry')
        self.assertEqual(len(s.list_breakpoints()['breakpoints']), 3)
        self.assertEqual(s.state, 'ready')
        s.close()

    def test_file_changed_during_startup_is_refused_and_cleaned(self):
        s = self.hw()
        real = mcp_cc2530.ProbeTarget

        class Racy(real):
            def open(inner):
                super().open()
                (self.program / 'main.cdb').write_text(CDB + '\n')
                return inner
        mcp_cc2530.ProbeTarget = Racy
        try:
            with self.assertRaisesRegex(RuntimeError, 'CDB changed'):
                s.open()
        finally:
            mcp_cc2530.ProbeTarget = real
        self.assertEqual(s.state, 'closed')
        self.assertIsNone(s.lockfile)
        self.assertEqual(len(self.calls('close')), 1)           # the worker closed the probe normally


class SimulatorTests(unittest.TestCase):
    def setUp(self):
        self.program = make_program(self.id().split('.')[-1])
        self.sessions = []

    def tearDown(self):
        for s in self.sessions:
            s.close()
        self.assertTrue(wait_none(str(self.program)), 'orphan s51')

    def sim(self, **kw):
        s = DebugSession(config(self.program, **kw))
        self.sessions.append(s)
        return s

    def test_no_port_9756_and_no_lock_needed_for_s51(self):
        a, b = self.sim(), self.sim()
        a.open()
        b.open()                                                # two simulators side by side on free ports
        ports = {a.target.port, b.target.port}
        self.assertEqual(len(ports), 2)
        self.assertNotIn(9756, ports)
        self.assertIsNone(a.lockfile)
        for session in (a, b):
            session.set_breakpoint('main', 'unique', 'next', None, 'body')
            self.assertEqual(session.execute('run')['reason'], 'breakpoint')
        a.close()
        b.close()

    def test_missing_and_corrupt_inputs_start_nothing(self):
        s = DebugSession(config(self.program / 'nothere'))
        with self.assertRaisesRegex(ValueError, 'missing file'):
            s.open()
        (self.program / 'main.cdb').write_text(CDB.replace('L:XG$main$0$0:115', 'L:XG$main$0$0:ZZ'))
        s = self.sim()
        with self.assertRaises(Exception):
            s.open()
        self.assertEqual(s.state, 'closed')
        self.assertIsNone(s.target)
        self.assertEqual(alive(str(self.program)), [])
        (self.program / 'main.cdb').write_bytes('M:main\xe8\n'.encode('latin-1'))
        with self.assertRaisesRegex(ValueError, 'ASCII'):
            self.sim().open()
        hw = self.sim(backend='hardware')
        with self.assertRaisesRegex(ValueError, 'probe shared library'):
            hw.open()

    def test_changed_files_during_startup_refused(self):
        real = mcp_cc2530.S51Target

        class Racy(real):
            def open(inner):
                super().open()
                (self.program / 'main.ihx').write_text(HEX + '\n')
                return inner
        mcp_cc2530.S51Target = Racy
        try:
            s = self.sim()
            with self.assertRaisesRegex(RuntimeError, 'HEX image changed'):
                s.open()
        finally:
            mcp_cc2530.S51Target = real
        self.assertEqual(s.state, 'closed')

    def test_errors_do_not_kill_session_but_double_open_and_closed_use_fail(self):
        s = self.sim()
        with self.assertRaisesRegex(RuntimeError, 'open a session'):
            s.registers()
        s.open()
        with self.assertRaisesRegex(RuntimeError, 'already open'):
            s.open()
        with self.assertRaisesRegex(RuntimeError, 'run the program'):
            s.execute('step')
        with self.assertRaisesRegex(ValueError, 'function name or file.c:line'):
            s.set_breakpoint('main; quit', 'unique', 'next', None, 'body')
        with self.assertRaisesRegex(Exception, 'no function'):
            s.set_breakpoint('nosuch', 'unique', 'next', None, 'body')
        with self.assertRaises(ValueError):
            s.read_variable('value\nquit', None)
        self.assertEqual(s.status()['state'], 'ready')
        pid = s.target._proc.pid
        s.close()
        self.assertTrue(wait_none(f' {pid} '))
        self.assertEqual(s.close()['state'], 'closed')          # idempotent


class RemovedOptionTests(unittest.TestCase):
    def run_server(self, *args):
        return subprocess.run([sys.executable, str(HERE / 'mcp_cc2530.py'), *args], capture_output=True, text=True,
                              timeout=30, stdin=subprocess.DEVNULL)

    def test_sdcdb_option_is_rejected_with_a_clear_error(self):
        for form in (['--sdcdb', '/usr/bin/sdcdb'], ['--sdcdb=/usr/bin/sdcdb'], ['--sdcdb']):
            r = self.run_server(*form, '--program', '/nonexistent/main')
            self.assertEqual(r.returncode, 2, form)
            self.assertIn('--sdcdb was removed', r.stderr)
            self.assertEqual(r.stdout, '')
        r = self.run_server('--program', '/x', '--sdc', 'y')      # no abbreviations either
        self.assertEqual(r.returncode, 2)
        self.assertIn('unrecognized', r.stderr)

    def test_bad_arguments_are_refused_before_anything_starts(self):
        for bad in (['--timeout', '0'], ['--startup-timeout', '5000'], ['--reserve-slots', '9'],
                    ['--probe-worker-cmd', 'notjson']):
            r = self.run_server('--program', '/x', *bad)
            self.assertEqual(r.returncode, 2, bad)


# ------------------------------------------------------------ ProbeTarget behind a real MCP client

async def mcp_probe_stub():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    program = make_program('mcp_stub')
    stub = ROOT / 'stub_worker.py'
    log = ROOT / 'mcp_stub.jsonl'
    env = dict(os.environ, STUB_LOG=str(log), STUB_IMAGE=str(program / 'main.ihx'))
    args = [str(HERE / 'mcp_cc2530.py'), '--backend', 'hardware', '--program', str(program / 'main'),
            '--probe-worker-cmd', json.dumps([sys.executable, str(stub), 'ok']),
            '--probe-lock', str(ROOT / 'mcp-probe.lock'), '--timeout', '5']
    params = StdioServerParameters(command=sys.executable, args=args, env=env)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as client:
            await client.initialize()

            async def call(name, arguments=None, error=False):
                result = await client.call_tool(name, arguments or {})
                assert bool(result.isError) == error, (name, result)
                return result.structuredContent

            opened = await call('open_session')
            assert opened['state'] == 'ready' and opened['backend'] == 'hardware' and opened['verified_bytes'] > 0, opened
            await call('open_session', error=True)
            bp = await call('set_breakpoint', {'location': 'main.c:4'})
            assert bp['addresses'] == [0x10c] and bp['breakpoint'] == 1, bp
            listed = await call('list_breakpoints')
            assert [b['breakpoint'] for b in listed['breakpoints']] == [1] and listed['slots_capacity'] == 4
            stop = await call('run')
            assert stop['reason'] == 'breakpoint' and stop['source']['line'] == 4 and stop['address'] == 0x10c, stop
            assert (await call('status'))['function'] == 'main'
            regs = await call('registers')
            assert regs['registers']['ip'] == 0x10c, regs
            mem = await call('read_memory', {'space': 'xdata', 'address': 0x100, 'length': 2})
            assert mem['bytes'] == [0, 0], mem
            written = await call('write_variable', {'name': 'value', 'value': 5})
            assert written['verified'] and written['previous_value'] == 0, written
            assert (await call('read_variable', {'name': 'value'}))['value'] == '0x05'
            await call('interrupt', error=True)                  # not provable on hardware yet: refused
            assert (await call('step_instruction'))['reason'] == 'step'
            await call('remove_breakpoint', {'number': 1})
            closed = await call('close_session')
            assert closed['adapter_exit'] == 0 and closed['target_reset_confirmed'] and closed['close_ok'], closed
            assert (await call('status'))['state'] == 'closed'
    rows = [json.loads(l) for l in log.read_text().splitlines()]
    assert not [r for r in rows if r[0] in ('write', 'flash') and r[1] not in ('iram', 'xram') and r[0] == 'write'], rows
    assert [r for r in rows if r[0] == 'close'], rows


class McpProbeStubTest(unittest.TestCase):
    def test_probetarget_opens_through_mcp_with_a_stub_probe(self):
        pid_pattern = str(ROOT / 'stub_worker.py')
        asyncio.run(mcp_probe_stub())
        self.assertTrue(wait_none(pid_pattern), 'stub worker survived the server')


if __name__ == '__main__':
    unittest.main(verbosity=2)
