/* Verify each hardware breakpoint slot on the reset-vector LJMP target. */
#define _DEFAULT_SOURCE
#include "cc2530_probe.h"
#include <signal.h>
#include <stdio.h>
#include <unistd.h>

int main(void) {
    uint8_t vector[3], status, response, bank;
    uint16_t address, pc;
    unsigned slot, bp_bank;
    int rc = 1, armed = -1;
    struct sigaction action = {0};
    action.sa_handler = on_signal;
    sigemptyset(&action.sa_mask);
    sigaction(SIGINT, &action, NULL);
    sigaction(SIGTERM, &action, NULL);
    if (open_probe() < 0 || read_code(0, vector, 3) < 0) goto done;
    if (vector[0] != 0x02) {
        fprintf(stderr, "Il vettore di reset non e un LJMP; prova non applicabile.\n");
        goto done;
    }
    address = (uint16_t)(vector[1] << 8 | vector[2]);
    if (address == 0) { fprintf(stderr, "Destinazione reset non valida per la prova.\n"); goto done; }
    if (get_bank(&bank) < 0) goto done;
    bp_bank = address < 0x8000 ? 0 : bank;
    for (slot = 0; slot < 4; ++slot) {
        if (reset_debug() < 0 || read_status(&status) < 0 ||
            halted(status, 1, "reset") < 0 ||
            set_hw_breakpoint(slot, bp_bank, address, 1, &response) < 0) goto done;
        armed = (int)slot;
        if (command(0x4c, &response) < 0) goto done;
        for (unsigned attempt = 0; attempt < 500; ++attempt) {
            if (read_status(&status) < 0) goto done;
            if (status & STATUS_CPU_HALTED) break;
            usleep(1000);
        }
        if (halted(status, 1, "breakpoint") < 0 ||
            !(status & STATUS_HALT_BY_BREAKPOINT) || get_pc(&pc) < 0 || pc != address) {
            fprintf(stderr, "Breakpoint %u non ha arrestato il target all'indirizzo atteso.\n", slot);
            goto done;
        }
        if (set_hw_breakpoint(slot, bp_bank, address, 0, &response) < 0) goto done;
        armed = -1;
        printf("Breakpoint %u: banco=%u PC=%04x stato=%02x OK\n", slot, bp_bank, pc, status);
    }
    rc = 0;
done:
    if (armed >= 0 && !interrupted && dev && target_touched) {
        if (command(0x44, &response) < 0 ||
            set_hw_breakpoint((unsigned)armed, bp_bank, address, 0, &response) < 0) rc = 1;
    }
    return cleanup() ? 1 : rc;
}
