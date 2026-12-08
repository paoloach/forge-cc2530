#!/usr/bin/env python3
"""Check that a banked function's CDB exit is its LJMP, not the next byte."""
import os
import subprocess
import tempfile
from pathlib import Path
from build_cc2530_source_fixture import load_hex

ROOT = Path(__file__).resolve().parents[2]
compiler = ROOT / 'icc8051-2/app/target/release/icc8051'
assembler = ROOT / 'a8051/app/target/release/a8051'
linker = ROOT / 'xlink/app/target/release/xlink'


def main():
    with tempfile.TemporaryDirectory(prefix='cdb-banked-return-') as name:
        path = Path(name)
        (path / 'sample.c').write_text('void sample(void) {\n __asm("NOP");\n}\n')
        (path / 'boot.s51').write_text(' NAME boot\n PUBLIC ?BRET\n PUBLIC ?BDISPATCH\n'
                                      ' EXTERN sample\n RSEG BOOT:CODE:ROOT(0)\n'
                                      ' LJMP sample\n?BRET:\n RET\n?BDISPATCH:\n RET\n END\n')
        env = dict(os.environ, ICC8051_A8051=str(assembler))
        def run(*args):
            subprocess.run([str(x) for x in args], check=True, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, env=env, timeout=30)
        run(compiler, path/'sample.c', '--debug', '--core=plain', '--dptr=16,1',
            '--data_model=small', '--code_model=banked', '--no_inline',
            '--no_cross_call', '-On', '-o', path)
        sidecar = (path/'sample.r51.s51').read_text()
        assert '// ICC8051-DEBUG-RETURN\n        LJMP      ?BRET\n' in sidecar
        run(assembler, path/'boot.s51', '-o', path/'boot.r51', '-S')
        run(linker, path/'boot.r51', path/'sample.r51', '-Z(CODE)BOOT=0-ff',
            '-Z(CODE)BANKED_CODE=100-7fff', '-Z(CODE)BANK_RELAYS=8000-ffff',
            '-Fintel-extended', '-o', path/'main.ihx', '--cdb', path/'main.cdb')
        cdb = (path/'main.cdb').read_text()
        image = load_hex(path/'main.ihx')
        assert 'L:G$sample$0$0:100\n' in cdb
        assert 'L:XG$sample$0$0:101\n' in cdb
        assert image[0x100] == 0x00 and image[0x101] == 0x02
        print('Banked return: marker, CDB e opcode LJMP verificati; nessun accesso hardware.')


if __name__ == '__main__':
    main()
