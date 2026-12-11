// Register arguments evaluated in order, with trailing loads into their ABI slots.
#include "t.h"

struct Fields { u8 bytes[7]; u16 word; };
__xdata struct Fields fields = { { 1, 2, 3, 4, 5, 6, 9 }, 0x1829 };
volatile __data u8 direct_byte;
volatile __xdata u16 wide_word;
__code const u8 table[] = { 17, 29 };
__xdata u32 long_word = 0x173b69a1UL;
char __xdata text[] = "ABC";
char __generic *generic = text;

u8 publish(u8 k)
{
  direct_byte = k ^ 0x85;
  wide_word = (u16)(k * 267u);
  return k + 1;
}

void set_word(u16 __xdata *p, u16 value) { *p = value; }
u32 pair(u8 a, u16 b) { return (u32)a * 525u + b; }
u32 triple(u8 a, u8 b, u16 c) { return ((u32)a << 21) ^ ((u32)b << 10) ^ c; }
u32 pair_long(u8 a, u32 b) { return a ^ b; }
u32 pair_pointer(u8 a, char __generic *b) { return (u32)a * 19u + (u8)b[2]; }
char __generic *pick(u8 k) { return k & 1 ? generic : (char __generic *)(text + 1); }
u32 pointer_word(char __generic *a, u16 b) { return (u32)b * 11u + (u8)a[1]; }

u32 exercise(u8 k, struct Fields __xdata *p, const u8 __code *q, u32 (*call)(u8, u16))
{
  s8 signed_byte = (s8)(k - 17);
  u16 frame_word;
  u32 result;
  set_word(&frame_word, 0x637a);
  result = triple(publish(k), direct_byte, wide_word);
  result += triple(publish(k + 3), p->bytes[6], p->word);
  result += triple(publish(k + 5), *q, frame_word);
  result += triple(k > 5 ? (u8)(k + 89) : (u8)(k + 51), signed_byte, frame_word);
  result += call(publish(k + 7), p->word);
  result += pair_long(publish(k + 13), long_word);
  result += pair_pointer(publish(k + 23), generic);
  result += pointer_word(pick(k), wide_word);
  result += pair(publish(k + 43), (u16)(k + wide_word));
  return result;
}

int main(void)
{
  u8 k;
  for (k = 1; k < 15; ++k)
    p32(exercise(k, &fields, &table[k & 1], pair));
  nl();
  done();
  return 0;
}
