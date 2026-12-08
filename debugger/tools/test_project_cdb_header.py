#!/usr/bin/env python3
"""Exercise included-header source lines with the project CDB and Engine + s51."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cc2530_cdb import load_cdb  # noqa: E402
from cc2530_engine import Engine  # noqa: E402
from cc2530_target import S51Target  # noqa: E402


root = Path(__file__).resolve().parents[2]
compiler = root / 'icc8051-2/app/target/release/icc8051'
assembler = root / 'a8051/app/target/release/a8051'
linker = root / 'xlink/app/target/release/xlink'
flags = ['--debug', '--core=plain', '--dptr=16,1', '--data_model=small',
         '--code_model=near', '--no_inline', '--no_cross_call', '-On']
program = 'void main(void) {\n#include "body.h"\n for (;;) {}\n}\n'
header = '__asm("NOP");\n__asm("NOP");\n'
boot = '''        NAME boot
        EXTERN main
        RSEG BOOT:CODE:ROOT(0)
        LJMP main
        END
'''


def expect_stop(event, file, line, address):
    got = (event.position.file, event.position.line, event.position.address)
    if got != (file, line, address):
        raise RuntimeError(f'arresto inatteso: {got}, atteso {(file, line, address)}')


def main():
    with tempfile.TemporaryDirectory(prefix='project-cdb-header-') as name:
        path = Path(name)
        (path/'main.c').write_text(program, encoding='ascii')
        (path/'body.h').write_text(header, encoding='ascii')
        (path/'boot.s51').write_text(boot, encoding='ascii')
        env = dict(os.environ, ICC8051_A8051=str(assembler))
        def run(cmd, **kwargs):
            return subprocess.run([str(x) for x in cmd], check=True, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, timeout=30, **kwargs)
        run([compiler, path/'main.c', '-o', path, *flags], env=env)
        run([assembler, path/'boot.s51', '-o', path/'boot.r51', '-S'])
        run([linker, path/'boot.r51', path/'main.r51', '-Z(CODE)BOOT=0-2',
             '-Z(CODE)NEAR_CODE=100-7fff', '-Fintel-extended', '-o', path/'main.ihx',
             '--cdb', path/'main.cdb'])
        cdb = (path/'main.cdb').read_text(encoding='ascii')
        for expected in ('M:main\n', 'L:G$main$0$0:100\n',
                         'L:C$body.h$1$1_0$2:100\n', 'L:C$body.h$2$1_0$2:101\n',
                         'L:C$main.c$3$1_0$2:102\n'):
            if expected not in cdb:
                raise RuntimeError(f'missing CDB record: {expected!r}')
        # NOP, NOP, SJMP -2: the source records above must name these final bytes.
        if ':04010000000080FE7D\n' not in (path/'main.ihx').read_text(encoding='ascii'):
            raise RuntimeError('unexpected final instruction bytes in Intel HEX')
        with S51Target(path/'main.ihx', timeout=20).open() as target:
            engine = Engine(load_cdb(path/'main.cdb'), target)
            breakpoint_ = engine.break_line('body.h', 1)
            if breakpoint_.addresses != (0x100,):
                raise RuntimeError(f'breakpoint in header inatteso: {breakpoint_.addresses}')
            expect_stop(engine.run(), 'body.h', 1, 0x100)
            expect_stop(engine.step(), 'body.h', 2, 0x101)
            expect_stop(engine.step(), 'main.c', 3, 0x102)
        print('Header incluso: file, breakpoint, passo C e indirizzi finali in s51: OK')


if __name__ == '__main__':
    main()
