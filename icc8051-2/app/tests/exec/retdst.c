// Return values computed where they are wanted (G2): byte returns in R1 (constants, locals,
// loads, ALU results, `?:`, comparisons, booleans, calls), returns in branches, loops and
// switches, three-byte generic pointers in R1..R3, call results consumed where they arrive
// (`x = f()`, `if (f())`, `!f()`, `f() == k`, arguments), inlined callees, void functions
// whose last call result is dropped, and mixed widths and signs.
#include "t.h"
u32 acc;
u8 g8;
s8 gs8;
u16 g16;
s16 gs16;
u32 g32;
__xdata u8 xb[6] = { 3, 1, 4, 1, 5, 9 };
const u8 tab[4] = { 10, 20, 30, 40 };
char __generic *gp;
__xdata char xs[4] = { 'a', 'b', 'c', 0 };
__code const char cs[4] = { 'x', 'y', 'z', 0 };

void mix(u32 v) { acc = acc * 31 + v; }

u8 rconst(u8 k) { if (k & 1) return 0x5a; return 0; }
u8 rlocal(u8 a, u8 b) { u8 t = (u8)(a ^ b); mix(t); return t; }
u8 rglobal(void) { return g8; }
u8 rxdata(u8 i) { return xb[i % 6]; }
u8 rcode(u8 i) { return tab[i & 3]; }
u8 ralu(u8 a, u8 b) { return (u8)((a + b) & 0x3c); }
u8 rcond(u8 a) { return a > 7 ? 11 : 22; }
u8 rcond16(u16 a) { return a > 300 ? 1 : 0; }
u8 req(u8 a, u8 b) { return a == b; }
u8 rlt(u16 a, u16 b) { return a < b; }
u8 rge(s8 a, s8 b) { return a >= b; }
u8 rand2(u8 a, u8 b) { return a && b; }
u8 ror2(u8 a, u8 b) { return a || b; }
u8 rnot(u16 a) { return !a; }
_Bool rbool(u16 a) { return a; }
_Bool rbool8(u8 a) { return a; }
_Bool rboolc(u8 a) { return a ? (u8)(a + 1) : 0; }
s8 rneg(s8 a) { return a < 0 ? (s8)-a : (s8)(a - 100); }
u8 rcall(u8 a) { return rcond(a); }
u8 rcall2(u8 a) { return a & 1 ? rconst(a) : rxdata(a); }
u8 rcallalu(u8 a) { return (u8)(rcode(a) + 1); }
u8 rloop(u8 n) { u8 i; for (i = 0; i < 10; i++) { if (xb[i % 6] == n) return i; } return 0xff; }
u8 rswitch(u8 k)
{
  switch (k & 7) {
  case 0: return 9;
  case 1: return g8;
  case 2: return (u8)(k * 3);
  case 3: return req(k, 3);
  case 5: return rcond(k);
  default: break;
  }
  return 0x77;
}
u16 rint(u8 a) { return a > 4 ? (u16)a * 300 : 7; }
s16 rsint(s8 a) { return a < 0 ? -1000 : (s16)a * 3; }
u32 rlong(u8 a) { return a & 1 ? 0x12345678UL : (u32)a << 20; }
char __generic *rgen(u8 a) { return a & 1 ? (char __generic *)xs : (char __generic *)cs; }
char __generic *rgen2(u8 a) { if (a > 5) return gp; return rgen(a); }
char __generic *rgen3(u8 a) { return rgen(a); }

static u8 inl_ret(u8 a) { if (a > 9) return (u8)(a - 9); return a == 3; }
static u8 inl_cond(u8 a) { return a & 2 ? 4 : 8; }

u8 ext(u8 a) { return (u8)(a * 7 + 1); }
u8 ext2(u8 a, u8 b) { return (u8)(a - b); }
u8 h(void) { return (u8)(g8 + 2); }
void useit(u8 a) { mix(a); }
void dropped(u8 a) { mix(a); ext(a); }

void run(u8 k)
{
  u8 x, y = (u8)(k * 3 + 1);
  u16 w;
  mix(rconst(k)); mix(rconst((u8)(k + 1)));
  mix(rlocal(k, y));
  g8 = (u8)(k + 40); mix(rglobal());
  mix(rxdata(k)); mix(rcode(k)); mix(ralu(k, y));
  mix(rcond(k)); mix(rcond16((u16)k * 50));
  mix(req(k, 3)); mix(req(k, k)); mix(rlt(k, 5)); mix(rlt((u16)k * 100, 600));
  mix(rge((s8)(k - 6), 0)); mix(rge(-3, (s8)k));
  mix(rand2(k, (u8)(k & 1))); mix(ror2(0, (u8)(k & 2))); mix(rnot(k & 4)); mix(rnot(0));
  mix(rbool((u16)k << 13)); mix(rbool8((u8)(k & 6))); mix(rboolc(k)); mix(rboolc(0xff));
  gs8 = rneg((s8)(k - 5)); mix((u32)(s32)gs8);
  mix(rcall(k)); mix(rcall2(k)); mix(rcallalu(k));
  mix(rloop(k)); mix(rswitch(k)); mix(rswitch((u8)(k + 3)));
  mix(rint(k)); gs16 = rsint((s8)(k - 4)); mix((u32)(s32)gs16); mix(rlong(k));
  gp = rgen(k); mix((u8)*gp); mix((u8)rgen2(k)[1]); mix((u8)rgen3((u8)(k + 1))[2]);
  mix(inl_ret(k)); mix(inl_ret((u8)(k + 9))); mix(inl_cond(k));
  x = ext(k);
  mix(x);
  if (ext(k)) mix(1);
  if (!ext((u8)(k * 0x25))) mix(2);
  if (ext(k) == 8) mix(3);
  if (ext(k) != 15) mix(4);
  useit(ext2(ext(k), y));
  useit(ext2(y, ext(k)));
  useit(ext(ext(h())));
  w = ext(k) + ext(y);
  mix(w);
  g8 = ext(y); mix(g8);
  x = ext(x) ? ext(y) : 0;
  mix(x);
  dropped(k);
}

int main(void)
{
  u8 i;
  for (i = 0; i < 12; i++) { run(i); p32(acc); }
  nl();
  done();
  return 0;
}
