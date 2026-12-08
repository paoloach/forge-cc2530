#!/usr/bin/env python3
"""Real MCP client for flash tools with fake cc-tool and page worker, never USB."""
import argparse
import asyncio
from datetime import timedelta
import json
from pathlib import Path
import sys
import tempfile
import textwrap

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent


async def call(client, name, arguments=None, error=False):
    result = await client.call_tool(name, arguments or {})
    assert bool(result.isError) == error, (name, arguments, result)
    if error:
        return None
    assert result.structuredContent is not None, name
    return result.structuredContent


async def test(fixture):
    with tempfile.TemporaryDirectory(prefix='mcp-flash-e2e-') as temporary:
        root = Path(temporary)
        log = root / 'calls.jsonl'
        state = root / 'fake-flash.bin'
        cc_tool = root / 'cc-tool.py'
        cc_tool.write_text(textwrap.dedent(f'''\
            #!/usr/bin/env python3
            import json, sys
            from pathlib import Path
            with Path({str(log)!r}).open('a') as output:
                output.write(json.dumps(sys.argv[1:]) + '\\n')
            state = Path({str(state)!r})
            if '-e' in sys.argv and '-w' not in sys.argv:
                state.write_bytes(b'\\xff' * 0x40000)
            if '-r' in sys.argv:
                target = Path(sys.argv[sys.argv.index('-r') + 1].split(',')[0])
                content = state.read_bytes() if state.exists() else bytes(
                    (index * 7 + 3) & 0xff for index in range(0x40000))
                target.write_bytes(content)
            print('fake cc-tool OK')
        '''))
        cc_tool.chmod(0o755)
        worker = root / 'worker.py'
        worker.write_text(textwrap.dedent('''\
            #!/usr/bin/env python3
            import json, sys
            from pathlib import Path
            request = json.loads(Path(sys.argv[1]).read_text())
            if request.get('operation') == 'update':
                print(json.dumps({'dry_run': request['dry_run'], 'pages_updated': [] if request['dry_run'] else [0],
                                  'pages_would_update': [0], 'pages_unchanged': [], 'pages_scanned': [0],
                                  'verified': not request['dry_run'], 'image_sha256': request['image_sha256']}))
            else:
                print(json.dumps({'address': request['address'], 'length': len(bytes.fromhex(request['data'])),
                                  'pages_written': [request['address'] // 2048], 'verified': True}))
            print('Target riavviato con reset normale.', file=sys.stderr)
        '''))
        worker.chmod(0o755)
        parameters = StdioServerParameters(command=sys.executable, args=[
            str(HERE / 'mcp_cc2530.py'), '--session-store', str(root / 'sessions'),
            '--cc-tool', str(cc_tool), '--flash-worker-cmd', json.dumps([str(worker)]),
            '--probe-lock', str(root / 'probe.lock'), '--startup-timeout', '5',
        ])
        async with stdio_client(parameters) as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=30)) as client:
                await client.initialize()
                names = {tool.name for tool in (await client.list_tools()).tools}
                assert {'program_flash', 'read_flash', 'write_flash', 'update_firmware', 'erase_flash'} <= names
                created = await call(client, 'create_session', {
                    'backend': 'hardware', 'ihx_path': str(fixture / 'main.ihx'),
                    'cdb_path': str(fixture / 'main.cdb'),
                })
                session_id = created['session_id']
                await call(client, 'read_flash', {'address': 0, 'length': 1}, error=True)
                simulator = await call(client, 'create_session', {
                    'backend': 'simulator', 'ihx_path': str(fixture / 'main.ihx'),
                    'cdb_path': str(fixture / 'main.cdb'),
                })
                await call(client, 'read_flash', {
                    'session_id': simulator['session_id'], 'address': 0, 'length': 1}, error=True)
                await call(client, 'program_flash', {'session_id': session_id}, error=True)
                programmed = await call(client, 'program_flash', {
                    'session_id': session_id, 'confirm': True})
                assert programmed['verified'] and programmed['session_id'] == session_id
                result = await call(client, 'read_flash', {
                    'session_id': session_id, 'address': 0x100, 'length': 4})
                assert result['data_hex'] == '030a1118'
                dump = root / 'dump.bin'
                saved = await call(client, 'read_flash', {
                    'session_id': session_id, 'address': 0, 'length': 0x40000,
                    'output_path': str(dump)})
                assert saved['output_path'] == str(dump) and dump.stat().st_size == 0x40000
                await call(client, 'write_flash', {
                    'session_id': session_id, 'address': 0x1000, 'data_hex': 'a5'}, error=True)
                written = await call(client, 'write_flash', {
                    'session_id': session_id, 'address': 0x1000, 'data_hex': 'a5',
                    'confirm': True, 'expected_sha256': 'a' * 64})
                assert written['verified'] and written['pages_written'] == [2]
                await call(client, 'update_firmware', {'session_id': session_id}, error=True)
                preview = await call(client, 'update_firmware', {
                    'session_id': session_id, 'dry_run': True})
                assert preview['dry_run'] and preview['pages_updated'] == []
                updated = await call(client, 'update_firmware', {
                    'session_id': session_id, 'confirm': True})
                assert updated['verified'] and updated['pages_updated'] == [0]
                await call(client, 'erase_flash', {'session_id': session_id}, error=True)
                erased = await call(client, 'erase_flash', {
                    'session_id': session_id, 'confirm': True})
                assert erased['erased'] and erased['verified']
                assert erased['session_id'] == session_id
        calls = [json.loads(line) for line in log.read_text().splitlines()]
        program = next(item for item in calls if '-e' in item)
        assert '--preserve-mac-address' in program
        assert program[program.index('-v') + 1] == 'read'
        assert '-e' in calls[-2] and '-w' not in calls[-2]
        assert '-r' in calls[-1] and '-e' not in calls[-1]
    print('MCP flash tools: UUID, confirmations, program/read/write/update/erase OK (fake backend, no USB)')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('fixture', type=Path)
    args = parser.parse_args()
    asyncio.run(test(args.fixture.resolve()))
