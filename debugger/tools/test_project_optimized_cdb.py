#!/usr/bin/env python3
"""CDB for OPTIMIZED code (-Ohz, inlining and outlining): build, compare the HEX with and without
--debug, check records and exercise function/line breakpoints, step, list and static variables
with Engine/Symbols + s51 (no sdcdb, no hardware)."""
import hashlib
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cc2530_cdb import SymbolNotFound, load_cdb  # noqa: E402
from cc2530_engine import Engine  # noqa: E402
from cc2530_symbols import Symbols  # noqa: E402
from cc2530_target import S51Target  # noqa: E402

HERE = Path(__file__).resolve().parent


def expect(text, *needles):
    for n in needles:
        if n not in text:
            raise RuntimeError(f'manca {n!r} in:\n{text}')


def main():
    with tempfile.TemporaryDirectory(prefix='optimized-cdb-') as name:
        base = Path(name)
        dbg, plain = base / 'debug', base / 'plain'
        for target, extra in ((dbg, []), (plain, ['--no-debug'])):
            subprocess.run([sys.executable, str(HERE / 'build_cc2530_optimized_fixture.py'), str(target), *extra],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
        # 1. Metadata never changes the code.
        digest = lambda p: hashlib.sha256((p).read_bytes()).hexdigest()
        if digest(dbg / 'main.hex') != digest(plain / 'main.hex'):
            raise RuntimeError('l\'HEX con --debug/--cdb differisce da quello senza')
        # 2. Records.
        cdb = (dbg / 'main.cdb').read_text()
        for n in ('F:G$work$0_0$0', 'F:G$main$0_0$0', 'S:Fmain$scount$0_0$0({2}SI:U)', 'S:Fmain$sbuf$0_0$0({8}DA8d,SC:U)',
                  'S:G$gbig$0_0$0({7}DA7d,SC:U)', 'S:G$gun$0_0$0({2}DA2d,SC:U)', 'L:C$defs.h$'):
            expect(cdb, n)
        # Negative: no static function that was fully inlined, no lines of inlined callees
        # defined before `work` (sq is on line 12), no const / unrepresentable symbols.
        for n in ('$sq$', '$pick$', 'L:C$main.c$12$', 'gptr'):
            if n in cdb:
                raise RuntimeError(f'record inatteso {n!r}')
        work = int(re.search(r'^L:G\$work\$0\$0:([0-9A-F]+)$', cdb, re.M).group(1), 16)
        exit_ = int(re.search(r'^L:XG\$work\$0\$0:([0-9A-F]+)$', cdb, re.M).group(1), 16)
        lines = [int(a, 16) for a in re.findall(r'^L:C\$main\.c\$\d+\$1_0\$2:([0-9A-F]+)$', cdb, re.M) if work <= int(a, 16) <= exit_]
        if not lines or max(lines) > exit_:
            raise RuntimeError('righe di work oltre l\'uscita')
        # 3. Engine + Symbols on s51.
        cdb = load_cdb(dbg / 'main.cdb')
        with S51Target(dbg / 'main.ihx', timeout=60).open() as target:
            engine = Engine(cdb, target)
            symbols = Symbols(cdb, engine)
            at_work = engine.break_function('work')
            at_29 = engine.break_line('main.c', 29, choose='lowest')
            at_defs = engine.break_line('defs.h', 7)
            expect(str([(b.positions[0].file, b.positions[0].line) for b in engine.breakpoints()]),
                   "('main.c', 25)", "('main.c', 29)", "('defs.h', 7)")
            ev = engine.run()
            if (ev.reason, ev.breakpoints, ev.position.function, ev.position.line) != ('breakpoint', (at_work.id,), 'work', 25):
                raise RuntimeError(f'primo arresto inatteso: {ev}')
            ev = engine.step()
            if (ev.position.function, ev.position.line) != ('work', 26):
                raise RuntimeError(f'step inatteso: {ev}')
            ev = engine.cont()
            if (ev.breakpoints, ev.position.line) != ((at_29.id,), 29):
                raise RuntimeError(f'continue inatteso: {ev}')
            # static of the file is readable by name while inside its module
            if symbols.read_variable('scount').value != 3 or symbols.read_variable('gbig').kind != 'array':
                raise RuntimeError('statica o globale illeggibile')
            if len(symbols.read_variable('sbuf').value) != 8:
                raise RuntimeError('array statico errato')
            engine.remove(at_29.id)
            engine.remove(at_work.id)
            ev = engine.cont()
            if (ev.breakpoints, ev.position.file, ev.position.line) != ((at_defs.id,), 'defs.h', 7):
                raise RuntimeError(f'breakpoint in header non raggiunto: {ev}')
        # Negative: a fully inlined function has no entry point to break on.
        try:
            with S51Target(dbg / 'main.ihx', timeout=60).open() as target:
                Engine(cdb, target).break_function('pick')
            raise RuntimeError('break pick accettato')
        except SymbolNotFound:
            pass
        print('CDB ottimizzato: HEX identico, record, breakpoint funzione/riga, passo, statiche: OK')


if __name__ == '__main__':
    main()
