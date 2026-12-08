#!/usr/bin/env python3
"""Build a minimal source fixture with an XDATA-stack local; run MCP/s51."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[2]
cc = root/'icc8051-2/app/target/release/icc8051'
asr = root/'a8051/app/target/release/a8051'
link = root/'xlink/app/target/release/xlink'

def main():
    with tempfile.TemporaryDirectory(prefix='cdb-frame-') as name:
        d=Path(name)
        (d/'main.c').write_text('''__no_init unsigned int __xdata *ptr;
void main(void) {
 unsigned int local = 0x4567;
 ptr = &local;
 __asm("NOP");
 for (;;) {}
}
''')
        (d/'boot.s51').write_text(''' NAME boot
 EXTERN main
 EXTERN ?XSP
 RSEG BOOT:CODE:ROOT(0)
 MOV ?XSP,#0x80
 MOV ?XSP+1,#0x01
 LJMP main
 END
''')
        (d/'stub.s51').write_text(''' NAME stub
 PUBLIC ?FUNC_ENTER_XDATA
 PUBLIC ?ALLOC_XSTACK8
 PUBLIC ?XSTACK_DISP0_8
 PUBLIC ?XSP
 PUBLIC ?V0
 RSEG STUB:CODE:ROOT(0)
?FUNC_ENTER_XDATA:
 RET
?ALLOC_XSTACK8:
 ADD A,?XSP
 MOV ?XSP,A
 MOV A,?XSP+1
 ADDC A,#0xff
 MOV ?XSP+1,A
 RET
?XSTACK_DISP0_8:
 ADD A,?XSP
 MOV DPL,A
 CLR A
 ADDC A,?XSP+1
 MOV DPH,A
 RET
 RSEG VDATA:DATA:ROOT(0)
?XSP:
 DS 2
?V0:
 DS 1
 END
''')
        env=dict(os.environ,ICC8051_A8051=str(asr))
        def run(cmd):
            p=subprocess.run([str(x) for x in cmd],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=45,env=env)
            if p.returncode: raise RuntimeError(p.stdout.decode(errors='replace'))
            return p.stdout.decode(errors='replace')
        run([cc,d/'main.c','-o',d,'--debug','--core=plain','--dptr=16,1','--data_model=small','--code_model=near','--nr_virtual_regs','16','--no_inline','--no_cross_call','-On'])
        for n in ('boot','stub'): run([asr,d/f'{n}.s51','-o',d/f'{n}.r51','-S'])
        run([link,d/'boot.r51',d/'main.r51',d/'stub.r51','-Z(CODE)BOOT=0-ff','-Z(CODE)NEAR_CODE=100-2ff','-Z(CODE)STUB=300-3ff','-Z(XDATA)XDATA_N=100-1ff','-Z(DATA)VDATA=20-7f','-Fintel-extended','-o',d/'main.ihx','--cdb',d/'main.cdb'])
        cdb=(d/'main.cdb').read_text()
        if '#ICC8051-LOCAL-XSTACK main main local SI:U ' not in cdb:
            raise RuntimeError('missing XSTACK local metadata:\n'+cdb)
        print(run([root/'debugger/.venv-mcp/bin/python',root/'debugger/tools/test_mcp_frame_fixture.py',d]))

if __name__ == '__main__': main()
