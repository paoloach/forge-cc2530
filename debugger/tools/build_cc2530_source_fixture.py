#!/usr/bin/env python3
"""Build a reviewable source-debug fixture without accessing target hardware."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).resolve().parents[1] / 'fixtures' / 'cc2530_source_smoke'


def load_hex(path):
    image = {}
    base, ended = 0, False
    for number, line in enumerate(path.read_text(encoding='ascii').splitlines(), 1):
        if ended or not line.startswith(':'):
            raise ValueError(f'linea Intel HEX non valida: {number}')
        b = bytes.fromhex(line[1:])
        if len(b) < 5 or len(b) != b[0] + 5 or sum(b) & 0xff:
            raise ValueError(f'checksum o lunghezza Intel HEX errati: {number}')
        count, address, kind, data = b[0], int.from_bytes(b[1:3], 'big'), b[3], b[4:-1]
        if kind == 0:
            if address + count > 0x10000:
                raise ValueError('record Intel HEX oltre 64 KiB')
            for i, value in enumerate(data):
                index = base + address + i
                if index >= 0x40000 or index in image:
                    raise ValueError('indirizzo HEX duplicato o fuori flash')
                image[index] = value
        elif kind == 1 and count == address == 0:
            ended = True
        elif kind in (2, 4) and count == 2 and address == 0:
            base = int.from_bytes(data, 'big') << (4 if kind == 2 else 16)
        elif kind in (3, 5) and count == 4 and address == 0:
            pass
        else:
            raise ValueError(f'tipo Intel HEX non supportato: {kind}')
    if not ended or not image:
        raise ValueError('HEX vuoto o senza EOF')
    return image


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output_dir', type=Path, help='directory nuova per la fixture')
    args = parser.parse_args()
    output = args.output_dir.absolute()
    output.mkdir(exist_ok=False)
    source = output / 'main.c'
    boot = output / 'boot.s51'
    shutil.copyfile(FIXTURE / 'main.c', source)
    shutil.copyfile(FIXTURE / 'boot.s51', boot)
    compiler = ROOT / 'icc8051-2/app/target/release/icc8051'
    assembler = ROOT / 'a8051/app/target/release/a8051'
    linker = ROOT / 'xlink/app/target/release/xlink'
    env = dict(os.environ, ICC8051_A8051=str(assembler))
    flags = ['--debug', '--core=plain', '--dptr=16,1', '--data_model=small',
             '--code_model=near', '--no_inline', '--no_cross_call', '-On']
    commands = [
        [str(compiler), str(source), '-o', str(output), *flags],
        [str(assembler), str(boot), '-o', str(output / 'boot.r51'), '-S'],
        [str(linker), str(output / 'boot.r51'), str(output / 'main.r51'),
         '-Z(CODE)BOOT=0-2', '-Z(CODE)NEAR_CODE=100-7fff', '-Fintel-extended',
         '-o', str(output / 'main.ihx'), '--cdb', str(output / 'main.cdb')],
    ]
    for i, cmd in enumerate(commands, 1):
        result = subprocess.run(cmd, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=30)
        (output / f'build-{i}.log').write_bytes(result.stdout)
        if result.returncode:
            raise RuntimeError(f'build fase {i} fallita: {output / f"build-{i}.log"}')
    cdb = (output / 'main.cdb').read_text(encoding='ascii')
    image = load_hex(output / 'main.ihx')
    expected = {0: 0x02, 1: 0x01, 2: 0x00, 0x100: 0x00,
                0x101: 0x00, 0x102: 0x80, 0x103: 0xfe}
    if image != expected:
        raise RuntimeError('HEX inatteso: esaminare gli artefatti prima di usarli')
    for record in ('L:G$main$0$0:100\n', 'L:C$main.c$3$1_0$2:100\n',
                   'L:C$main.c$4$1_0$2:101\n'):
        if record not in cdb:
            raise RuntimeError(f'CDB inatteso, record assente: {record.strip()}')
    files = ('main.c', 'boot.s51', 'main.r51', 'main.r51.s51', 'boot.r51', 'main.ihx', 'main.cdb')
    manifest = {'target': 'CC2530F256', 'expected_reset_pc': '0000',
                'expected_main_pc': '0100', 'expected_step_pc': '0101',
                'flash_bytes_in_hex': len(image),
                'files_sha256': {f: hashlib.sha256((output / f).read_bytes()).hexdigest() for f in files}}
    (output / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(f'Fixture creata e controllata offline: {output}')
    print('Non è stata contattata la sonda né programmata la flash.')
    print('La scrittura sul dispositivo richiede un passaggio separato.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        raise SystemExit(f'Errore: {exc}') from exc
