#include "t.h"
__sfr __no_init volatile union { unsigned char byte; struct { unsigned char b0 : 1; unsigned char b1 : 1; unsigned char b2 : 1; unsigned char b3 : 1; unsigned char b4 : 1; unsigned char b5 : 1; unsigned char b6 : 1; unsigned char b7 : 1; } bits; } @ 0x90;
u8 g1 = 1; u8 g2 = 2; u16 g3 = 0x100;
static u8 get(void) { return bits_dummy(); }static void show(u8 v) { p8(byte); p8(v); nl(); }
int main(void)
{
  u8 s, i;
  u16 w;
  byte = 0;
  bits.b7 = 1; show(0);
  bits.b0 = 1; show(bits.b0);
  bits.b7 = 0; show(bits.b7);
  bits.b3 = g1; show(bits.b3);
  bits.b3 = g2; show(bits.b3);
  bits.b4 = g3; show(bits.b4);
  s = bits.b0; bits.b0 = 0; show(s); bits.b0 = s; show(s);
  w = bits.b0; p16(w); nl();
  for (i = 0; i < 8; i++) { byte = (u8)(1u << i); if (bits.b0) p8(1); if (!bits.b3) p8(2); if (bits.b7 && bits.b0 == 0) p8(3); nl(); }
  byte = 0xff; s = (bits.b5 = 0); show(s); s = (bits.b5 = 3); show(s);
  if (bits.b6 == 1) p8(9); if (bits.b6 != 0) p8(10); nl();
  done();
  return 0;
}