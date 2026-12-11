#include "t.h"

struct rhs_fields { u8 bytes[7]; u16 word; };

volatile __xdata u8 rhs_byte;
volatile __data u16 rhs_direct;
volatile __xdata u16 rhs_word;
volatile __xdata s8 rhs_signed;
struct rhs_fields __xdata fields = { { 1, 2, 3, 4, 5, 6, 201 }, 0x7f31 };
const __code u16 words[] = { 0x81ff, 0x1702 };

u16 left(u8 k)
{
  rhs_word = (u16)(k + 1) * 517u;
  return ((u16)k << 8) | 0x13;
}

void combine(u8 k, struct rhs_fields __xdata *p, const u16 __code *q, u16 __generic *g)
{
  u16 local;
  volatile u16 __xdata *frame = &local;
  *frame = (u16)k * 307u;
  rhs_byte = k ^ 0xe7;
  rhs_direct = ((u16)k << 7) + 0xff;
  rhs_signed = (s8)(k - 127);

  p16(left(k) - rhs_word);
  p16(left(k) + rhs_direct);
  p16(left(k) + p->word);
  p16(left(k) - p->bytes[6]);
  p16(left(k) + *q);
  p16(left(k) ^ *frame);
  p16(left(k) & (u16)rhs_byte);
  p16(left(k) | (u16)rhs_byte);
  p8((u8)((u8)left(k) ^ rhs_byte));
  p8((u8)((u8)left(k) - rhs_byte));
  p16((left(k) - rhs_word) ^ p->word);
  p16(left(k) + rhs_signed);
  p16(left(k) - *g);
  nl();
}

int main(void)
{
  u8 i;
  for (i = 1; i < 10; ++i)
    combine(i * 19, &fields, words + (i & 1), &fields.word);
  done();
  return 0;
}
