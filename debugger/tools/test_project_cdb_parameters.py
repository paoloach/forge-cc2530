#!/usr/bin/env python3
"""Build and exercise an unoptimized function with parameters using MCP/s51."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path
root=Path(__file__).resolve().parents[2]
cc=root/'icc8051-2/app/target/release/icc8051'
asr=root/'a8051/app/target/release/a8051'
link=root/'xlink/app/target/release/xlink'

def main():
    with tempfile.TemporaryDirectory(prefix='cdb-params-') as name:
        d=Path(name)
        (d/'unit.c').write_text('''__no_init volatile unsigned char result;
void target(unsigned char one, unsigned int two, unsigned char three, unsigned char unused, unsigned int five) {
 result = one;
 result = two;
 result = three;
 result = five;
 for (;;) {}
}
''')
        (d/'boot.s51').write_text(''' NAME boot
 EXTERN target
 EXTERN ?XSP
 RSEG BOOT:CODE:ROOT(0)
 MOV ?XSP,#0x80
 MOV ?XSP+1,#0x01
 MOV DPTR,#0x0180
 MOV A,#0x78
 MOVX @DPTR,A
 INC DPTR
 MOV A,#0x56
 MOVX @DPTR,A
 MOV R1,#0x2a
 MOV R2,#0x34
 MOV R3,#0x12
 MOV R4,#0x56
 LJMP target
 END
''')
        vregs=''.join(f' PUBLIC ?V{i}\n' for i in range(16))
        vdata=''.join(f'?V{i}:\n DS 1\n' for i in range(16))
        (d/'stub.s51').write_text(''' NAME stub
 PUBLIC ?FUNC_ENTER_XDATA
 PUBLIC ?XSTACK_DISP0_8
 PUBLIC ?XSP
'''+vregs+''' RSEG STUB:CODE:ROOT(0)
?FUNC_ENTER_XDATA:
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
'''+vdata+' END\n')
        env=dict(os.environ,ICC8051_A8051=str(asr))
        def run(cmd):
            p=subprocess.run([str(x) for x in cmd],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=45,env=env)
            if p.returncode: raise RuntimeError(p.stdout.decode(errors='replace'))
            return p.stdout.decode(errors='replace')
        run([cc,d/'unit.c','-o',d,'--debug','--core=plain','--dptr=16,1','--data_model=small','--code_model=near','--nr_virtual_regs','16','--no_inline','--no_cross_call','-On'])
        for n in ('boot','stub'): run([asr,d/f'{n}.s51','-o',d/f'{n}.r51','-S'])
        run([link,d/'boot.r51',d/'unit.r51',d/'stub.r51','-Z(CODE)BOOT=0-ff','-Z(CODE)NEAR_CODE=100-2ff','-Z(CODE)STUB=300-3ff','-Z(XDATA)XDATA_N=100-1ff','-Z(DATA)VDATA=20-7f','-Fintel-extended','-o',d/'unit.ihx','--cdb',d/'unit.cdb'])
        cdb=(d/'unit.cdb').read_text()
        for name in ('one','two','three'):
            if f'#ICC8051-LOCAL unit target {name} ' not in cdb:
                raise RuntimeError('missing parameter marker '+name+':\n'+cdb)
        if '#ICC8051-LOCAL unit target unused ' in cdb:
            raise RuntimeError('unused parameter must not be assigned a bogus location')
        if '#ICC8051-LOCAL-XSTACK unit target five SI:U ' not in cdb:
            raise RuntimeError('missing incoming stack parameter marker:\n'+cdb)
        print(run([root/'debugger/.venv-mcp/bin/python',root/'debugger/tools/test_mcp_parameter_fixture.py',d]))

if __name__ == '__main__': main()
