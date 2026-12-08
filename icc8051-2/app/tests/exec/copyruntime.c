#include "t.h"

struct Small { u8 bytes[10]; };
struct Large { u8 bytes[256]; };
struct Small source, destination;
struct Large big_source, big_destination;

void copy_small(struct Small *dst, struct Small *src)
{
  *dst = *src;
}

void copy_large(void)
{
  big_destination = big_source;
}

u16 take_struct(u16 a, u16 b, u16 c, u16 d, struct Small value)
{
  return a + b + c + d + value.bytes[0] + value.bytes[9];
}

int main(void)
{
  u16 i;
  for (i = 0; i < 10; i++) source.bytes[i] = (u8)(i + 11);
  copy_small(&destination, &source);
  p8(destination.bytes[0]);
  p8(destination.bytes[9]);
  p16(take_struct(1, 2, 3, 4, destination));
  big_source.bytes[0] = 37;
  big_source.bytes[255] = 91;
  copy_large();
  p8(big_destination.bytes[0]);
  p8(big_destination.bytes[255]);
  nl();
  done();
  return 0;
}
