#include "t.h"
struct S { u16 a; u16 b; u8 c[4]; };
u16 sum(u16 *q, u8 n)
{
  u16 t = 0;
  while (n--) t += *q++;
  return t;
}
u32 work(struct S *p, u16 *q, u8 n)
{
  u32 acc = 0;
  u16 v = p->a;
  u8 k;
  for (k = 0; k < n; k++) {
    p->b += q[k] + v;
    p->c[0] = (u8)(p->c[0] + p->b);
    p->c[3] ^= (u8)p->a;
    acc += p->b;
    acc += sum(q, k);
    p->a++;
    v = v + p->c[3];
  }
  return acc + v;
}