/* Hardware regression check; shared probe transport is in cc2530_probe.c. */
#define _DEFAULT_SOURCE
#include "cc2530_probe.h"
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

int main(void) {
    uint8_t info[8], label[32], vector[3], mapped[3], idregs[2], data[8], idata[8];
    uint8_t code_banked[3], flash_banked[3];
    uint8_t status_value, bank, acc, response, chip, revision;
    struct cpu_state before, after;
    uint16_t pc, expected_pc = 0, breakpoint_pc = 0;
    unsigned breakpoint_bank = 0;
    int breakpoint_armed = 0, rc = 1;
    setvbuf(stdout, NULL, _IOLBF, 0);
    signal(SIGINT, on_signal);
    signal(SIGTERM, on_signal);
    if (check(libusb_init(&ctx), "libusb init") < 0) goto done;
    dev = libusb_open_device_with_vid_pid(ctx, 0x11a0, 0xeb20);
    if (!dev) {
        fprintf(stderr, "SmartRF04EB 11a0:eb20 non accessibile\n");
        goto done;
    }
    if (check(libusb_reset_device(dev), "USB reset") < 0 ||
        check(libusb_set_configuration(dev, 1), "USB configuration") < 0 ||
        check(libusb_claim_interface(dev, 0), "USB claim") < 0) goto done;
    claimed = 1;
    if (control(0xc0, 0xc0, 0, 0, info, sizeof info) < 0) goto done;
    if (info[0] != 0x30 || info[1] != 0x25) {
        fprintf(stderr, "Il programmatore non segnala CC2530: %02x %02x\n",
                info[0], info[1]);
        goto done;
    }
    printf("SmartRF04EB: target CC2530, firmware %02x%02x revisione %02x%02x\n",
           info[3], info[2], info[5], info[4]);
    if (control(0x40, 0xcf, 1, 0, NULL, 0) < 0 ||
        control(0x40, 0xc5, 0, 0, NULL, 0) < 0) goto done;
    memset(label, ' ', sizeof label);
    memcpy(label, "CC2530", 6);
    memcpy(label + 16, "DID: 0050", 9);
    if (control(0x40, 0xc8, 1, 0, label, sizeof label) < 0) goto done;
    target_touched = 1;

    if (reset_debug() < 0 || read_status(&status_value) < 0 ||
        halted(status_value, 1, "reset debug") < 0 ||
        get_chip_id(&chip, &revision) < 0) goto done;
    printf("GET_CHIP_ID: chip=%02x revisione=%02x stato=%02x\n",
           chip, revision, status_value);
    if (chip != 0xa5) goto done;

    if (read_cpu_state(&before) < 0) goto done;
    print_cpu_state(&before);
    if (before.pc != 0 || before.bank != 1 || before.sp != 0x07 || before.dps != 0) goto done;

    if (read_code(0, vector, sizeof vector) < 0 ||
        read_xdata(0x8000, mapped, sizeof mapped) < 0 ||
        read_code(0x8000, code_banked, sizeof code_banked) < 0 ||
        read_flash_bank(1, 0x8000, flash_banked, sizeof flash_banked) < 0 ||
        read_xdata(0x6249, idregs, sizeof idregs) < 0 ||
        read_direct(0, data, sizeof data) < 0 ||
        read_idata(0, idata, sizeof idata) < 0 ||
        read_cpu_state(&after) < 0) goto done;
    print_bytes("CODE[0000..0002]", vector, sizeof vector);
    print_bytes("XDATA flash banco 0[8000..8002]", mapped, sizeof mapped);
    print_bytes("CODE FMAP=1[8000..8002]", code_banked, sizeof code_banked);
    print_bytes("XDATA flash banco 1[8000..8002]", flash_banked, sizeof flash_banked);
    print_bytes("XDATA CHIPREV/CHIPID[6249..624a]", idregs, sizeof idregs);
    print_bytes("DATA diretta[00..07]", data, sizeof data);
    print_bytes("IDATA[00..07]", idata, sizeof idata);
    if (memcmp(vector, mapped, sizeof vector) != 0 ||
        memcmp(code_banked, flash_banked, sizeof code_banked) != 0 ||
        idregs[0] != revision || idregs[1] != chip ||
        memcmp(data, idata, sizeof data) != 0 ||
        !same_cpu_state(&before, &after)) {
        fprintf(stderr, "Verifica memorie o ripristino del contesto fallita\n");
        goto done;
    }
    puts("Letture CODE/DATA/IDATA/XDATA e ripristino del contesto: OK");

    if (reset_debug() < 0 || read_status(&status_value) < 0 ||
        halted(status_value, 1, "inizio passo") < 0 ||
        get_bank(&bank) < 0 || command(0x5c, &acc) < 0 ||
        read_status(&status_value) < 0 ||
        halted(status_value, 1, "fine passo") < 0 || get_pc(&pc) < 0) goto done;
    printf("STEP: A=%02x PC=%04x stato=%02x banco=%u\n", acc, pc, status_value, bank);
    if (vector[0] == 0x02) {
        expected_pc = (uint16_t)(vector[1] << 8 | vector[2]);
        printf("LJMP di reset: destinazione=%04x PC completo %s\n",
               expected_pc, pc == expected_pc ? "coerente" : "NON COERENTE");
        if (pc != expected_pc) goto done;
    }

    breakpoint_pc = vector[0] == 0x02 ? expected_pc : 0;
    breakpoint_bank = breakpoint_pc < 0x8000 ? 0 : bank;
    /* Do not resume directly onto a breakpoint: debug hardware can ignore the
       current instruction when continuing. Reset and reach it from CODE[0]. */
    if (reset_debug() < 0 || read_status(&status_value) < 0 ||
        halted(status_value, 1, "prima del breakpoint") < 0 ||
        set_hw_breakpoint(0, breakpoint_bank, breakpoint_pc, 1, &response) < 0) goto done;
    breakpoint_armed = 1;
    printf("Breakpoint 0 impostato a banco=%u CODE=%04x, risposta=%02x\n",
           breakpoint_bank, breakpoint_pc, response);
    if (command(0x4c, &response) < 0) goto done;
    for (unsigned attempt = 0; attempt < 500; attempt++) {
        if (read_status(&status_value) < 0) goto done;
        if (status_value & STATUS_CPU_HALTED) break;
        usleep(1000);
    }
    if (halted(status_value, 1, "attesa breakpoint") < 0 ||
        !(status_value & STATUS_HALT_BY_BREAKPOINT) || get_pc(&pc) < 0) goto done;
    printf("Breakpoint raggiunto: PC=%04x stato=%02x\n", pc, status_value);
    if (pc != breakpoint_pc) goto done;
    if (set_hw_breakpoint(0, breakpoint_bank, breakpoint_pc, 0, &response) < 0) goto done;
    breakpoint_armed = 0;

    if (command(0x4c, &response) < 0) goto done;
    usleep(10000);
    if (read_status(&status_value) < 0 ||
        halted(status_value, 0, "dopo RESUME") < 0) goto done;
    printf("RESUME: risposta=%02x stato=%02x (CPU attiva)\n", response, status_value);
    if (command(0x44, &response) < 0 || read_status(&status_value) < 0 ||
        halted(status_value, 1, "dopo HALT") < 0) goto done;
    printf("HALT: stato=%02x (CPU arrestata)\n", status_value);
    puts("Verifica completata: identita, PC16, registri, memorie, breakpoint, STEP, RESUME e HALT.");
    rc = 0;
done:
    if (dev && target_touched && breakpoint_armed) {
        command(0x44, &response);
        set_hw_breakpoint(0, breakpoint_bank, breakpoint_pc, 0, &response);
    }
    return cleanup() ? 1 : rc;
}

