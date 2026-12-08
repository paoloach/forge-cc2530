#include "cc2530_address.h"
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

int main(void) {
    uint16_t code;
    uint8_t bank;
    uint32_t flash;
    for (uint32_t i = 0; i < 0x40000; ++i) {
        assert(cc2530_flash_to_code(i, &code, &bank) == 0);
        assert(cc2530_code_to_flash(code, bank, 0, &flash) == 0 && flash == i);
    }
    for (unsigned i = 0; i < 8; ++i) {
        assert(cc2530_code_to_flash(0x7fff, i, 0, &flash) == 0 && flash == 0x7fff);
        assert(cc2530_code_to_flash(0x8000, i, 0, &flash) == 0 && flash == i * 0x8000);
    }
    assert(cc2530_flash_to_code(0x40000, &code, &bank) < 0);
    assert(cc2530_flash_to_code(0, NULL, &bank) < 0);
    assert(cc2530_code_to_flash(0, 8, 0, &flash) < 0);
    assert(cc2530_code_to_flash(0, 0, 0, NULL) < 0);
    assert(cc2530_code_to_flash(0x8000, 1, 8, &flash) < 0);
    assert(cc2530_code_to_flash(0x9fff, 1, 8, &flash) < 0);
    assert(cc2530_code_to_flash(0xa000, 1, 8, &flash) == 0 && flash == 0xa000);
    puts("CC2530 CODE/flash mapping: OK");
    return 0;
}
