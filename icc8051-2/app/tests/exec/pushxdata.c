#include "t.h"

u16 source16 = 0x1234;
u32 source32 = 0x89abcdefUL;
volatile u16 volatile16 = 0x5678;
volatile u32 volatile32 = 0x10203040UL;

u32 consume(u16 a, u16 b, u16 c, u16 d, u32 e, u16 f, u32 g)
{
  return (u32)a + b + c + d + e + f + g;
}

u32 from_incoming(u16 a, u16 b, u16 c, u16 d, u32 e)
{
  u16 local = d + 1;
  u16 *p = &local;
  *p += a;
  return consume(a, b, c, local, e, d, source32);
}

int main(void)
{
  u16 *p = &source16;
  p32(consume(1, 2, 3, source16, source32, source16, source32));
  p32(consume(4, 5, 6, volatile16, volatile32, *p, source32));
  p32(from_incoming(7, 8, 9, source16, source32));
  nl();
  done();
  return 0;
}
