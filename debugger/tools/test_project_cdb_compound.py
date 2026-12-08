#!/usr/bin/env python3
"""Check compiler CDB arrays and RAM pointers with the MCP server and s51 (no sdcdb)."""
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[2]
cc = root/'icc8051-2/app/target/release/icc8051'
asr = root/'a8051/app/target/release/a8051'
link = root/'xlink/app/target/release/xlink'

def main():
    with tempfile.TemporaryDirectory(prefix='cdb-compound-') as name:
        d = Path(name)
        (d/'main.c').write_text('''struct Sample { unsigned char a; signed int b; unsigned long c; signed char d; }; struct WithArray { unsigned char a[2]; }; struct WithPointer { unsigned char *p; }; struct Inner { unsigned char x; }; struct Nested { struct Inner inner; unsigned char y; }; union Union { unsigned char a; unsigned int b; }; __no_init volatile struct Sample state; __no_init __data struct Sample data_state; __no_init __idata struct Sample idata_state; __no_init struct WithArray with_array; __no_init struct WithPointer with_pointer; __no_init struct Nested nested; __no_init union Union union_value; __no_init volatile unsigned char bytes[4];
__no_init unsigned char __xdata *ptr; __no_init volatile unsigned char matrix[2][3]; __no_init unsigned char __data *dptr; __no_init unsigned char __idata *iptr; __no_init unsigned char __generic *gptr; __no_init unsigned char __generic *gdata; __no_init unsigned char __generic *gcode; __no_init unsigned char __generic *gunknown; __no_init unsigned char __idata small[2];
void main(void) {
 unsigned char local = 17; unsigned int wide = 0x1234; unsigned long big = 0x12345678UL; signed char negative = -3; { volatile unsigned char inner = 7; bytes[0] = inner; }
 bytes[0] = local;
 if (wide) bytes[1] = 34;
 if (big) bytes[2] = 51; matrix[1][2] = 77;
 if (negative < 0) bytes[3] = 68; dptr = (unsigned char __data *)0x20; iptr = (unsigned char __idata *)0x20; small[0] = 0x55; small[1] = 0x66;
 state.a = 0x11; state.b = -0x1234; state.c = 0x89abcdefUL; state.d = -5; data_state.a = 0x22; data_state.b = 0x1234; data_state.c = 0x12345678UL; data_state.d = 7; idata_state.a = 0x33; idata_state.b = -2; idata_state.c = 4; idata_state.d = -8; ptr = (unsigned char __xdata *)bytes; gptr = (unsigned char __generic *)ptr; gdata = (unsigned char __generic *)dptr; gcode = (unsigned char __generic *)main; gunknown = (unsigned char __generic *)dptr; ((unsigned char __xdata *)&gunknown)[2] = 0xff;
 for (;;) {}
}
''')
        (d/'boot.s51').write_text(' NAME boot\n EXTERN main\n RSEG BOOT:CODE:ROOT(0)\n LJMP main\n END\n')
        # Same instructions as the IAR runtime routine ?XSTORE_R2345 (iar_long.s51): store R2..R5 to XDATA at DPTR.
        xstore = '?XSTORE_R2345:\n MOV A,R2\n MOVX @DPTR,A\n INC DPTR\n MOV A,R3\n MOVX @DPTR,A\n INC DPTR\n MOV A,R4\n MOVX @DPTR,A\n INC DPTR\n MOV A,R5\n MOVX @DPTR,A\n RET\n'
        vregs = ''.join(f' PUBLIC ?V{i}\n' for i in range(16))
        vreg_data = ''.join(f'?V{i}:\n DS 1\n' for i in range(16))
        (d/'stub.s51').write_text(' NAME stub\n PUBLIC ?FUNC_ENTER_XDATA\n PUBLIC ?XSTORE_R2345\n' + vregs + ' RSEG STUB:CODE:ROOT(0)\n?FUNC_ENTER_XDATA:\n RET\n' + xstore + ' RSEG VDATA:DATA:ROOT(0)\n' + vreg_data + ' END\n')
        env=dict(os.environ,ICC8051_A8051=str(asr))
        def run(cmd):
            p=subprocess.run([str(x) for x in cmd],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=30,env=env)
            if p.returncode: raise RuntimeError(p.stdout.decode(errors='replace'))
        run([cc,d/'main.c','-o',d,'--debug','--core=plain','--dptr=16,1','--data_model=small','--code_model=near','--nr_virtual_regs','16','--no_inline','--no_cross_call','-On'])
        for n in ('boot','stub'): run([asr,d/f'{n}.s51','-o',d/f'{n}.r51','-S'])
        run([link,d/'boot.r51',d/'main.r51',d/'stub.r51','-Z(CODE)BOOT=0-2','-Z(CODE)NEAR_CODE=100-2ff','-Z(CODE)STUB=300-3ff','-Z(XDATA)XDATA_N=100-1ff','-Z(DATA)VDATA=20-3f','-Z(IDATA)IDATA_N=40-5f','-Z(DATA)DATA_N=60-7f','-Fintel-extended','-o',d/'main.ihx','--cdb',d/'main.cdb'])
        cdb=(d/'main.cdb').read_text()
        if '#ICC8051-LOCAL main main local SC:U ' not in cdb or '#ICC8051-LOCAL main main inner ' in cdb:
            raise RuntimeError('local scope metadata is incorrect: '+cdb)
        for marker in (' wide SI:U ', ' big SL:U ', ' negative SC:S '):
            if marker not in cdb: raise RuntimeError('missing local marker: '+marker+'\n'+cdb)
        for item in ('S:G$bytes$0_0$0({4}DA4d,SC:U),F,0,0', 'S:G$ptr$0_0$0({2}DX,SC:U),F,0,0', 'S:G$matrix$0_0$0({6}DA2d,DA3d,SC:U),F,0,0', 'S:G$dptr$0_0$0({1}DD,SC:U),F,0,0', 'S:G$iptr$0_0$0({1}DI,SC:U),F,0,0', 'S:G$gptr$0_0$0({3}DG,SC:U),F,0,0', 'S:G$gdata$0_0$0({3}DG,SC:U),F,0,0', 'S:G$gcode$0_0$0({3}DG,SC:U),F,0,0', 'S:G$gunknown$0_0$0({3}DG,SC:U),F,0,0'):
            if item not in cdb: raise RuntimeError('missing CDB record: '+item+'\n'+cdb)
        run([root/'debugger/.venv-mcp/bin/python', root/'debugger/tools/test_mcp_compound_fixture.py', d])
        print('MCP array, pointer and local tools checked with a real client and s51')

if __name__ == '__main__': main()
