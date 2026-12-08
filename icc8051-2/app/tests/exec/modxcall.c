#include "t.h"
// sequences repeated across functions become shared subroutines of the module
struct N { struct N *next; u16 desc; u16 fn; u8 delay; u8 win; u8 flags; u32 big; };
struct N pool[4];
struct N *head;
struct N *tail;
u16 counter;
u32 total;
u16 bump(u16 v) { counter += v; return counter; }
void push_front(struct N *e, u16 d) { e->next = head; head = e; e->desc = d; e->fn = bump(d); e->delay = 50; e->win = 1; e->flags = 1; }
void push_back(struct N *e, u16 d) { e->next = tail; tail = e; e->desc = d; e->fn = bump(d + 1); e->delay = 20; e->win = 2; e->flags = 3; }
void swap_ends(void) { struct N *t = head; head = tail; tail = t; }
void copy_ends(void) { struct N *t = tail; tail = head; head = t; }
void dump(struct N *e) { while (e != 0) { p16(e->desc); p16(e->fn); p8(e->delay); p8(e->win); p8(e->flags); p32(e->big); e = e->next; } nl(); }
u32 sum1(u16 a, u16 b, u16 c, u16 d, u32 e) { u32 x = (u32)a * b; x += c; x += d; total += x; return x + e + bump(c); }
u32 sum2(u16 a, u16 b, u16 c, u16 d, u32 e) { u32 x = (u32)a * b; x += c; x -= d; total += x; return x - e + bump(d); }
u32 sum3(u16 a, u16 b, u16 c, u16 d, u32 e) { u32 x = (u32)a + b; x += c; x += d; total += x; return x + e + bump(a); }
u32 rec(u8 n, u32 acc) { u32 y; if (n == 0) return acc; y = sum1(n, 3, 5, 7, acc); total += y; return rec(n - 1, y + sum2(n, 3, 5, 7, acc)); }
void never_called(struct N *e) { e->next = head; head = e; e->desc = 9; e->fn = bump(9); }
void (*ops[2])(void) = { swap_ends, copy_ends };
int main(void)
{
  u8 i;
  for (i = 0; i < 4; i++) { pool[i].big = 1000UL * i + 7; if (i & 1) push_back(&pool[i], 100 + i); else push_front(&pool[i], 200 + i); }
  dump(head); dump(tail);
  swap_ends(); dump(head); copy_ends(); dump(tail);
  for (i = 0; i < 2; i++) { ops[i](); dump(head); }
  p32(sum1(11, 13, 17, 19, 23)); p32(sum2(11, 13, 17, 19, 23)); p32(sum3(11, 13, 17, 19, 23)); nl();
  p32(sum1(60000, 60000, 65535, 1, 0xFFFFFFFFUL)); p32(sum2(1, 1, 0, 2, 5)); p32(sum3(65535, 65535, 65535, 65535, 1)); nl();
  p32(rec(5, 1)); p32(total); p16(counter); nl();
  done();
  return 0;
}