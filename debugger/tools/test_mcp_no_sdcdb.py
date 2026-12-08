#!/usr/bin/env python3
"""Guard against reintroducing sdcdb (removed from the repository) in the MCP server and debug modules.

Static: mcp_cc2530.py, cc2530_cdb.py, cc2530_engine.py, cc2530_symbols.py and cc2530_target.py contain no code
(identifiers, imports, executable string literals) that names sdcdb, its prompt or its fixed port.  The probe classes
(`Probe`, `verify_image`, `parse_hex_bytes`, `BackendError`) live in cc2530_probe_io.py, which imports only ctypes.
The only tolerated reference is the refusal of the removed --sdcdb option in mcp_cc2530.py.

Run time: a session on s51 with a fake `sdcdb` first in PATH; the fake is never run and no process whose
command line mentions sdcdb exists while the session is open.  No hardware.
"""
import ast
import asyncio
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent
FILES = ['mcp_cc2530.py', 'cc2530_cdb.py', 'cc2530_engine.py', 'cc2530_symbols.py', 'cc2530_target.py',
         'cc2530_probe_io.py']
ADAPTER_IMPORT = {'BackendError', 'Probe', 'parse_hex_bytes', 'verify_image'}
FORBIDDEN = re.compile(r'sdcdb|\(sdcdb\)|9756|SIGINT|RAW_WRITE_CACHE', re.I)
HEX = (':020000040000FA\n:03000000020100FA\n:1001000074F81202007A01900100EAF07A0290017C\n'
       ':0501100000EAF080FE92\n:0102000022DB\n:00000001FF\n')
CDB = ('M:main\nF:G$main$0_0$0({2}DF,SV:S),C,0,0,0,0,0\nS:G$main$0_0$0({2}DF,SV:S),C,0,0\n'
       'S:G$value$0_0$0({1}SC:U),F,0,0\nL:G$value$0_0$0:100\nL:G$main$0$0:100\nL:C$main.c$3$1_0$2:105\n'
       'L:C$main.c$4$1_0$2:10C\nL:C$main.c$5$1_0$2:113\nL:XG$main$0$0:115\n')


def executable_text(path):
    """Everything executable in a module: names, attributes, imports and non-docstring string constants."""
    tree = ast.parse(path.read_text())
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                docstrings.add(id(first.value))
    items = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            items.append(node.id)
        elif isinstance(node, ast.Attribute):
            items.append(node.attr)
        elif isinstance(node, ast.arg):
            items.append(node.arg)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            items.append(node.name)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            items.append(node.value)
        elif isinstance(node, ast.alias):
            items.append(node.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            items.append(node.module)
    return items


class StaticTests(unittest.TestCase):
    def test_no_sdcdb_in_code(self):
        for name in FILES:
            for item in executable_text(HERE / name):
                if not FORBIDDEN.search(item):
                    continue
                # the refusal of the removed option in the server, and its explanation
                if name == 'mcp_cc2530.py' and (item == 'sdcdb' or item.startswith('--sdcdb')):
                    continue
                self.fail(f'{name}: executable reference to sdcdb: {item!r}')

    def test_server_imports_nothing_of_sdcdb(self):
        tree = ast.parse((HERE / 'mcp_cc2530.py').read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                self.assertFalse([a for a in node.names if 'sdcdb' in a.name], node.names)
            if isinstance(node, ast.ImportFrom):
                self.assertNotIn('sdcdb', node.module or '')

    def test_target_imports_probe_classes_from_the_neutral_module(self):
        tree = ast.parse((HERE / 'cc2530_target.py').read_text())
        found = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == 'cc2530_probe_io']
        self.assertEqual(len(found), 1)
        self.assertEqual({a.name for a in found[0].names}, ADAPTER_IMPORT)

    def test_probe_module_imports_only_ctypes(self):
        path = HERE / 'cc2530_probe_io.py'
        self.assertEqual([i for i in executable_text(path) if FORBIDDEN.search(i)], [])
        tree = ast.parse(path.read_text())
        mods = [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
        mods += [n.module or '' for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
        self.assertEqual(mods, ['ctypes'])

    def test_no_subprocess_ever_receives_sdcdb(self):
        for name in FILES:
            text = (HERE / name).read_text()
            for call in re.finditer(r'Popen\(\s*\[([^\]]*)\]|run\(\s*\[([^\]]*)\]', text):
                self.assertNotRegex(call.group(0), r'(?i)sdcdb', name)

    def test_other_modules_do_not_import_the_server_or_each_other_circularly(self):
        for name in ('cc2530_cdb.py', 'cc2530_engine.py', 'cc2530_symbols.py'):
            tree = ast.parse((HERE / name).read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    self.assertNotEqual(node.module, 'mcp_cc2530', name)


class RuntimeTests(unittest.TestCase):
    def test_session_runs_with_a_tripwire_sdcdb_in_path(self):
        with tempfile.TemporaryDirectory(prefix='mcp-notrap-') as name:
            root = Path(name)
            prog = root / 'prog'
            prog.mkdir()
            (prog / 'main.ihx').write_text(HEX)
            (prog / 'main.cdb').write_text(CDB)
            trap = root / 'bin'
            trap.mkdir()
            marker = root / 'sdcdb-was-run'
            for exe in ('sdcdb',):
                (trap / exe).write_text(f'#!/bin/sh\necho "$0 $@" >> {marker}\nexit 1\n')
                (trap / exe).chmod(0o755)
            env = dict(os.environ, PATH=f'{trap}:{os.environ["PATH"]}')
            seen = []

            async def body():
                params = StdioServerParameters(command=sys.executable,
                                               args=[str(HERE / 'mcp_cc2530.py'), '--program', str(prog / 'main')], env=env)
                async with stdio_client(params) as (read, write):
                    async with ClientSession(read, write) as client:
                        await client.initialize()
                        assert not (await client.call_tool('open_session', {})).isError
                        assert not (await client.call_tool('set_breakpoint', {'location': 'main'})).isError
                        assert (await client.call_tool('run', {})).structuredContent['reason'] == 'breakpoint'
                        out = subprocess.run(['ps', '-eo', 'pid,args'], capture_output=True, text=True).stdout
                        seen.extend(l for l in out.splitlines() if str(prog) in l and 'ps -eo' not in l)
                        assert not (await client.call_tool('close_session', {})).isError
            asyncio.run(body())
            self.assertTrue(any('s51' in l for l in seen), seen)
            self.assertFalse([l for l in seen if 'sdcdb' in l.lower()], seen)
            self.assertFalse(marker.exists(), marker.read_text() if marker.exists() else '')


if __name__ == '__main__':
    unittest.main(verbosity=2)
