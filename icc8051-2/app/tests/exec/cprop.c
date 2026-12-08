#include "t.h"
// values of locals followed through straight code: f(x++) chains, compound assignments,
// branches that agree or not, loops, labels, switch, address-taken locals, dead stores
u8 g;
static u8 calls;
static void use8(u8 v) { p8(v); }
static u8 side(void) { calls++; return 7; }
static void bump(u8 *p) { (*p) += 10; }
int main(void)
{
  u8 id = 0, i, k, t;
  s8 s;
  u16 w;
  u8 a;
  use8(id++); use8(id++); use8(++id); use8(id); nl();
  k = 5; k += 3; k <<= 1; k |= 1; use8(k); k -= 20; use8(k); nl();
  s = -1; s--; p8((u8)s); w = 0xFFFF; w++; p16(w); w -= 2; p16(w); nl();
  t = 1;
  if (g) t = 2; else t = 2;
  use8(t);
  if (g) t = 3;
  use8(t);
  g = 1;
  if (g) t = 4; else t = 5;
  use8(t); nl();
  k = 0;
  for (i = 0; i < 3; i++) k += 2;
  use8(k); use8(i);
  k = 9;
  while (k > 6) k--;
  use8(k); nl();
  k = 1; i = 0;
again:
  use8(k);
  k = k + 1;
  if (++i < 3) goto again;
  nl();
  k = 2;
  switch (g) { case 1: k = 3; break; case 2: k = 4; }
  use8(k);
  k = 2;
  switch (g) { case 0: k = 7; break; default: break; }
  use8(k); nl();
  a = 1; bump(&a); use8(a);
  t = side(); t = 3; use8(t); use8(calls); nl();
  done();
  return 0;
}
