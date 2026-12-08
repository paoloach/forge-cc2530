#!/usr/bin/env python3
"""Check that debug UBROF points at an existing assembler source sidecar."""
import os
import subprocess
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[2]
compiler = root / 'icc8051-2/app/target/release/icc8051'
assembler = root / 'a8051/app/target/release/a8051'
flags = ['--core=plain', '--dptr=16,1', '--data_model=large',
         '--code_model=banked', '--calling_convention=xdata_reentrant',
         '--place_constants=data_rom', '--nr_virtual_regs', '16']
with tempfile.TemporaryDirectory(prefix='icc-debug-') as name:
    path = Path(name)
    source = path / 'sample.c'
    source.write_text('volatile unsigned char value;\nvoid main(void) {\n value = 1;\n}\n')
    env = dict(os.environ, ICC8051_A8051=str(assembler))
    debug = path / 'debug'
    normal = path / 'normal'
    debug.mkdir()
    normal.mkdir()
    for out, extra in ((debug, ['--debug']), (normal, [])):
        subprocess.run([str(compiler), str(source), '-o', str(out), *extra, *flags],
                       env=env, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    sidecar = debug / 'sample.r51.s51'
    assert sidecar.is_file(), 'debug assembler sidecar missing'
    result = subprocess.run([str(assembler), '--dump-ubrof', str(debug / 'sample.r51')],
                            check=True, stdout=subprocess.PIPE, text=True).stdout
    assert f"'{sidecar}'" in result and 'src_stat' in result, 'UBROF reference missing'
    content = sidecar.read_text()
    assert 'value = 1' in content, 'C source annotation missing'
    assert '// ICC8051-DEBUG-FILE ' + str(source).encode().hex() in content
    assert '// ICC8051-DEBUG-LINE 3' in content
    assert not (normal / 'sample.r51.s51').exists(), 'sidecar generated without --debug'
    print('ICC debug: UBROF references a retained assembler sidecar; non-debug unchanged.')
