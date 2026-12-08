#include "t.h"
// switch on bytes: ascending steps with DEC/ADD and JZ, case values the byte cannot hold,
// signed bytes, fall-through, default or not; 16-bit switches still work
static u8 su(u8 x)
{
  switch (x) {
  case 0: return 10;
  case 1: case 2: return 11;
  case 3: return 12;
  case 0x20: return 13;
  case 0x21: x = 99; /* fall through */
  case 0x7F: return x;
  case 0x80: return 15;
  case 0xFE: return 16;
  case 0xFF: return 17;
  case 300: return 18;       /* never: a u8 is not 300 */
  case -1: return 19;        /* never: a u8 is not -1 */
  }
  return 0;
}
static u8 ss(s8 x)
{
  switch (x) {
  case -128: return 1;
  case -2: return 2;
  case -1: return 3;
  case 0: return 4;
  case 5: return 5;
  case 127: return 6;
  case 200: return 7;        /* never */
  default: return 9;
  }
}
static u8 sw(u16 x)
{
  switch (x) {
  case 0x0001: return 1;
  case 0x0101: return 2;
  case 0xFFFF: return 3;
  default: return 4;
  }
}
int main(void)
{
  u16 i;
  for (i = 0; i < 256; i++) {
    u8 r = su((u8)i);
    if (r) { p8((u8)i); p8(r); }
  }
  nl();
  for (i = 0; i < 256; i++) {
    u8 r = ss((s8)i);
    if (r != 9) { p8((u8)i); p8(r); }
  }
  nl();
  p8(sw(1)); p8(sw(0x101)); p8(sw(0xFFFF)); p8(sw(0x201)); p8(sw(0x100));
  nl();
  done();
  return 0;
}
