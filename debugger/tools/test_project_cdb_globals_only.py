#!/usr/bin/env python3
"""Check optimized globals-only module, CDB addresses, and symbolic reads."""
import os
import re
import sys
import subprocess
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[2]
compiler = root/'icc8051-2/app/target/release/icc8051'
assembler = root/'a8051/app/target/release/a8051'
linker = root/'xlink/app/target/release/xlink'

def main():
    with tempfile.TemporaryDirectory(prefix='globals-only-') as name:
        d = Path(name)
        (d/'main.c').write_text('extern volatile unsigned char value;\nextern volatile unsigned int wide;\nvoid main(void) {\n value = 1;\n value = 2;\n wide = 0x1234;\n for (;;) {}\n}\n')
        (d/'data.c').write_text('__no_init volatile unsigned char value;\n__no_init volatile unsigned int wide;\nunsigned char twice(unsigned char x) { return x+x; }\n')
        (d/'boot.s51').write_text(' NAME boot\n EXTERN main\n RSEG BOOT:CODE:ROOT(0)\n LJMP main\n END\n')
        (d/'stub.s51').write_text(' NAME stub\n PUBLIC ?FUNC_ENTER_XDATA\n PUBLIC ?V0\n RSEG STUB:CODE:ROOT(0)\n?FUNC_ENTER_XDATA:\n RET\n RSEG VDATA:DATA:ROOT(0)\n?V0:\n DS 1\n END\n')
        env=dict(os.environ,ICC8051_A8051=str(assembler))
        def run(cmd):
            subprocess.run([str(x) for x in cmd],check=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=30,env=env)
        common=['--core=plain','--dptr=16,1','--data_model=small','--code_model=near','--no_inline','--no_cross_call']
        run([compiler,d/'main.c','-o',d,'--debug','-On',*common])
        run([compiler,d/'data.c','-o',d,'--debug-globals-only','-Ohz',*common])
        sidecar=(d/'data.r51.s51').read_text()
        assert 'ICC8051-DEBUG-GLOBAL 76616c7565 ' in sidecar
        for marker in ('ICC8051-DEBUG-FUNCTION','ICC8051-DEBUG-LINE','ICC8051-DEBUG-RETURN'):
            assert marker not in sidecar, marker
        for n in ('boot','stub'): run([assembler,d/f'{n}.s51','-o',d/f'{n}.r51','-S'])
        run([linker,d/'boot.r51',d/'main.r51',d/'data.r51',d/'stub.r51',
             '-Z(CODE)BOOT=0-2','-Z(CODE)NEAR_CODE=100-1ff','-Z(CODE)STUB=200-2ff',
             '-Z(XDATA)XDATA_N=100-1ff','-Z(DATA)VDATA=20-7f','-Fintel-extended',
             '-o',d/'main.ihx','--cdb',d/'main.cdb'])
        cdb=(d/'main.cdb').read_text()
        assert 'M:data\n' in cdb and 'S:G$value$0_0$0({1}SC:U),F,0,0\n' in cdb
        assert 'L:G$value$0_0$0:100\n' in cdb and '$twice$' not in cdb
        assert 'S:G$wide$0_0$0({2}SI:U),F,0,0\n' in cdb
        wide_address = int(re.search(r'L:G\$wide\$0_0\$0:([0-9A-F]+)', cdb).group(1), 16)
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from cc2530_cdb import load_cdb
        from cc2530_engine import Engine
        from cc2530_symbols import Symbols
        from cc2530_target import S51Target
        with S51Target(d/'main.ihx', timeout=20).open() as target:
            engine = Engine(load_cdb(d/'main.cdb'), target)
            symbols = Symbols(engine.cdb, engine)
            engine.break_function('main')
            assert engine.run().position.function == 'main'
            engine.step()
            assert symbols.read_variable('value').value == 1
            engine.step()
            assert symbols.read_variable('value').value == 2
            engine.step()
            assert symbols.read_variable('wide').value == 0x1234
            assert target.read('xdata', wide_address, 2) == bytes([0x34, 0x12])
            assert symbols.write_variable('wide', 22136).verified
            assert symbols.read_variable('wide').value == 22136
            assert target.read('xdata', wide_address, 2) == bytes([0x78, 0x56])
        print('Globals-only optimized module: marker, CDB and Engine/Symbols/s51 symbolic 8/16-bit values OK')

if __name__ == '__main__': main()
