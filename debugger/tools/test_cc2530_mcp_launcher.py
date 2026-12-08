#!/usr/bin/env python3
"""Offline tests for the CC2530 MCP launcher, using a fake project and toolchain."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAUNCHER = HERE / 'cc2530-mcp'


def executable(path, text):
    path.write_text(text)
    path.chmod(0o755)


class LauncherTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='cc2530-launcher-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project = self.root / 'project'
        self.tools = self.project / 'tools'
        self.bin = self.root / 'bin'
        self.venv_bin = self.project / '.venv-mcp' / 'bin'
        self.tools.mkdir(parents=True)
        self.bin.mkdir()
        self.venv_bin.mkdir(parents=True)
        self.launcher = self.tools / LAUNCHER.name
        shutil.copy2(LAUNCHER, self.launcher)
        self.source = self.tools / 'cc2530_probe.c'
        self.header = self.tools / 'cc2530_probe.h'
        self.server = self.tools / 'mcp_cc2530.py'
        self.source.write_text('int probe;\n')
        self.header.write_text('#define PROBE 1\n')
        self.server.write_text('fake server\n')
        self.build_log = self.root / 'build.jsonl'
        self.server_log = self.root / 'server.jsonl'
        executable(self.venv_bin / 'python', textwrap.dedent(f'''\
            #!{sys.executable}
            import json, os, sys
            with open(os.environ['SERVER_LOG'], 'a') as stream:
                stream.write(json.dumps(sys.argv[1:]) + '\\n')
            '''))
        executable(self.bin / 'cc', textwrap.dedent(f'''\
            #!{sys.executable}
            import json, os, pathlib, sys, time
            with open(os.environ['BUILD_LOG'], 'a') as stream:
                stream.write(json.dumps(sys.argv[1:]) + '\\n')
            output = pathlib.Path(sys.argv[sys.argv.index('-o') + 1])
            time.sleep(float(os.environ.get('FAKE_CC_DELAY', '0')))
            output.write_text(os.environ.get('FAKE_CC_CONTENT', 'library'))
            if os.environ.get('FAKE_CC_FAIL'):
                sys.exit(23)
            '''))
        executable(self.bin / 'pkg-config', textwrap.dedent(f'''\
            #!{sys.executable}
            import os, sys
            if sys.argv[1:] == ['--exists', 'libusb-1.0']:
                sys.exit(int(os.environ.get('FAKE_PKG_MISSING', '0')))
            if sys.argv[1:] == ['--cflags', 'libusb-1.0']:
                print('-I/fake/include -DFAKE_USB=1')
            elif sys.argv[1:] == ['--libs', 'libusb-1.0']:
                print('-L/fake/lib -lusb-1.0')
            else:
                sys.exit(2)
            '''))
        self.cache_home = self.root / 'cache'
        self.env = dict(os.environ,
                        PATH=f'{self.bin}:{os.environ["PATH"]}',
                        HOME=str(self.root / 'home'),
                        XDG_CACHE_HOME=str(self.cache_home),
                        BUILD_LOG=str(self.build_log),
                        SERVER_LOG=str(self.server_log))
        self.env.pop('CC2530_MCP_PROJECT', None)
        self.env.pop('CC', None)
        self.env.pop('PKG_CONFIG', None)

    @property
    def library(self):
        return self.cache_home / 'cc2530-mcp' / 'libcc2530_probe.so'

    def run_launcher(self, *args, launcher=None, env=None, expected=0):
        environment = dict(self.env)
        if env:
            environment.update(env)
        result = subprocess.run([str(launcher or self.launcher), *args], env=environment,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def builds(self):
        if not self.build_log.exists():
            return []
        return [json.loads(line) for line in self.build_log.read_text().splitlines()]

    def server_calls(self):
        if not self.server_log.exists():
            return []
        return [json.loads(line) for line in self.server_log.read_text().splitlines()]

    def test_build_cache_source_and_header_rebuild(self):
        arguments = ('--backend', 'simulator', '--program', '/tmp/a path/main', '--timeout', '7')
        self.run_launcher(*arguments, env={'FAKE_CC_CONTENT': 'first'})
        self.assertEqual(self.library.read_text(), 'first')
        self.assertEqual(len(self.builds()), 1)
        compile_args = self.builds()[0]
        self.assertEqual(compile_args[compile_args.index('-o') + 2], str(self.source))
        self.assertIn('-DFAKE_USB=1', compile_args)
        self.assertIn('-lusb-1.0', compile_args)
        self.assertEqual(self.server_calls(), [
            [str(self.server), *arguments, '--library', str(self.library)]
        ])

        self.run_launcher(*arguments, env={'FAKE_CC_CONTENT': 'unused'})
        self.assertEqual(len(self.builds()), 1)
        self.assertEqual(self.library.read_text(), 'first')

        time.sleep(0.03)
        self.source.touch()
        self.run_launcher(*arguments, env={'FAKE_CC_CONTENT': 'source'})
        self.assertEqual(len(self.builds()), 2)
        self.assertEqual(self.library.read_text(), 'source')

        time.sleep(0.03)
        self.header.touch()
        self.run_launcher(*arguments, env={'FAKE_CC_CONTENT': 'header'})
        self.assertEqual(len(self.builds()), 3)
        self.assertEqual(self.library.read_text(), 'header')

    def test_explicit_library_and_argument_passthrough(self):
        self.run_launcher('--program', '/tmp/main')
        self.build_log.unlink()
        custom = '/tmp/custom library.so'
        arguments = ('--library', custom, '--backend', 'hardware', '--program=/tmp/main',
                     '--probe-worker-cmd', '["python", "a b"]', '')
        self.run_launcher(*arguments)
        self.run_launcher('--library=/tmp/other.so', '--program', '/tmp/main')
        self.assertEqual(self.builds(), [])
        self.assertEqual(self.server_calls()[1:], [
            [str(self.server), *arguments],
            [str(self.server), '--library=/tmp/other.so', '--program', '/tmp/main'],
        ])
        self.assertNotIn(str(self.library), self.server_calls()[1])

    def test_symlink_and_copied_launcher_find_the_project(self):
        global_bin = self.root / 'global'
        global_bin.mkdir()
        linked = global_bin / LAUNCHER.name
        linked.symlink_to(self.launcher)
        copied = global_bin / 'copied-launcher'
        shutil.copy2(self.launcher, copied)
        self.run_launcher('--program', '/tmp/linked', launcher=linked)
        self.run_launcher('--program', '/tmp/copied', launcher=copied,
                          env={'CC2530_MCP_PROJECT': str(self.project)})
        self.assertEqual(len(self.builds()), 1)
        self.assertEqual(self.server_calls(), [
            [str(self.server), '--program', '/tmp/linked', '--library', str(self.library)],
            [str(self.server), '--program', '/tmp/copied', '--library', str(self.library)],
        ])

    def test_default_cache_and_concurrent_build_lock(self):
        env = dict(self.env)
        env.pop('XDG_CACHE_HOME')
        env.update(FAKE_CC_DELAY='0.4', FAKE_CC_CONTENT='locked')
        first = subprocess.Popen([str(self.launcher), '--program', '/tmp/one'], env=env,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        second = subprocess.Popen([str(self.launcher), '--program', '/tmp/two'], env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for process in (first, second):
            stdout, stderr = process.communicate(timeout=15)
            self.assertEqual(process.returncode, 0, stdout + stderr)
        default_library = Path(env['HOME']) / '.cache' / 'cc2530-mcp' / 'libcc2530_probe.so'
        self.assertEqual(default_library.read_text(), 'locked')
        self.assertEqual(len(self.builds()), 1)
        self.assertEqual(len(self.server_calls()), 2)

    def test_failed_build_preserves_previous_library_and_removes_temporary_file(self):
        self.run_launcher('--program', '/tmp/main', env={'FAKE_CC_CONTENT': 'good'})
        time.sleep(0.03)
        self.source.touch()
        result = self.run_launcher('--program', '/tmp/main', expected=1,
                                   env={'FAKE_CC_CONTENT': 'partial', 'FAKE_CC_FAIL': '1'})
        self.assertIn('compilazione', result.stderr)
        self.assertEqual(self.library.read_text(), 'good')
        self.assertEqual(list(self.library.parent.glob('.libcc2530_probe.so.*')), [])

    def test_missing_tools_and_libusb_have_clear_errors(self):
        cases = (
            ({'CC': str(self.root / 'missing-cc')}, 'compilatore C'),
            ({'PKG_CONFIG': str(self.root / 'missing-pkg-config')}, 'pkg-config'),
            ({'FAKE_PKG_MISSING': '1'}, 'libusb-1.0'),
        )
        for index, (env, message) in enumerate(cases):
            with self.subTest(message=message):
                environment = dict(env, XDG_CACHE_HOME=str(self.root / f'error-cache-{index}'))
                result = self.run_launcher('--program', '/tmp/main', expected=1, env=environment)
                self.assertIn(message, result.stderr)
        self.assertEqual(self.server_calls(), [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
