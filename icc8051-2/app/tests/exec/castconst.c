#include "t.h"
// regression: a cast of a folded constant read (`(s8)q_ct[3]`) must cut the value
struct TOut { u8 tag; struct TIn ins[2]; s32 s; unsigned f : 3; unsigned g : 7; signed h : 5; unsigned i : 1; };
struct TOut q_so;
union { u32 l; u16 w[2]; u8 b[4]; } q_gu;
const u32 q_ct[4] = { 0xdb8d316eUL, 0x10000UL, 0x80000000UL, 0x10000UL };
u8 g0 = (u8)0x100UL;
u16 g1 = (u16)0xffffUL;
u32 g2 = (u32)0x1UL;
s8 g3 = (s8)0xffUL;
s16 g4 = (s16)0x1UL;
s32 g5 = (s32)0x10000UL;
u16 q_hits;
void qf0(u8 a, u16 b, u32 c, struct TIn *s)
{
}
void qf1(u8 a, u16 b, u32 c, struct TIn *s)
{
}
void qf2(u8 a, u16 b, u32 c, struct TIn *s)
{
  g5 ^= (s32)(((s8)(q_ct[3])));
}
static void qf3(u8 a, u16 b, u32 c, struct TIn *s)
{
}
static void qf4(u8 a, u16 b, u32 c, struct TIn *s)
{
}
static void dumpo(struct TOut *o)
{
}
static void dump(void)
{
  p32(q_gu.l); p8(g0); p16(g1); p32(g2); p8((u8)g3); p16((u16)g4); p32((u32)g5); p16(q_hits);
}
int main(void)
{
  qf2((u8)0x100UL, (u16)0x0UL, 0x100UL, &q_so.ins[0]);
  dump();
  done();
  return 0;
}
