// An interrupt function without calls (saved with PUSH, ends in RETI) while main runs.
#include "t.h"
#include <intrinsics.h>
#define SIM_IRQ (*(volatile u8 __xdata *)0x7002)
__sfr __no_init volatile union { unsigned char IEN0; struct { unsigned char b0:1, b1:1, b2:1, b3:1, b4:1, b5:1, b6:1, EA:1; }; } @ 0xA8;
__sfr __no_init volatile unsigned char FLAG @ 0x91;
volatile u8 fired;
u8 in8, o8; u16 in16, o16; u32 in32, o32; u8 buf[6];
__interrupt void isr(void);
#pragma vector = 0x03
__interrupt void isr(void)
{
  u8 st = EA; EA = 1;
  if (FLAG & 0x08) o8 = (u8)(in8 + 5); else o8 = 1;
  o16 = (u16)(in16 ^ 0x55AA);
  buf[0] = (u8)(in16 >> 8); buf[1] = (u8)in16; buf[2] = (u8)((buf[0] + buf[1]) ^ in8);
  EA = st;
  fired = 1;
}
u16 work(u16 s)
{
  u8 i, j; u32 t = 0x12345678UL; u8 tab[8];
  for (i = 0; i < 8; i++) tab[i] = (u8)(s + i * 17);
  for (i = 0; i < 40; i++) {
    for (j = 0; j < 8; j++) { s = (u16)(s * 13 + tab[j]); t = t + (u32)s * 3; tab[j] ^= (u8)(t >> 5); }
    if (s & 1) t /= 3; else t ^= (u32)s * i;
  }
  p32(t);
  return s;
}
int main(void)
{
  u8 i, k;
  FLAG = 0x18; in8 = 0xB7; in16 = 0xBEEF; in32 = 0x89ABCDEFUL;
  SIM_IRQ = 3;
  __enable_interrupt();
  for (k = 0; k < 12; k++) p16(work((u16)(k * 4001 + 3)));
  while (!fired) ;
  __disable_interrupt();
  nl();
  p8(o8); p16(o16); p32(o32); for (i = 0; i < 6; i++) p8(buf[i]); nl();
  done();
  return 0;
}
