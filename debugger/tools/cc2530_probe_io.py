#!/usr/bin/env python3
"""CC2530 probe I/O of the MCP backend and of the flash worker.

`Probe` wraps the cc2530_probe C library through ctypes; `verify_image` compares an Intel HEX image with the
flash; `parse_hex_bytes` parses Intel HEX.  It imports only ctypes. RAM writes
are restricted to IRAM and CC2530F256 SRAM in XDATA. Flash erase/write primitives are exposed separately
for the explicit flash-maintenance tools and are never used by the debugger.
"""
import ctypes as C


class BackendError(Exception):
    pass


def validate_chip_info(chipinfo0, chipinfo1):
    # The backend's address and XMAP calculations are for CC2530F256 with
    # 8 KiB SRAM. Unsupported bank selections are ignored by smaller chips,
    # so treating them as F256 could silently read the wrong flash bytes.
    if (chipinfo0 >> 4) & 7 != 4 or (chipinfo1 & 7) != 7:
        raise BackendError(f'capacita non supportata: CHIPINFO0={chipinfo0:02x} CHIPINFO1={chipinfo1:02x}; richiesti 256 KiB flash e 8 KiB SRAM')


class Probe:
    def __init__(self, path, *, auto_open=True):
        self.opened = False
        self.lib = C.CDLL(str(path))
        self.lib.open_probe.restype = C.c_int
        self.lib.cleanup.restype = C.c_int
        self.lib.command.argtypes = [C.c_uint8, C.POINTER(C.c_uint8)]
        self.lib.read_status.argtypes = [C.POINTER(C.c_uint8)]
        self.lib.get_pc.argtypes = [C.POINTER(C.c_uint16)]
        self.lib.get_bank.argtypes = [C.POINTER(C.c_uint8)]
        self.lib.set_hw_breakpoint.argtypes = [C.c_uint, C.c_uint, C.c_uint16, C.c_int, C.POINTER(C.c_uint8)]
        for name in ('read_idata', 'read_direct', 'read_xdata', 'read_code'):
            address_type = C.c_uint8 if name in ('read_idata', 'read_direct') else C.c_uint16
            getattr(self.lib, name).argtypes = [address_type, C.POINTER(C.c_uint8), C.c_size_t]
        self.lib.read_flash_bank.argtypes = [C.c_uint, C.c_uint16, C.POINTER(C.c_uint8), C.c_size_t]
        self.lib.write_idata_ram.argtypes = [C.c_uint8, C.POINTER(C.c_uint8), C.c_size_t]
        self.lib.write_xdata_ram.argtypes = [C.c_uint16, C.POINTER(C.c_uint8), C.c_size_t]
        self.lib.erase_flash_page.argtypes = [C.c_uint32]
        self.lib.write_flash.argtypes = [C.c_uint32, C.POINTER(C.c_uint8), C.c_size_t]
        if auto_open:
            self.open()

    def open(self):
        if self.opened:
            raise BackendError('sonda gia aperta')
        self.opened = True  # cleanup also covers a partial failure
        try:
            if self.lib.open_probe() < 0:
                raise BackendError('impossibile aprire la sonda')
            info = self.read('xram', 0x6276, 2)
            validate_chip_info(info[0], info[1])
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.opened:
            self.opened = False
            if self.lib.cleanup() != 0:
                raise BackendError('reset finale fallito')

    def command(self, value):
        output = C.c_uint8()
        if self.lib.command(value, C.byref(output)) < 0:
            raise BackendError('comando hardware fallito')
        return output.value

    def status(self):
        value = C.c_uint8()
        if self.lib.read_status(C.byref(value)) < 0:
            raise BackendError('lettura stato fallita')
        return value.value

    def pc(self):
        value = C.c_uint16()
        if self.lib.get_pc(C.byref(value)) < 0:
            raise BackendError('lettura PC fallita')
        return value.value

    def physical_pc(self):
        code = self.pc()
        if code < 0x8000:
            return code
        memctr = self.read('sfr', 0xc7, 1)[0]
        if memctr & 0x08 and code < 0xa000:
            raise BackendError('PC nella SRAM mappata in CODE: non supportato')
        bank = C.c_uint8()
        if self.lib.get_bank(C.byref(bank)) < 0:
            raise BackendError('lettura FMAP fallita')
        if bank.value == 0:
            raise BackendError('alias banco 0 nella finestra alta: PC ambiguo')
        return (bank.value << 15) | (code & 0x7fff)

    def reset(self):
        if self.lib.reset_debug() < 0 or not self.status() & 0x20:
            raise BackendError('reset in debug fallito')

    def breakpoint(self, slot, address, enable):
        value = C.c_uint8()
        bank = address >> 15
        code = address if bank == 0 else 0x8000 | (address & 0x7fff)
        if self.lib.set_hw_breakpoint(slot, bank, code, enable, C.byref(value)) < 0:
            raise BackendError('configurazione breakpoint fallita')

    def read(self, space, address, count):
        buffer = (C.c_uint8 * count)()
        func = getattr(self.lib, {'iram': 'read_idata', 'sfr': 'read_direct',
                                  'xram': 'read_xdata', 'rom': 'read_code'}[space])
        if func(address, buffer, count) < 0:
            raise BackendError('lettura memoria fallita')
        return bytes(buffer)

    def write(self, space, address, data):
        limit = {'iram': 0xff, 'xram': 0x1fff}.get(space)
        # Validate before ctypes can narrow an out-of-range address to 8/16 bits.
        if (limit is None or not data or address < 0 or address > limit or
                len(data) > limit + 1 - address):
            raise BackendError('scrittura RAM non valida')
        buf = (C.c_uint8 * len(data)).from_buffer_copy(data)
        func = self.lib.write_idata_ram if space == 'iram' else self.lib.write_xdata_ram
        if func(address, buf, len(data)) < 0:
            raise BackendError('scrittura RAM fallita; il contenuto puo essere stato modificato parzialmente')

    def flash(self, address, count):
        buffer = (C.c_uint8 * count)()
        bank = address >> 15
        if count > 0x8000 - (address & 0x7fff):
            raise BackendError('lettura flash attraversa il banco')
        if self.lib.read_flash_bank(bank, 0x8000 | (address & 0x7fff), buffer, count) < 0:
            raise BackendError('lettura flash fallita')
        return bytes(buffer)

    def erase_page(self, address):
        if self.lib.erase_flash_page(address) < 0:
            raise BackendError(f'cancellazione pagina flash fallita a 0x{address:05x}')

    def write_page(self, address, data):
        if len(data) != 0x800 or address % 0x800:
            raise BackendError('scrittura flash: richiesta una pagina intera da 2048 byte allineata')
        buf = (C.c_uint8 * len(data)).from_buffer_copy(data)
        if self.lib.write_flash(address, buf, len(data)) < 0:
            raise BackendError(f'scrittura pagina flash fallita a 0x{address:05x}; contenuto potenzialmente parziale')


def parse_hex_bytes(content):
    image = {}
    base, eof = 0, False
    for number, line in enumerate(content.decode('ascii').splitlines(), 1):
        if eof or not line.startswith(':'):
            raise BackendError(f'Intel HEX non valido alla riga {number}')
        try:
            raw = bytes.fromhex(line[1:])
        except ValueError as exc:
            raise BackendError(f'Intel HEX non valido alla riga {number}') from exc
        if len(raw) < 5 or len(raw) != raw[0] + 5 or sum(raw) & 0xff:
            raise BackendError(f'checksum o lunghezza HEX errati alla riga {number}')
        length, address, kind, payload = raw[0], (raw[1] << 8) | raw[2], raw[3], raw[4:-1]
        if kind == 0:
            if address + length > 0x10000:
                raise BackendError('record HEX oltre il limite di 64 KiB')
            for offset, byte in enumerate(payload):
                pos = base + address + offset
                if pos >= 0x40000 or (pos in image and image[pos] != byte):
                    raise BackendError('dati HEX fuori flash o sovrapposti')
                image[pos] = byte
        elif kind == 1 and length == 0 and address == 0:
            eof = True
        elif kind in (2, 4) and length == 2 and address == 0:
            base = int.from_bytes(payload, 'big') << (4 if kind == 2 else 16)
        elif kind in (3, 5) and length == 4 and address == 0:
            pass  # execution entry point does not change flash content
        else:
            raise BackendError(f'record HEX non supportato alla riga {number}')
    if not eof or not image:
        raise BackendError('immagine HEX vuota o priva di EOF')
    return image


def verify_image(probe, image):
    # Only bytes present in the HEX are compared, not gaps in the image.
    addresses = sorted(image)
    i = 0
    while i < len(addresses):
        first = addresses[i]
        end = i + 1
        while (end < len(addresses) and addresses[end] == addresses[end - 1] + 1
               and addresses[end] >> 15 == first >> 15 and end - i < 64):
            end += 1
        actual = probe.flash(first, end - i)
        expected = bytes(image[p] for p in addresses[i:end])
        if actual != expected:
            raise BackendError(f'immagine HEX diversa dalla flash a partire da 0x{first:05x}')
        i = end
