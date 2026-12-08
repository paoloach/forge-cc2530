// Compound shifts: the operation has the promoted type of the left side, not of the count.
#include "t.h"
u8 gu8; s8 gs8; u16 gu16; s16 gs16; u32 gu32; s32 gs32;
u32 arr[2]; struct { u32 v; u16 w; unsigned f : 5; unsigned g : 11; } st; u32 *pp = &gu32;
volatile s16 volatile_word;
u16 side_values[2];
void set(void)
{
  gu8 = 0xB7; gs8 = (s8)0xB7; gu16 = 0xB1B7; gs16 = (s16)0xB1B7; gu32 = 0x895931B7UL; gs32 = (s32)0x895931B7UL;
  arr[1] = 0x895931B7UL; st.v = 0x895931B7UL; st.w = 0xB1B7; st.f = 0x17; st.g = 0x5B7;
}
void dump(void)
{
  p8(gu8); p8((u8)gs8); p16(gu16); p16((u16)gs16); p32(gu32); p32((u32)gs32);
  p32(arr[1]); p32(st.v); p16(st.w); p16(st.f); p16(st.g); nl();
}
void right_const(void) { gu8 >>= 3; gs8 >>= 3; gu16 >>= 1; gs16 >>= 1; gu32 >>= 1; gs32 >>= 3; arr[1] >>= 8; st.v >>= 17; st.w >>= 4; st.f >>= 2; st.g >>= 3; }
void left_const(void) { gu8 <<= 3; gu16 <<= 1; gu32 <<= 1; arr[1] <<= 8; st.v <<= 17; st.w <<= 4; st.f <<= 2; st.g <<= 3; }
void right_var(u8 n) { gu8 >>= n; gs8 >>= n; gu16 >>= n; gs16 >>= n; gu32 >>= n; gs32 >>= n; arr[1] >>= n; *pp >>= 1; st.v >>= n; st.w >>= n; }
void left_var(u8 n) { gu8 <<= n; gu16 <<= n; gu32 <<= n; arr[1] <<= n; *pp <<= 1; st.v <<= n; st.w <<= n; }
void locals(u8 n)
{
  u8 a = gu8; u16 b = gu16; s16 c = gs16; u32 d = gu32; s32 e = gs32;
  a >>= n; b >>= n; c >>= n; d >>= n; e >>= n;
  p8(a); p16(b); p16((u16)c); p32(d); p32((u32)e);
  d <<= n; b <<= 1;
  p32(d); p16(b); nl();
}
void assignment_results(void)
{
  u16 *p = side_values;
  s16 a = (s16)0x8123;
  s16 b = (s16)0x8123;
  side_values[0] = 0x1234;
  side_values[1] = 0x5678;
  volatile_word = (s16)0x8123;
  st.f = 23;
  p16((u16)(a >>= 8));
  p16((u16)(b >>= 15));
  p16((*p++ <<= 1));
  p16(*p);
  p16((u16)(volatile_word >>= 8));
  p16((st.f >>= 2));
  p16(st.f);
  nl();
}
int main(void)
{
  u8 n;
  set(); right_const(); dump();
  set(); left_const(); dump();
  for (n = 0; n < 8; n++) { set(); right_var(n); dump(); set(); left_var(n); dump(); set(); locals(n); }
  set(); right_var(15); dump(); set(); locals(15);
  assignment_results();
  done();
  return 0;
}
