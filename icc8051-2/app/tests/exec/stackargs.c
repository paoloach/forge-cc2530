#include "t.h"
void o4(u32 a, u32 b, u32 c);
void o1(u32 a, u8 b, u32 c, u8 d, u16 e);
void o2(u16 a, u16 b, u16 c, u16 d, u16 e);
void og(u32 a, char __generic *p, char __generic *q, u8 x);
u32 ov(u16 a, u16 b, u8 c, u32 d, u16 e);
u32 gx = 0x11223344ul; u8 gb = 0x5a; char gs[3] = { 0x61, 0x62, 0x63 };
static void mine(u32 a, u8 b, u32 c, u8 d, u16 e) { p32(a); p8(b); p32(c); p8(d); p16(e); nl(); }
static void run(u32 v, u16 w, u8 c)
{
  char __generic *g = gs + 1;
  o4(v, gx, 0x01020304ul);
  o4(gx + v, v, gx);
  o1(v, c, gx, gb, w);
  o1(0x99887766ul, 3, v, c, w + 1);
  o2(w, 2, w + 1, gb, w);
  o2(1, 2, 3, 4, 5);
  og(v, gs, g, c);
  p32(ov(w, 1, c, v, w)); p32(ov(1, 2, 3, 4, 5)); nl();
  mine(v, c, gx, gb, w);
  p32(v); p16(w); p8(c); nl();
}
int main(void)
{
  run(0xaabbccddul, 0x1234, 7);
  done();
  return 0;
}