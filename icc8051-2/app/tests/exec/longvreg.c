// 32-bit multiply, divide and remainder on virtual-register areas (?L_MUL, ?L_MUL8,
// ?UL_DIV_MOD, ?L_DIV_MOD, constants through ?L_MOV_X): expressions, x = a op b and x op= b
// with x a 32-bit local, nested operations, values in virtual registers across calls, and
// edge values.
#include "t.h"
volatile u32 va, vb, vc;
volatile s32 sa, sb;
u32 gx = 0x12345678UL;
u32 gy = 1000UL;
struct T { u8 h; u8 m; u8 s; u32 k; } gt;
u32 arr[3];

u32 id32(u32 x) { return x; }

/* osal_ConvertUTCSecs shape: byte * constant, chained */
u32 secs(struct T *t)
{
  u32 seconds;
  u16 days = t->s;
  seconds = (((t->h * 60UL) + t->m) * 60UL) + t->s;
  seconds += days * 86400UL;
  return seconds;
}

/* osal_ConvertUTCTime shape: remainder into a local, nested % and / */
void split(u32 secTime, u8 *out)
{
  u32 day = secTime % 86400UL;
  u16 numDays = secTime / 86400UL;
  out[0] = day % 60UL;
  out[1] = (day % 3600UL) / 60UL;
  out[2] = day / 3600UL;
  out[3] = (u8)numDays;
  out[4] = (u8)(numDays >> 8);
}

/* _ltoa shape: several operations on a parameter, narrowed results */
void ltoa_parts(u32 l, u16 *n)
{
  n[0] = l % 10000;
  n[1] = (l / 10000) % 10000;
  n[2] = (u16)(l / 100000000);
}

u32 expr_ops(u32 a, u32 b)
{
  u32 r = a * b;
  r ^= a / b;
  r += a % b;
  r ^= a * 255;
  r += a * 1;
  r ^= (a + 1) * (b + 3);
  r += (a ^ b) / ((b & 0xff) + 1);
  r ^= gx * a;
  r += gx % (b | 1);
  r ^= a / gy;
  r += gt.k * 7;
  r ^= 123456789UL / (a | 1);
  r += 0xFFFFFFFFUL % (b | 1);
  return r;
}

u32 dest_forms(u32 a, u32 b)
{
  u32 x, y, z;
  x = a * b;
  y = a / (b | 1);
  z = a % (b | 1);
  p32(x); p32(y); p32(z);
  x = x * b;       /* left is x */
  y = b * y;       /* right is y */
  z = z * z;       /* both */
  p32(x); p32(y); p32(z);
  x = a % (x | 1); /* divisor is x */
  y = y / (y | 1); /* both */
  z = a / (z | 1);
  p32(x); p32(y); p32(z);
  x = 100000UL * a; /* constant on the left */
  y = 77 * b;       /* byte constant on the left */
  z = a * 200;
  p32(x); p32(y); p32(z);
  return x + y + z;
}

u32 compound(u32 a, u32 b)
{
  u32 x = a, y = b, z;
  x *= 86400UL;
  y /= 60;
  p32(x); p32(y);
  x %= 3600;
  y *= y;
  p32(x); p32(y);
  x *= 13;
  y %= (x | 1);
  p32(x); p32(y);
  z = (x *= 3);
  p32(z);
  z = (y /= 7) + 1;
  p32(z);
  return x ^ y ^ z;
}

/* values in virtual registers that live across calls and long operations */
u32 across(u32 a, u32 b)
{
  u32 k1 = a * 3600UL;
  u32 k2 = id32(b) / 7;
  u32 k3 = id32(a) % 1000;
  u32 k4 = k1 / (k2 | 1);
  id32(k4);
  k1 = k1 * k2 + k3;
  k2 = id32(k1) % 86400UL;
  return k1 ^ k2 ^ k3 ^ k4;
}

/* many locals: the areas compete with them for the virtual registers */
u32 crowded(u32 a, u32 b, u16 c)
{
  u32 s1 = a + c, s2 = b - c, s3 = a ^ b;
  u16 w = c * 3;
  u8 t = (u8)c;
  s1 = s1 * s2 / (s3 | 1) % 100003UL;
  s2 = (s2 % 3600) / 60 + w;
  s3 = s3 / 86400UL * t;
  return s1 + s2 + s3 + w + t;
}

s32 sdiv(s32 a, s32 b)
{
  s32 q = a / b;
  s32 r = a % b;
  s32 p = a * b;
  s32 x = a;
  p32(q); p32(r); p32(p);
  x /= -7;
  p32(x);
  x = a % 1000;
  p32(x);
  x *= -3;
  p32(x);
  x = a * 100;
  p32(x);
  return (a / 60) + (a % 60) + (b * 255);
}

static const u32 vals[] = { 0, 1, 2, 59, 60, 61, 255, 256, 3599, 3600, 86399, 86400, 86401,
  0x7FFFFFFFUL, 0x80000000UL, 0x80000001UL, 0xFFFFFFFEUL, 0xFFFFFFFFUL, 0x12345678UL, 1000000000UL };

int main(void)
{
  u8 i, j;
  u8 out[5];
  u16 n[3];
  gt.h = 23; gt.m = 59; gt.s = 58; gt.k = 0x01020304UL;
  p32(secs(&gt));
  gt.h = 0; gt.m = 1; gt.s = 0;
  p32(secs(&gt)); nl();
  for (i = 0; i < sizeof vals / sizeof vals[0]; i++) {
    va = vals[i];
    split(va, out);
    p8(out[0]); p8(out[1]); p8(out[2]); p8(out[3]); p8(out[4]);
    ltoa_parts(va, n);
    p16(n[0]); p16(n[1]); p16(n[2]);
    nl();
  }
  for (i = 0; i < sizeof vals / sizeof vals[0]; i += 3) {
    for (j = 1; j < sizeof vals / sizeof vals[0]; j += 4) {
      va = vals[i]; vb = vals[j];
      if (vb == 0) vb = 1;
      p32(expr_ops(va, vb));
      p32(dest_forms(va, vb));
      p32(compound(va, vb));
      p32(across(va, vb));
      p32(crowded(va, vb, (u16)vb));
      nl();
    }
  }
  sa = -2000000000L; sb = 65537L; p32(sdiv(sa, sb)); nl();
  sa = 1999999999L; sb = -3L; p32(sdiv(sa, sb)); nl();
  sa = -1L; sb = -1L; p32(sdiv(sa, sb)); nl();
  sa = (s32)0x80000001UL; sb = 1000L; p32(sdiv(sa, sb)); nl();
  sa = 59L; sb = 60L; p32(sdiv(sa, sb)); nl();
  vc = 5; arr[0] = vc * 0x10001UL; arr[1] = arr[0] / vc; arr[2] = arr[0] % 7;
  p32(arr[0]); p32(arr[1]); p32(arr[2]); nl();
  done();
  return 0;
}
