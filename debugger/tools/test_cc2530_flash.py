#!/usr/bin/env python3
"""Offline tests for explicit flash operations and page-preserving writes."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import tempfile
import textwrap
import unittest

from cc2530_flash import FLASH_SIZE, FlashOperations
from cc2530_flash_worker import update_image, write_range

HEX = ':0100000000FF\n:00000001FF\n'


class FakeProbe:
    def __init__(self):
        self.content = bytearray((index * 7 + 3) & 0xff for index in range(FLASH_SIZE))
        self.erased = []
        self.written = []

    def flash(self, address, count):
        return bytes(self.content[address:address + count])

    def erase_page(self, address):
        self.erased.append(address)
        self.content[address:address + 0x800] = b'\xff' * 0x800

    def write_page(self, address, data):
        self.written.append(address)
        self.content[address:address + 0x800] = data


class PageWriteTests(unittest.TestCase):
    def test_single_byte_erases_only_its_page_and_preserves_every_other_byte(self):
        probe = FakeProbe()
        before = probe.content[:]
        address = 0x1001
        value = before[address] ^ 0xff
        result = write_range(probe, address, bytes([value]))
        self.assertEqual(probe.erased, [0x1000])
        self.assertEqual(probe.written, [0x1000])
        self.assertEqual(result['pages_written'], [2])
        self.assertEqual(result['bytes_changed'], 1)
        self.assertEqual(probe.content[address], value)
        self.assertEqual(probe.content[:address], before[:address])
        self.assertEqual(probe.content[address + 1:], before[address + 1:])

    def test_cross_page_write_erases_only_touched_pages(self):
        probe = FakeProbe()
        before = probe.content[:]
        address = 0x7ff
        data = bytes(before[address + index] ^ 0xff for index in range(3))
        result = write_range(probe, address, data)
        self.assertEqual(probe.erased, [0, 0x800])
        self.assertEqual(result['pages_written'], [0, 1])
        self.assertEqual(probe.content[address:address + 3], data)
        self.assertEqual(probe.content[:address], before[:address])
        self.assertEqual(probe.content[address + 3:], before[address + 3:])

    def test_noop_does_not_erase(self):
        probe = FakeProbe()
        data = probe.flash(0x2000, 4)
        result = write_range(probe, 0x2000, data)
        self.assertEqual(probe.erased, [])
        self.assertEqual(probe.written, [])
        self.assertEqual(result['pages_unchanged'], [4])

    def test_expected_hash_mismatch_is_refused_before_erase(self):
        probe = FakeProbe()
        before = probe.content[:]
        with self.assertRaisesRegex(RuntimeError, 'expected_sha256'):
            write_range(probe, 0x100, b'1234', '0' * 64)
        self.assertEqual(probe.erased, [])
        self.assertEqual(probe.content, before)

    def test_expected_hash_accepts_unchanged_range(self):
        probe = FakeProbe()
        selected = probe.flash(0x100, 1)
        result = write_range(probe, 0x100, bytes([selected[0] ^ 1]), hashlib.sha256(selected).hexdigest())
        self.assertTrue(result['verified'])

    def test_invalid_ranges_and_lock_trailer_are_refused(self):
        for address, data in ((0, b''), (-1, b'0'), (FLASH_SIZE, b'0'),
                              (FLASH_SIZE - 24, b'0'), (FLASH_SIZE - 25, b'12')):
            probe = FakeProbe()
            with self.assertRaises(ValueError):
                write_range(probe, address, data)
            self.assertEqual(probe.erased, [])


class FirmwareUpdateTests(unittest.TestCase):
    def test_only_different_referenced_page_is_erased_and_gaps_survive(self):
        probe = FakeProbe()
        before = probe.content[:]
        same_address = 0x100
        changed_address = 0x900
        image = {
            same_address: before[same_address],
            changed_address: before[changed_address] ^ 0xff,
        }
        result = update_image(probe, image)
        self.assertEqual(result['pages_scanned'], [0, 1])
        self.assertEqual(result['pages_updated'], [1])
        self.assertEqual(result['pages_unchanged'], [0])
        self.assertEqual(probe.erased, [0x800])
        self.assertEqual(probe.written, [0x800])
        self.assertEqual(probe.content[changed_address], image[changed_address])
        for address in (0, 0x101, 0x801, 0x901, 0x1000, FLASH_SIZE - 1):
            self.assertEqual(probe.content[address], before[address])
        self.assertTrue(result['verified'])

    def test_no_change_and_dry_run_never_erase(self):
        probe = FakeProbe()
        address = 0x2000
        unchanged = update_image(probe, {address: probe.content[address]})
        self.assertEqual(unchanged['pages_updated'], [])
        self.assertEqual(unchanged['pages_unchanged'], [4])
        self.assertEqual(probe.erased, [])

        before = probe.content[:]
        preview = update_image(probe, {address: before[address] ^ 0xff}, dry_run=True)
        self.assertEqual(preview['pages_would_update'], [4])
        self.assertEqual(preview['pages_updated'], [])
        self.assertFalse(preview['verified'])
        self.assertEqual(probe.erased, [])
        self.assertEqual(probe.written, [])
        self.assertEqual(probe.content, before)

    def test_secondary_mac_and_lock_trailer_is_refused(self):
        probe = FakeProbe()
        before = probe.content[:]
        with self.assertRaisesRegex(ValueError, 'MAC/lock'):
            update_image(probe, {FLASH_SIZE - 24: 0})
        self.assertEqual(probe.erased, [])
        self.assertEqual(probe.content, before)


class OperationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='cc2530-flash-test-')
        self.root = Path(self.temporary.name)
        self.log = self.root / 'calls.jsonl'
        os.environ['CC2530_TEST_LOG'] = str(self.log)
        self.state = self.root / 'fake-flash.bin'
        os.environ['CC2530_TEST_STATE'] = str(self.state)
        self.cc_tool = self.root / 'cc-tool.py'
        self.cc_tool.write_text(textwrap.dedent('''\
            #!/usr/bin/env python3
            import json, os, sys
            from pathlib import Path
            with Path(os.environ['CC2530_TEST_LOG']).open('a') as output:
                output.write(json.dumps(sys.argv[1:]) + '\\n')
            state = Path(os.environ['CC2530_TEST_STATE'])
            if '-e' in sys.argv:
                state.write_bytes(b'\\xff' * 0x40000)
            if '-r' in sys.argv:
                target = Path(sys.argv[sys.argv.index('-r') + 1].split(',')[0])
                content = state.read_bytes() if state.exists() else bytes(
                    (index * 7 + 3) & 0xff for index in range(0x40000))
                target.write_bytes(content)
            print('fake cc-tool OK')
        '''))
        self.cc_tool.chmod(0o755)
        self.ihx = self.root / 'firmware.ihx'
        self.ihx.write_text(HEX)
        self.worker = self.root / 'worker.py'
        self.worker.write_text(textwrap.dedent('''\
            #!/usr/bin/env python3
            import json, os, sys
            from pathlib import Path
            request = json.loads(Path(sys.argv[1]).read_text())
            with Path(os.environ['CC2530_TEST_LOG']).open('a') as output:
                output.write(json.dumps(request) + '\\n')
            if request.get('operation') == 'update':
                print(json.dumps({'dry_run': request['dry_run'], 'pages_updated': [] if request['dry_run'] else [0],
                                  'pages_would_update': [0], 'pages_unchanged': [], 'pages_scanned': [0],
                                  'verified': not request['dry_run'], 'image_sha256': request['image_sha256']}))
            else:
                print(json.dumps({'address': request['address'], 'length': len(bytes.fromhex(request['data'])),
                                  'pages_written': [request['address'] // 2048], 'verified': True}))
            print('Target riavviato con reset normale.', file=sys.stderr)
        '''))
        self.worker.chmod(0o755)
        self.config = argparse.Namespace(
            library=self.root / 'libprobe.so', cc_tool=str(self.cc_tool), startup_timeout=5,
            probe_lock=str(self.root / 'probe.lock'),
            flash_worker_cmd=[str(self.worker)],
        )
        self.operations = FlashOperations(self.config, self.ihx)

    def tearDown(self):
        os.environ.pop('CC2530_TEST_LOG', None)
        os.environ.pop('CC2530_TEST_STATE', None)
        self.temporary.cleanup()

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_read_inline_and_output_file(self):
        result = self.operations.read(0x100, 4)
        self.assertEqual(result['data_hex'], '030a1118')
        self.assertEqual(len(self.calls()), 1)
        destination = self.root / 'dump.bin'
        saved = self.operations.read(0, FLASH_SIZE, str(destination))
        self.assertEqual(saved['output_path'], str(destination))
        self.assertEqual(destination.stat().st_size, FLASH_SIZE)
        self.assertEqual(saved['sha256'], hashlib.sha256(destination.read_bytes()).hexdigest())

    def test_large_inline_read_is_refused_before_running_cc_tool(self):
        with self.assertRaisesRegex(ValueError, 'output_path'):
            self.operations.read(0, FLASH_SIZE)
        self.assertEqual(self.calls(), [])

    def test_program_requires_confirmation_and_uses_readback(self):
        with self.assertRaisesRegex(RuntimeError, 'confirm=true'):
            self.operations.program()
        self.assertEqual(self.calls(), [])
        result = self.operations.program(confirm=True)
        self.assertTrue(result['verified'])
        arguments = self.calls()[0]
        self.assertIn('-e', arguments)
        self.assertIn('--preserve-mac-address', arguments)
        self.assertEqual(arguments[arguments.index('-v') + 1], 'read')
        self.assertTrue(arguments[arguments.index('-w') + 1].endswith('/firmware.hex'))
        self.operations.program(confirm=True, preserve_mac=False)
        self.assertNotIn('--preserve-mac-address', self.calls()[1])

    def test_invalid_image_never_reaches_programmer(self):
        self.ihx.write_text('invalid')
        with self.assertRaises(ValueError):
            self.operations.program(confirm=True)
        self.assertEqual(self.calls(), [])

    def test_write_validates_and_passes_exact_request_to_worker(self):
        with self.assertRaisesRegex(RuntimeError, 'confirm=true'):
            self.operations.write(0x100, 'a5')
        with self.assertRaises(ValueError):
            self.operations.write(0x100, 'not hex', confirm=True)
        with self.assertRaises(ValueError):
            self.operations.write(FLASH_SIZE - 24, 'a5', confirm=True)
        self.assertEqual(self.calls(), [])
        result = self.operations.write(0x100, 'a5 10', confirm=True, expected_sha256='a' * 64)
        self.assertEqual(result['length'], 2)
        request = self.calls()[0]
        self.assertEqual(request['data'], 'a510')
        self.assertEqual(request['expected_sha256'], 'a' * 64)
        self.assertEqual(request['library'], str(self.config.library))

    def test_update_confirmation_dry_run_and_exact_request(self):
        with self.assertRaisesRegex(RuntimeError, 'confirm=true'):
            self.operations.update()
        self.assertEqual(self.calls(), [])
        preview = self.operations.update(dry_run=True)
        self.assertTrue(preview['dry_run'])
        self.assertEqual(preview['pages_updated'], [])
        request = self.calls()[0]
        self.assertEqual(request['operation'], 'update')
        self.assertTrue(request['dry_run'])
        self.assertEqual(request['ihx_path'], str(self.ihx))
        self.assertEqual(request['image_sha256'], hashlib.sha256(self.ihx.read_bytes()).hexdigest())

        updated = self.operations.update(confirm=True)
        self.assertEqual(updated['pages_updated'], [0])
        self.assertFalse(self.calls()[1]['dry_run'])

    def test_update_rejects_invalid_or_protected_image_before_worker(self):
        self.ihx.write_text('invalid')
        with self.assertRaises(ValueError):
            self.operations.update(dry_run=True)
        self.ihx.write_text(':020000040003F7\n:01FFE8000018\n:00000001FF\n')
        with self.assertRaisesRegex(ValueError, 'MAC/lock'):
            self.operations.update(dry_run=True)
        self.assertEqual(self.calls(), [])

    def test_erase_requires_confirmation_then_erases_and_verifies(self):
        with self.assertRaisesRegex(RuntimeError, 'confirm=true'):
            self.operations.erase()
        self.assertEqual(self.calls(), [])
        result = self.operations.erase(confirm=True)
        self.assertTrue(result['erased'] and result['verified'])
        self.assertEqual(result['flash_sha256'], hashlib.sha256(b'\xff' * FLASH_SIZE).hexdigest())
        calls = self.calls()
        self.assertEqual(len(calls), 2)
        self.assertIn('-e', calls[0])
        self.assertNotIn('-r', calls[0])
        self.assertIn('-r', calls[1])
        self.assertNotIn('-e', calls[1])
        self.assertEqual(self.state.read_bytes(), b'\xff' * FLASH_SIZE)

    def test_probe_lock_is_exclusive(self):
        with open(self.config.probe_lock, 'a+') as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(RuntimeError, 'already owned'):
                self.operations.read(0, 1)
        self.assertEqual(self.calls(), [])


if __name__ == '__main__':
    unittest.main()
