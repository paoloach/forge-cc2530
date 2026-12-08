/* Fake-probe instruction-level test of SRAM writes, including R0 aliasing.
 * Does not access USB hardware. Linked with libusb for unused API references;
 * this file supplies the bulk-transfer implementation. */
#include "cc2530_probe.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static uint8_t tx[5], idata[256], xdata[65536], a, psw, dps;
static uint16_t dptr[2];
static unsigned bulk_calls;
static uint8_t fake_status;

static uint8_t *xbyte(uint16_t address) {
    return address >= 0x1f00 && address < 0x2000 ? &idata[address - 0x1f00] : &xdata[address];
}
static uint8_t *r0(void) { return &idata[psw & 0x18]; }
static uint8_t read_direct_fake(uint8_t address) {
    if (address < 0x80) return idata[address];
    switch (address) {
        case 0xd0: return psw;
        case 0x92: return dps;
        case 0x82: return (uint8_t)dptr[0];
        case 0x83: return (uint8_t)(dptr[0] >> 8);
        case 0x84: return (uint8_t)dptr[1];
        case 0x85: return (uint8_t)(dptr[1] >> 8);
        default: assert(!"unexpected direct read"); return 0;
    }
}
static void execute(const uint8_t *op) {
    switch (op[0]) {
        case 0x00: break;
        case 0x08: ++*r0(); break;
        case 0x74: a = op[1]; break;
        case 0x75: assert(op[1] == 0xd0); psw = op[2]; break;
        case 0x78: *r0() = op[1]; break;
        case 0x90: dptr[dps & 1] = (uint16_t)(op[1] << 8 | op[2]); break;
        case 0xa3: ++dptr[dps & 1]; break;
        case 0xe0: a = *xbyte(dptr[dps & 1]); break;
        case 0xe5: a = read_direct_fake(op[1]); break;
        case 0xe6: a = idata[*r0()]; break;
        case 0xe8: a = *r0(); break;
        case 0xf0: *xbyte(dptr[dps & 1]) = a; break;
        case 0xf6: idata[*r0()] = a; break;
        default: fprintf(stderr, "unexpected opcode %02x\n", op[0]); assert(0);
    }
}

int LIBUSB_CALL libusb_bulk_transfer(libusb_device_handle *handle, unsigned char endpoint,
                                    unsigned char *data, int length, int *transferred,
                                    unsigned int timeout) {
    (void)handle; (void)timeout; ++bulk_calls;
    *transferred = length;
    if (endpoint == 0x02) {
        assert(length >= 2 && length <= 5);
        memcpy(tx, data, (size_t)length);
    } else {
        assert(endpoint == 0x82 && length == 1);
        if (tx[1] == 0x34) data[0] = fake_status;
        else {
            assert(tx[1] >= 0x55 && tx[1] <= 0x57);
            execute(tx + 2);
            data[0] = a;
        }
    }
    return 0;
}

static void init(void) {
    memset(idata, 0, sizeof idata); memset(xdata, 0, sizeof xdata);
    psw = 0x10; dps = 0; a = 0x57; dptr[0] = 0x1234; dptr[1] = 0x5678;
    *r0() = 0x99; xdata[0x6276] = 0x44; xdata[0x6277] = 0x07;
    bulk_calls = 0; fake_status = 0x22;
}
static void context_ok(uint8_t expected_r0) {
    assert(a == 0x57 && psw == 0x10 && dps == 0);
    assert(dptr[0] == 0x1234 && dptr[1] == 0x5678 && *r0() == expected_r0);
}

int main(void) {
    uint8_t input[] = {0x11, 0x22, 0x33}, output[3];
    init();
    assert(write_idata_ram(0x0f, input, 3) == 0);
    assert(idata[0x0f] == 0x11 && idata[0x10] == 0x22 && idata[0x11] == 0x33);
    context_ok(0x22);
    assert(read_idata(0x0f, output, 3) == 0 && !memcmp(input, output, 3));
    context_ok(0x22);

    init();
    assert(write_xdata_ram(0x1f0f, input, 3) == 0);
    assert(idata[0x0f] == 0x11 && idata[0x10] == 0x22 && idata[0x11] == 0x33);
    context_ok(0x22);

    init();
    dps = 1; /* Ensure the selected alternate DPTR, and the inactive one, survive. */
    assert(write_xdata_ram(0x1f0f, input, 3) == 0);
    assert(idata[0x0f] == 0x11 && idata[0x10] == 0x22 && idata[0x11] == 0x33);
    assert(a == 0x57 && psw == 0x10 && dps == 1 && *r0() == 0x22);
    assert(dptr[0] == 0x1234 && dptr[1] == 0x5678);

    init();
    psw = 0x18; *r0() = 0x99; /* Exercise register bank 3. */
    assert(write_idata_ram(0x17, input, 3) == 0);
    assert(idata[0x17] == 0x11 && idata[0x18] == 0x22 && idata[0x19] == 0x33);
    assert(a == 0x57 && psw == 0x18 && dps == 0 && *r0() == 0x22);
    assert(dptr[0] == 0x1234 && dptr[1] == 0x5678);

    init();
    assert(write_idata_ram(0xff, input, 2) < 0);
    assert(write_xdata_ram(0x1fff, input, 2) < 0);
    assert(write_xdata_ram(0x2000, input, 1) < 0);
    assert(write_xdata_ram(0x7080, input, 1) < 0);
    assert(write_xdata_ram(0x8000, input, 1) < 0);
    assert(write_xdata_ram(0x0000, NULL, 1) < 0);
    assert(write_idata_ram(0x00, input, 0) < 0);
    assert(bulk_calls == 0); /* all invalid ranges rejected before USB access */

    init();
    fake_status = 0x02;
    assert(write_idata_ram(0xe0, input, 1) < 0 && idata[0xe0] == 0);
    assert(write_xdata_ram(0x100, input, 1) < 0 && xdata[0x100] == 0);
    context_ok(0x99);

    init();
    xdata[0x6276] = 0x34; /* a smaller CC2530 must not be treated as F256 */
    assert(write_xdata_ram(0x100, input, 1) < 0 && xdata[0x100] == 0);
    context_ok(0x99);
    puts("RAM write and active R0 alias tests: OK");
    return 0;
}
