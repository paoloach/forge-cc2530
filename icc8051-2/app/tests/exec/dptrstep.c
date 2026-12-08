#include "t.h"
// member accesses through pointers: DPTR stepped forward instead of computed again
struct S { u16 next; u16 desc; u16 fn; u8 delay; u8 win; u8 flags; u16 app; u32 big; u8 pad[300]; u16 far1; u16 far2; };
struct S gs[3];
struct S *head;
u8 sink;
void use(u16 a) { p16(a); }
void reg(struct S *e, u16 d, u16 f, u16 a)
{
  e->next = (u16)head; head = e; e->desc = d; e->fn = f;
  e->delay = 50; e->win = 1; e->flags = 1; e->app = a;
}
void dump(struct S *e)
{
  p16(e->desc); p16(e->fn); p8(e->delay); p8(e->win); p8(e->flags); p16(e->app); p32(e->big); p16(e->far1); p16(e->far2); nl();
}
void branches(struct S *e, u8 k)
{
  if (e->flags != 0 || e->flags < 240) { e->win = e->flags + k; }
  e->flags = e->win; e->delay = e->flags;
  if (k & 1) e->app = e->app + 1; else e->fn = e->app;
  e->desc = e->fn;
}
void moving(struct S *e)
{
  u8 i;
  for (i = 0; i < 3; i++) { e->win = i; e->flags = i + 1; p8(e->win); p8(e->flags); e++; }
  nl();
  e = &gs[0]; e->delay = 7; e = &gs[1]; e->win = 8; e->flags = 9; e = &gs[0]; e->win = 10; e->flags = 11;
}
void far_fields(struct S *e)
{
  e->far1 = 0x1234; e->far2 = 0x5678; e->big = 0x11223344UL; e->big += 1; e->pad[0] = 1; e->pad[1] = 2; e->pad[255] = 3; e->pad[256] = 4;
  p8(e->pad[0]); p8(e->pad[1]); p8(e->pad[255]); p8(e->pad[256]); nl();
}
void across(struct S *e)
{
  e->delay = 3; use(e->desc); e->win = e->delay; use(e->fn); e->flags = e->win; e->app = e->flags; nl();
}
int main(void)
{
  u8 i;
  reg(&gs[0], 0x1111, 0x2222, 0x3333); reg(&gs[1], 0x4444, 0x5555, 0x6666); reg(&gs[2], 0x7777, 0x8888, 0x9999);
  for (i = 0; i < 3; i++) dump(&gs[i]);
  for (i = 0; i < 3; i++) { branches(&gs[i], i); dump(&gs[i]); }
  moving(&gs[0]); for (i = 0; i < 3; i++) dump(&gs[i]);
  far_fields(&gs[1]); dump(&gs[1]); dump(&gs[2]);
  across(&gs[2]); dump(&gs[2]);
  done();
  return 0;
}