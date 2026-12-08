// #pragma optimize=... per function: none/low/medium/no_inline/no_cross_call code must compute
// the same as the optimized code; static functions called once from or into them.
#include "t.h"
struct S { u8 a; u16 b; u32 c; };
u32 acc; u16 g16; u8 arr[8]; struct S st[2]; volatile u8 sinkv;
static u8 once_none(u8 a) { return (u8)(a * 7 + 3); }
#pragma optimize=none
static u16 none_static(u16 a, u8 b) { u8 i; for (i = 0; i < b; i++) a = (u16)(a * 3 + i); return a; }
#pragma optimize=none
void delay(u8 n) { while (n--) { sinkv = 0; sinkv = 0; } }
#pragma optimize=none
u32 none_mix(u8 k, u32 x, struct S *p)
{
  u8 buf[5]; u8 i; u32 t = x;
  for (i = 0; i < 5; i++) buf[i] = (u8)(t >> (i * 3)) ^ once_none((u8)(k + i));
  p->a = buf[k % 5]; p->b = (u16)(buf[0] * 256u + buf[4]); p->c = t + p->b;
  arr[k & 7] += buf[2];
  delay(2);
  return p->c ^ ((u32)buf[1] << 16);
}
#pragma optimize=low
u16 low_f(u16 a, u16 b) { u16 r = 0; while (b) { if (b & 1) r += a; a <<= 1; b >>= 1; } return r; }
#pragma optimize=medium
u32 med_f(u32 a, u8 s) { switch (s & 3) { case 0: return a + 1; case 1: return a << 3; case 2: return a ^ 0xA5A5A5A5UL; } return a - s; }
static u16 noinl_callee(u16 x) { return (u16)(x * 5 + 2); }
#pragma optimize=no_inline
u16 noinl(u16 x) { return noinl_callee(x) + 1; }
#pragma optimize=no_cross_call
void noxc(u8 k) { st[0].a = k; st[0].b = (u16)(k * 3); st[1].a = (u8)(k + 1); st[1].b = (u16)(k * 5); acc += st[0].b; acc += st[1].b; }
void xc(u8 k) { st[0].a = k; st[0].b = (u16)(k * 3); st[1].a = (u8)(k + 2); st[1].b = (u16)(k * 7); acc += st[0].b; acc += st[1].b; }
void run(u8 k)
{
  u32 e = k * 100003UL;
  acc = e;
  acc += none_mix(k, e, &st[k & 1]);
  g16 = none_static((u16)(k * 11), (u8)(k & 3));
  g16 += low_f((u16)(k + 3), (u16)(k * 9));
  acc ^= med_f(e, k);
  g16 ^= noinl((u16)k);
  noxc(k); xc(k);
  p32(acc); p16(g16); p8(st[0].a); p16(st[0].b); p32(st[k & 1].c); p8(st[1].a); p16(st[1].b); p8(arr[k & 7]); nl();
}
int main(void)
{
  u8 i;
  for (i = 0; i < 12; i++) run(i);
  done();
  return 0;
}