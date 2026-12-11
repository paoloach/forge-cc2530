#include "t.h"

volatile __xdata u8 byte_value;
volatile __xdata u16 word_value;

/* Small branches with both equality senses and constants that set the high bit. */
u8 near_compare(u8 x)
{
  if (x == 0xff)
    return 23;
  if (x != 0x80)
    return 17;
  return 39;
}

/* The block must span more than one short branch. The first operations update A and C. */
#define N8 asm("NOP\nNOP\nNOP\nNOP\nNOP\nNOP\nNOP\nNOP")
#define N128 N8; N8; N8; N8; N8; N8; N8; N8; N8; N8; N8; N8; N8; N8; N8; N8

#pragma optimize=no_cross_call
void far_equal(u8 x)
{
  if (x != 0xfe)
  {
    word_value += 257u;
    N128;
  }
}

#pragma optimize=no_cross_call
void far_not_equal(u8 x)
{
  if (x == 0xfe)
  {
    word_value ^= 513u;
    N128;
  }
}

int main(void)
{
  const u8 inputs[] = {0, 0x7f, 0x80, 0x81, 0xfd, 0xfe, 0xff};
  u8 i;
  for (i = 0; i < sizeof inputs; ++i)
  {
    byte_value = inputs[i];
    p8(near_compare(byte_value));
    far_equal(byte_value);
    far_not_equal(byte_value);
    p16(word_value);
  }
  nl();
  done();
  return 0;
}
