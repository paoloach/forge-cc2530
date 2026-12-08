#!/usr/bin/env python3
"""Source breakpoints and steps on the preprogrammed source fixture; --simulate uses s51 instead.

Build the fixture with build_cc2530_source_fixture.py.  Without --simulate the fixture image must
already be in the flash (the probe target only verifies it) and the target is reset on close.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cc2530_cdb import load_cdb  # noqa: E402
from cc2530_engine import Engine, EngineError  # noqa: E402
from cc2530_target import BackendError, ProbeTarget, S51Target  # noqa: E402


def expect_stop(event, line, address):
    got = (event.position.function, event.position.file, event.position.line, event.position.address)
    if got != ('main', 'main.c', line, address):
        raise RuntimeError(f'arresto inatteso: {got}, attesi riga {line} e indirizzo 0x{address:04x}')


def check_source(target, engine):
    engine.break_function('main')
    expect_stop(engine.run(), 3, 0x100)
    expect_stop(engine.step(), 4, 0x101)
    expect_stop(engine.step(), 5, 0x102)
    at_loop = engine.break_line('main.c', 5)
    if at_loop.addresses != (0x102,):
        raise RuntimeError(f'indirizzo della riga 5 inatteso: {at_loop.addresses}')
    event = engine.cont()
    expect_stop(event, 5, 0x102)
    if event.reason != 'breakpoint' or at_loop.id not in event.breakpoints:
        raise RuntimeError(f'continue non fermato sul breakpoint: {event}')


def run_fixture(check, success, description):
    """Parse the arguments, verify the manifest hashes, open the target and run ``check``."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument('fixture_dir', type=Path)
    parser.add_argument('--library', type=Path, help='libreria libcc2530_probe.so')
    parser.add_argument('--simulate', action='store_true', help='usa s51, senza hardware')
    args = parser.parse_args()
    if not args.simulate and args.library is None:
        parser.error('--library è obbligatorio per la prova hardware')
    try:
        root = args.fixture_dir.resolve(strict=True)
        manifest = json.loads((root / 'manifest.json').read_text(encoding='ascii'))
        for name in ('main.c', 'main.ihx', 'main.cdb'):
            if hashlib.sha256((root / name).read_bytes()).hexdigest() != manifest['files_sha256'][name]:
                raise ValueError(f'hash non corrispondente per {name}')
        image = root / 'main.ihx'
        target = S51Target(image) if args.simulate else ProbeTarget(args.library.resolve(strict=True), image)
        target.open()
        try:
            engine = Engine(load_cdb(root / 'main.cdb'), target)
            check(target, engine)
            engine.close()
        finally:
            closed = target.close()
        if not closed.ok or (not args.simulate and not closed.reset_confirmed):
            raise RuntimeError(f'chiusura del target fallita: {closed}')
    except (OSError, ValueError, KeyError, RuntimeError, BackendError, EngineError) as exc:
        raise SystemExit(f'Errore: {exc}') from exc
    print(success)


if __name__ == '__main__':
    run_fixture(check_source, 'Breakpoint, due passi, PC e continue fino alla riga 5: OK', __doc__)
