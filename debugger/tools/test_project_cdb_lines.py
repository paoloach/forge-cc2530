#!/usr/bin/env python3
"""Compile/link a project CDB (also optimized, and a corrupted marker) and step it with Engine + s51."""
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
program = 'void main(void) {\n __asm("NOP");\n __asm("NOP");\n for (;;) {}\n}\n'
boot = '        NAME boot\n        EXTERN main\n        RSEG BOOT:CODE:ROOT(0)\n        LJMP main\n        END\n'


def expect_stop(event, file, line, address):
    got = (event.position.file, event.position.line, event.position.address)
    if got != (file, line, address):
        raise RuntimeError(f'arresto inatteso: {got}, atteso {(file, line, address)}')


def main():
    with tempfile.TemporaryDirectory(prefix='project-cdb-') as name:
        path = Path(name)
        (path/'main.c').write_text(program)
        (path/'boot.s51').write_text(boot)
        env = dict(os.environ, ICC8051_A8051=str(assembler))
        def run(cmd, **kwargs):
            return subprocess.run([str(x) for x in cmd], check=True, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, timeout=30, **kwargs)
        run([compiler, path/'main.c', '-o', path, *flags], env=env)
        run([assembler, path/'boot.s51', '-o', path/'boot.r51', '-S'])
        linkargs = [linker, path/'boot.r51', path/'main.r51', '-Z(CODE)BOOT=0-2',
                    '-Z(CODE)NEAR_CODE=100-7fff', '-Fintel-extended', '-o', path/'main.ihx',
                    '--cdb', path/'main.cdb']
        run(linkargs)
        # Optimized code is described too (best-effort lines); the link must succeed and
        # the code must not depend on the debug metadata.
        optimized = path / 'optimized'
        optimized.mkdir()
        run([compiler, path/'main.c', '-o', optimized, '--debug', '--core=plain',
             '--dptr=16,1', '--data_model=small', '--code_model=near', '-Oh'], env=env)
        run([linker, path/'boot.r51', optimized/'main.r51', '-Z(CODE)BOOT=0-2',
             '-Z(CODE)NEAR_CODE=100-7fff', '-Fintel-extended', '-o', optimized/'main.ihx',
             '--cdb', optimized/'main.cdb'])
        optimized_cdb = (optimized/'main.cdb').read_text()
        for expected in ('M:main\n', 'F:G$main$0_0$0', 'L:G$main$0$0:', 'L:C$main.c$'):
            if expected not in optimized_cdb:
                raise RuntimeError(f'missing optimized CDB record: {expected!r}')
        # Negative: a corrupted marker must still stop the link (no silent bad metadata).
        sidecar_path = optimized/'main.r51.s51'
        sidecar = sidecar_path.read_text()
        sidecar_path.write_text(sidecar.replace('// ICC8051-DEBUG-LINE ', '// ICC8051-DEBUG-LINE x', 1))
        rejected = subprocess.run([str(linker), str(path/'boot.r51'), str(optimized/'main.r51'),
                                   '-Z(CODE)BOOT=0-2', '-Z(CODE)NEAR_CODE=100-7fff',
                                   '-Fintel-extended', '-o', str(optimized/'bad.ihx'),
                                   '--cdb', str(optimized/'bad.cdb')], stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, timeout=30)
        sidecar_path.write_text(sidecar)
        if rejected.returncode == 0 or (optimized/'bad.cdb').exists():
            raise RuntimeError('corrupted debug marker was not rejected')
        cdb = (path/'main.cdb').read_text()
        for expected in ('M:main\n', 'L:G$main$0$0:100\n',
                         'L:C$main.c$2$1_0$2:100\n', 'L:C$main.c$3$1_0$2:101\n'):
            if expected not in cdb:
                raise RuntimeError(f'missing CDB record: {expected!r}')
        with S51Target(path/'main.ihx', timeout=20).open() as target:
            engine = Engine(load_cdb(path/'main.cdb'), target)
            engine.break_function('main')
            expect_stop(engine.run(), 'main.c', 2, 0x100)
            expect_stop(engine.step(), 'main.c', 3, 0x101)
            expect_stop(engine.step(), 'main.c', 4, 0x102)
        print('Compilatore, linker, CDB e passi sorgente in simulatore: OK')


if __name__ == '__main__':
    main()
