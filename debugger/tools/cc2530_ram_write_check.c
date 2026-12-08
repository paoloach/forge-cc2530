/* One-location, save/restore test of CC2530F256 RAM writes and aliasing.
 * It modifies IDATA e0 / XDATA 1fe0 only, restores the byte before reset,
 * and never writes flash or peripheral registers. */
#define _DEFAULT_SOURCE
#include "cc2530_probe.h"
#include <signal.h>
#include <stdint.h>
#include <stdio.h>

int main(void) {
    struct cpu_state before, after;
    struct sigaction action = {0};
    uint8_t chipinfo[2], old, value, actual, alias;
    int rc = 1, saved = 0, dirty = 0;
    action.sa_handler = on_signal;
    sigemptyset(&action.sa_mask);
    sigaction(SIGINT, &action, NULL);
    sigaction(SIGTERM, &action, NULL);
    if (open_probe() < 0 || read_xdata(0x6276, chipinfo, 2) < 0) goto done;
    if (((chipinfo[0] >> 4) & 7) != 4 || (chipinfo[1] & 7) != 7) {
        fprintf(stderr, "Test applicabile solo a CC2530F256 con 8 KiB SRAM.\n");
        goto done;
    }
    if (read_cpu_state(&before) < 0 || read_idata(0xe0, &old, 1) < 0 ||
        read_xdata(0x1fe0, &alias, 1) < 0) goto done;
    if (old != alias) { fprintf(stderr, "Alias IDATA/XDATA non corrispondente.\n"); goto done; }
    saved = 1;
    dirty = 1; /* A failed transfer can still have modified the cell. */
    value = (uint8_t)(old ^ 0x5a);
    if (write_idata_ram(0xe0, &value, 1) < 0 || read_xdata(0x1fe0, &actual, 1) < 0 || actual != value) {
        fprintf(stderr, "Scrittura IDATA o verifica tramite XDATA fallita.\n"); goto restore;
    }
    value = (uint8_t)(old ^ 0xa5);
    if (write_xdata_ram(0x1fe0, &value, 1) < 0 || read_idata(0xe0, &actual, 1) < 0 || actual != value) {
        fprintf(stderr, "Scrittura XDATA o verifica tramite IDATA fallita.\n"); goto restore;
    }
    rc = 0;
restore:
    if (saved && dirty) {
        /* Restore even after a handled SIGINT/SIGTERM. USB failure or forced
         * termination can still prevent it; report any failed restoration. */
        if (interrupted) { interrupted = 0; rc = 1; }
        if (write_xdata_ram(0x1fe0, &old, 1) < 0 ||
            read_xdata(0x1fe0, &actual, 1) < 0 || read_idata(0xe0, &alias, 1) < 0 ||
            actual != old || alias != old) {
            fprintf(stderr, "Ripristino RAM non confermato.\n"); rc = 1;
        } else {
            dirty = 0;
            printf("RAM ripristinata: IDATA[e0] = XDATA[1fe0] = %02x\n", old);
        }
        if (read_cpu_state(&after) < 0 || !same_cpu_state(&before, &after)) {
            fprintf(stderr, "Contesto CPU non ripristinato.\n"); rc = 1;
        } else puts("Contesto CPU preservato: OK");
    }
done:
    if (dirty) fprintf(stderr, "ATTENZIONE: contenuto della cella SRAM non verificato.\n");
    if (cleanup()) rc = 1;
    return rc;
}
