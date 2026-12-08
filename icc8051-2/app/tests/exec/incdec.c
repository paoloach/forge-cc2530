#include "t.h"
// increments and decrements by one at 8 and 16 bits, across every carry/borrow boundary,
// in registers, globals and through pointers, with and without the value used
u8 g8;
u16 g16;
s16 gs16;
u8 arr[4];
static u16 vals[] = { 0x0000, 0x00FE, 0x00FF, 0x0100, 0x01FF, 0x7FFF, 0x8000, 0xFFFE, 0xFFFF };
static void t16(u16 v)
{
  u16 a = v, b = v;
  a++; b--;
  p16(a); p16(b);
  ++a; --b;
  p16(a); p16(b);
  p16(a++); p16(b--); p16(a); p16(b);
  nl();
}
static u16 count(u16 n)
{
  u16 k = n, c = 0;
  while (k) { c++; k--; }
  return c;
}
static u16 sum(u8 *p, u16 n)
{
  u16 s = 0, i;
  for (i = 0; i < n; i++) s += p[i];
  return s;
}
int main(void)
{
  u8 i, c;
  s8 sc;
  s16 si;
  u8 *pp = arr;
  for (i = 0; i < sizeof vals / sizeof vals[0]; i++) t16(vals[i]);
  c = 0xFF; c++; p8(c); c--; p8(c); c--; p8(c);
  sc = 127; sc++; p8((u8)sc); sc--; p8((u8)sc);
  si = -1; si++; p16((u16)si); si--; si--; p16((u16)si);
  g8 = 0xFF; g8++; p8(g8); g8--; p8(g8);
  g16 = 0x00FF; g16++; p16(g16); g16--; p16(g16); g16 = 0; g16--; p16(g16); g16++; p16(g16);
  gs16 = 0x7FFF; gs16++; p16((u16)gs16);
  nl();
  arr[0] = 1; arr[1] = 0xFF; arr[2] = 0; arr[3] = 7;
  pp[1]++; pp[2]--; (*pp)++;
  p8(arr[0]); p8(arr[1]); p8(arr[2]); p16(sum(arr, 4)); p16(count(300)); p16(count(0)); p16(count(256));
  nl();
  done();
  return 0;
}
