// Promoted unsigned-byte arithmetic: hardware byte operations and exact extension.
#include "t.h"
volatile u8 a, b;
volatile s8 s;
volatile u16 w;
static void show(void)
{
  u8 truncated;
  p16(a * b); p16(a * 14);
  p8((u8)(a * 14)); p8((u8)(14 * a));
  truncated = a * 14; p8(truncated);
  p16(a / b); p16(a % b); p16(a % 8);
  p16(100 / a); p16(100 % a);
  p16(w % 8); p16(w % 256);
  p16((u16)(s % 8)); p16((u16)(s % 4));
  nl();
}
int main(void)
{
  a = 20; b = 14; s = -13; w = 0x1235; show();
  a = 250; b = 3; s = 13; w = 0xfffe; show();
  a = 200; b = 100; s = -128; w = 7; show();
  done();
  return 0;
}
