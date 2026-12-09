// Instructions that do nothing (`ICC_NOPEEPNOOP`): ORL A,#0 / XRL A,#0 / ANL A,#0xFF, ADD A,#0
// (removed, ADDC turned into ADD, or CLR C) and PUSH A ... POP A pairs.
#include "t.h"
volatile u16 w, v;
volatile u32 l;
volatile u8 bytes[4];
u8 __generic *gp;
static u16 events;

static u8 test_bits(u16 e)
{
  u8 r = 0;
  if (e & 1) r |= 1;
  if (e & 2) r |= 2;
  if ((e & 3) != 0) r |= 4;
  if (e & 0x20) r |= 8;
  if (!(e & 0x80)) r |= 0x10;
  if (e & 0x8000) r |= 0x20;
  if ((e & 0x0300) == 0) r |= 0x40;
  return r;
}

static u16 add_consts(u16 x)
{
  u16 a = x + 0x8000;
  u16 b = x + 0x100;
  u16 c = x - 0x200;
  u16 d = x | 0x1200;
  u16 e = x ^ 0x0300;
  u16 f = x & 0xff00;
  u16 g = x & 0x00ff;
  p16(a); p16(b); p16(c); p16(d); p16(e); p16(f); p16(g);
  return a ^ b ^ c;
}

static u32 add_long(u32 x)
{
  return x + 0x10000UL;
}

static u16 divs(u16 a, u16 b)
{
  u16 q = a / b;
  u16 r = a % b;
  u16 q2 = (a + 3) / (b | 1);
  return q + r * 3 + q2;
}

static u8 gload(u8 __generic *p) { return *p + 1; }

int main(void)
{
  u16 i;
  for (i = 0; i < 6; i++) {
    static const u16 vals[6] = { 0, 1, 2, 0x83, 0x8320, 0xffff };
    events = vals[i];
    p8(test_bits(events));
    p16(add_consts(events));
    p32(add_long(l + events));
    nl();
  }
  w = 1000; v = 7; p16(divs(w, v));
  w = 65535; v = 255; p16(divs(w, v));
  w = 5; v = 1000; p16(divs(w, v));
  nl();
  bytes[0] = 0x41; bytes[1] = 0xfe;
  gp = (u8 __generic *)&bytes[0]; p8(gload(gp));
  gp = (u8 __generic *)&bytes[1]; p8(gload(gp));
  nl();
  done();
  return 0;
}
