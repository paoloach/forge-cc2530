#include "t.h"
// Sparse byte switches: shared ranges, isolated values, signed bytes, both endpoints,
// default/no-default and every way of leaving a case. The small switch must stay a chain.
static volatile u8 vu;
static volatile s8 vs;

static u8 ranges(u8 x)
{
  switch (x) {
  case 0: case 1: case 2: case 3: case 4: case 5:
    x = 10;
    break;
  case 7: case 8: case 9:
    x = 11;
    break;
  case 0x80:
    return 20;
  case 0xFE:
    x = 21;                 /* fall through */
  case 0xFF:
    return x;
  default:
    return 99;
  }
  return x;
}

static u8 no_default(u8 x)
{
  switch (x) {
  case 0: case 1: case 2: case 3: case 4: case 5:
    return 7;
  case 0x10: case 0x11: case 0x12: case 0x13: case 0x14: case 0x15:
    return 8;
  case 0xFE: case 0xFF:
    return 9;
  }
  return 42;
}

static u8 signed_ranges(s8 x)
{
  switch (x) {
  case -128: case -127: case -126:
    return 1;
  case -4: case -3: case -2: case -1:
    return 2;
  case 0: case 1: case 2: case 3: case 4:
    return 3;
  case 125: case 126: case 127:
    return 4;
  default:
    return 5;
  }
}

static u8 small(u8 x)
{
  switch (x) {
  case 0: case 1: return 1;
  case 0xFF: return 2;
  default: return 3;
  }
}

int main(void)
{
  u16 i;
  for (i = 0; i < 256; i++) {
    vu = (u8)i;
    p8(ranges(vu));
  }
  nl();
  for (i = 0; i < 256; i++) {
    vu = (u8)i;
    p8(no_default(vu));
  }
  nl();
  for (i = 0; i < 256; i++) {
    vs = (s8)i;
    p8(signed_ranges(vs));
  }
  nl();
  vu = 0; p8(small(vu));
  vu = 1; p8(small(vu));
  vu = 2; p8(small(vu));
  vu = 0xFF; p8(small(vu));
  nl();
  done();
  return 0;
}
