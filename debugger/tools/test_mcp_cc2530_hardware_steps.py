#!/usr/bin/env python3
"""MCP smoke test on a CC2530 that holds the full-CDB GenericApp: breakpoints on other functions and
lines, status, registers, step/next/finish with timings and assertions.  One session, no parallel use
of the probe.  Resets the target on close."""
import argparse
import asyncio
from datetime import timedelta
import json
import sys
import time
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main(args):
    server = Path(__file__).with_name('mcp_cc2530.py')
    params = StdioServerParameters(command=sys.executable, args=[str(server), '--backend', 'hardware',
        '--library', str(args.library), '--program', str(args.program), '--startup-timeout', '600',
        '--timeout', str(args.timeout)])
    log = []

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=650)) as client:
            await client.initialize()

            async def call(name, kwargs=None):
                t = time.monotonic()
                result = await client.call_tool(name, kwargs or {})
                dt = time.monotonic() - t
                if result.isError:
                    raise RuntimeError(f'{name}: {result.content[0].text if result.content else "unknown MCP error"}')
                data = result.structuredContent or json.loads(result.content[0].text)
                short = {k: data[k] for k in ('reason', 'function', 'address', 'bank', 'source', 'mid_line', 'entered',
                                              'from_function', 'method', 'detail', 'output', 'moved',
                                              'breakpoint', 'target_reset_confirmed', 'adapter_exit', 'state',
                                              'target_state', 'slots_used', 'value', 'registers') if k in data}
                print(f'[{dt:7.2f}s] {name} {kwargs or ""} -> {short}', flush=True)
                log.append((name, kwargs, dt))
                return data

            def stopped(data, function, line=None, bank=None):
                assert data['function'] == function, data
                if line is not None:
                    assert data['source']['line'] == line, data
                if bank is not None:
                    assert data['bank'] == bank, data

            if args.scenario == 1:
                await call('open_session')
                await call('status')
                await call('set_breakpoint', {'location': 'osalInitTasks'})
                stopped(await call('run'), 'osalInitTasks', 142, 6)
                await call('status')
                await call('registers')
                await call('list_breakpoints')
                stopped(await call('step'), 'osalInitTasks', 144, 6)
                stopped(await call('step'), 'osal_mem_alloc', 323, 6)
                await call('next')
                await call('next')
                await call('set_breakpoint', {'location': 'zclGenericApp_Init'})
                stopped(await call('continue_execution'), 'zclGenericApp_Init', 244, 6)
                await call('status')
                stopped(await call('step'), 'zclGenericApp_Init', 247, 6)
                stopped(await call('step'), 'bdb_RegisterSimpleDescriptor', 300, 5)
                await call('next')
                await call('next')
                stopped(await call('finish'), 'zclGenericApp_Init', 250, 6)
                await call('status')
                await call('remove_breakpoint', {'number': 1})
                await call('remove_breakpoint', {'number': 2})
                await call('set_breakpoint', {'location': 'osal_start_system'})
                stopped(await call('continue_execution'), 'osal_start_system', 1394, 1)
                await call('status')
                moved = await call('set_breakpoint', {'location': 'OSAL.c:1395'})
                assert moved['moved'] and moved['line'] == 1555, moved
                stopped(await call('step'), 'osal_run_system', 1555, 1)
                stopped(await call('finish'), 'osal_start_system', 1394, 1)
                await call('list_breakpoints')
            else:
                await call('open_session')
                await call('set_breakpoint', {'location': 'ZDApp.c:312'})
                stopped(await call('run'), 'ZDApp_Init', 312, 4)
                await call('status')
                await call('set_breakpoint', {'location': 'afRegister'})
                stopped(await call('continue_execution'), 'afRegister', 206, 6)
                await call('next')
                stopped(await call('finish'), 'ZDApp_Init', 324, 4)
                await call('remove_breakpoint', {'number': 1})
                await call('remove_breakpoint', {'number': 2})
                await call('set_breakpoint', {'location': 'zclGenericApp_Init'})
                stopped(await call('continue_execution'), 'zclGenericApp_Init', 244, 6)
                await call('set_breakpoint', {'location': 'zcl_registerAttrList'})
                stopped(await call('continue_execution'), 'zcl_registerAttrList', bank=3)
                await call('next')
                stopped(await call('finish'), 'zclGenericApp_Init', 258, 6)
                await call('registers')
                await call('remove_breakpoint', {'number': 3})
                await call('remove_breakpoint', {'number': 4})
                await call('set_breakpoint', {'location': 'OSAL.c:1561'})
                stopped(await call('continue_execution'), 'osal_run_system', 1561, 1)
                await call('status')
                stopped(await call('continue_execution'), 'osal_run_system', 1561, 1)
                await call('next')
                await call('next')
                await call('next')
            closed = await call('close_session')
            assert closed['target_reset_confirmed'] and closed['adapter_exit'] == 0, closed
    print(f'MCP GenericApp hardware steps scenario {args.scenario}: OK ({len(log)} calls)')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--program', required=True, type=Path)
    p.add_argument('--library', type=Path, default=Path('/tmp/libcc2530_probe.so'))
    p.add_argument('--scenario', type=int, choices=(1, 2), default=1)
    p.add_argument('--timeout', type=float, default=30)
    asyncio.run(main(p.parse_args()))
