// Single-call static functions exercise selective inlining: small bodies are inlined while
// loops and switch stay out-of-line. Values survive returns, nesting, pointers and stack arguments.
#include "t.h"
struct R { u8 k; u32 v; u16 w; };
u32 acc; u16 g16; u8 arr[8]; u16 words[4]; struct R rec[2]; struct R *pr = &rec[1];
static u8 leaf1(u8 a) { return (u8)(a * 3 + 1); }
static u16 early(u16 a, u8 b) { u8 i; for (i = 0; i < 6; i++) { if (i == b) return (u16)(a + i); if (i == 4) break; if (i & 1) continue; a ^= (u16)(i << 4); } return a; }
static u32 inner(u32 x) { u8 buf[6]; u8 i; for (i = 0; i < 6; i++) buf[i] = (u8)(x >> (i * 4)); return (u32)buf[0] + buf[5] * 1000UL + x; }
static u32 middle(u32 x, u8 y) { u32 t = x + y; return inner(t) ^ y; }
static void sink(u16 *p, u8 n) { while (n--) *p = (u16)(*p * 5 + n); }
static u8 pick(u8 s) { switch (s & 7) { case 0: return 10; case 1: return 20; case 2: s += 3; break; case 5: return 55; default: s ^= 0xF0; } return s; }
static u16 forstack(u8 s) { return (u16)(s * 257u + 9); }
static u32 forfield(u16 s) { return 0x10000UL * s + s; }
static u16 forcomp(u8 s) { return (u16)(s + 1000); }
static void nothing(void) { arr[7]++; }
static u8 cond(u8 s) { return (u8)(s > 3 && s < 9); }
u16 many(u8 a, u8 b, u8 c, u8 d, u8 e, u8 f, u16 g) { return (u16)(a + b * 2 + c * 3 + d * 4 + e * 5 + f * 6 + g); }
void run(u8 k)
{
  u8 a = (u8)(k + 1), b = (u8)(k * 7), i;
  u16 c = (u16)(k * 1234), d = 5;
  u32 e = k * 100000UL, *pe = &acc;
  u16 *pw = &words[k & 3];
  acc = e;
  arr[k & 7] = leaf1(a);
  *pw += early(c, (u8)(b & 7));
  *pe += middle(e, b);
  sink(pw, (u8)(k & 3));
  for (i = 0; i < 3; i++) d += pick((u8)(i + k));
  g16 = many(a, b, a, b, a, b, forstack(a));
  pr->v = forfield(c);
  words[(k + 1) & 3] += forcomp(b);
  nothing();
  if (cond(a)) d += 100;
  p8(a); p8(b); p16(c); p16(d); p32(e); p32(acc); p16(*pw); p16(g16); p32(pr->v); p16(words[(k + 1) & 3]); p8(arr[k & 7]); p8(arr[7]); nl();
}
int main(void)
{
  u8 i;
  for (i = 0; i < 12; i++) run(i);
  done();
  return 0;
}
