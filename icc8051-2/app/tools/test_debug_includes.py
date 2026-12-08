#!/usr/bin/env python3
"""Check included-file debug provenance without changing generated code."""
import os
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parents[1]
COMPILER = HERE / 'target/release/icc8051'
ASSEMBLER = ROOT / 'a8051/app/target/release/a8051'
FLAGS = ['--core=plain', '--dptr=16,1', '--data_model=small', '--code_model=near']


def executable_text(path):
    return [line.rstrip() for line in path.read_text().splitlines()
            if line.strip() and not line.lstrip().startswith('//')]


def main():
    with tempfile.TemporaryDirectory(prefix='icc-debug-includes-') as name:
        root = Path(name)
        (root/'helper.h').write_text('void helper(void) {\n __asm("NOP");\n}\n')
        (root/'body.h').write_text('__asm("NOP");\n')
        (root/'main.c').write_text('#include "helper.h"\nvoid main(void) {\n#include "body.h"\n __asm("NOP");\n for (;;) {}\n}\n')
        env = dict(os.environ, ICC8051_A8051=str(ASSEMBLER))
        for opt in ('-On', '-Ohz'):
            debug, normal = root / ('debug'+opt), root / ('normal'+opt)
            debug.mkdir(); normal.mkdir()
            for directory, extra in ((debug, ['--debug']), (normal, ['-lA', str(normal)])):
                subprocess.run([str(COMPILER), str(root/'main.c'), '-o', str(directory),
                                *extra, *FLAGS, opt], env=env, check=True,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
            s51 = debug/'main.r51.s51'
            if executable_text(s51) != executable_text(normal/'main.s51'):
                raise AssertionError(f'--debug changed assembler instructions/directives at {opt}')
            if opt != '-On':
                continue
            current_file = None
            current_line = None
            locations = []
            for line in s51.read_text().splitlines():
                text = line.strip()
                if text.startswith('// ICC8051-DEBUG-FILE '):
                    current_file = bytes.fromhex(text.split()[-1]).decode('utf-8')
                elif text.startswith('// ICC8051-DEBUG-LINE '):
                    current_line = int(text.split()[-1])
                elif text == 'NOP':
                    locations.append((Path(current_file).name, current_line))
            expected = [('helper.h', 2), ('body.h', 1), ('main.c', 4)]
            if locations != expected:
                raise AssertionError(f'wrong included-file locations: {locations!r}, expected {expected!r}')
        print('Debug include provenance and unchanged assembler (-On, -Ohz): OK')


if __name__ == '__main__':
    main()
