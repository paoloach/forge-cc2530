#include "defs.h"

/* Fixture of the debug engine tests (cc2530_engine.py): recursion, several returns,
   nested calls, near and banked callees, a call through a function pointer, a function
   written in assembly (no CDB record) and a loop that never ends. */
volatile unsigned char gtick;
volatile unsigned char gstage;
unsigned int gfact;
unsigned char gval;

unsigned int fact(unsigned char n)
{
  if (n <= 1)
    return 1;
  return n * fact(n - 1);
}

unsigned char classify(unsigned char x)
{
  if (x == 0)
    return 10;
  if (x < 5)
    return 20;
  if (x < 10)
    return 30;
  return 40;
}

unsigned char leaf(unsigned char a)
{
  gtick++;
  return a + 1;
}

unsigned char __near_func nearleaf(unsigned char a)
{
  gtick += 2;
  return a + 2;
}

unsigned char outer(unsigned char a)
{
  unsigned char r;
  r = leaf(a);
  r += nearleaf(r);
  r = hdr_inc(r);
  return r;
}

extern unsigned char __near_func asmfn(unsigned char a);
unsigned char (*fp)(unsigned char) = leaf;

void spin(void)
{
  for (;;)
    gtick++;
}

void main(void)
{
  gstage = 1;
  gval = outer(3);

  gval += classify(gval);
  gfact = fact(4);
  gval += asmfn(2);
  gval += fp(1);


  gstage = 2;
  spin();
}
