#!/usr/bin/env python3
"""MCP protocol with a real client on s51 (no sdcdb): breakpoints by function and line, ambiguity choices,
step/next/finish/step_instruction, variables and writes, interrupt, timeout and process cleanup.

Fixtures are built with the project toolchain into a temporary directory (fixtures/cc2530_engine_smoke,
banked -On, and fixtures/cc2530_optimized_smoke, -Ohz).  Run: .venv-mcp/bin/python tools/test_mcp_cc2530_engine.py
"""
import asyncio
import json
import os
import select
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build_cc2530_engine_fixture as bef  # noqa: E402
import cc2530_test_env as test_env  # noqa: E402

SERVER = HERE / 'mcp_cc2530.py'
SCRATCH = Path(tempfile.mkdtemp(prefix='mcp-engine-test-'))
_built = {}


def need_toolchain():
    # Same tool variables as the fixture builders (ICC8051, ICC8051_A8051, XLINK or TOOLS_DIR).
    os.environ.update(test_env.build_env())
    if not bef.ZSTACK.is_dir():
        raise unittest.SkipTest(f'Z-Stack sources missing: {bef.ZSTACK} (set ZSTACK_ROOT)')


def engine_dir():
    if 'engine' not in _built:
        need_toolchain()
        _built['engine'] = bef.build(SCRATCH / 'engine')
    return _built['engine']


def optimized_dir():
    if 'optimized' not in _built:
        need_toolchain()
        out = SCRATCH / 'optimized'
        subprocess.run([sys.executable, str(HERE / 'build_cc2530_optimized_fixture.py'), str(out)],
                       check=True, capture_output=True, timeout=300)
        _built['optimized'] = out
    return _built['optimized']


def processes(directory):
    out = subprocess.run(['ps', '-eo', 'pid,args'], capture_output=True, text=True).stdout
    return [l for l in out.splitlines() if str(directory) in l and 'ps -eo' not in l and 'test_mcp_cc2530_engine' not in l]


def wait_clean(directory):
    for _ in range(80):
        if not processes(directory):
            return
        time.sleep(0.1)
    raise AssertionError(('orphan processes', processes(directory)))


async def with_client(directory, extra, body):
    params = StdioServerParameters(command=sys.executable,
                                   args=[str(SERVER), '--program', str(directory / 'main'), *extra])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as client:
            await client.initialize()

            async def call(name, arguments=None, error=False):
                result = await client.call_tool(name, arguments or {})
                if bool(result.isError) != error:
                    raise AssertionError((name, arguments, result))
                if error:
                    return result.content[0].text
                assert result.structuredContent is not None, name
                return result.structuredContent
            await body(call, client)


async def tour(call, client):
    names = {t.name for t in (await client.list_tools()).tools}
    assert {'open_session', 'close_session', 'status', 'set_breakpoint', 'remove_breakpoint', 'list_breakpoints',
            'run', 'continue_execution', 'step', 'next', 'finish', 'step_instruction', 'interrupt', 'registers',
            'read_variable', 'write_variable', 'read_array', 'write_array', 'read_pointer', 'write_pointer',
            'read_local', 'write_local', 'read_memory', 'read_struct', 'write_struct_field'} <= names, names
    assert (await call('status'))['state'] == 'closed'
    await call('run', error=True)                            # nothing open
    opened = await call('open_session')
    assert opened['state'] == 'ready' and opened['cdb']['functions'] > 5 and opened['verification'] == 'simulator'
    await call('step', error=True)                           # before run
    # function breakpoint (after the prologue), then by line, then removal and listing
    outer = await call('set_breakpoint', {'location': 'outer'})
    assert outer['kind'] == 'function' and outer['breakpoint'] == 1 and outer['positions'][0]['function'] == 'outer'
    line = await call('set_breakpoint', {'location': 'main.c:71'})
    assert line['kind'] == 'line' and line['line'] == 71 and line['breakpoint'] == 2, line
    entry = await call('set_breakpoint', {'location': 'leaf', 'at': 'entry'})
    assert entry['addresses'][0] < (await call('set_breakpoint', {'location': 'leaf'}))['addresses'][0]
    listed = await call('list_breakpoints')
    assert [b['breakpoint'] for b in listed['breakpoints']] == [1, 2, 3, 4] and listed['slots_capacity'] is None
    await call('remove_breakpoint', {'number': 3})
    await call('remove_breakpoint', {'number': 4})
    await call('remove_breakpoint', {'number': 4}, error=True)
    await call('set_breakpoint', {'location': 'nosuchfunction'}, error=True)
    await call('set_breakpoint', {'location': 'main.c:abc'}, error=True)
    # run to outer: status carries function, file:line, pc and bank
    stop = await call('run')
    assert (stop['reason'], stop['function'], stop['breakpoints']) == ('breakpoint', 'outer', [1]), stop
    assert stop['source'] == {'file': 'main.c', 'line': 44} and stop['bank'] is None or stop['bank'] is not None
    st = await call('status')
    assert (st['state'], st['function'], st['source']['line'], st['breakpoints']) == ('ready', 'outer', 44, 2), st
    assert st['pc'] == st['position']['pc'] and st['started'] is True
    # step enters leaf, finish returns mid-line (no value), next steps over the rest of the line
    step = await call('step')
    assert (step['reason'], step.get('entered'), step['function'], step['source']['line']) == ('step', 'leaf', 'leaf', 31), step
    fin = await call('finish')
    assert (fin['reason'], fin['from_function'], fin['function'], fin['mid_line']) == ('finish', 'leaf', 'outer', True), fin
    assert fin['return_value'] is None and 'return' in fin['return_value_note']
    nxt = await call('next')
    assert (nxt['function'], nxt['source']['line']) == ('outer', 45), nxt
    ins = await call('step_instruction')
    assert ins['reason'] == 'step' and ins['address'] > 0
    regs = await call('registers')
    assert {'ip', 'acc', 'b', 'dptr', 'sp', 'psw', 'r0', 'r7', 'register_bank'} <= regs['registers'].keys()
    assert 'RegisterBank' in regs['output'] and regs['registers']['sp'] > 0
    # up to the line breakpoint, then variables and writes
    stop = await call('continue_execution')
    assert (stop['reason'], stop['breakpoints'], stop['source']['line']) == ('breakpoint', [2], 71), stop
    gfact = await call('read_variable', {'name': 'gfact'})
    assert gfact['value'] == '24' and gfact['typed_value'] == 24 and gfact['type'] == 'unsigned int', gfact
    raw = await call('read_memory', {'space': 'xdata', 'address': gfact['address'], 'length': 2})
    assert raw['bytes'] == [24, 0]
    gval = await call('read_variable', {'name': 'gval'})
    assert gval['value'] == f"0x{gval['typed_value']:02x}", gval
    w = await call('write_variable', {'name': 'gval', 'value': 0x5a})
    assert w['verified'] and w['changed'] and w['previous_value'] == gval['typed_value'] and w['value'] == 0x5a, w
    assert (await call('read_memory', {'space': 'xdata', 'address': gval['address'], 'length': 1}))['bytes'] == [0x5a]
    assert not (await call('write_variable', {'name': 'gval', 'value': 0x5a}))['changed']
    await call('write_variable', {'name': 'gval', 'value': gval['typed_value']})
    await call('write_variable', {'name': 'gval', 'value': 256}, error=True)
    await call('write_variable', {'name': 'nosuch', 'value': 1}, error=True)
    fp = await call('read_variable', {'name': 'fp'})                  # pointer to code: raw bytes, not a pointer
    assert fp['type'] == 'unsigned char[2]' and fp['kind'] == 'array', fp
    await call('write_variable', {'name': 'fp', 'value': 1}, error=True)
    await call('read_variable', {'name': 'gval\nquit'}, error=True)
    await call('read_local', {'name': 'r'}, error=True)               # not in scope in main
    assert (await call('status'))['state'] == 'ready'
    # a loop that never ends: run-state tools fail fast, status says running, interrupt stops it
    await call('remove_breakpoint', {'number': 2})
    task = asyncio.create_task(client.call_tool('continue_execution', {}))
    await asyncio.sleep(0.6)
    assert not task.done()
    assert (await call('status'))['state'] == 'running'
    for tool, args in (('read_variable', {'name': 'gval'}), ('registers', {}), ('close_session', {}),
                       ('set_breakpoint', {'location': 'main'}), ('step', {}), ('open_session', {})):
        assert 'execution in progress' in await call(tool, args, error=True), tool
    await call('interrupt')
    done = await asyncio.wait_for(task, 20)
    assert not done.isError and done.structuredContent['interrupted'] == 'interrupt'
    assert done.structuredContent['function'] == 'spin', done.structuredContent
    assert (await call('status'))['state'] == 'ready'
    assert (await call('step_instruction'))['reason'] == 'step'      # the session is still usable after the stop
    closed = await call('close_session')
    assert closed['state'] == 'closed' and closed['target_exit'] == 0 and closed['close_ok'], closed
    assert (await call('status'))['state'] == 'closed'
    await call('registers', error=True)


async def timeouts(call, client):
    await call('open_session')
    for tool in ('run', 'continue_execution', 'continue_execution'):
        data = await call(tool)
        assert data['interrupted'] == 'timeout' and data['reason'] == 'timeout', data
        assert data['function'] == 'spin', data
        assert (await call('status'))['state'] == 'ready'
        assert (await call('registers'))['registers']['ip'] == data['address']
    await call('close_session')


async def timeout_closes(call, client):
    await call('open_session')
    await call('run', error=True)                                     # spin never stops: default timeout closes
    assert (await call('status'))['state'] == 'closed'
    await call('open_session')                                        # and a new session can be opened at once
    await call('close_session')


async def ambiguity(call, client):
    await call('open_session')
    text = await call('set_breakpoint', {'location': 'main.c:28'}, error=True)
    assert '2 addresses' in text and 'choose' in text, text
    assert (await call('list_breakpoints'))['breakpoints'] == []     # the refusal left nothing behind
    lo = await call('set_breakpoint', {'location': 'main.c:28', 'choose': 'lowest'})
    hi = await call('set_breakpoint', {'location': 'main.c:28', 'choose': 'highest'})
    assert lo['addresses'][0] < hi['addresses'][0]
    both = await call('set_breakpoint', {'location': 'main.c:28', 'choose': 'all'})
    assert len(both['addresses']) == 2
    explicit = await call('set_breakpoint', {'location': 'main.c:28', 'choose': hi['addresses'][0]})
    assert explicit['addresses'] == hi['addresses']
    await call('set_breakpoint', {'location': 'main.c:28', 'choose': 'bogus'}, error=True)
    moved = await call('set_breakpoint', {'location': 'main.c:24'})
    assert moved['moved'] and (moved['requested_line'], moved['line']) == (24, 25), moved
    await call('set_breakpoint', {'location': 'main.c:24', 'on_missing': 'error'}, error=True)
    header = await call('set_breakpoint', {'location': 'defs.h:7'})
    assert header['positions'][0]['file'] == 'defs.h'
    await call('remove_breakpoint', {'number': 1})
    await call('close_session')


def raw_server(directory, *extra):
    return subprocess.Popen([sys.executable, str(SERVER), '--program', str(directory / 'main'), *extra],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def rpc_send(proc, message):
    proc.stdin.write((json.dumps(message) + '\n').encode())
    proc.stdin.flush()


def rpc_wait(proc, rid, timeout=30):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        ready, _, _ = select.select([proc.stdout], [], [], 0.2)
        if ready:
            message = json.loads(proc.stdout.readline())
            if message.get('id') == rid:
                return message
    raise AssertionError('no reply')


class McpEngineTests(unittest.TestCase):
    def test_tour_breakpoints_stepping_variables_interrupt_cleanup(self):
        d = engine_dir()
        asyncio.run(with_client(d, ['--timeout', '60'], tour))
        wait_clean(d)

    def test_timeout_with_interrupt_keeps_session(self):
        d = engine_dir()
        asyncio.run(with_client(d, ['--timeout', '2', '--interrupt-on-timeout'], timeouts))
        wait_clean(d)

    def test_timeout_without_option_closes_and_leaves_no_process(self):
        d = engine_dir()
        asyncio.run(with_client(d, ['--timeout', '2'], timeout_closes))
        wait_clean(d)

    def test_ambiguous_lines_and_missing_code_choices(self):
        d = optimized_dir()
        asyncio.run(with_client(d, [], ambiguity))
        wait_clean(d)

    def test_sigterm_during_a_run_kills_the_process_groups(self):
        d = engine_dir()
        proc = raw_server(d, '--timeout', '60')
        try:
            rpc_send(proc, {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
                'protocolVersion': '2024-11-05', 'capabilities': {}, 'clientInfo': {'name': 't', 'version': '1'}}})
            rpc_wait(proc, 1)
            rpc_send(proc, {'jsonrpc': '2.0', 'method': 'notifications/initialized'})
            rpc_send(proc, {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'open_session', 'arguments': {}}})
            self.assertFalse(rpc_wait(proc, 2)['result']['isError'])
            rpc_send(proc, {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'run', 'arguments': {}}})
            time.sleep(0.8)
            self.assertTrue(processes(d), 's51 should be running')
            proc.send_signal(signal.SIGTERM)
            self.assertEqual(proc.wait(timeout=10), 143)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdout.close()
            proc.stdin.close()
        wait_clean(d)

    def test_stdin_eof_closes_the_session(self):
        d = engine_dir()
        proc = raw_server(d)
        rpc_send(proc, {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
            'protocolVersion': '2024-11-05', 'capabilities': {}, 'clientInfo': {'name': 't', 'version': '1'}}})
        rpc_wait(proc, 1)
        rpc_send(proc, {'jsonrpc': '2.0', 'method': 'notifications/initialized'})
        rpc_send(proc, {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'open_session', 'arguments': {}}})
        rpc_wait(proc, 2)
        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=15), 0)
        proc.stdout.close()
        wait_clean(d)


if __name__ == '__main__':
    unittest.main(verbosity=2)
