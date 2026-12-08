#include "t.h"
// constants stored into bit-fields: one byte, spanning two bytes, signed, whole byte,
// through pointers, in idata, in an array, and the value of the assignment
struct S { u8 a : 3; u8 b : 1; u8 c : 4; u16 d : 5; u16 e : 7; u16 f : 4; s8 g : 3; u8 h : 8; };
struct S gs;
__idata struct S is;
struct S arr[3];
struct S *gp = &gs;
struct S __generic *gg = &gs;
static void show(struct S *p)
{
  p8(p->a); p8(p->b); p8(p->c); p16(p->d); p16(p->e); p16(p->f); p8((u8)p->g); p8(p->h); nl();
}
int main(void)
{
  u16 w; s16 v;
  u8 *raw = (u8 *)&gs;
  u8 i;
  for (i = 0; i < sizeof gs; i++) raw[i] = 0xA5 + i * 17;
  gs.a = 5; gs.b = 0; gs.c = 9; show(&gs);
  gs.d = 31; gs.e = 0x55; gs.f = 0; show(&gs);
  gs.e = 0x2A; show(&gs);
  gs.e = 0x1FF; show(&gs);          /* truncated to 7 bits */
  gs.g = -2; show(&gs);
  gs.h = 0x3C; show(&gs);
  for (i = 0; i < sizeof gs; i++) p8(raw[i]);
  nl();
  w = (gs.a = 13); p16(w);          /* 13 cut to 3 bits */
  v = (gs.g = 5); p16((u16)v);      /* 5 in a signed 3-bit field is -3 */
  w = (gs.e = 200); p16(w); nl();
  gp->c = 3; gp->d = 1; gp->e = 0x7F; show(gp);
  gg->a = 2; gg->f = 15; show(&gs);
  is.a = 7; is.e = 1; is.g = -1; is.h = 0x81;
  p8(is.a); p16(is.e); p8((u8)is.g); p8(is.h); nl();
  arr[2].c = 15; arr[2].d = 0; arr[1].f = 9; arr[2].f = 3;
  p8(arr[2].c); p16(arr[2].d); p16(arr[1].f); p16(arr[2].f); p16(arr[0].f); nl();
  done();
  return 0;
}
