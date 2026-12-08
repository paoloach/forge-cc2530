// What a call passes in registers, as the dataflow pass sees it: mixed widths, stack
// arguments, pointers to functions, values computed just before a call.
#include "t.h"
u32 acc;
u8 g8;
u16 g16;
static void f0(void) { acc += g8; }
void f1(u8 a) { acc = acc * 3 + a; }
void f2(u16 a, u8 b) { acc = acc * 5 + a + b; }
void f3(u8 a, u16 b, u8 c) { acc = acc * 7 + a + b * 2 + c * 3; }
void f4(u32 a, u8 b) { acc ^= a + b; }
void f5(u8 a, u8 b, u8 c, u8 d, u8 e, u8 f) { acc = acc * 11 + a + b * 2 + c * 4 + d * 8 + e * 16 + (u32)f * 32; }
void f6(u16 *p, u32 v) { *p = (u16)(v >> 3); acc += *p; }
u8 r1val(u8 a) { return (u8)(a + 1); }
void (*const table[3])(u8) = { f1, f1, f1 };
void run(u8 k)
{
  u8 x = (u8)(k + 3), y = (u8)(k * 5);
  u16 z = (u16)(k * 1000);
  g8 = 7; f0();
  g8 = 9; f1(x);
  f1(0);
  f2(z, y);
  f2(0x1234, 5);
  f3(x, z, y);
  f3(1, 2, 3);
  f4((u32)z * z, x);
  f5(x, y, 3, 4, (u8)(x + y), 6);
  f6(&g16, (u32)z * 3);
  table[k % 3](x);
  f1(r1val(r1val(x)));
  f2(r1val(x), r1val(y));
  g8 = y; f0(); if (acc & 1) { acc >>= 1; f0(); }
}
int main(void)
{
  u8 i;
  for (i = 0; i < 12; i++) { run(i); p32(acc); p16(g16); }
  nl();
  done();
  return 0;
}
