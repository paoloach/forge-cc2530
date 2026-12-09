// 32-bit areas placed by the lifetimes of the locals (ICC_NOLONGAREA) and ?L_ADD/?L_SUB on
// areas (ICC_NOLONGADD): long locals that stay in virtual registers across long operations
// while the areas borrow the registers of dead locals, loops (the lifetimes are extended over
// them), backward goto, inlined callees, switch, nested operations, sums and differences of
// zero-extended bytes/words, constants, xdata objects and other locals, x += a * b, signed
// values, values across calls and crowded functions that fall back to the old path.
#include "t.h"
volatile u32 va, vb, vc;
volatile s32 sa, sb;
volatile u8 vbyte;
volatile u16 vword;
u32 gx = 0x00012345UL;
struct T { u8 h; u8 m; u8 s; u8 day; u8 month; u16 year; } gt;

u32 id32(u32 x) { return x; }
u16 id16(u16 x) { return x; }

/* osal_ConvertUTCSecs: seconds stays in virtual registers, days/month/year die before the
   product and their registers hold the areas */
u32 secs(struct T *tm)
{
  u32 seconds;
  seconds = (((tm->h * 60UL) + tm->m) * 60UL) + tm->s;
  {
    u16 days = tm->day;
    {
      s8 month = tm->month;
      while (--month >= 0)
        days += (month & 1) ? 30 : 31;
    }
    {
      u16 year = tm->year;
      while (--year >= 2000)
        days += (year & 3) ? 365 : 366;
    }
    seconds += days * 86400UL;
  }
  return seconds;
}

/* long locals live across products while short-lived locals come and go */
u32 lives(u32 a, u32 b)
{
  u32 keep = a ^ 0x5A5A5A5AUL;
  u32 r;
  u16 p = (u16)a, q = (u16)(b >> 3);
  u8 c = (u8)(a >> 8);
  r = p + q + c;
  r += a * b;            /* p, q, c are dead: their registers may hold an area */
  r -= b / (a | 1);
  keep += r % 1000003UL;
  {
    u16 w = id16((u16)keep);
    r ^= (u32)w * 77777UL;
  }
  return r + keep;
}

/* sums and differences around area operations, x = ... with x as the result area */
u32 sums(u32 a, u32 b, u8 c, u16 w)
{
  u32 x, y, z;
  x = a * b + c;
  y = c + a * b;              /* chain on the right of + */
  z = 1000000UL - a / (b | 1); /* chain on the right of - */
  p32(x); p32(y); p32(z);
  x = (a * b + w) * 60UL + c;
  y = (a % 3600 + b % 60) / 7 - w;
  z = a * b - b * a + (a / 3) * 3 + a % 3;
  p32(x); p32(y); p32(z);
  x = (a * b + x) * 3;        /* x read in the expression */
  y = y * 7 + y;              /* y on both sides */
  z = gx * a + gx;            /* xdata operands */
  p32(x); p32(y); p32(z);
  x = a * b + 0x10000UL;      /* constant: ?L_ADD_X */
  y = a * b - 0x7FFFFFFFUL;
  z = (a * 255 + c) * 255 + w;
  p32(x); p32(y); p32(z);
  return x ^ y ^ z;
}

/* x += e / x -= e with x a 32-bit local */
u32 accum(u32 a, u32 b, u8 c, u16 w)
{
  u32 x = a, y = b, z = 7;
  x += a * b;
  y -= a / (b | 1);
  z += x % 10007;
  p32(x); p32(y); p32(z);
  x += c;
  y -= w;
  z += x;
  x -= y;
  y += y;
  p32(x); p32(y); p32(z);
  x += x * 3 + 1;     /* x read by e */
  y -= (y / 5) * 4;
  z = (x += b * 13UL) + 1;
  p32(x); p32(y); p32(z);
  x += vbyte;
  y -= vword;
  z += va * vb;
  p32(x); p32(y); p32(z);
  return x + y + z;
}

s32 saccum(s32 a, s32 b, s8 c, s16 w)
{
  s32 x = a, y = b;
  x += a * b;
  y -= a / b;
  x += c;
  y -= w;
  x -= (s32)c * w;
  y += a % b + c;
  p32(x); p32(y);
  x = a / b + c;
  y = w - a % b;
  p32(x); p32(y);
  return x - y;
}

/* loops: a local written late in the body is read early in the next iteration */
u32 loopy(u32 a, u8 n)
{
  u32 acc = 0, prev = 0, t;
  u16 k = 0;
  u8 i;
  for (i = 0; i < n; i++) {
    if (i)
      acc += prev ^ k;
    t = a * (i + 3UL);
    acc += t / 7;
    k += (u16)t;
    prev = t % 1000;
  }
  i = 0;
  do {
    acc -= (acc / 3) * (i + 1UL);
    i++;
  } while (i < 2);
  while (n--) {
    u32 s = acc * 5;
    acc = s + n;
  }
  return acc + k + prev;
}

/* backward goto around long operations */
u32 jumpy(u32 a, u32 b)
{
  u32 r = 0, m = a;
  u8 times = 0;
again:
  r += m * b;
  m = m / 3 + times;
  if (++times < 4)
    goto again;
  return r ^ m;
}

/* switch with long operations in the cases */
u32 cases(u8 sel, u32 a, u32 b)
{
  u32 r = 0;
  u16 h = (u16)(a >> 16);
  switch (sel) {
  case 0: r = a * b + h; break;
  case 1: r = a / (b | 1) - h; break;
  case 2: r = h; r += a % (b | 1); break;
  default: r = (a + b) * (a - b); break;
  }
  return r + h;
}

/* an inlined static callee with its own long locals */
static u32 helper(u32 a, u32 b)
{
  u32 t = a * b;
  t += a / (b | 1);
  return t ^ (b % 1009);
}

u32 inl(u32 a, u32 b)
{
  u32 k = a + 1;
  u32 r = helper(a, b) + k * b;
  return r - k;
}

/* values across calls with areas used in between */
u32 across(u32 a, u32 b)
{
  u32 k1 = id32(a) * 3600UL;
  u32 k2 = id32(b) / 7;
  u16 s = id16((u16)a);
  k1 += id32(k2) * s;
  k2 -= id32(k1) % 86400UL;
  k1 += k2 * s + id32(a);
  return k1 ^ k2 ^ s;
}

/* many locals live at once: no room, the old path */
u32 crowded(u32 a, u32 b, u16 c)
{
  u32 s1 = a + c, s2 = b - c, s3 = a ^ b, s4 = a | b;
  u16 w = c * 3;
  u8 t = (u8)c;
  s1 += s2 * s3;
  s2 = (s2 % 3600) / 60 + w + s4 / (s1 | 1);
  s3 += s3 / 86400UL * t;
  s4 -= s1 * s2 + s3;
  return s1 + s2 + s3 + s4 + w + t;
}

static const u32 vals[] = { 0, 1, 2, 59, 60, 61, 255, 256, 3599, 3600, 86399, 86400, 86401,
  0x7FFFFFFFUL, 0x80000000UL, 0x80000001UL, 0xFFFFFFFEUL, 0xFFFFFFFFUL, 0x12345678UL, 1000000000UL };

int main(void)
{
  u8 i, j;
  gt.h = 23; gt.m = 59; gt.s = 58; gt.day = 31; gt.month = 11; gt.year = 2026;
  p32(secs(&gt));
  gt.h = 0; gt.m = 1; gt.s = 0; gt.day = 1; gt.month = 0; gt.year = 2000;
  p32(secs(&gt)); nl();
  vbyte = 0xF3; vword = 0xBEEF;
  for (i = 0; i < sizeof vals / sizeof vals[0]; i += 2) {
    for (j = 1; j < sizeof vals / sizeof vals[0]; j += 3) {
      va = vals[i]; vb = vals[j];
      if (vb == 0) vb = 1;
      p32(lives(va, vb));
      p32(sums(va, vb, (u8)vb, (u16)(va >> 5)));
      p32(accum(va, vb, (u8)(va >> 3), (u16)vb));
      p32(loopy(va, (u8)(vb & 7)));
      p32(jumpy(va, vb));
      p32(cases((u8)(i + j) & 3, va, vb));
      p32(inl(va, vb));
      p32(across(va, vb));
      p32(crowded(va, vb, (u16)vb));
      nl();
    }
  }
  sa = -2000000000L; sb = 65537L; p32(saccum(sa, sb, -5, -300)); nl();
  sa = 1999999999L; sb = -3L; p32(saccum(sa, sb, 127, 32767)); nl();
  sa = -1L; sb = -1L; p32(saccum(sa, sb, -128, -32768)); nl();
  sa = 59L; sb = 60L; p32(saccum(sa, sb, 1, -1)); nl();
  done();
  return 0;
}
