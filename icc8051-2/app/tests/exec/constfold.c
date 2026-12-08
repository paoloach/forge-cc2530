#include "t.h"
// reads of const objects with known initializers, constants on the left of commutative
// operators, bytes of a local reached through a pointer cast
const u8 cnt = 11;
const s8 neg = -3;
const u16 tab[4] = { 0x1234, 0xFFFF, 7 };
const struct { u8 a; s16 b; u32 c; } cs = { 9, -300, 0x01020304 };
const char *names[2] = { "ab", "cd" };   /* the array itself is not const */
const u8 *cp = &cnt;                     /* neither is this pointer */
u8 x8 = 5;
u16 x16 = 0x0102;
static u32 swapped(u32 v)
{
  u32 t;
  ((u8 *)&t)[0] = ((u8 *)&v)[3];
  ((u8 *)&t)[1] = ((u8 *)&v)[2];
  ((u8 *)&t)[2] = ((u8 *)&v)[1];
  ((u8 *)&t)[3] = ((u8 *)&v)[0];
  return t;
}
int main(void)
{
  u8 i;
  p16(2 * cnt); p16(sizeof(u16) * cnt); p8((u8)neg); p16((u16)(neg * 2));
  for (i = 0; i < 4; i++) p16(tab[i]);
  p16(tab[1] + 1); p16(tab[3]);
  p8(cs.a); p16((u16)cs.b); p32(cs.c);
  nl();
  names[1] = "xy";
  p8(names[1][0]); p8(names[0][1]);
  cp = &x8; p8(*cp);
  nl();
  p16(3 * x8); p16(2 * x16); p16(4 * x16); p16(1 + x16); p8(0xF0 & x8); p8(0x80 | x8); p8(0xFF ^ x8);
  p32(swapped(0x11223344));
  nl();
  done();
  return 0;
}
