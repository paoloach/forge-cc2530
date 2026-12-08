// R6/R7 locals stay live across arithmetic runtimes that preserve those registers.
#include "t.h"
volatile u16 ua, ub;
volatile s16 sa, sb;
volatile u32 ul_a, ul_b;
volatile s32 sl_a, sl_b;
u16 out16;

u16 cross_us_div(u16 *p) { u16 q = ua / ub; p16(*p); p16(*p); return *p + *p + *p + q; }
u16 cross_us_mod(u16 *p) { u16 r = ua % ub; p16(*p); p16(*p); return *p + *p + *p + r; }
s16 cross_s_div(u16 *p) { s16 q = sa / sb; p16(*p); p16(*p); p16(*p); p16(*p); return (s16)*p + *p + *p + q; }
s16 cross_s_mod(u16 *p) { s16 r = sa % sb; p16(*p); p16(*p); p16(*p); p16(*p); return (s16)*p + *p + *p + r; }
u32 cross_ul_div(u16 *p) { u32 q = ul_a / ul_b; p16(*p); p16(*p); return *p + *p + *p + q; }
u32 cross_ul_mod(u16 *p) { u32 r = ul_a % ul_b; p16(*p); p16(*p); return *p + *p + *p + r; }
s32 cross_sl_div(u16 *p) { s32 q = sl_a / sl_b; p16(*p); p16(*p); return (s32)*p + *p + *p + q; }
s32 cross_sl_mod(u16 *p) { s32 r = sl_a % sl_b; p16(*p); p16(*p); return (s32)*p + *p + *p + r; }
u32 cross_mul(u16 *p) { u32 product = ul_a * ul_b; p16(*p); p16(*p); return *p + *p + *p + product; }

int main(void)
{
  ua = 60000; ub = 257; sa = -30000; sb = 123;
  ul_a = 0xF1234567UL; ul_b = 0x00010203UL;
  sl_a = -2000000000L; sl_b = 65537L;
  out16 = 0x1234;
  p16(cross_us_div(&out16)); p16(cross_us_mod(&out16));
  p16(cross_s_div(&out16)); p16(cross_s_mod(&out16));
  p32(cross_ul_div(&out16)); p32(cross_ul_mod(&out16));
  p32(cross_sl_div(&out16)); p32(cross_sl_mod(&out16)); p32(cross_mul(&out16)); nl();

  ua = 65535; ub = 3; sa = 30000; sb = -257;
  ul_a = 0x80000001UL; ul_b = 0x00010001UL;
  sl_a = 1900000000L; sl_b = -65539L;
  out16 = 0xFEDC;
  p16(cross_us_div(&out16)); p16(cross_us_mod(&out16));
  p16(cross_s_div(&out16)); p16(cross_s_mod(&out16));
  p32(cross_ul_div(&out16)); p32(cross_ul_mod(&out16));
  p32(cross_sl_div(&out16)); p32(cross_sl_mod(&out16)); p32(cross_mul(&out16)); nl();
  done();
  return 0;
}
