#!/usr/bin/env python3
"""Inspect two already-captured CC2530F256 flash dumps; never contacts USB."""
import argparse
import hashlib
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('first', type=Path)
    parser.add_argument('second', type=Path)
    args = parser.parse_args()
    backups = [p.read_bytes() for p in (args.first, args.second)]
    if any(len(data) != 262144 for data in backups):
        raise SystemExit('Errore: ciascun dump deve contenere esattamente 262144 byte')
    hashes = [hashlib.sha256(data).hexdigest() for data in backups]
    for path, digest in zip((args.first, args.second), hashes):
        print(f'{path}: 262144 byte; SHA-256 {digest}')
    if backups[0] != backups[1]:
        raise SystemExit('Errore: i due dump non coincidono')
    lock = backups[0][-16:]
    if not lock[-1] & 0x80:
        raise SystemExit('Errore: DBGLOCK nel dump è 0; non procedere con il ripristino automatico')
    if lock != b'\xff' * 16:
        raise SystemExit('Errore: sono presenti bit di protezione non cancellati; valutare il ripristino prima di procedere')
    print('Dump identici; ultimi 16 byte senza lock impostati.')
    print('Il confronto non dimostra che un ripristino o i dati esterni alla flash siano recuperabili.')


if __name__ == '__main__':
    try:
        main()
    except OSError as exc:
        raise SystemExit(f'Errore: {exc}') from exc
