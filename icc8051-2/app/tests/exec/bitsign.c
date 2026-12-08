#include "t.h"
// a signed bit-field read through a same-size or narrower conversion keeps its sign
struct S { u8 tag; signed h : 5; unsigned g : 7; signed s8 : 8; };
struct S gs = { 1, -3, 100, -2 };
struct S *gp = &gs;
u32 h_val(u32 a) { return a * 5; }
int main(void)
{
  u16 w; u32 l; u8 b;
  p32((u32)(u16)(-(u32)(gs.h))); nl();
  w = (u16)gs.h; p16(w); nl();
  w = (u16)gp->h; p16(w); nl();
  l = (u32)(u16)gs.h; p32(l); nl();
  l = (u32)gs.h; p32(l); nl();
  l = (u32)(u16)(gs.h + 1); p32(l); nl();
  w = 0; w += gs.h; p16(w); nl();
  w = 100; w -= gs.s8; p16(w); nl();
  b = (u8)gs.h; p8(b); nl();
  l = h_val((u32)(u16)(-(u32)(gs.h))); p32(l); nl();
  p16((u16)gs.g); nl();
  p16((u16)(gs.h = -9)); nl();
  p32((u32)(u16)gs.h); nl();
  done();
  return 0;
}