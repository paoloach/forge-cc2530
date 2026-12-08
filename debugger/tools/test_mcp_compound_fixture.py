#!/usr/bin/env python3
"""Exercise MCP array and RAM pointer reads/writes on an existing s51 fixture."""
import asyncio
from pathlib import Path
import sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def test(root):
    def pointer_address(name):
        prefix = f'L:G${name}$0_0$0:'
        records = [line for line in (root/'main.cdb').read_text().splitlines() if line.startswith(prefix)]
        assert len(records) == 1, (name, records)
        return int(records[0][len(prefix):], 16)

    server = Path(__file__).with_name('mcp_cc2530.py')
    p = StdioServerParameters(command=sys.executable,args=[str(server),'--program',str(root/'main'),'--directory',str(root)])
    async with stdio_client(p) as (read,write):
        async with ClientSession(read,write) as c:
            await c.initialize()
            async def call(name, args=None, fail=False):
                result=await c.call_tool(name,args or {})
                if bool(result.isError) != fail: raise RuntimeError(str(result))
                return result.structuredContent
            await call('open_session')
            await call('set_breakpoint', {'location':'main'})
            await call('run')
            await call('read_local', {'name':'local'}, True)
            await call('set_breakpoint', {'location':'main.c:9'})
            await call('continue_execution')
            assert (await call('read_local', {'name':'local'}))['value'] == 17
            assert (await call('read_local', {'name':'wide'}))['value'] == 0x1234
            assert (await call('read_local', {'name':'big'}))['value'] == 0x12345678
            assert (await call('read_local', {'name':'negative'}))['value'] == -3
            assert (await call('write_local', {'name':'local','value':19}))['verified']
            assert (await call('read_local', {'name':'local'}))['value'] == 19
            await call('write_local', {'name':'local','value':17})
            await call('read_local', {'name':'inner'}, True)
            await call('set_breakpoint', {'location':'main.c:10'})
            await call('continue_execution')
            await call('read_local', {'name':'local'}, True)
            assert (await call('read_array', {'name':'bytes','count':4}))['values'] == [17,34,51,68]
            assert (await call('read_pointer', {'name':'ptr','index':1,'count':2}))['values'] == [34,51]
            data_byte = (await call('read_memory', {'space':'idata','address':0x20,'length':1}))['bytes'][0]
            assert (await call('read_pointer', {'name':'dptr'}))['values'] == [data_byte]
            assert (await call('read_pointer', {'name':'iptr'}))['values'] == [data_byte]
            generic_xdata_raw = (await call('read_memory', {'space':'xdata','address':pointer_address('gptr'),'length':3}))['bytes']
            generic_xdata = await call('read_pointer', {'name':'gptr','count':2})
            assert generic_xdata_raw[2] == 0
            assert generic_xdata['values'] == [17,34] and generic_xdata['pointer_space'] == 'xdata'
            assert generic_xdata['pointer'] == int.from_bytes(bytes(generic_xdata_raw[:2]), 'little')
            generic_data_raw = (await call('read_memory', {'space':'xdata','address':pointer_address('gdata'),'length':3}))['bytes']
            generic_data = await call('read_pointer', {'name':'gdata'})
            assert generic_data_raw == [0x20,0,1]
            assert generic_data['values'] == [data_byte] and generic_data['pointer_space'] == 'idata'
            assert generic_data['memory']['space'] == 'idata' and generic_data['memory']['address'] == 0x20
            assert generic_data['memory']['bytes'] == [data_byte]
            generic_code_raw = (await call('read_memory', {'space':'xdata','address':pointer_address('gcode'),'length':3}))['bytes']
            assert generic_code_raw == [0,1,0x80], generic_code_raw
            generic_unknown_raw = (await call('read_memory', {'space':'xdata','address':pointer_address('gunknown'),'length':3}))['bytes']
            assert generic_unknown_raw == [0x20,0,0xff]
            for name in ('gcode','gunknown'):
                await call('read_pointer', {'name':name}, True)
                await call('write_pointer', {'name':name,'index':0,'value':1}, True)
                expected = generic_code_raw if name == 'gcode' else generic_unknown_raw
                assert (await call('read_memory', {'space':'xdata','address':pointer_address(name),'length':3}))['bytes'] == expected
            assert (await call('read_variable', {'name':'small'}))['value'].replace(' ', '') == '{0x55,0x66}'
            await call('write_array', {'name':'small','indices':[1],'value':0x77})
            assert (await call('read_variable', {'name':'small'}))['value'].replace(' ', '') == '{0x55,0x77}'
            await call('write_array', {'name':'small','indices':[1],'value':0x66})
            await call('read_pointer', {'name':'dptr','index':96}, True)
            await call('read_pointer', {'name':'iptr','index':224}, True)
            matrix = await call('read_array', {'name':'matrix','indices':[1,2]})
            assert matrix['dimensions'] == [2,3] and matrix['values'] == [77]
            assert (await call('write_array', {'name':'matrix','indices':[1,2],'value':88}))['verified']
            assert (await call('read_array', {'name':'matrix','indices':[1,2]}))['values'] == [88]
            await call('write_array', {'name':'matrix','indices':[1,2],'value':77})
            assert (await call('write_pointer', {'name':'ptr','index':1,'value':90}))['verified']
            assert (await call('read_array', {'name':'bytes','start':1}))['values'] == [90]
            await call('write_pointer', {'name':'ptr','index':1,'value':34})
            generic_xdata_write = await call('write_pointer', {'name':'gptr','index':2,'value':90})
            assert generic_xdata_write['verified'] and generic_xdata_write['previous_value'] == 51
            assert generic_xdata_write['memory']['space'] == 'xdata'
            assert (await call('read_array', {'name':'bytes','start':2}))['values'] == [90]
            await call('write_pointer', {'name':'gptr','index':2,'value':51})
            assert (await call('read_array', {'name':'bytes','start':2}))['values'] == [51]
            replacement = 0xa5 if data_byte != 0xa5 else 0x5a
            generic_data_write = await call('write_pointer', {'name':'gdata','index':0,'value':replacement})
            assert generic_data_write['verified'] and generic_data_write['previous_value'] == data_byte
            assert generic_data_write['memory']['space'] == 'idata'
            assert (await call('read_memory', {'space':'idata','address':0x20,'length':1}))['bytes'] == [replacement]
            assert (await call('read_pointer', {'name':'gdata'}))['values'] == [replacement]
            await call('write_pointer', {'name':'gdata','index':0,'value':data_byte})
            assert (await call('read_memory', {'space':'idata','address':0x20,'length':1}))['bytes'] == [data_byte]
            assert (await call('read_pointer', {'name':'gdata'}))['values'] == [data_byte]
            await call('write_pointer', {'name':'gptr','index':2,'value':256}, True)
            await call('read_pointer', {'name':'gptr','index':8192}, True)
            await call('read_pointer', {'name':'gdata','index':224}, True)
            assert (await call('read_array', {'name':'bytes','count':4}))['values'] == [17,34,51,68]
            await call('write_array', {'name':'matrix','indices':[1,2],'value':256}, True)
            await call('read_array', {'name':'matrix','indices':[2,0]}, True)
            await call('read_array', {'name':'bytes','start':3,'count':2}, True)
            await call('read_pointer', {'name':'ptr','index':8192}, True)
            await call('close_session')
    print('MCP array/pointer read, write, restore, generic-tag and range checks OK')

if __name__ == '__main__': asyncio.run(test(Path(sys.argv[1]).resolve()))
