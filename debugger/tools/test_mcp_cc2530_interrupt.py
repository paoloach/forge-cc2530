#!/usr/bin/env python3
"""Verify interrupt/timeout-interrupt of a running s51 program through the MCP server (no sdcdb).

Simulator only (free port, no probe). Fixture: any build whose main ends in an infinite loop
(for example the one produced by build_cc2530_globals_fixture.py): main sets `value` to 2 and
loops at 0x113.
"""
import argparse
import asyncio
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

sys.path.insert(0, str(Path(__file__).parent))
from mcp_cc2530 import DebugSession


def orphans(fixture):
    out = subprocess.run(['ps', '-eo', 'pid,args'], capture_output=True, text=True).stdout
    return [l for l in out.splitlines() if str(fixture / 'main') in l and 'ps -eo' not in l
            and 'test_mcp_cc2530_interrupt' not in l and 'mcp_cc2530.py' not in l]


def wait_clean(fixture):
    for _ in range(50):
        if not orphans(fixture):
            return
        time.sleep(.1)
    raise AssertionError(('orphan processes', orphans(fixture)))


async def session(fixture, extra, body):
    server = Path(__file__).with_name('mcp_cc2530.py')
    params = StdioServerParameters(command=sys.executable, args=[str(server),
        '--program', str(fixture / 'main'), *extra])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as client:
            await client.initialize()
            async def call(name, args=None, error=False):
                result = await client.call_tool(name, args or {})
                if bool(result.isError) != error:
                    raise AssertionError((name, result))
                return result.structuredContent
            await body(call, client)


async def positive_interrupt(call, client):
    names = {t.name for t in (await client.list_tools()).tools}
    assert 'interrupt' in names
    await call('interrupt', error=True)  # closed session: nothing to interrupt
    await call('open_session')
    await call('interrupt', error=True)  # open but idle
    for index, tool in enumerate(['run', 'continue_execution', 'continue_execution', 'continue_execution']):
        task = asyncio.create_task(client.call_tool(tool, {}))
        await asyncio.sleep(.5)
        assert not task.done(), ('program should still be running', index, task.result())
        assert (await call('status'))['state'] == 'running'
        await call('read_variable', {'name': 'value'}, error=True)  # fails fast, does not hang
        await call('close_session', error=True)
        await call('interrupt')
        result = await asyncio.wait_for(task, 20)
        assert not result.isError, result
        data = result.structuredContent
        assert data['interrupted'] == 'interrupt' and data['reason'] == 'interrupted', data
        assert data['address'] == 0x113, data
        assert (await call('status'))['state'] == 'ready'
        assert (await call('registers'))['registers']['ip'] == 0x113
        assert (await call('read_variable', {'name': 'value'}))['value'] == '0x02'
    await call('step_instruction')
    assert (await call('close_session'))['state'] == 'closed'


async def positive_timeout(call, client):
    await call('open_session')
    for tool in ('run', 'continue_execution', 'continue_execution'):
        data = await call(tool)
        assert data['interrupted'] == 'timeout' and data['address'] == 0x113, data
        assert (await call('status'))['state'] == 'ready'
        assert (await call('registers'))['registers']['ip'] == 0x113
    await call('close_session')


async def killed_while_running(call, client):
    await call('open_session')
    asyncio.create_task(client.call_tool('run', {}))
    await asyncio.sleep(.5)
    assert (await call('status'))['state'] == 'running'
    # leaving the context terminates the server while the program runs; orphans are checked afterwards


async def negative_timeout(call, client):
    await call('open_session')
    await call('run', error=True)  # timeout without --interrupt-on-timeout: session closed
    assert (await call('status'))['state'] == 'closed'
    await call('registers', error=True)
    await call('open_session')     # and the session can be reopened
    await call('close_session')


def offline_negative():
    """Hardware refuses interrupt without touching anything; no run means no interrupt."""
    cfg = argparse.Namespace(backend='hardware', timeout=1, startup_timeout=1)
    try:
        DebugSession(cfg).interrupt()
        raise AssertionError('hardware interrupt accepted')
    except RuntimeError as exc:
        assert 'simulator' in str(exc)
    cfg = argparse.Namespace(backend='simulator', timeout=1, startup_timeout=1)
    try:
        DebugSession(cfg).interrupt()
        raise AssertionError('interrupt without execution accepted')
    except RuntimeError as exc:
        assert 'no execution' in str(exc)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('fixture', type=Path)
    a = parser.parse_args()
    fixture = a.fixture.resolve()
    wait_clean(fixture)
    offline_negative()
    asyncio.run(session(fixture, ['--timeout', '60'], positive_interrupt))
    wait_clean(fixture)
    asyncio.run(session(fixture, ['--timeout', '3', '--interrupt-on-timeout'], positive_timeout))
    wait_clean(fixture)
    asyncio.run(session(fixture, ['--timeout', '3'], negative_timeout))
    wait_clean(fixture)
    asyncio.run(session(fixture, ['--timeout', '60'], killed_while_running))
    wait_clean(fixture)
    print('MCP interrupt: tool, timeout-interrupt, negative cases and cleanup OK (s51 only)')


if __name__ == '__main__':
    main()
