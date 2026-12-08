#!/usr/bin/env python3
"""Compare the register reading with raw SFR/IDATA on the source fixture; --simulate uses s51 instead.

This never programs the target. For hardware, program and independently verify its fixture image
first; the target is reset on entry and exit.
"""
from test_cc2530_source_fixture_hw import expect_stop, run_fixture


def check_registers(target, engine):
    engine.break_function('main')
    expect_stop(engine.run(), 3, 0x100)
    before = engine.registers()
    sfr = {address: target.read('sfr', address, 1)[0] for address in (0x81, 0x82, 0x83, 0xd0, 0xe0, 0xf0)}
    bank = (sfr[0xd0] >> 3) & 3
    ram = target.read('idata', 0, 0x20)
    if before['register_bank'] != bank or bytes(before[f'R{i}'] for i in range(8)) != ram[8 * bank:8 * bank + 8]:
        raise ValueError('R0–R7 o banco non corrispondono a IDATA/PSW')
    if (before['SP'], before['PSW'], before['ACC'], before['B']) != tuple(sfr[a] for a in (0x81, 0xd0, 0xe0, 0xf0)):
        raise ValueError('SP/PSW/ACC/B non corrispondono agli SFR')
    if before['DPTR'] != sfr[0x82] + 256 * sfr[0x83]:
        raise ValueError('DPTR non corrisponde agli SFR')
    if before['PC'] != 0x100 or engine.registers() != before:
        raise ValueError('registri/PC cambiati dopo le sole letture')
    engine.step_instruction()                          # NOP
    after = engine.registers()
    if after != dict(before, PC=0x101):
        raise ValueError(f'registri/PC inattesi dopo NOP: {before} -> {after}')


if __name__ == '__main__':
    run_fixture(check_registers, 'Registri, SFR, IDATA e conservazione dopo NOP: OK', __doc__)
