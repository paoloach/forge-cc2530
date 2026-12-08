#ifndef CC2530_PROBE_H
#define CC2530_PROBE_H
#include <libusb.h>
#include <signal.h>
#include <stddef.h>
#include <stdint.h>
#define STATUS_STACK_OVERFLOW 0x01
#define STATUS_OSCILLATOR_STABLE 0x02
#define STATUS_DEBUG_LOCKED 0x04
#define STATUS_HALT_BY_BREAKPOINT 0x08
#define STATUS_CPU_HALTED 0x20
/* Debug configuration byte (SWRU191 table 3-2). The reset value 0x26 has
 * DMA_PAUSE set; reset_debug replaces it with SOFT_POWER_MODE|TIMER_SUSPEND. */
#define CONFIG_TIMER_SUSPEND 0x02
#define CONFIG_DMA_PAUSE 0x04
#define CONFIG_SOFT_POWER_MODE 0x20
#define DEBUG_CONFIG (CONFIG_SOFT_POWER_MODE | CONFIG_TIMER_SUSPEND)
struct cpu_state {
    uint16_t pc, dptr, dptr1;
    uint8_t bank, a, b, sp, psw, dps, r[8];
};


/* One probe session per process. open_probe enters debug with target reset;
 * cleanup performs normal reset, including after a partially failed open.
 * Every debug reset (reset_debug, also used by open_probe) enables DMA and
 * fails unless the configuration reads back as DEBUG_CONFIG. */
extern libusb_context *ctx;
extern libusb_device_handle *dev;
extern int claimed, target_touched;
extern volatile sig_atomic_t interrupted;
void on_signal(int sig);
int check(int result, const char *what);
int control(uint8_t type, uint8_t request, uint16_t value, uint16_t index, uint8_t *data, uint16_t length);
int open_probe(void);
int cleanup(void);
int reset_debug(void);
int read_status(uint8_t *value);
int halted(uint8_t value, int expected, const char *where);
int command(uint8_t cmd, uint8_t *result);
int get_pc(uint16_t *pc);
int get_bank(uint8_t *bank);
int get_chip_id(uint8_t *chip, uint8_t *revision);
int set_hw_breakpoint(unsigned number, unsigned bank, uint16_t address, int enable, uint8_t *response);
int read_cpu_state(struct cpu_state *state);
int same_cpu_state(const struct cpu_state *a, const struct cpu_state *b);
void print_cpu_state(const struct cpu_state *state);
int read_code(uint16_t address, uint8_t *output, size_t count);
int read_xdata(uint16_t address, uint8_t *output, size_t count);
int read_direct(uint8_t address, uint8_t *output, size_t count);
int read_idata(uint8_t address, uint8_t *output, size_t count);
/* CPU must be halted. XDATA writes are restricted to F256 SRAM 0000..1fff;
 * ranges may be partially written if USB fails. No flash or SFR writes. */
int write_idata_ram(uint8_t address, const uint8_t *input, size_t count);
int write_xdata_ram(uint16_t address, const uint8_t *input, size_t count);
int read_flash_bank(unsigned bank, uint16_t address, uint8_t *output, size_t count);
int erase_flash_page(uint32_t address);
int write_flash(uint32_t address, const uint8_t *input, size_t count);
void print_bytes(const char *label, const uint8_t *data, size_t count);
#endif
