#!/usr/bin/env python3
"""Build the debug-engine fixture (fixtures/cc2530_engine_smoke) with the project toolchain.

Same toolchain, startup, linker script and free runtime as the optimized fixture; options select
the optimisation level (--opt n|h|hz); code model banked (the near model does not link this fixture:
the compiler emits an undefined `??leaf::?relay` for the function pointer).  The
function written in assembly (asmfn.s51) has no CDB records.  No hardware access.

    python3 tools/build_cc2530_engine_fixture.py /tmp/out [--opt n]

The runtime is chosen with environment variables (all optional); no IAR file is bundled:
    CC8051_RUNTIME_ROOT     base directory (default: <repo>/runtime)
    CC8051_RUNTIME_INC      header directory (default: <root>/inc)
    CC8051_RUNTIME_LIB      runtime library (default: <root>/lib/clib-pli-blxd.r51)
    CC8051_BANKED_SUPPORT   banked support source (default: <root>/src/banked_cc2530.s51)

Tool paths use the same names as runtime/build.sh:
    ICC8051                 compiler (default: <repo>/icc8051-2/app/target/release/icc8051)
    ICC8051_A8051           assembler (default: <repo>/a8051/app/target/release/a8051)
    XLINK                   linker (default: <repo>/xlink/app/target/release/xlink)
"""
import argparse
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).resolve().parents[1] / 'fixtures/cc2530_engine_smoke'
ZSTACK = Path(os.environ.get('ZSTACK_ROOT') or Path.home() / 'Z-Stack 3.0.2') / 'Projects' / 'zstack'


def runtime_paths():
    """Return (inc, lib, banked) of the free runtime; fail fast when it is missing."""
    root = Path(os.environ.get('CC8051_RUNTIME_ROOT') or ROOT / 'runtime').expanduser()
    inc = Path(os.environ.get('CC8051_RUNTIME_INC') or root / 'inc').expanduser()
    lib = Path(os.environ.get('CC8051_RUNTIME_LIB') or root / 'lib' / 'clib-pli-blxd.r51').expanduser()
    banked = Path(os.environ.get('CC8051_BANKED_SUPPORT') or root / 'src' / 'banked_cc2530.s51').expanduser()
    wanted = (('CC8051_RUNTIME_INC', inc), ('CC8051_RUNTIME_LIB', lib), ('CC8051_BANKED_SUPPORT', banked))
    missing = [f'{name}={path}' for name, path in wanted if not path.exists()]
    if missing:
        raise RuntimeError('free runtime missing: ' + '; '.join(missing)
                           + ' — set CC8051_RUNTIME_ROOT (default '
                           + f'{ROOT / "runtime"}'
                           + ') or the individual variables; no IAR file is bundled')
    return inc, lib, banked


def inc_dirs(inc):
    """Header directories of the runtime: <inc> and, when present, <inc>/clib."""
    return [p for p in (inc, inc / 'clib') if p.is_dir()]


def build(out, opt='n', inline=False, zstack=ZSTACK, code_model='banked'):
    inc, lib, banked = runtime_paths()
    dirs = inc_dirs(inc)
    out = Path(out).absolute()
    out.mkdir(parents=True, exist_ok=False)
    for name in ('main.c', 'defs.h', 'asmfn.s51'):
        shutil.copyfile(FIXTURE / name, out / name)
    cc = Path(os.environ.get('ICC8051') or ROOT / 'icc8051-2/app/target/release/icc8051').expanduser()
    asm = Path(os.environ.get('ICC8051_A8051') or ROOT / 'a8051/app/target/release/a8051').expanduser()
    link = Path(os.environ.get('XLINK') or ROOT / 'xlink/app/target/release/xlink').expanduser()
    env = dict(os.environ, ICC8051_A8051=str(asm))
    asm_flags = ['-S', '-D__CORE__=1', f'-D__CODE_MODEL__={2 if code_model == "banked" else 1}',
                 '-D__DATA_MODEL__=2', '-D__CALLING_CONVENTION__=4', '-D__NUMBER_OF_DPTRS__=1',
                 *[f'-I{d}' for d in dirs]]
    extra = [] if inline else ['--no_inline', '--no_cross_call']
    cmds = [
        [cc, out/'main.c', '-o', out, '--debug', '--core=plain', '--dptr=16,1', '--code_model', code_model,
         '--data_model', 'large', '--calling_convention', 'xdata_reentrant', '--place_constants=data_rom',
         '--nr_virtual_regs', '16', f'-O{opt}', *extra, *[x for d in dirs for x in ('-I', d)]],
        [asm, out/'asmfn.s51', '-S', '-o', out/'asmfn.r51'],
        [asm, zstack/'ZMain/TI2530DB/chipcon_cstartup.s51', *asm_flags, '-o', out/'cstartup.r51'],
        [asm, banked, *asm_flags, '-o', out/'banked_support.r51'],
        [link, '-D_IDATA_STACK_SIZE=C0', '-D_PDATA_STACK_SIZE=80', '-D_XDATA_STACK_SIZE=400',
         '-D_EXTENDED_STACK_SIZE=3FF', '-D_EXTENDED_STACK_START=0', '-D_NR_OF_BANKS=7',
         '-D_CODEBANK_START=8000', '-D_CODEBANK_END=FFFF', '-D?CBANK=9F', '-D?CBANK_MASK=FF',
         '-f', zstack/'Tools/CC2530DB/f8w2530.xcl',
         out/'main.r51', out/'asmfn.r51', out/'cstartup.r51', out/'banked_support.r51', '-C', lib,
         '-xsme', '-l', out/'main.map', '-Fintel-extended', '-o', out/'main.ihx', '--cdb', out/'main.cdb'],
    ]
    for i, cmd in enumerate(cmds, 1):
        r = subprocess.run([str(x) for x in cmd], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
        (out/f'build-{i}.log').write_bytes(r.stdout)
        if r.returncode:
            raise RuntimeError(f'build step {i} failed: {out}/build-{i}.log')
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output_dir', type=Path)
    parser.add_argument('--opt', default='n', choices=['n', 'h', 'hz'])
    parser.add_argument('--inline', action='store_true', help='allow inlining and outlining')
    parser.add_argument('--zstack-projects', type=Path, default=ZSTACK)
    args = parser.parse_args()
    out = build(args.output_dir, args.opt, args.inline, args.zstack_projects)
    print(f'Engine fixture built: {out}; no hardware access.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        raise SystemExit(f'Error: {exc}') from exc
