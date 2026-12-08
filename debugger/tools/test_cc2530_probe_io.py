#!/usr/bin/env python3
"""Offline tests of cc2530_probe_io.py: Probe open/cleanup, chip capacity, banked PC, Intel HEX parsing,
flash verification and RAM write limits.  No hardware: the C library is replaced by fakes."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cc2530_probe_io import BackendError, Probe, parse_hex_bytes, validate_chip_info, verify_image


class FakeProbe:
    def __init__(self):
        self.flash_data = b'\x02\x09\xb0' + bytes([0xff]) * (0x40000 - 3)

    def flash(self, address, count): return self.flash_data[address:address+count]


class ProbeIoTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'image.hex'
        self.path.write_text(':030000000209B042\n:00000001FF\n', encoding='ascii')
        self.probe = FakeProbe()

    def tearDown(self): self.temp.cleanup()

    def test_cleanup_on_open_interruption_and_wrong_capacity(self):
        class Func:
            def __init__(self, func): self.func = func
            def __call__(self, *args): return self.func(*args)
        class Library:
            def __init__(self, interrupt=False):
                self.cleaned = 0
                def opening():
                    if interrupt: raise KeyboardInterrupt()
                    return 0
                def closing():
                    self.cleaned += 1
                    return 0
                def xdata(_address, out, _count):
                    out[0], out[1] = 0x34, 0x07  # 128 KiB, not 256 KiB
                    return 0
                for name in ('command', 'read_status', 'get_pc', 'get_bank',
                             'set_hw_breakpoint', 'read_idata', 'read_direct',
                             'read_code', 'read_flash_bank', 'write_idata_ram',
                             'write_xdata_ram', 'erase_flash_page', 'write_flash'):
                    setattr(self, name, Func(lambda *_: 0))
                self.open_probe = Func(opening)
                self.cleanup = Func(closing)
                self.read_xdata = Func(xdata)
        for interrupt in (True, False):
            library = Library(interrupt)
            with patch('cc2530_probe_io.C.CDLL', return_value=library):
                probe = Probe('/unused', auto_open=False)
                with self.assertRaises(KeyboardInterrupt if interrupt else BackendError):
                    probe.open()
                probe.close()  # idempotent after a failed open
                self.assertEqual(library.cleaned, 1)

    def test_capacity_validation(self):
        validate_chip_info(0x44, 0x07)  # CC2530F256: 256 KiB / 8 KiB
        for flash_info, ram_info in ((0x34, 0x07), (0x44, 0x03), (0x04, 0x07)):
            with self.assertRaises(BackendError):
                validate_chip_info(flash_info, ram_info)

    def test_physical_pc_alias_and_sram_fail_closed(self):
        class Library:
            bank = 0
            def get_bank(self, out):
                out._obj.value = self.bank
                return 0
        probe = Probe.__new__(Probe)
        probe.lib = Library()
        probe.pc = lambda: 0x991d
        probe.read = lambda *_: b'\x00'
        probe.lib.bank = 5
        self.assertEqual(probe.physical_pc(), 0x2991d)
        probe.lib.bank = 0
        with self.assertRaises(BackendError): probe.physical_pc()
        probe.lib.bank = 5
        probe.read = lambda *_: b'\x08'
        with self.assertRaises(BackendError): probe.physical_pc()
        probe.pc = lambda: 0xa000
        self.assertEqual(probe.physical_pc(), 0x2a000)

    def test_hex_limits_and_bank_boundary(self):
        def record(addr, kind, payload):
            raw = bytes([len(payload), addr >> 8, addr & 0xff, kind]) + bytes(payload)
            return b':' + (raw + bytes([-sum(raw) & 0xff])).hex().upper().encode() + b'\n'
        eof = record(0, 1, [])
        valid = record(0x7fff, 0, [0x12, 0x34]) + eof
        image = parse_hex_bytes(valid)
        self.assertEqual(image, {0x7fff: 0x12, 0x8000: 0x34})
        class TrackingProbe(FakeProbe):
            def __init__(self):
                super().__init__()
                data = bytearray(self.flash_data)
                data[0x7fff], data[0x8000] = 0x12, 0x34
                self.flash_data = bytes(data)
                self.reads = []
            def flash(self, address, count):
                self.reads.append((address, count))
                return super().flash(address, count)
        probe = TrackingProbe()
        verify_image(probe, image)
        self.assertEqual(probe.reads, [(0x7fff, 1), (0x8000, 1)])
        invalid = [
            record(0xffff, 0, [1, 2]) + eof,  # wraps 64 KiB record space
            record(0, 4, [0, 4]) + record(0, 0, [1]) + eof,  # past flash
            record(0, 0, [1]) + record(0, 0, [2]) + eof,  # conflicting overlap
            record(0, 0, [1]),  # no EOF
            record(0, 0, [1]) + eof + eof,  # data after EOF
        ]
        for data in invalid:
            with self.subTest(data=data), self.assertRaises(BackendError):
                parse_hex_bytes(data)

    def test_hex_verification(self):
        image = parse_hex_bytes(self.path.read_bytes())
        verify_image(self.probe, image)
        self.probe.flash_data = b'\x00' + self.probe.flash_data[1:]
        with self.assertRaises(BackendError): verify_image(self.probe, image)
        self.path.write_text(':030000000209B043\n:00000001FF\n', encoding='ascii')
        with self.assertRaises(BackendError): parse_hex_bytes(self.path.read_bytes())

    def test_probe_rejects_addresses_before_ctypes_narrowing(self):
        class Library:
            def write_idata_ram(self, *_): raise AssertionError('must not reach backend')
            def write_xdata_ram(self, *_): raise AssertionError('must not reach backend')
        probe = Probe.__new__(Probe)
        probe.lib = Library()
        for space, address, data in (('iram', 0x100, b'x'), ('iram', 0x1e0, b'x'),
                                     ('xram', 0x10000, b'x'), ('xram', 0x1fff, b'xy'),
                                     ('xram', -1, b'x'), ('sfr', 0x80, b'x')):
            with self.subTest(space=space, address=address), self.assertRaises(BackendError):
                probe.write(space, address, data)


if __name__ == '__main__': unittest.main()
