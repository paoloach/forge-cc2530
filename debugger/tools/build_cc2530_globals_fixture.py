#!/usr/bin/env python3
"""Build the CC2530 global-variable smoke fixture without accessing hardware."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from build_cc2530_source_fixture import load_hex

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).resolve().parents[1] / 'fixtures/cc2530_globals_smoke'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output_dir', type=Path)
    output = parser.parse_args().output_dir.absolute()
    output.mkdir(exist_ok=False)
    for name in ('main.c', 'boot.s51', 'stub.s51'):
        shutil.copyfile(FIXTURE / name, output / name)
    compiler = ROOT / 'icc8051-2/app/target/release/icc8051'
    assembler = ROOT / 'a8051/app/target/release/a8051'
    linker = ROOT / 'xlink/app/target/release/xlink'
    env = dict(os.environ, ICC8051_A8051=str(assembler))
    commands = [
        [compiler, output/'main.c', '-o', output, '--debug', '--core=plain', '--dptr=16,1',
         '--data_model=small', '--code_model=near', '--no_inline', '--no_cross_call', '-On'],
        *[[assembler, output/f'{name}.s51', '-o', output/f'{name}.r51', '-S']
          for name in ('boot', 'stub')],
        [linker, output/'boot.r51', output/'main.r51', output/'stub.r51',
         '-Z(CODE)BOOT=0-2', '-Z(CODE)NEAR_CODE=100-1ff', '-Z(CODE)STUB=200-2ff',
         '-Z(XDATA)XDATA_N=100-1ff', '-Z(DATA)VDATA=20-7f', '-Fintel-extended',
         '-o', output/'main.ihx', '--cdb', output/'main.cdb'],
    ]
    for index, command in enumerate(commands, 1):
        result = subprocess.run([str(x) for x in command], env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=30)
        (output/f'build-{index}.log').write_bytes(result.stdout)
        if result.returncode:
            raise RuntimeError(f'build fase {index} fallita: {output / f"build-{index}.log"}')
    cdb = (output/'main.cdb').read_text(encoding='ascii')
    for record in ('S:G$value$0_0$0({1}SC:U),F,0,0\n', 'L:G$value$0_0$0:100\n',
                   'L:C$main.c$3$1_0$2:105\n', 'L:C$main.c$4$1_0$2:10C\n'):
        if record not in cdb:
            raise RuntimeError(f'CDB inatteso: {record.strip()}')
    image = load_hex(output/'main.ihx')
    expected = dict(enumerate(bytes.fromhex('02 01 00')))
    expected.update({0x100 + i: b for i, b in enumerate(bytes.fromhex(
        '74 f8 12 02 00 7a 01 90 01 00 ea f0 7a 02 90 01 00 ea f0 80 fe'))})
    expected[0x200] = 0x22
    if image != expected:
        raise RuntimeError('HEX inatteso: esaminare gli artefatti prima di usarli')
    files = ('main.c', 'boot.s51', 'stub.s51', 'main.r51', 'main.r51.s51',
             'boot.r51', 'stub.r51', 'main.ihx', 'main.cdb')
    manifest = {'target': 'CC2530F256', 'flash_bytes_in_hex': len(image),
                'files_sha256': {f: hashlib.sha256((output/f).read_bytes()).hexdigest() for f in files}}
    (output/'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(f'Fixture globali generata: {output}; nessun accesso hardware.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        raise SystemExit(f'Errore: {exc}') from exc
