#include "t.h"
// virtual registers renumbered after optimization: values live across calls, long helpers
// and stack arguments that take their operands from virtual registers
u16 *gp; u16 gv[4] = { 3, 5, 7, 11 };
u32 many(u32 a, u32 b, u16 c, u16 d, u32 e) { return a * 3 + b / 5 + c + d + e % 7; }
u16 get(u8 i) { return gv[i & 3]; }
u32 deep(u8 n, u32 acc)
{
  u16 *p = gp; u16 x = get(n); u32 y = acc * x + n; u16 z;
  if (p != 0) { z = *p + x; } else { z = 1; }
  if (n > 0) y += deep(n - 1, y) / (z + 1);
  p32(y); p16(x); p16(z); nl();
  return y + x + z + (u16)p[1];
}
u32 keep(u16 a, u16 b, u16 c, u16 d)
{
  u16 *p = &gv[a & 3]; u16 q = get((u8)b); u32 r;
  r = many((u32)a * b, (u32)c * d, q, *p, (u32)q * 100000UL);
  r += many(r, r / (d + 1), c, a, r * r);
  *p = (u16)r; p32(r); p16(*p); p16(q); nl();
  return r + a + b + c + d;
}
int main(void)
{
  gp = &gv[1];
  p32(deep(4, 77)); nl();
  p32(keep(1000, 2000, 3000, 4000)); nl();
  p32(keep(2, 3, 5, 7)); nl();
  gp = 0;
  p32(keep(65535, 1, 65535, 2)); nl();
  done();
  return 0;
}