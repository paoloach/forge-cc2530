#!/usr/bin/env python3
"""Exercise the MCP stdio server with a real client and s51."""
import argparse
import asyncio
import json
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def test(fixture):
    server = Path(__file__).with_name('mcp_cc2530.py')
    params = StdioServerParameters(command=sys.executable, args=[str(server), '--backend', 'simulator',
        '--program', str(fixture / 'main'), '--directory', str(fixture)])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as client:
            await client.initialize()
            names = {tool.name for tool in (await client.list_tools()).tools}
            assert {'open_session', 'close_session', 'status', 'set_breakpoint', 'run',
                    'step', 'registers', 'read_variable', 'read_memory'} <= names
            async def call(name, arguments=None, error=False):
                result = await client.call_tool(name, arguments or {})
                if bool(result.isError) != error:
                    raise AssertionError((name, result))
                assert result.structuredContent is not None, f'{name} has no structured MCP result'
                return result.structuredContent or json.loads(result.content[0].text)
            assert (await call('open_session'))['state'] == 'ready'
            bp = await call('set_breakpoint', {'location': 'main'})
            await call('remove_breakpoint', {'number': bp['breakpoint']})
            await call('set_breakpoint', {'location': 'main'})
            assert (await call('run'))['source']['line'] == 3
            assert (await call('step'))['source']['line'] == 4
            assert (await call('read_variable', {'name': 'value'}))['value'] == '0x01'
            assert (await call('read_memory', {'space': 'xdata', 'address': 256, 'length': 1}))['bytes'] == [1]
            assert (await call('write_variable', {'name': 'value', 'value': 7}))['verified']
            assert (await call('read_memory', {'space': 'xdata', 'address': 256, 'length': 1}))['bytes'] == [7]
            assert (await call('write_variable', {'name': 'value', 'value': 1}))['verified']
            for arguments in ({'name': 'value', 'value': 256}, {'name': 'unknown', 'value': 1}):
                result = await client.call_tool('write_variable', arguments)
                assert result.isError
            assert (await call('read_variable', {'name': 'value'}))['value'] == '0x01'
            assert (await call('registers'))['registers']['ip'] == 0x10c
            # Errors returned as MCP tool errors, without executing injected commands.
            result = await client.call_tool('read_variable', {'name': 'value\nquit'})
            assert result.isError
            assert (await call('status'))['state'] == 'ready'
            assert (await call('close_session'))['state'] == 'closed'
    print('MCP stdio + s51: breakpoint, step, variable, memory, registers, validation and cleanup OK')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('fixture', type=Path)
    a = parser.parse_args()
    asyncio.run(test(a.fixture.resolve()))
