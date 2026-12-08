#!/usr/bin/env python3
"""MCP regression for a local stored in an XDATA frame."""
import asyncio
from pathlib import Path
import sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def test(root):
    p = StdioServerParameters(command=sys.executable,args=[str(Path(__file__).with_name('mcp_cc2530.py')),
        '--program',str(root/'main'),'--directory',str(root)])
    async with stdio_client(p) as (read,write):
        async with ClientSession(read,write) as c:
            await c.initialize()
            async def call(name,args=None,fail=False):
                result=await c.call_tool(name,args or {})
                if bool(result.isError) != fail: raise RuntimeError(str(result))
                return result.structuredContent
            await call('open_session')
            await call('set_breakpoint', {'location':'main'})
            await call('run')
            await call('read_local', {'name':'local'}, True)
            await call('step')
            local = await call('read_local', {'name':'local'})
            assert local['value'] == 0x4567 and local['memory']['space'] == 'xdata'
            assert local['memory']['bytes'] == [0x67,0x45]
            assert (await call('write_local', {'name':'local','value':0x5678}))['verified']
            assert (await call('read_local', {'name':'local'}))['value'] == 0x5678
            await call('write_local', {'name':'local','value':0x4567})
            await call('step')
            pointer = await call('read_pointer', {'name':'ptr'})
            assert pointer['pointer'] == local['memory']['address']
            assert pointer['values'] == [0x4567]
            await call('close_session')
    print('MCP XDATA frame local: scope, value, address and pointer verified')

if __name__ == '__main__': asyncio.run(test(Path(sys.argv[1]).resolve()))
