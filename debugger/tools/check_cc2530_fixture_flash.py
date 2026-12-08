#!/usr/bin/env python3
"""Compare a saved full-flash dump to the expected erased + fixture HEX image."""
import argparse
import hashlib
from pathlib import Path

from build_cc2530_source_fixture import load_hex


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('fixture_hex', type=Path)
    parser.add_argument('flash_dump', type=Path)
    args = parser.parse_args()
    image = load_hex(args.fixture_hex)
    actual = args.flash_dump.read_bytes()
    if len(actual) != 262144:
        raise ValueError('il dump deve contenere esattamente 262144 byte')
    expected = bytearray(b'\xff' * len(actual))
    for address, value in image.items():
        expected[address] = value
    mismatches = [i for i, (a, b) in enumerate(zip(actual, expected)) if a != b]
    if mismatches:
        raise ValueError(f'flash diversa in {len(mismatches)} byte; prima differenza 0x{mismatches[0]:05x}')
    print(f'Flash intera corrispondente a HEX + riempimento 0xff: SHA-256 {hashlib.sha256(actual).hexdigest()}')
    print('La verifica non accerta i dati della pagina informazioni né la corrispondenza del CDB.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError) as exc:
        raise SystemExit(f'Errore: {exc}') from exc
