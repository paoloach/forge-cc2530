#ifndef CC2530_ADDRESS_H
#define CC2530_ADDRESS_H
#include <stdint.h>

/* CC2530F256: eight physical 32 KiB flash banks. For CODE below 0x8000
 * FMAP is ignored; the upper window is selected by FMAP. MEMCTR.XMAP can
 * map SRAM at 0x8000..0x9fff; such CODE addresses are rejected. The inverse
 * returns a canonical mapping and requires XMAP disabled when it uses the
 * upper window. These helpers do not translate breakpoint encodings. */
int cc2530_code_to_flash(uint16_t code, uint8_t fmap, uint8_t memctr, uint32_t *flash);
int cc2530_flash_to_code(uint32_t flash, uint16_t *code, uint8_t *fmap);
#endif
