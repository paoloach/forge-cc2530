/* Minimal source-debug fixture; no peripherals or persistent data. */
void main(void) {
    __asm("NOP");
    __asm("NOP");
    for (;;) {}
}
