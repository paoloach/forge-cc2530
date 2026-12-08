// 32-bit constants stored through every kind of lvalue (the address must survive the load).
#include "t.h"
struct R { u8 k; u32 stamp; u32 mask; };
u32 arr[3]; u32 g; struct R recs[2]; struct R one; struct R *pr = &one; u32 *pu = &g; u8 idx = 1;
void stores(struct R *p, u32 *q, u8 i)
{
  p->stamp = 0x11223344UL; p->mask = 0;
  *q = 0x55667788UL;
  arr[0] = 0x01020304UL; arr[i] = 0xA1B2C3D4UL; arr[i + 1] = 1000000UL;
  recs[i].stamp = 0xCAFEBABEUL; recs[0].mask = 0x7FFF800UL;
  pr->mask = 0x80000000UL;
  pr->k = 5;
}
void inits(void)
{
  u32 t[3] = { 0x10203040UL, 0, 0xFFFFFFFFUL };
  struct R r = { 3, 0x31415926UL, 7 };
  u32 x = 0x27182818UL, *px = &x;
  p32(t[0]); p32(t[1]); p32(t[2]); p32(r.stamp); p32(r.mask); p32(x);
  *px = 0x99999999UL; p32(x);
  *px += 0x01010101UL; p32(x);
}
int main(void)
{
  u8 i;
  arr[2] = 9; g = 9; one.stamp = 9; one.mask = 9;
  stores(&recs[1], &g, idx);
  p32(g); *pu = 0; p32(g);
  for (i = 0; i < 3; i++) p32(arr[i]);
  for (i = 0; i < 2; i++) { p32(recs[i].stamp); p32(recs[i].mask); }
  p32(one.stamp); p32(one.mask); p8(one.k); nl();
  inits(); nl();
  done();
  return 0;
}
