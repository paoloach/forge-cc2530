/* Persistent experimental console using the verified probe primitives. */
#define _DEFAULT_SOURCE
#include "cc2530_probe.h"
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <ctype.h>

static void help(void) {
    puts("Comandi (indirizzi e valori esadecimali):\n"
         "  status                 stato CPU e PC se arrestata\n"
         "  regs                   registri (CPU arrestata)\n"
         "  mem code|data|idata|xdata INDIRIZZO [NUMERO] (max 40 hex)\n"
         "  break BANCO INDIRIZZO  abilita breakpoint hardware 0\n"
         "  delete                 disabilita breakpoint 0\n"
         "  step | continue | halt controllo esecuzione\n"
         "  reset                  reset in debug, CPU arrestata\n"
         "  help | quit            aiuto / reset normale e uscita");
}

static int number(const char *s, unsigned limit, unsigned *out) {
    char *end;
    unsigned long n;
    if (!s || !*s || *s == '-' || *s == '+') return -1;
    errno = 0;
    n = strtoul(s, &end, 16);
    if (errno || *end || n > limit) return -1;
    *out = (unsigned)n;
    return 0;
}

static int require_halted(void) {
    uint8_t s;
    if (read_status(&s) < 0) return -1;
    if (!(s & STATUS_CPU_HALTED)) {
        fprintf(stderr, "CPU attiva: usare halt prima del comando.\n");
        return 1;
    }
    return 0;
}


int main(int argc, char **argv) {
    char line[256];
    unsigned bp_bank = 0, bp_address = 0;
    int armed = 0, rc = 0;
    uint8_t response;
    if (argc == 2 && !strcmp(argv[1], "--help")) { help(); return 0; }
    if (argc != 1) { fprintf(stderr, "Uso: %s [--help]\n", argv[0]); return 2; }
    setvbuf(stdout, NULL, _IOLBF, 0);
    struct sigaction action = {0};
    action.sa_handler = on_signal;
    sigemptyset(&action.sa_mask);
    sigaction(SIGINT, &action, NULL);
    sigaction(SIGTERM, &action, NULL);
    if (open_probe() < 0) { rc = 1; goto done; }
    help();
    while (!interrupted) {
        char *args[5], *p, *save = NULL;
        int n = 0, h;
        unsigned a, b;
        printf("cc2530> "); fflush(stdout);
        if (!fgets(line, sizeof line, stdin)) break;
        if (!strchr(line, '\n') && !feof(stdin)) {
            int c; while ((c = getchar()) != '\n' && c != EOF) {}
            fprintf(stderr, "Riga troppo lunga\n"); continue;
        }
        for (p = strtok_r(line, " \t\r\n", &save); p && n < 5;
             p = strtok_r(NULL, " \t\r\n", &save)) args[n++] = p;
        if (!n) continue;
        if (!strcmp(args[0], "quit") && n == 1) break;
        if (!strcmp(args[0], "help") && n == 1) { help(); continue; }
        if (!strcmp(args[0], "status") && n == 1) {
            uint8_t s, bank; uint16_t pc;
            if (read_status(&s) < 0) { rc = 1; break; }
            printf("stato=%02x CPU=%s", s, s & STATUS_CPU_HALTED ? "arrestata" : "attiva");
            if (s & STATUS_CPU_HALTED) {
                if (get_pc(&pc) < 0 || get_bank(&bank) < 0) { rc = 1; break; }
                printf(" PC=%04x FMAP=%u", pc, bank);
            }
            putchar('\n'); continue;
        }
        if (!strcmp(args[0], "halt") && n == 1) {
            if (command(0x44, &response) < 0 || read_status(&response) < 0 ||
                halted(response, 1, "halt") < 0) { rc = 1; break; }
            printf("CPU arrestata, stato=%02x\n", response); continue;
        }
        if (!strcmp(args[0], "reset") && n == 1) {
            if (armed && (command(0x44, &response) < 0 ||
                set_hw_breakpoint(0, bp_bank, (uint16_t)bp_address, 0, &response) < 0)) {
                rc = 1; break;
            }
            armed = 0;
            if (reset_debug() < 0 || read_status(&response) < 0 ||
                halted(response, 1, "reset") < 0) { rc = 1; break; }
            puts("CPU arrestata dopo reset; breakpoint disabilitato."); continue;
        }
        if ((!strcmp(args[0], "step") || !strcmp(args[0], "continue")) && n == 1) {
            h = require_halted(); if (h < 0) { rc = 1; break; } if (h) continue;
            if (command(!strcmp(args[0], "step") ? 0x5c : 0x4c, &response) < 0 ||
                read_status(&response) < 0) { rc = 1; break; }
            if (!strcmp(args[0], "step") && halted(response, 1, "step") < 0) { rc = 1; break; }
            printf("stato=%02x CPU=%s\n", response, response & STATUS_CPU_HALTED ? "arrestata" : "attiva"); continue;
        }
        if (!strcmp(args[0], "regs") && n == 1) {
            struct cpu_state state;
            h = require_halted(); if (h < 0) { rc = 1; break; } if (h) continue;
            if (read_cpu_state(&state) < 0) { rc = 1; break; }
            print_cpu_state(&state); continue;
        }
        if (!strcmp(args[0], "mem") && (n == 3 || n == 4)) {
            uint8_t data[64]; unsigned count = 16, limit;
            int result;
            if (strcmp(args[1], "code") && strcmp(args[1], "data") &&
                strcmp(args[1], "idata") && strcmp(args[1], "xdata")) goto invalid;
            limit = (!strcmp(args[1], "data") || !strcmp(args[1], "idata")) ? 0xff : 0xffff;
            if (number(args[2], limit, &a) || (n == 4 && number(args[3], 64, &count)) ||
                !count || count > limit + 1 - a) goto invalid;
            h = require_halted(); if (h < 0) { rc = 1; break; } if (h) continue;
            if (!strcmp(args[1], "code")) result = read_code((uint16_t)a, data, count);
            else if (!strcmp(args[1], "xdata")) result = read_xdata((uint16_t)a, data, count);
            else if (!strcmp(args[1], "data")) result = read_direct((uint8_t)a, data, count);
            else result = read_idata((uint8_t)a, data, count);
            if (result < 0) { rc = 1; break; }
            print_bytes(args[1], data, count); continue;
        }
        if (!strcmp(args[0], "break") && n == 3) {
            if (number(args[1], 7, &a) || number(args[2], 0xffff, &b) || (b < 0x8000 && a != 0)) goto invalid;
            h = require_halted(); if (h < 0) { rc = 1; break; } if (h) continue;
            if (set_hw_breakpoint(0, a, (uint16_t)b, 1, &response) < 0) { rc = 1; break; }
            bp_bank = a; bp_address = b; armed = 1;
            printf("Breakpoint 0: banco=%u indirizzo=%04x\n", a, b); continue;
        }
        if (!strcmp(args[0], "delete") && n == 1) {
            h = require_halted(); if (h < 0) { rc = 1; break; } if (h) continue;
            if (set_hw_breakpoint(0, bp_bank, (uint16_t)bp_address, 0, &response) < 0) { rc = 1; break; }
            armed = 0; puts("Breakpoint 0 disabilitato."); continue;
        }
invalid:
        fprintf(stderr, "Comando o argomenti non validi; usare help.\n");
    }
    if (interrupted) rc = 1;
done:
    /* cleanup resets the target even when breakpoint configuration is uncertain. */
    if (armed && !interrupted && dev && target_touched) {
        if (command(0x44, &response) < 0 ||
            set_hw_breakpoint(0, bp_bank, (uint16_t)bp_address, 0, &response) < 0) rc = 1;
    }
    return cleanup() ? 1 : rc;
}
