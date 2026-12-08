#!/usr/bin/env python3
"""Exercise offline flash-image and backup checks without touching a target."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


def command(*args):
    return subprocess.run([sys.executable, *map(str, args)], stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, timeout=5)


class OfflineFixtureChecks(unittest.TestCase):
    def test_backup_integrity_and_lock(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            data = bytes([0xff]) * 262144
            first, second = root / 'a.bin', root / 'b.bin'
            first.write_bytes(data); second.write_bytes(data)
            checker = HERE / 'check_cc2530_flash_backups.py'
            self.assertEqual(command(checker, first, second).returncode, 0)
            second.write_bytes(data[:-1] + b'\x7f')
            self.assertNotEqual(command(checker, first, second).returncode, 0)
            self.assertNotEqual(command(checker, second, second).returncode, 0)
            second.write_bytes(data[:-16] + b'\xfe' + data[-15:])
            self.assertNotEqual(command(checker, second, second).returncode, 0)
            second.write_bytes(data[:-1])
            self.assertNotEqual(command(checker, second, second).returncode, 0)

    def test_fixture_compares_holes_and_rejects_bad_hex(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            image, dump = root / 'fixture.ihx', root / 'flash.bin'
            image.write_text(':03000000020100FA\n:04010000000080FE7D\n:00000001FF\n')
            data = bytearray(b'\xff' * 262144)
            data[:3] = bytes([2, 1, 0]); data[0x100:0x104] = bytes([0, 0, 0x80, 0xfe])
            dump.write_bytes(data)
            checker = HERE / 'check_cc2530_fixture_flash.py'
            self.assertEqual(command(checker, image, dump).returncode, 0)
            data[0x200] = 0  # an omitted HEX address must be erased too
            dump.write_bytes(data)
            self.assertNotEqual(command(checker, image, dump).returncode, 0)
            image.write_text(':03000000020100FB\n:00000001FF\n')
            self.assertNotEqual(command(checker, image, dump).returncode, 0)

    def test_builder_never_overwrites_existing_directory(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / 'existing'
            path.mkdir()
            sentinel = path / 'keep'
            sentinel.write_text('do not touch')
            result = command(HERE / 'build_cc2530_source_fixture.py', path)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(sentinel.read_text(), 'do not touch')


if __name__ == '__main__':
    unittest.main()
