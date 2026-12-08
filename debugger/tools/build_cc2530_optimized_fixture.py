#!/usr/bin/env python3
"""Build the optimized (-Ohz, inlining and outlining on) CC2530 debug fixture.

Usa le stesse opzioni, lo stesso file xcl e lo stesso cstartup TI di GenericApp, con il
runtime libero del repository (`runtime/`); nessun file IAR è incorporato né richiesto.
Nessun accesso hardware.

Il runtime si sceglie con variabili d'ambiente (tutte facoltative):
    CC8051_RUNTIME_ROOT     directory base (default: <repo>/runtime)
    CC8051_RUNTIME_INC      directory degli header (default: <root>/inc)
    CC8051_RUNTIME_LIB      libreria del runtime (default: <root>/lib/clib-pli-blxd.r51)
    CC8051_BANKED_SUPPORT   supporto banked (default: <root>/src/banked_cc2530.s51)
    CC8051_RUNTIME_MAP_NEEDLES  simboli attesi nella mappa, separati da virgola
                                (default: ?RESET_XSP; vuoto = nessun controllo)

I percorsi degli strumenti si scelgono con gli stessi nomi di runtime/build.sh:
    ICC8051                 compilatore (default: <repo>/icc8051-2/app/target/release/icc8051)
    ICC8051_A8051           assembler (default: <repo>/a8051/app/target/release/a8051)
    XLINK                   linker (default: <repo>/xlink/app/target/release/xlink)
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from build_cc2530_source_fixture import load_hex

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).resolve().parents[1] / 'fixtures/cc2530_optimized_smoke'
ZSTACK = Path(os.environ.get('ZSTACK_ROOT') or Path.home() / 'Z-Stack 3.0.2') / 'Projects' / 'zstack'

DEFAULT_MAP_NEEDLES = ('?RESET_XSP',)


def runtime_paths():
    """Return (inc, lib, banked) of the free runtime; fail fast when it is missing."""
    root = Path(os.environ.get('CC8051_RUNTIME_ROOT') or ROOT / 'runtime').expanduser()
    inc = Path(os.environ.get('CC8051_RUNTIME_INC') or root / 'inc').expanduser()
    lib = Path(os.environ.get('CC8051_RUNTIME_LIB') or root / 'lib' / 'clib-pli-blxd.r51').expanduser()
    banked = Path(os.environ.get('CC8051_BANKED_SUPPORT') or root / 'src' / 'banked_cc2530.s51').expanduser()
    wanted = (('CC8051_RUNTIME_INC', inc), ('CC8051_RUNTIME_LIB', lib), ('CC8051_BANKED_SUPPORT', banked))
    missing = [f'{name}={path}' for name, path in wanted if not path.exists()]
    if missing:
        raise RuntimeError('runtime libero mancante: ' + '; '.join(missing)
                           + ' — impostare CC8051_RUNTIME_ROOT (default '
                           + f'{ROOT / "runtime"}'
                           + ') o le singole variabili; nessun file IAR è incorporato')
    return inc, lib, banked


def inc_dirs(inc):
    """Header directories of the runtime: <inc> and, when present, <inc>/clib."""
    return [p for p in (inc, inc / 'clib') if p.is_dir()]


def map_needles():
    if 'CC8051_RUNTIME_MAP_NEEDLES' not in os.environ:
        return DEFAULT_MAP_NEEDLES
    return tuple(n.strip() for n in os.environ['CC8051_RUNTIME_MAP_NEEDLES'].split(',') if n.strip())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output_dir', type=Path)
    parser.add_argument('--zstack-projects', type=Path, default=ZSTACK)
    parser.add_argument('--no-debug', action='store_true', help='senza --debug e senza CDB (per confrontare l\'HEX)')
    args = parser.parse_args()
    inc, lib, banked = runtime_paths()
    dirs = inc_dirs(inc)
    out = args.output_dir.absolute()
    out.mkdir(exist_ok=False)
    shutil.copyfile(FIXTURE / 'main.c', out / 'main.c')
    shutil.copyfile(FIXTURE / 'defs.h', out / 'defs.h')
    cc = Path(os.environ.get('ICC8051') or ROOT / 'icc8051-2/app/target/release/icc8051').expanduser()
    asm = Path(os.environ.get('ICC8051_A8051') or ROOT / 'a8051/app/target/release/a8051').expanduser()
    link = Path(os.environ.get('XLINK') or ROOT / 'xlink/app/target/release/xlink').expanduser()
    env = dict(os.environ, ICC8051_A8051=str(asm))
    asm_flags = ['-S', '-D__CORE__=1', '-D__CODE_MODEL__=2', '-D__DATA_MODEL__=2',
                 '-D__CALLING_CONVENTION__=4', '-D__NUMBER_OF_DPTRS__=1', *[f'-I{d}' for d in dirs]]
    cmds = [
        [cc, out/'main.c', '-o', out, *([] if args.no_debug else ['--debug']), '--core=plain', '--dptr=16,1', '--code_model', 'banked',
         '--data_model', 'large', '--calling_convention', 'xdata_reentrant', '--place_constants=data_rom',
         '--nr_virtual_regs', '16', '-Ohz', *[x for d in dirs for x in ('-I', d)]],
        [asm, args.zstack_projects/'ZMain/TI2530DB/chipcon_cstartup.s51', *asm_flags, '-o', out/'cstartup.r51'],
        [asm, banked, *asm_flags, '-o', out/'banked_support.r51'],
        [link, '-D_IDATA_STACK_SIZE=C0', '-D_PDATA_STACK_SIZE=80', '-D_XDATA_STACK_SIZE=400',
         '-D_EXTENDED_STACK_SIZE=3FF', '-D_EXTENDED_STACK_START=0', '-D_NR_OF_BANKS=7',
         '-D_CODEBANK_START=8000', '-D_CODEBANK_END=FFFF', '-D?CBANK=9F', '-D?CBANK_MASK=FF',
         '-f', args.zstack_projects/'Tools/CC2530DB/f8w2530.xcl',
         out/'main.r51', out/'cstartup.r51', out/'banked_support.r51', '-C', lib,
         '-xsme', '-l', out/'main.map', '-Fintel-extended', '-o', out/'main.ihx',
         *([] if args.no_debug else ['--cdb', out/'main.cdb'])],
    ]
    for i, cmd in enumerate(cmds, 1):
        r = subprocess.run([str(x) for x in cmd], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
        (out/f'build-{i}.log').write_bytes(r.stdout)
        if r.returncode:
            raise RuntimeError(f'build fase {i} fallita: {out}/build-{i}.log')
    shutil.copyfile(out/'main.ihx', out/'main.hex')  # cc-tool rifiuta .ihx
    image = load_hex(out/'main.hex')
    lock = [a for a in image if a >= 0x3fff0]
    if lock:
        raise RuntimeError('l\'HEX scrive nell\'area dei lock bit: non programmare')
    if max(image) >= 0x3c800:
        raise RuntimeError('l\'HEX invade l\'area NV')
    map_text = (out/'main.map').read_text(errors='replace')
    for needle in map_needles():
        if needle not in map_text:
            raise RuntimeError('runtime reale mancante nella mappa: ' + needle)
    files = ('main.c', 'defs.h', 'main.r51', 'main.ihx', 'main.hex', 'main.map') + (() if args.no_debug else ('main.cdb',))
    manifest = {'target': 'CC2530F256', 'flash_bytes_in_hex': len(image), 'max_address': max(image),
                'files_sha256': {f: hashlib.sha256((out/f).read_bytes()).hexdigest() for f in files}}
    (out/'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(f'Fixture ottimizzata generata: {out}; {len(image)} byte HEX; nessun accesso hardware.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        raise SystemExit(f'Errore: {exc}') from exc
