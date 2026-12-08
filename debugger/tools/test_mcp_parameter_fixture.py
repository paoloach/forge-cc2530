#!/usr/bin/env python3
"""MCP regression for unoptimized function parameters."""
import asyncio
from pathlib import Path
import sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def test(root):
    p=StdioServerParameters(command=sys.executable,args=[str(Path(__file__).with_name('mcp_cc2530.py')),
        '--program',str(root/'unit'),'--directory',str(root)])
    async with stdio_client(p) as (read,write):
        async with ClientSession(read,write) as c:
            await c.initialize()
            async def call(name,args=None,fail=False):
                result=await c.call_tool(name,args or {})
                if bool(result.isError) != fail: raise RuntimeError(str(result))
                return result.structuredContent
            await call('open_session')
            await call('read_local', {'name':'one'}, True)
            await call('set_breakpoint', {'location':'target'})
            await call('run')
            assert (await call('read_local', {'name':'one'}))['value'] == 0x2a
            assert (await call('read_local', {'name':'two'}))['value'] == 0x1234
            assert (await call('read_local', {'name':'three'}))['value'] == 0x56
            stack_param = await call('read_local', {'name':'five'})
            assert stack_param['value'] == 0x5678 and stack_param['memory']['space'] == 'xdata'
            await call('read_local', {'name':'unused'}, True)
            await call('close_session')
    print('MCP function parameters: 8/16-bit register parameters and unavailable unused parameter verified')

if __name__ == '__main__': asyncio.run(test(Path(sys.argv[1]).resolve()))
