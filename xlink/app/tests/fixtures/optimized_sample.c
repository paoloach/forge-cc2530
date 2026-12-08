#include "defs.h"
static unsigned char sbuf[8];
static unsigned int scount = 3;
unsigned char gval;
unsigned char garr[4];
struct big { unsigned char a; unsigned int b[3]; } gbig;
union u { unsigned char c; unsigned int i; } gun;
unsigned char *gptr;

static unsigned char sq(unsigned char x)
{
  return x * x + 1;
}

static unsigned char pick(unsigned char x)
{
  if (x == 1) return 10;
  if (x == 2) return 20;
  if (x == 3) return 30;
  return 0;
}

unsigned char work(unsigned char n)
{
  unsigned char i, s = 0;
  for (i = 0; i < n; i++)
  {
    s += sq(i);
    sbuf[i & 7] = s;
  }
  return s + pick(n);
}

void main(void)
{
  gval = work(4);
  gval += hdr_twice(gval);
  gbig.b[1] = scount;
  gun.i = 5;
  garr[1] = gval;
  scount++;
  for (;;) {}
}

unsigned char ticks;

#pragma vector=0x33
__interrupt void timer_isr(void)
{
  ticks++;
}
