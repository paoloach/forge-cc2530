/* Fake-probe test of the debug configuration written after each debug reset,
 * and of the DMA flash write that depends on it. Does not access USB hardware:
 * this file supplies the libusb calls used by cc2530_probe.c. */
#include "cc2530_probe.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static uint8_t tx[5], xdata[65536], flash[0x40000], a, psw, dps, r0, config;
static uint16_t dptr;
static int ignore_write_config, fail_reset, locked;
static unsigned debug_resets, normal_resets, config_writes;

/* DMA channel 0 and flash controller, as far as write_flash uses them. */
static void store_xdata(uint16_t address, uint8_t value) {
    /* SWRU191: DMA registers must not be accessed while DMA_PAUSE is set. */
    if (address >= 0x70d1 && address <= 0x70d7) assert(!(config & CONFIG_DMA_PAUSE));
    xdata[address] = value;
    if (address != 0x6270) return;
    uint32_t target = (uint32_t)(xdata[0x6272] << 8 | xdata[0x6271]) * 4;
    if (value & 0x01) memset(flash + (target & ~0x7ffu), 0xff, 0x800);
    if (value & 0x02) {
        unsigned descriptor = (unsigned)(xdata[0x70d5] << 8 | xdata[0x70d4]);
        const uint8_t *d = xdata + descriptor;
        unsigned source = (unsigned)(d[0] << 8 | d[1]);
        unsigned length = (unsigned)((d[4] & 0x1f) << 8 | d[5]);
        assert(!(config & CONFIG_DMA_PAUSE) && (xdata[0x70d6] & 1));
        assert((d[2] << 8 | d[3]) == 0x6273 && (d[6] & 0x1f) == 18);
        memcpy(flash + target, xdata + source, length);
        xdata[0x70d6] = 0;
    }
    xdata[0x6270] = 0; /* operation finished */
}

static void execute(const uint8_t *op) {
    switch (op[0]) {
        case 0x00: break;
        case 0x74: a = op[1]; break;
        case 0x75: assert(op[1] == 0xd0); psw = op[2]; break;
        case 0x78: r0 = op[1]; break;
        case 0x90: dptr = (uint16_t)(op[1] << 8 | op[2]); break;
        case 0xa3: ++dptr; break;
        case 0xe0: a = xdata[dptr]; break;
        case 0xe5:
            a = op[1] == 0xd0 ? psw : op[1] == 0x92 ? dps :
                op[1] == 0x82 ? (uint8_t)dptr : op[1] == 0x83 ? (uint8_t)(dptr >> 8) : 0;
            break;
        case 0xe8: a = r0; break;
        case 0xf0: store_xdata(dptr, a); break;
        default: fprintf(stderr, "unexpected opcode %02x\n", op[0]); assert(0);
    }
}

int LIBUSB_CALL libusb_bulk_transfer(libusb_device_handle *handle, unsigned char endpoint,
                                    unsigned char *data, int length, int *transferred,
                                    unsigned int timeout) {
    (void)handle; (void)timeout;
    *transferred = length;
    if (endpoint == 0x02) {
        assert(length >= 2 && length <= 5);
        memcpy(tx, data, (size_t)length);
        return 0;
    }
    assert(endpoint == 0x82);
    switch (tx[1]) {
        case 0x34: data[0] = locked ? 0x26 : 0x22; break;
        case 0x1d: /* WR_CONFIG: header 4f, one input byte, status byte out */
            assert(tx[0] == 0x4f && length == 1);
            ++config_writes;
            if (!ignore_write_config) config = tx[2];
            data[0] = 0x22;
            break;
        case 0x24: assert(tx[0] == 0x1f && length == 1); data[0] = config; break;
        case 0x68: assert(length == 2); data[0] = 0xa5; data[1] = 0x24; break;
        default:
            assert(tx[1] >= 0x55 && tx[1] <= 0x57 && length == 1);
            execute(tx + 2);
            data[0] = a;
    }
    return 0;
}

int LIBUSB_CALL libusb_control_transfer(libusb_device_handle *handle, uint8_t type,
                                       uint8_t request, uint16_t value, uint16_t index,
                                       unsigned char *data, uint16_t length,
                                       unsigned int timeout) {
    (void)handle; (void)type; (void)value; (void)timeout;
    if (request == 0xc0) { memset(data, 0, length); data[0] = 0x30; data[1] = 0x25; }
    if (request == 0xc9) {
        if (fail_reset) return LIBUSB_ERROR_IO;
        config = 0x26; /* any reset restores the datasheet default */
        if (index) ++debug_resets; else ++normal_resets;
    }
    return length;
}

static int fake_handle;
int LIBUSB_CALL libusb_init(libusb_context **context) { *context = NULL; return 0; }
void LIBUSB_CALL libusb_exit(libusb_context *context) { (void)context; }
libusb_device_handle * LIBUSB_CALL libusb_open_device_with_vid_pid(
        libusb_context *context, uint16_t vendor, uint16_t product) {
    (void)context; (void)vendor; (void)product;
    return (libusb_device_handle *)&fake_handle;
}
void LIBUSB_CALL libusb_close(libusb_device_handle *handle) { (void)handle; }
int LIBUSB_CALL libusb_reset_device(libusb_device_handle *handle) { (void)handle; return 0; }
int LIBUSB_CALL libusb_set_configuration(libusb_device_handle *handle, int number) {
    (void)handle; (void)number; return 0;
}
int LIBUSB_CALL libusb_claim_interface(libusb_device_handle *handle, int number) {
    (void)handle; (void)number; return 0;
}
int LIBUSB_CALL libusb_release_interface(libusb_device_handle *handle, int number) {
    (void)handle; (void)number; return 0;
}

int main(void) {
    static uint8_t page[0x800];
    xdata[0x6276] = 0x44; xdata[0x6277] = 0x07;
    memset(flash, 0x00, sizeof flash);

    assert(DEBUG_CONFIG == 0x22);
    assert(open_probe() == 0);
    assert(debug_resets == 1 && config_writes == 1 && config == DEBUG_CONFIG);

    for (size_t i = 0; i < sizeof page; ++i) page[i] = (uint8_t)(i * 7 + 3);
    assert(erase_flash_page(0x3000) == 0);
    assert(flash[0x3000] == 0xff && flash[0x37ff] == 0xff && flash[0x2fff] == 0);
    assert(write_flash(0x3000, page, sizeof page) == 0);
    assert(!memcmp(flash + 0x3000, page, sizeof page) && flash[0x3800] == 0);

    /* An explicit reset restores 0x26 in the chip and must be reconfigured. */
    assert(reset_debug() == 0);
    assert(debug_resets == 2 && config_writes == 2 && config == DEBUG_CONFIG);

    ignore_write_config = 1; /* read-back mismatch is an error */
    assert(reset_debug() < 0 && config == 0x26);
    assert(open_probe() < 0);
    ignore_write_config = 0;

    locked = 1; /* locked interface: reported before WR_CONFIG */
    unsigned writes = config_writes;
    assert(reset_debug() < 0 && config_writes == writes);
    locked = 0;

    fail_reset = 1;
    assert(reset_debug() < 0 && config_writes == writes);
    fail_reset = 0;

    assert(cleanup() == 0 && normal_resets == 1);
    puts("Debug configuration and DMA flash write tests: OK");
    return 0;
}
