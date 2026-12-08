#include "t.h"
struct S { u16 a; u16 b; u8 c[4]; };
u32 work(struct S *p, u16 *q, u8 n);
u16 sum(u16 *q, u8 n);
struct S s[3];
u16 arr[6] = { 1, 2, 3, 4, 5, 6 };
int main(void)
{
  struct S *p = s;
  u16 *q = arr;
  u16 keep = 0x5aa5, k2 = 0x1234;
  u8 i;
  for (i = 0; i < 3; i++, p++) {
    p->a = i; p->b = 100; p->c[0] = 1; p->c[3] = 9;
    p32(work(p, q, 4));
    p16(sum(q, 6)); p16(keep); p16(k2); p16(p->a); p16(p->b); p8(p->c[0]); p8(p->c[3]); nl();
  }
  done();
  return 0;
}