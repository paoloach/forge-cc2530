#include "cc2530_address.h"
#include <stddef.h>

int cc2530_code_to_flash(uint16_t code, uint8_t fmap, uint8_t memctr, uint32_t *flash) {
    if (!flash || fmap > 7 || ((memctr & 0x08) && code >= 0x8000 && code < 0xa000)) return -1;
    *flash = code < 0x8000 ? code : ((uint32_t)fmap << 15) | (code & 0x7fff);
    return 0;
}

int cc2530_flash_to_code(uint32_t flash, uint16_t *code, uint8_t *fmap) {
    if (!code || !fmap || flash >= 0x40000) return -1;
    if (flash < 0x8000) {
        *code = (uint16_t)flash;
        *fmap = 0; /* canonical; fixed window does not depend on FMAP */
    } else {
        *code = (uint16_t)(0x8000 | (flash & 0x7fff));
        *fmap = (uint8_t)(flash >> 15);
    }
    return 0;
}
