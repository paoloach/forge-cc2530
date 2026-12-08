#!/usr/bin/env python3
"""Non-destructive hardware smoke test for MCP flash reads and firmware-update preview."""
import argparse
import asyncio
from datetime import timedelta
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent


async def test(program, address, length, update_dry_run, library):
    parameters = StdioServerParameters(command=sys.executable, args=[
        str(HERE / 'mcp_cc2530.py'), '--backend', 'hardware', '--program', str(program),
        '--library', str(library), '--startup-timeout', '300',
    ])
    async with stdio_client(parameters) as (read, write):
        async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=330)) as client:
            await client.initialize()
            result = await client.call_tool('read_flash', {'address': address, 'length': length})
            assert not result.isError, result
            content = result.structuredContent
            assert content['address'] == address and content['length'] == length
            assert len(content['data_hex']) == length * 2
            print(f"read_flash hardware OK: 0x{address:05x}, {length} byte, "
                  f"SHA-256 {content['sha256']}, data {content['data_hex']}")
            if update_dry_run:
                result = await client.call_tool('update_firmware', {'dry_run': True})
                assert not result.isError, result
                preview = result.structuredContent
                assert preview['dry_run'] and preview['pages_updated'] == []
                print(f"update_firmware dry-run hardware OK: {len(preview['pages_scanned'])} pagine lette, "
                      f"{len(preview['pages_would_update'])} da aggiornare, "
                      f"{preview['bytes_changed']} byte IHX diversi; nessuna scrittura")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--program', required=True, type=Path)
    parser.add_argument('--address', type=lambda value: int(value, 0), default=0)
    parser.add_argument('--length', type=lambda value: int(value, 0), default=16)
    parser.add_argument('--update-dry-run', action='store_true')
    parser.add_argument('--library', type=Path,
                        default=Path.home() / '.cache' / 'cc2530-mcp' / 'libcc2530_probe.so')
    args = parser.parse_args()
    asyncio.run(test(args.program.resolve(), args.address, args.length,
                     args.update_dry_run, args.library.resolve()))
