/* Fixture CC2530 con runtime reale: casi a 32 bit, puntatori generici, frame XDATA, parametri.
   Compilata come GenericApp (banked, large, xdata_reentrant) senza ottimizzazioni. */
__no_init volatile unsigned long wide_u;
__no_init volatile signed long wide_s;
__no_init volatile unsigned char bytes[4];
__no_init unsigned int __xdata *lptr;
__no_init unsigned char __generic *gx;
__no_init unsigned char __generic *gd;
__no_init unsigned char __generic *gc;
__no_init unsigned char __generic *gu;
__no_init __data unsigned char dval;
__no_init volatile unsigned char sink;

void callee(unsigned char one, unsigned int two, unsigned char three, unsigned int four) {
 sink = one;
 sink = (unsigned char)two;
 sink = three;
 sink = (unsigned char)four;
 for (;;) {}
}

void main(void) {
 unsigned int local = 0x4567;
 lptr = &local;
 wide_u = 0x89abcdefUL;
 wide_s = -123456789L;
 bytes[0] = 0x11; bytes[1] = 0x22; bytes[2] = 0x33; bytes[3] = 0x44;
 dval = 0x5a;
 gx = (unsigned char __generic *)bytes;
 gd = (unsigned char __generic *)&dval;
 gc = (unsigned char __generic *)main;
 gu = (unsigned char __generic *)&dval;
 ((unsigned char __xdata *)&gu)[2] = 0xff;
 sink = (unsigned char)local;
 callee(0x2a, 0x1234, 0x56, 0x789a);
}
