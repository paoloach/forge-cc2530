#include "t.h"
// stores to static objects combined into one per byte (macro bodies opened), constant
// locals, constant array indexes; calls and reads in between must see each store
#define st(x) do { x } while (__LINE__ == -1)
typedef struct { u8 h, l, dh, dl, v, len, ca, cb; } D;
typedef struct { u8 t : 3; u8 c : 1; u8 u : 1; u8 r : 3; u8 aps : 3; u8 fb : 5; u8 cap; u8 m[2]; u16 sm; u16 w : 10; u16 x : 6; } N;
D d0, darr[3];
N nd;
u8 b1, b2;
u16 w1;
u32 l1;
volatile u8 vb;
u8 seen;
static void look(void) { seen = d0.ca; }
static void dump(void)
{
  u8 *p = (u8 *)&d0;
  u8 i;
  for (i = 0; i < sizeof d0; i++) p8(p[i]);
  p = (u8 *)&nd;
  for (i = 0; i < sizeof nd; i++) p8(p[i]);
  nl();
}
static void dma(u8 *buf, u16 cnt, u8 mode)
{
  D *ch = &d0;
  st( ch->h = (u8)((u16)buf >> 8); ch->l = (u8)(u16)buf; );
  st( ch->v &= ~0xe0; ch->v |= (mode << 5); );
  st( ch->len = (u8)cnt; ch->v &= ~0x1f; ch->v |= (u8)(cnt >> 8); );
  st( ch->ca &= ~0x80; ch->ca |= (0 << 7); );
  st( ch->ca &= ~0x60; ch->ca |= (0 << 5); );
  st( ch->ca &= ~0x1f; ch->ca |= 0x12; );
  st( ch->cb &= ~0xc0; ch->cb |= 0x40; );
  st( ch->cb &= ~0x08; ch->cb |= (mode << 3); );
}
int main(void)
{
  const u8 k = 3;
  D *q = &darr[1];
  u8 n = 2;
  u8 *pb = &b2;
  u8 i;
  for (i = 0; i < sizeof nd; i++) ((u8 *)&nd)[i] = 0x5A ^ i;
  d0.ca = 0xFF; d0.cb = 0x0F; d0.v = 0x77;
  dma((u8 *)0x1234, 0x0567, 1); dump();
  dma((u8 *)0xABCD, 0x1FFF, 0); dump();
  nd.t = 0; nd.c = 0; nd.u = 1; nd.r = 5;
  nd.aps = 0; nd.fb = 2;
  nd.cap = 0x8f; nd.m[0] = 0; nd.m[1] = 0x11;
  nd.sm |= 0x0040; nd.sm &= 0xFF7F;
  nd.w = 0x2AB; nd.x = 9; nd.w = 0x155;
  dump();
  /* a call between the stores sees the first one */
  d0.ca = 1; look(); d0.ca = 2; p8(seen);
  /* a read between the stores sees the first one */
  b1 = 7; b2 = b1; b1 = 9; p8(b1); p8(b2);
  b1 |= 0x30; b1 &= 0x3F; b1 |= k; p8(b1);
  b1 = n; b1 |= (u8)(n << 4); p8(b1);
  w1 = 0x1234; w1 |= 0x8001; w1 &= 0xF0FF; p16(w1);
  l1 = 0x11223344; l1 &= 0xFF00FF00; l1 |= 0x55; p32(l1);
  vb = 1; vb |= 2; vb &= 3; p8(vb);
  nl();
  /* constant locals and constant indexes */
  q->h = k; q[1].l = k + 1; darr[0].len = n; darr[k - 1].ca = 0xC3;
  for (i = 0; i < 3; i++) { p8(darr[i].h); p8(darr[i].l); p8(darr[i].len); p8(darr[i].ca); }
  *pb = 0x66; p8(b2);
  n = 5; p8(n);
  nl();
  /* constant conditions: the live branch joins the stores around it */
  if (sizeof(int) == 2 && k) { b1 = 0x10; } else { b1 = 0x20; }
  b1 |= 1;
  if (!k) b1 = 0x55;
  b1 |= 2;
  p8(b1);
  /* a dead branch something jumps into stays */
  i = 0;
  if (0) { mid: b2 |= 0x40; goto out; }
  b2 = 0x80;
  if (i++ == 0) goto mid;
out:
  p8(b2);
  nl();
  done();
  return 0;
}
