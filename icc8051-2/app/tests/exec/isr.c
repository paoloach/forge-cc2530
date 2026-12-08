// Interrupt functions shaped like the Z-Stack MAC ones, fired by the simulator while main runs.
#include "t.h"
#include <intrinsics.h>
#define SIM_IRQ (*(volatile u8 __xdata *)0x7002)
#define XR(a) (*(volatile u8 __xdata *)(a))
__sfr __no_init volatile union { unsigned char IEN0; struct { unsigned char b0:1, b1:1, b2:1, b3:1, b4:1, b5:1, b6:1, EA:1; }; } @ 0xA8;
__sfr __no_init volatile unsigned char FLAGS1 @ 0x91;
__sfr __no_init volatile unsigned char FLAGS0 @ 0xE9;
__sfr __no_init volatile unsigned char S1CON @ 0x9B;

u8 hits[4];
u32 out[6];
u8 maxv;
volatile u8 fired;

static void hit(u8 k) { hits[k] = (u8)(hits[k] | (k + 1)); }
u16 scale(u16 a, u8 b) { return (u16)(a * b + 7); }
u32 mix(u32 a, u32 b, u16 c) { return a * 31 + (b ^ c); }

__interrupt void isr(void);
#pragma vector = 0x03
__interrupt void isr(void)
{
  u8 st, rfim, f, i;
  u16 w;
  u32 acc;
  u8 buf[6];
  st = EA; EA = 1;
  rfim = XR(0x61A4);
  S1CON = 0x00;
  if ((FLAGS1 & 0x08) & rfim) { FLAGS1 = (0x08 ^ 0xFF); hit(0); }
  else if ((FLAGS1 & 0x10) & rfim) { hit(1); }
  rfim = XR(0x61A3);
  if ((FLAGS0 & 0x04) & rfim) {
    i = 3;
    do { hit(2); } while (--i);
  }
  f = XR(0x6198);
  if ((s8)f > (s8)maxv) { maxv = f; }
  XR(0x6193) &= (u8)~1;
  if ((XR(0x6193) & 0x40) || (f & 0x80)) hit(3);
  w = scale(f, 3) + scale(rfim, 5);
  acc = 0;
  for (i = 0; i < 6; i++) buf[i] = (u8)(w >> (i & 7));
  for (i = 0; i < 6; i++) acc = mix(acc, buf[i], w);
  switch (f & 3) { case 0: w += 1; break; case 1: w -= 2; break; case 2: w ^= 0x55; break; default: w = (u16)(w / 7); }
  out[0] = acc;
  out[1] = w;
  out[2] = (u32)f * 100000UL / 7;
  out[3] = (s32)(s8)f >> 2;
  out[4] = rfim + (u16)f * rfim;
  out[5] = (rfim > 3 && f < 200) ? 11 : 22;
  fired = 1;
  EA = st;
}

u16 work(u16 seed)
{
  u8 i, j;
  u16 s = seed;
  u32 t = 0x12345678UL;
  u8 tab[8];
  for (i = 0; i < 8; i++) tab[i] = (u8)(s + i * 17);
  for (i = 0; i < 40; i++) {
    for (j = 0; j < 8; j++) { s = (u16)(s * 13 + tab[j]); t = t + (u32)s * 3; tab[j] ^= (u8)(t >> 5); }
    if (s & 1) t /= 3; else t ^= scale(s, i);
  }
  p32(t);
  return s;
}

int main(void)
{
  u8 i, k;
  XR(0x61A4) = 0x1F; XR(0x61A3) = 0x04; XR(0x6198) = 0xB5; XR(0x6193) = 0x41;
  FLAGS1 = 0x18; FLAGS0 = 0x04; maxv = 0x80;
  SIM_IRQ = 3;
  __enable_interrupt();
  for (k = 0; k < 12; k++) { p16(work((u16)(k * 4001 + 3))); }
  while (!fired) ;
  __disable_interrupt();
  nl();
  for (i = 0; i < 4; i++) p8(hits[i]);
  p8(maxv);
  for (i = 0; i < 6; i++) p32(out[i]);
  nl();
  done();
  return 0;
}
