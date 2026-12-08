#!/usr/bin/env python3
"""Read and write the XDATA global of the preprogrammed globals fixture; --simulate uses s51 instead."""
from test_cc2530_source_fixture_hw import expect_stop, run_fixture
from cc2530_symbols import Symbols

ADDRESS = 0x100   # checked in the CDB by build_cc2530_globals_fixture.py


def check_globals(target, engine):
    symbols = Symbols(engine.cdb, engine)

    def expect_value(value):
        got = (symbols.read_variable('value').value, target.read('xdata', ADDRESS, 1))
        if got != (value, bytes([value])):
            raise RuntimeError(f'globale inattesa: {got}, attesa {value}')

    engine.break_function('main')
    expect_stop(engine.run(), 3, 0x105)
    expect_stop(engine.step(), 4, 0x10C)
    expect_value(1)
    if not symbols.write_variable('value', 7).verified:
        raise RuntimeError('scrittura non verificata')
    expect_value(7)
    engine.step()
    expect_value(2)


if __name__ == '__main__':
    run_fixture(check_globals, 'Globale XDATA: lettura 1, modifica 7, nuova assegnazione 2: OK', __doc__)
