#include "t.h"
// the value of =, op= and ++/-- on a bit-field is the truncated field value
struct S { u8 tag; unsigned f : 3; signed h : 5; unsigned g : 7; unsigned b : 1; };
struct S gs;
struct S *gp = &gs;
u16 v9 = 9, v20 = 20;
int main(void)
{
  u32 l; u16 w;
  w = --gs.f; p16(w); nl();
  w = ++gs.f; p16(w); nl();
  w = gs.f--; p16(w); nl();
  w = gs.f++; p16(w); nl();
  w = (gs.f = v9); p16(w); p16(gs.f); nl();
  w = (gs.f += v20); p16(w); p16(gs.f); nl();
  w = (gs.h = v20); p16(w); nl();
  l = (u32)(gs.h = v20); p32(l); nl();
  w = (gp->h += v9); p16(w); nl();
  gs.h = 15; w = ++gs.h; p16(w); nl();
  w = --gp->h; p16(w); nl();
  w = (gs.g -= v9); p16(w); nl();
  w = ++gs.b; p16(w); nl();
  w = ++gs.b; p16(w); nl();
  gs.f = 0; if (--gs.f == 7) p8(1); else p8(0); nl();
  p8(gs.tag); nl();
  done();
  return 0;
}