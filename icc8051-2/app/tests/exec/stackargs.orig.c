#include "t.h"
void o4(u32 a, u32 b, u32 c) { p32(a); p32(b); p32(c); nl(); }
void o1(u32 a, u8 b, u32 c, u8 d, u16 e) { p32(a); p8(b); p32(c); p8(d); p16(e); nl(); }
void o2(u16 a, u16 b, u16 c, u16 d, u16 e) { p16(a); p16(b); p16(c); p16(d); p16(e); nl(); }
void og(u32 a, char __generic *p, char __generic *q, u8 x) { p32(a); p8(*p); p8(*q); p8(x); nl(); }
u32 ov(u16 a, u16 b, u8 c, u32 d, u16 e) { return (u32)a + b + c + d + e; }