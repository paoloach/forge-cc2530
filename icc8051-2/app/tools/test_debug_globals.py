#!/usr/bin/env python3
"""Check supported GLOBAL metadata and that it is absent without --debug."""
import os
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parents[1]
COMPILER = HERE/'target/release/icc8051'
ASSEMBLER = ROOT/'a8051/app/target/release/a8051'
FLAGS = ['--core=plain', '--dptr=16,1', '--data_model=small', '--code_model=near', '-On']
SOURCE = '''#include "defs.h"
volatile unsigned char value;
signed char small;
signed int sval;
unsigned int uval;
signed long swide;
unsigned long wide;
float scalar;
unsigned short fromhdr;
static unsigned char hidden;
unsigned char array[2];
unsigned char *pointer;
extern unsigned char ext;
__sfr __no_init volatile unsigned char FLAG @ 0x91;
void main(void) { for (;;) {} }
'''


def main():
    with tempfile.TemporaryDirectory(prefix='icc-debug-globals-') as name:
        root = Path(name)
        (root/'defs.h').write_text('extern unsigned short fromhdr;\nunsigned char header_value;\n')
        (root/'main.c').write_text(SOURCE)
        debug, normal = root/'debug', root/'normal'
        debug.mkdir(); normal.mkdir()
        env = dict(os.environ, ICC8051_A8051=str(ASSEMBLER))
        for directory, extra in ((debug, ['--debug']), (normal, ['-lA', str(normal)])):
            subprocess.run([str(COMPILER), str(root/'main.c'), '-o', str(directory), *extra, *FLAGS],
                           env=env, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        lines = (debug/'main.r51.s51').read_text().splitlines()
        found = {}
        for line in lines:
            if line.startswith('// ICC8051-DEBUG-GLOBAL '):
                _, _, hex_name, type_code, size, hex_file = line.split()
                found[bytes.fromhex(hex_name).decode()] = (type_code, int(size), bytes.fromhex(hex_file).decode())
        main_file = str(root/'main.c')
        expected = {
            'header_value': ('SC:U', 1, str(root/'defs.h')),
            'fromhdr': ('SI:U', 2, main_file),
            'value': ('SC:U', 1, main_file),
            'small': ('SC:S', 1, main_file),
            'sval': ('SI:S', 2, main_file),
            'uval': ('SI:U', 2, main_file),
            'swide': ('SL:S', 4, main_file),
            'wide': ('SL:U', 4, main_file),
            'scalar': ('SF:S', 4, main_file),
        }
        if found != expected:
            raise AssertionError(f'global markers differ: {found!r} != {expected!r}')
        if 'ICC8051-DEBUG-GLOBAL' in (normal/'main.s51').read_text():
            raise AssertionError('global metadata emitted without --debug')
        def noncomments(path):
            return [line.rstrip() for line in path.read_text().splitlines()
                    if line.strip() and not line.lstrip().startswith('//')]
        if noncomments(debug/'main.r51.s51') != noncomments(normal/'main.s51'):
            raise AssertionError('debug global metadata changed assembler code')
        print('Debug globals: scalar types, file provenance, exclusions and code equivalence OK')


if __name__ == '__main__': main()
