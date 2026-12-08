#include "t.h"
u8 add(u8 a, u8 b) { return a + b; }
u16 w2(u16 a, u16 b) { return a + b; }
u32 w4(u32 a) { return a ^ 0x01010101ul; }
u8 pick(u8 a, u8 b, u8 c) { if (a > b) return c; return a; }
__near_func u8 nf(u8 a) { return a ^ 0x55; }
void nothing(void) { }
static void charr(void)
{
  char a[10] = "ab";
  char b[4] = { 1, 2 };
  char c[6] = "";
  u8 i;
  for (i = 0; i < 10; i++) p8(a[i]);
  for (i = 0; i < 4; i++) p8(b[i]);
  for (i = 0; i < 6; i++) p8(c[i]);
  nl();
}
int main(void)
{
  u8 keep = 7;
  u16 k2 = 0x1234;
  nothing();
  p8(add(200, 100)); p16(w2(0xfff0, 0x20)); p32(w4(0x12345678ul)); p8(pick(3, 2, 9)); p8(pick(1, 2, 9)); p8(nf(0x0f)); nl();
  p8(keep); p16(k2); nl();
  charr();
  done();
  return 0;
}