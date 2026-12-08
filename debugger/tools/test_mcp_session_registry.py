#!/usr/bin/env python3
"""Real MCP client: persistent UUID firmware sessions, CRUD and simulator debugging."""
import argparse
import asyncio
from datetime import timedelta
import json
from pathlib import Path
import sys
import tempfile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent


async def call(client, name, arguments=None, error=False):
    result = await client.call_tool(name, arguments or {})
    assert bool(result.isError) == error, (name, arguments, result)
    if error:
        assert result.content, name
        return None
    assert result.structuredContent is not None, name
    return result.structuredContent


def server(fixture, store):
    params = StdioServerParameters(command=sys.executable, args=[
        str(HERE / 'mcp_cc2530.py'), '--backend', 'simulator',
        '--session-store', str(store), '--timeout', '10'])
    return stdio_client(params)


async def test(fixture):
    ihx = (fixture / 'main.ihx').read_bytes().decode('ascii')
    cdb = (fixture / 'main.cdb').read_bytes().decode('ascii')
    with tempfile.TemporaryDirectory(prefix='mcp-uuid-e2e-') as tmp:
        store = Path(tmp) / 'sessions'
        async with server(fixture, store) as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=30)) as client:
                await client.initialize()
                tools = (await client.list_tools()).tools
                names = {tool.name for tool in tools}
                debug_tools = {
                    'open_session', 'close_session', 'interrupt', 'status',
                    'set_breakpoint', 'list_breakpoints', 'remove_breakpoint',
                    'run', 'continue_execution', 'step', 'next', 'finish', 'step_instruction',
                    'registers', 'read_variable', 'write_variable', 'read_memory',
                    'read_array', 'read_struct', 'write_struct_field',
                    'read_pointer', 'write_array', 'write_pointer', 'read_local', 'write_local',
                }
                assert debug_tools <= names
                for tool in tools:
                    if tool.name in debug_tools:
                        assert 'session_id' in tool.inputSchema['properties'], tool.name
                assert {'create_session', 'get_session', 'list_sessions', 'update_session_files',
                        'delete_session'} <= names
                await call(client, 'open_session', error=True)
                await call(client, 'create_session', {'ihx_path': str(fixture / 'main.ihx')}, error=True)
                await call(client, 'create_session', {
                    'ihx_path': str(fixture / 'main.ihx'), 'cdb_path': str(fixture / 'main.cdb'),
                    'ihx_content': ihx, 'cdb_content': cdb}, error=True)

                by_path = await call(client, 'create_session', {
                    'backend': 'simulator', 'ihx_path': str(fixture / 'main.ihx'),
                    'cdb_path': str(fixture / 'main.cdb')})
                by_content = await call(client, 'create_session', {
                    'backend': 'simulator', 'ihx_content': ihx, 'cdb_content': cdb})
                first, second = by_path['session_id'], by_content['session_id']
                assert first != second
                assert by_path['ihx']['sha256'] == by_content['ihx']['sha256']
                assert by_path['cdb']['sha256'] == by_content['cdb']['sha256']
                listed = await call(client, 'list_sessions')
                assert {item['session_id'] for item in listed['sessions']} == {first, second}
                assert (await call(client, 'get_session', {'session_id': first}))['session_id'] == first

                opened = await call(client, 'open_session', {'session_id': first})
                assert opened['session_id'] == first and opened['state'] == 'ready'
                await call(client, 'update_session_files', {'session_id': second, 'cdb_content': cdb}, error=True)
                await call(client, 'update_session_files', {'session_id': first, 'cdb_content': cdb}, error=True)
                await call(client, 'delete_session', {'session_id': first}, error=True)
                await call(client, 'open_session', {'session_id': second}, error=True)
                bp = await call(client, 'set_breakpoint', {'session_id': first, 'location': 'main'})
                assert bp['breakpoint'] == 1
                assert (await call(client, 'run', {'session_id': first}))['source']['line'] == 3
                assert (await call(client, 'step', {'session_id': first}))['source']['line'] == 4
                assert (await call(client, 'read_variable', {
                    'session_id': first, 'name': 'value'}))['value'] == '0x01'
                assert (await call(client, 'close_session', {'session_id': first}))['state'] == 'closed'

                old_cdb_hash = (await call(client, 'get_session', {'session_id': first}))['cdb']['sha256']
                await call(client, 'update_session_files', {
                    'session_id': first, 'cdb_content': 'not a CDB'}, error=True)
                assert (await call(client, 'get_session', {
                    'session_id': first}))['cdb']['sha256'] == old_cdb_hash
                changed_cdb = cdb.replace('value', 'renamed')
                updated = await call(client, 'update_session_files', {
                    'session_id': first, 'cdb_content': changed_cdb})
                assert updated['cdb']['sha256'] != old_cdb_hash
                await call(client, 'open_session', {'session_id': first})
                await call(client, 'set_breakpoint', {'session_id': first, 'location': 'main'})
                await call(client, 'run', {'session_id': first})
                await call(client, 'step', {'session_id': first})
                assert (await call(client, 'read_variable', {
                    'session_id': first, 'name': 'renamed'}))['value'] == '0x01'
                await call(client, 'close_session', {'session_id': first})
                assert (await call(client, 'delete_session', {'session_id': first}))['deleted']
                await call(client, 'get_session', {'session_id': first}, error=True)
                assert [item['session_id'] for item in
                        (await call(client, 'list_sessions'))['sessions']] == [second]

        async with server(fixture, store) as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=30)) as client:
                await client.initialize()
                assert (await call(client, 'open_session', {'session_id': second}))['state'] == 'ready'
                await call(client, 'set_breakpoint', {'session_id': second, 'location': 'main'})
                await call(client, 'run', {'session_id': second})
                await call(client, 'step', {'session_id': second})
                assert (await call(client, 'read_variable', {
                    'session_id': second, 'name': 'value'}))['value'] == '0x01'
                await call(client, 'close_session', {'session_id': second})
                assert (await call(client, 'delete_session', {'session_id': second}))['deleted']
                assert (await call(client, 'list_sessions'))['sessions'] == []
        assert not list(store.iterdir()) or list(store.iterdir()) == [store / '.lock']
    print('MCP UUID sessions: path/content, CRUD, validation, restart and s51 debugging OK')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('fixture', type=Path)
    args = parser.parse_args()
    asyncio.run(test(args.fixture.resolve()))
