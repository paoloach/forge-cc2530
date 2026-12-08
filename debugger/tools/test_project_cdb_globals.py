#!/usr/bin/env python3
"""Check global-scalar debug markers and records, then read/write them while stepping in s51."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cc2530_cdb import load_cdb  # noqa: E402
from cc2530_engine import Engine  # noqa: E402
from cc2530_target import S51Target  # noqa: E402
from cc2530_symbols import Symbols  # noqa: E402


root = Path(__file__).resolve().parents[2]
compiler = root / 'icc8051-2/app/target/release/icc8051'
assembler = root / 'a8051/app/target/release/a8051'
linker = root / 'xlink/app/target/release/xlink'
source = '''__no_init volatile unsigned char value; const unsigned char fixed = 3;
void main(void) {
 value = 1;
 value = 2;
 for (;;) {}
}
'''
boot = '''        NAME boot
        EXTERN main
        RSEG BOOT:CODE:ROOT(0)
        LJMP main
        END
'''
# These minimal stubs only make this test's non-returning function runnable
# in the simulator. They are not the project's production runtime.
stub = '''        NAME stub
        PUBLIC ?FUNC_ENTER_XDATA
        PUBLIC ?V0
        RSEG STUB:CODE:ROOT(0)
?FUNC_ENTER_XDATA:
        RET
        RSEG VDATA:DATA:ROOT(0)
?V0:
        DS 1
        END
'''


def expect_stop(event, file, line, address):
    got = (event.position.file, event.position.line, event.position.address)
    if got != (file, line, address):
        raise RuntimeError(f'arresto inatteso: {got}, atteso {(file, line, address)}')


def main():
    with tempfile.TemporaryDirectory(prefix='project-cdb-globals-') as name:
        path = Path(name)
        (path/'main.c').write_text(source)
        (path/'boot.s51').write_text(boot)
        (path/'stub.s51').write_text(stub)
        env = dict(os.environ, ICC8051_A8051=str(assembler))
        def run(cmd, **kwargs):
            return subprocess.run([str(x) for x in cmd], check=True, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, timeout=30, **kwargs)
        run([compiler, path/'main.c', '-o', path, '--debug', '--core=plain', '--dptr=16,1',
             '--data_model=small', '--code_model=near', '--no_inline', '--no_cross_call', '-On'], env=env)
        sidecar = (path/'main.r51.s51').read_text()
        if 'ICC8051-DEBUG-GLOBAL 76616c7565 ' not in sidecar:
            raise RuntimeError('missing variable debug marker')
        if 'ICC8051-DEBUG-GLOBAL 6669786564 ' in sidecar:
            raise RuntimeError('const scalar must not get a misleading debug marker')
        for name in ('boot', 'stub'):
            run([assembler, path/f'{name}.s51', '-o', path/f'{name}.r51', '-S'])
        run([linker, path/'boot.r51', path/'main.r51', path/'stub.r51',
             '-Z(CODE)BOOT=0-2', '-Z(CODE)NEAR_CODE=100-1ff', '-Z(CODE)STUB=200-2ff',
             '-Z(XDATA)XDATA_N=100-1ff', '-Z(DATA)VDATA=20-7f', '-Fintel-extended',
             '-o', path/'main.ihx', '--cdb', path/'main.cdb'])
        cdb = (path/'main.cdb').read_text()
        for expected in ('S:G$value$0_0$0({1}SC:U),F,0,0\n', 'L:G$value$0_0$0:100\n',
                         'L:C$main.c$3$1_0$2:105\n', 'L:C$main.c$4$1_0$2:10C\n'):
            if expected not in cdb:
                raise RuntimeError(f'missing CDB record: {expected!r}')
        if cdb.count('L:C$main.c$3$') != 1 or cdb.count('L:C$main.c$4$') != 1:
            raise RuntimeError('a source statement was mapped to more than its first instruction')
        with S51Target(path/'main.ihx', timeout=20).open() as target:
            engine = Engine(load_cdb(path/'main.cdb'), target)
            symbols = Symbols(engine.cdb, engine)

            def expect_value(value):
                got = (symbols.read_variable('value').value, target.read('xdata', 0x100, 1))
                if got != (value, bytes([value])):
                    raise RuntimeError(f'globale inattesa: {got}, attesa {value}')
            engine.break_function('main')
            expect_stop(engine.run(), 'main.c', 3, 0x105)
            expect_stop(engine.step(), 'main.c', 4, 0x10C)
            expect_value(1)
            if not symbols.write_variable('value', 7).verified:
                raise RuntimeError('scrittura non verificata')
            expect_value(7)
            engine.step()
            expect_value(2)
        print('CDB del progetto: passi, lettura e scrittura della globale XDATA in simulatore OK')


if __name__ == '__main__':
    main()
