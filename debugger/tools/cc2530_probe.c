/* SmartRF04EB / CC2530 debug-interface verification.
 * The SmartRF04EB USB protocol was learned from cc-tool (code and USB
 * exchanges) and verified on 11a0:eb20. No cc-tool code is included.
 * Entering debug mode and normal exit both reset the target.
 */
#define _DEFAULT_SOURCE
#include <libusb.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "cc2530_probe.h"

struct basic_context {
    uint8_t a, psw, r0, dps;
    uint16_t dptr;
};

libusb_context *ctx;
libusb_device_handle *dev;
int claimed, target_touched;
volatile sig_atomic_t interrupted;

void on_signal(int sig) { (void)sig; interrupted = 1; }

int check(int result, const char *what) {
    if (result < 0) {
        fprintf(stderr, "%s: %s\n", what, libusb_error_name(result));
        return -1;
    }
    if (interrupted) {
        fprintf(stderr, "Interrotto\n");
        return -1;
    }
    return 0;
}

int control(uint8_t type, uint8_t request, uint16_t value,
                   uint16_t index, uint8_t *data, uint16_t length) {
    int n = libusb_control_transfer(dev, type, request, value, index,
                                    data, length, 2000);
    if (check(n, "USB control") < 0) return -1;
    if (n != length) {
        fprintf(stderr, "Trasferimento control incompleto\n");
        return -1;
    }
    return 0;
}

static int bulk(uint8_t endpoint, uint8_t *data, int length) {
    int n = 0;
    if (check(libusb_bulk_transfer(dev, endpoint, data, length, &n, 2000),
              "USB bulk") < 0) return -1;
    if (n != length) {
        fprintf(stderr, "Trasferimento bulk incompleto (%d/%d)\n", n, length);
        return -1;
    }
    return 0;
}

/* The Chinese SmartRF04EB header encodes each input byte with 0x30 and
 * each response byte after the first with 0x20. Bit 0 requests the response.
 * This covers all target commands used here, including two-byte GET_PC.
 */
static int target_command(uint8_t cmd, const uint8_t *input, size_t input_len,
                          uint8_t *output, size_t output_len) {
    uint8_t tx[5];
    if (input_len > 3 || output_len < 1 || output_len > 2) return -1;
    tx[0] = (uint8_t)(0x1f + 0x30 * input_len + 0x20 * (output_len - 1));
    tx[1] = cmd;
    if (input_len) memcpy(tx + 2, input, input_len);
    if (bulk(0x02, tx, (int)input_len + 2) < 0) return -1;
    if (bulk(0x82, output, (int)output_len) < 0) {
        fprintf(stderr, "Comando target %02x, header %02x, risposta attesa %zu byte\n",
                cmd, tx[0], output_len);
        return -1;
    }
    return 0;
}

int command(uint8_t cmd, uint8_t *result) {
    return target_command(cmd, NULL, 0, result, 1);
}

static int debug_instr(const uint8_t *instruction, size_t length, uint8_t *acc) {
    if (length < 1 || length > 3) return -1;
    return target_command((uint8_t)(0x54 | length), instruction, length, acc, 1);
}

static int run_instr(const uint8_t *instruction, size_t length) {
    uint8_t acc;
    return debug_instr(instruction, length, &acc);
}

/* After a debug reset the chip pauses DMA (configuration 0x26): firmware run
 * by the probe would hang waiting for AES, and the DMA registers used by
 * write_flash must not be accessed. WR_CONFIG answers with the status byte,
 * so the value is confirmed with RD_CONFIG. */
static int configure_debug(void) {
    const uint8_t wanted = DEBUG_CONFIG;
    uint8_t status, config;
    /* Reports a locked interface before any command it would disable. */
    if (read_status(&status) < 0 ||
        target_command(0x1d, &wanted, 1, &status, 1) < 0 ||
        command(0x24, &config) < 0) return -1;
    if (config != wanted) {
        fprintf(stderr, "Configurazione debug non accettata: %02x, attesa %02x\n",
                config, wanted);
        return -1;
    }
    return 0;
}

int reset_debug(void) {
    if (control(0x40, 0xc9, 0, 1, NULL, 0) < 0) return -1;
    usleep(30000);
    return configure_debug();
}

int cleanup(void) {
    int failed = 0;
    if (dev && target_touched) {
        int rc = libusb_control_transfer(dev, 0x40, 0xc9, 0, 0, NULL, 0, 2000);
        if (rc < 0) {
            fprintf(stderr, "Reset finale fallito: %s\n", libusb_error_name(rc));
            failed = 1;
        } else {
            fprintf(stderr, "Target riavviato con reset normale.\n");
        }
    }
    if (dev && claimed) libusb_release_interface(dev, 0);
    if (dev) libusb_close(dev);
    if (ctx) libusb_exit(ctx);
    return failed;
}

int read_status(uint8_t *value) {
    if (command(0x34, value) < 0) return -1;
    if (*value & STATUS_DEBUG_LOCKED) {
        fprintf(stderr, "Interfaccia debug bloccata\n");
        return -1;
    }
    if (!(*value & STATUS_OSCILLATOR_STABLE)) {
        fprintf(stderr, "Oscillatore non stabile: stato %02x\n", *value);
        return -1;
    }
    return 0;
}

int halted(uint8_t value, int expected, const char *where) {
    if (!!(value & STATUS_CPU_HALTED) != expected) {
        fprintf(stderr, "%s: stato inatteso %02x\n", where, value);
        return -1;
    }
    return 0;
}

int get_pc(uint16_t *pc) {
    uint8_t response[2];
    if (target_command(0x28, NULL, 0, response, sizeof response) < 0) return -1;
    *pc = (uint16_t)(response[0] << 8 | response[1]);
    return 0;
}

int get_bank(uint8_t *bank) {
    if (command(0x60, bank) < 0) return -1;
    *bank &= 7;
    return 0;
}

int get_chip_id(uint8_t *chip, uint8_t *revision) {
    uint8_t response[2];
    if (target_command(0x68, NULL, 0, response, sizeof response) < 0) return -1;
    *chip = response[0];
    *revision = response[1];
    return 0;
}

int set_hw_breakpoint(unsigned number, unsigned bank, uint16_t address,
                             int enable, uint8_t *response) {
    uint8_t input[3];
    if (number > 3 || bank > 7) return -1;
    input[0] = (uint8_t)(number << 4 | (enable ? 0x08 : 0) | bank);
    input[1] = (uint8_t)(address >> 8);
    input[2] = (uint8_t)address;
    return target_command(0x3f, input, sizeof input, response, 1);
}

static int read_sfr_raw(uint8_t address, uint8_t *value) {
    uint8_t instruction[] = {0xe5, address};
    return debug_instr(instruction, sizeof instruction, value);
}

static int save_basic_context(struct basic_context *saved) {
    uint8_t nop = 0x00, read_r0 = 0xe8;
    uint8_t dpl, dph;
    if (debug_instr(&nop, 1, &saved->a) < 0 ||
        read_sfr_raw(0xd0, &saved->psw) < 0 ||
        read_sfr_raw(0x92, &saved->dps) < 0 ||
        read_sfr_raw(saved->dps & 1 ? 0x84 : 0x82, &dpl) < 0 ||
        read_sfr_raw(saved->dps & 1 ? 0x85 : 0x83, &dph) < 0 ||
        debug_instr(&read_r0, 1, &saved->r0) < 0) return -1;
    saved->dptr = (uint16_t)(dph << 8 | dpl);
    return 0;
}

static int restore_basic_context(const struct basic_context *saved) {
    uint8_t load_dptr[] = {0x90, (uint8_t)(saved->dptr >> 8), (uint8_t)saved->dptr};
    uint8_t load_r0[] = {0x78, saved->r0};
    uint8_t load_psw[] = {0x75, 0xd0, saved->psw};
    uint8_t load_a[] = {0x74, saved->a};
    if (run_instr(load_dptr, sizeof load_dptr) < 0 ||
        run_instr(load_r0, sizeof load_r0) < 0 ||
        run_instr(load_psw, sizeof load_psw) < 0 ||
        run_instr(load_a, sizeof load_a) < 0) return -1;
    return 0;
}

int read_cpu_state(struct cpu_state *state) {
    struct basic_context saved;
    uint8_t dpl, dph, dpl1, dph1, instruction;
    int rc = -1;
    memset(state, 0, sizeof *state);
    if (save_basic_context(&saved) < 0 || get_pc(&state->pc) < 0 ||
        get_bank(&state->bank) < 0) return -1;
    state->a = saved.a;
    state->psw = saved.psw;
    state->r[0] = saved.r0;
    state->dptr = saved.dptr;
    if (read_sfr_raw(0xf0, &state->b) < 0 ||
        read_sfr_raw(0x81, &state->sp) < 0 ||
        read_sfr_raw(0x92, &state->dps) < 0 ||
        read_sfr_raw(0x84, &dpl1) < 0 ||
        read_sfr_raw(0x85, &dph1) < 0 ||
        read_sfr_raw(0x82, &dpl) < 0 ||
        read_sfr_raw(0x83, &dph) < 0) goto restore;
    state->dptr1 = (uint16_t)(dph1 << 8 | dpl1);
    state->dptr = (uint16_t)(dph << 8 | dpl);
    for (unsigned i = 1; i < 8; i++) {
        instruction = (uint8_t)(0xe8 + i);
        if (debug_instr(&instruction, 1, &state->r[i]) < 0) goto restore;
    }
    rc = 0;
restore:
    if (restore_basic_context(&saved) < 0) return -1;
    return rc;
}

int same_cpu_state(const struct cpu_state *a, const struct cpu_state *b) {
    return a->pc == b->pc && a->dptr == b->dptr && a->dptr1 == b->dptr1 &&
           a->bank == b->bank && a->a == b->a && a->b == b->b &&
           a->sp == b->sp && a->psw == b->psw && a->dps == b->dps &&
           memcmp(a->r, b->r, sizeof a->r) == 0;
}

void print_cpu_state(const struct cpu_state *state) {
    printf("CPU: PC=%04x banco=%u A=%02x B=%02x SP=%02x DPTR=%04x DPTR1=%04x PSW=%02x DPS=%02x\n",
           state->pc, state->bank, state->a, state->b, state->sp,
           state->dptr, state->dptr1, state->psw, state->dps);
    printf("R0..R7:");
    for (unsigned i = 0; i < 8; i++) printf(" %02x", state->r[i]);
    putchar('\n');
}

int read_code(uint16_t address, uint8_t *output, size_t count) {
    struct basic_context saved;
    uint8_t load_dptr[] = {0x90, (uint8_t)(address >> 8), (uint8_t)address};
    uint8_t clr_a = 0xe4, movc = 0x93, inc_dptr = 0xa3;
    int rc = -1;
    if (!count || (uint32_t)address + count > 0x10000) return -1;
    if (save_basic_context(&saved) < 0) return -1;
    if (run_instr(load_dptr, sizeof load_dptr) < 0) goto restore;
    for (size_t i = 0; i < count; i++) {
        if (run_instr(&clr_a, 1) < 0 ||
            debug_instr(&movc, 1, &output[i]) < 0) goto restore;
        if (i + 1 < count && run_instr(&inc_dptr, 1) < 0) goto restore;
    }
    rc = 0;
restore:
    if (restore_basic_context(&saved) < 0) return -1;
    return rc;
}

int read_xdata(uint16_t address, uint8_t *output, size_t count) {
    struct basic_context saved;
    uint8_t load_dptr[] = {0x90, (uint8_t)(address >> 8), (uint8_t)address};
    uint8_t movx = 0xe0, inc_dptr = 0xa3;
    int rc = -1;
    if (!count || (uint32_t)address + count > 0x10000) return -1;
    if (save_basic_context(&saved) < 0) return -1;
    if (run_instr(load_dptr, sizeof load_dptr) < 0) goto restore;
    for (size_t i = 0; i < count; i++) {
        if (debug_instr(&movx, 1, &output[i]) < 0) goto restore;
        if (i + 1 < count && run_instr(&inc_dptr, 1) < 0) goto restore;
    }
    rc = 0;
restore:
    if (restore_basic_context(&saved) < 0) return -1;
    return rc;
}

int read_direct(uint8_t address, uint8_t *output, size_t count) {
    struct basic_context saved;
    int rc = -1;
    if (!count || (unsigned)address + count > 0x100) return -1;
    if (save_basic_context(&saved) < 0) return -1;
    for (size_t i = 0; i < count; i++) {
        if (read_sfr_raw((uint8_t)(address + i), &output[i]) < 0) goto restore;
    }
    rc = 0;
restore:
    if (restore_basic_context(&saved) < 0) return -1;
    return rc;
}

static int write_direct(uint8_t address, uint8_t value) {
    struct basic_context saved;
    uint8_t instruction[] = {0x75, address, value};
    int rc;
    if (save_basic_context(&saved) < 0) return -1;
    rc = run_instr(instruction, sizeof instruction);
    if (restore_basic_context(&saved) < 0) return -1;
    return rc;
}

int read_idata(uint8_t address, uint8_t *output, size_t count) {
    struct basic_context saved;
    uint8_t load_r0[] = {0x78, address};
    uint8_t read_r0 = 0xe6, inc_r0 = 0x08;
    int rc = -1;
    if (!count || (unsigned)address + count > 0x100) return -1;
    if (save_basic_context(&saved) < 0) return -1;
    if (run_instr(load_r0, sizeof load_r0) < 0) goto restore;
    for (size_t i = 0; i < count; i++) {
        if (debug_instr(&read_r0, 1, &output[i]) < 0) goto restore;
        /* R0 is also the first byte of the selected IDATA register bank.
         * The pointer instruction overwrote it; return the original value. */
        if ((unsigned)address + i == (saved.psw & 0x18)) output[i] = saved.r0;
        if (i + 1 < count && run_instr(&inc_r0, 1) < 0) goto restore;
    }
    rc = 0;
restore:
    if (restore_basic_context(&saved) < 0) return -1;
    return rc;
}

/* RAM writes operate only on a halted CPU. Scratch registers are restored;
 * if the requested bytes include the active bank's R0, the requested R0
 * value intentionally becomes the restored value. Failed USB transactions
 * can leave a partially written range and are always reported as errors. */
int write_idata_ram(uint8_t address, const uint8_t *input, size_t count) {
    struct basic_context saved;
    uint8_t status, load_r0[] = {0x78, address};
    uint8_t load_a[] = {0x74, 0}, store_r0 = 0xf6;
    int rc = -1;
    if (!input || !count || count > 0x100u - (unsigned)address) return -1;
    if (read_status(&status) < 0 || halted(status, 1, "scrittura IDATA") < 0) return -1;
    if (save_basic_context(&saved) < 0) return -1;
    for (size_t i = 0; i < count; ++i) {
        /* A store to R0's own bank cell changes the pointer; reload it for
           every byte rather than incrementing a possibly overwritten R0. */
        load_r0[1] = (uint8_t)(address + i);
        load_a[1] = input[i];
        if (run_instr(load_r0, sizeof load_r0) < 0 ||
            run_instr(load_a, sizeof load_a) < 0 || run_instr(&store_r0, 1) < 0) goto restore;
        if ((unsigned)address + i == (saved.psw & 0x18)) saved.r0 = input[i];
    }
    rc = 0;
restore:
    if (restore_basic_context(&saved) < 0) return -1;
    return rc;
}

/* CC2530F256: SRAM is XDATA 0000..1fff; IDATA is the last 256 bytes.
 * Check capacity locally rather than trusting a caller's image or VID/PID. */
static int write_xdata(uint16_t address, const uint8_t *input, size_t count) {
    struct basic_context saved;
    uint8_t status;
    uint8_t load_dptr[] = {0x90, (uint8_t)(address >> 8), (uint8_t)address};
    uint8_t load_a[] = {0x74, 0}, store_dptr = 0xf0, inc_dptr = 0xa3;
    int rc = -1;
    if (!input || !count || (uint32_t)address + count > 0x10000) return -1;
    if (read_status(&status) < 0 || halted(status, 1, "scrittura XDATA") < 0) return -1;
    if (save_basic_context(&saved) < 0) return -1;
    if (run_instr(load_dptr, sizeof load_dptr) < 0) goto restore;
    for (size_t i = 0; i < count; ++i) {
        load_a[1] = input[i];
        if (run_instr(load_a, sizeof load_a) < 0 || run_instr(&store_dptr, 1) < 0) goto restore;
        /* The active R0 register is aliased at this XDATA address; retain an
           intentional write instead of undoing it during context restore. */
        if ((unsigned)address + i == 0x1f00u + (saved.psw & 0x18)) saved.r0 = input[i];
        if (i + 1 < count && run_instr(&inc_dptr, 1) < 0) goto restore;
    }
    rc = 0;
restore:
    if (restore_basic_context(&saved) < 0) return -1;
    return rc;
}

int write_xdata_ram(uint16_t address, const uint8_t *input, size_t count) {
    uint8_t chipinfo[2];
    if (!input || !count || address >= 0x2000 || count > 0x2000u - (unsigned)address) return -1;
    if (read_xdata(0x6276, chipinfo, sizeof chipinfo) < 0) return -1;
    if (((chipinfo[0] >> 4) & 7) != 4 || (chipinfo[1] & 7) != 7) {
        fprintf(stderr, "Scrittura XDATA: richiesto CC2530F256 con 8 KiB SRAM\n");
        return -1;
    }
    return write_xdata(address, input, count);
}

static int check_flash_target(void) {
    uint8_t status, chipinfo[2];
    if (read_status(&status) < 0 || halted(status, 1, "programmazione flash") < 0 ||
        read_xdata(0x6276, chipinfo, sizeof chipinfo) < 0) return -1;
    if (((chipinfo[0] >> 4) & 7) != 4 || (chipinfo[1] & 7) != 7) {
        fprintf(stderr, "Programmazione flash: richiesto CC2530F256 con 8 KiB SRAM\n");
        return -1;
    }
    return 0;
}

static int wait_flash(void) {
    uint8_t fctl = 0;
    for (unsigned attempt = 0; attempt < 2000; ++attempt) {
        if (read_xdata(0x6270, &fctl, 1) < 0) return -1;
        if (!(fctl & 0x80)) {
            if (fctl & 0x20) {
                fprintf(stderr, "Operazione flash annullata: pagina bloccata\n");
                return -1;
            }
            return 0;
        }
        usleep(1000);
    }
    fprintf(stderr, "Timeout del controller flash (FCTL=%02x)\n", fctl);
    return -1;
}

int erase_flash_page(uint32_t address) {
    uint8_t faddr[2] = {0, (uint8_t)((address / 4) >> 8)}, erase = 0x01;
    if (address >= 0x40000 || address % 0x800) return -1;
    if (check_flash_target() < 0 || wait_flash() < 0 ||
        write_xdata(0x6271, faddr, sizeof faddr) < 0 ||
        write_xdata(0x6270, &erase, 1) < 0) return -1;
    return wait_flash();
}

int write_flash(uint32_t address, const uint8_t *input, size_t count) {
    const uint8_t descriptor[8] = {0x00, 0x00, 0x62, 0x73, 0x04, 0x00, 18, 0x42};
    const uint8_t descriptor_address[2] = {0x00, 0x08};
    const uint8_t arm = 0x01, write = 0x06;
    if (!input || !count || count > 0x800 || count % 0x400 ||
        address % 0x400 || address + count > 0x40000) return -1;
    if (check_flash_target() < 0 || wait_flash() < 0 ||
        write_xdata(0x0800, descriptor, sizeof descriptor) < 0 ||
        write_xdata(0x70d4, descriptor_address, sizeof descriptor_address) < 0) return -1;
    for (size_t offset = 0; offset < count; offset += 0x400) {
        uint32_t word_address = (address + (uint32_t)offset) / 4;
        uint8_t faddr[2] = {(uint8_t)word_address, (uint8_t)(word_address >> 8)};
        if (write_xdata(0x6271, faddr, sizeof faddr) < 0 ||
            write_xdata(0x0000, input + offset, 0x400) < 0 ||
            write_xdata(0x70d6, &arm, 1) < 0 ||
            write_xdata(0x6270, &write, 1) < 0 || wait_flash() < 0) return -1;
    }
    return 0;
}

int read_flash_bank(unsigned bank, uint16_t address,
                           uint8_t *output, size_t count) {
    uint8_t old_memctr;
    int rc;
    if (bank > 7 || read_direct(0xc7, &old_memctr, 1) < 0) return -1;
    if (write_direct(0xc7, (uint8_t)((old_memctr & 0x08) | bank)) < 0) return -1;
    rc = read_xdata(address, output, count);
    if (write_direct(0xc7, old_memctr) < 0) return -1;
    return rc;
}

void print_bytes(const char *label, const uint8_t *data, size_t count) {
    printf("%s:", label);
    for (size_t i = 0; i < count; i++) printf(" %02x", data[i]);
    putchar('\n');
}


int open_probe(void) {
    uint8_t info[8], label[32], status, chip, revision;
    if (check(libusb_init(&ctx), "libusb init") < 0) return -1;
    dev = libusb_open_device_with_vid_pid(ctx, 0x11a0, 0xeb20);
    if (!dev) { fprintf(stderr, "SmartRF04EB 11a0:eb20 non accessibile\n"); return -1; }
    if (check(libusb_reset_device(dev), "USB reset") < 0 ||
        check(libusb_set_configuration(dev, 1), "USB configuration") < 0 ||
        check(libusb_claim_interface(dev, 0), "USB claim") < 0) return -1;
    claimed = 1;
    if (control(0xc0, 0xc0, 0, 0, info, sizeof info) < 0) return -1;
    if (info[0] != 0x30 || info[1] != 0x25) {
        fprintf(stderr, "Target non riconosciuto come CC2530\n"); return -1;
    }
    if (control(0x40, 0xcf, 1, 0, NULL, 0) < 0 ||
        control(0x40, 0xc5, 0, 0, NULL, 0) < 0) return -1;
    memset(label, ' ', sizeof label);
    memcpy(label, "CC2530", 6); memcpy(label + 16, "DID: 0050", 9);
    if (control(0x40, 0xc8, 1, 0, label, sizeof label) < 0) return -1;
    target_touched = 1;
    if (reset_debug() < 0 || read_status(&status) < 0 ||
        halted(status, 1, "reset debug") < 0 ||
        get_chip_id(&chip, &revision) < 0) return -1;
    if (chip != 0xa5) { fprintf(stderr, "Chip ID inatteso: %02x\n", chip); return -1; }
    fprintf(stderr, "CC2530 chip=%02x revisione=%02x; CPU arrestata dopo reset.\n", chip, revision);
    return 0;
}

