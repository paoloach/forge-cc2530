#include "t.h"
// Generated sparse byte switches (tools/gen_switchsparse.py, seed 7): values computed before the
// switch and read only inside case bodies (reached only through the table), signed and
// unsigned selectors, ranges and singles sharing targets, with and without default.
static volatile u8 va, vb;
static u8 sink;
static void touch(u8 x) { sink ^= x; }
static u8 sw0(u8 s, u8 a, u8 b)
{
  u8 t = (u8)(a + b);
  u8 u = (u8)(a ^ (b << 1));
  u8 w = (u8)(a - b);
  switch (s) {
  case 12: case 13:
    t = (u8)(u - w); break;
  case 109: case 111: case 112: case 113: case 114: case 115: case 149: case 150:
    w = (u8)(t + 3);  /* fall through */
  case 141: case 142: case 143: case 144: case 145:
    t = t; break;
  case 63:
    return u;
  case 31:
    t = u; break;
  default:
    u = (u8)(u + w); break;
  }
  return (u8)(t + u + w);
}
static u8 sw1(u8 s, u8 a, u8 b)
{
  u8 t = (u8)(a + b);
  u8 u = (u8)(a ^ (b << 1));
  u8 w = (u8)(a - b);
  touch(t);
  switch (s) {
  case 92: case 146: case 147: case 148: case 149: case 150: case 151: case 152:
    t = t; break;
  case 140: case 141: case 142: case 143: case 144: case 145:
    t = u; break;
  case 105:
    w = (u8)(u + 3);  /* fall through */
  case 218: case 238:
    return (u8)(t + u);
  case 124: case 185: case 203: case 204: case 205:
    return (u8)(t ^ w);
  case 253:
    t = (u8)(u - w); break;
  case 37:
    return (u8)(t + 6);
  }
  return (u8)(t + u + w);
}
static u8 sw2(s8 s, u8 a, u8 b)
{
  u8 t = (u8)(a + b);
  u8 u = (u8)(a ^ (b << 1));
  u8 w = (u8)(a - b);
  switch (s) {
  case -105: case -104: case -103: case -102: case 42: case 43: case 76: case 77: case 78: case 79: case 80:
    w = (u8)((u8)(t + u) + 3);  /* fall through */
  case 30:
    return (u8)(t + u);
  case -30: case -29: case -28: case -27: case -26: case -25: case -24: case 100: case 112: case 113: case 114: case 115: case 116:
    t = (u8)(t + u); break;
  case -99: case -98: case -97: case -96: case -95: case 68: case 69: case 70: case 71:
    w = (u8)(w + 3);  /* fall through */
  case 75:
    t = (u8)(t + 4); break;
  default:
    u = (u8)(u + w); break;
  }
  return (u8)(t + u + w);
}
static u8 sw3(u8 s, u8 a, u8 b)
{
  u8 t = (u8)(a + b);
  u8 u = (u8)(a ^ (b << 1));
  u8 w = (u8)(a - b);
  switch (s) {
  case 183: case 194:
    return u;
  case 45: case 46: case 47:
    return (u8)(u - w);
  case 6:
    t = t; break;
  case 1: case 2: case 3: case 93:
    return (u8)(u - w);
  case 27: case 163:
    t = w; break;
  case 100: case 101: case 200:
    w = (u8)(t + 3);  /* fall through */
  case 31: case 53: case 54: case 55: case 56: case 57:
    return (u8)(u - w);
  }
  return (u8)(t + u + w);
}
static u8 sw4(u8 s, u8 a, u8 b)
{
  u8 t = (u8)(a + b);
  u8 u = (u8)(a ^ (b << 1));
  u8 w = (u8)(a - b);
  switch (s) {
  case 217: case 218: case 219: case 220: case 221: case 242:
    t = w; break;
  case 79: case 80: case 191: case 192: case 193: case 194:
    t = (u8)(u - w); break;
  case 5: case 6: case 7: case 185: case 212: case 213: case 214: case 215: case 216:
    return (u8)(u - w);
  case 13:
    t = u; break;
  case 85: case 133: case 164: case 165:
    w = (u8)((u8)(t + 4) + 3);  /* fall through */
  default:
    u = (u8)(u + w); break;
  }
  return (u8)(t + u + w);
}
static u8 sw5(s8 s, u8 a, u8 b)
{
  u8 t = (u8)(a + b);
  u8 u = (u8)(a ^ (b << 1));
  u8 w = (u8)(a - b);
  touch(t);
  switch (s) {
  case -12:
    return t;
  case 54:
    t = u; break;
  case -121: case -120: case -119: case -118: case -79: case -78: case -77: case -76: case -75: case -74: case -73: case 48:
    return w;
  case 50: case 58:
    w = (u8)((u8)(u - w) + 3);  /* fall through */
  }
  return (u8)(t + u + w);
}
static u8 sw6(u8 s, u8 a, u8 b)
{
  u8 t = (u8)(a + b);
  u8 u = (u8)(a ^ (b << 1));
  u8 w = (u8)(a - b);
  switch (s) {
  case 167: case 168: case 169: case 170:
    return (u8)(t ^ w);
  case 45: case 46: case 47: case 48: case 49: case 102:
    w = (u8)((u8)(t ^ w) + 3);  /* fall through */
  case 81: case 103: case 104: case 105: case 106: case 107: case 108: case 205: case 206: case 207: case 208: case 209: case 210: case 211:
    w = (u8)((u8)(t + u) + 3);  /* fall through */
  case 14:
    w = (u8)(u + 3);  /* fall through */
  case 238:
    return u;
  case 140: case 141: case 142: case 179: case 212: case 213: case 214: case 215: case 216:
    return u;
  case 248: case 249: case 250: case 251: case 252: case 253: case 254:
    t = u; break;
  default:
    u = (u8)(u + w); break;
  }
  return (u8)(t + u + w);
}
static u8 sw7(u8 s, u8 a, u8 b)
{
  u8 t = (u8)(a + b);
  u8 u = (u8)(a ^ (b << 1));
  u8 w = (u8)(a - b);
  switch (s) {
  case 67: case 189: case 190: case 191: case 192:
    t = (u8)(t ^ w); break;
  case 66: case 215:
    t = (u8)(u - w); break;
  case 76: case 93: case 130: case 131:
    return (u8)(t + 2);
  case 158: case 159: case 160: case 161: case 162: case 163: case 164:
    return (u8)(u - w);
  case 166:
    return u;
  }
  return (u8)(t + u + w);
}
static u8 sw8(s8 s, u8 a, u8 b)
{
  u8 t = (u8)(a + b);
  u8 u = (u8)(a ^ (b << 1));
  u8 w = (u8)(a - b);
  switch (s) {
  case -121: case -120: case -26: case 28: case 29: case 30: case 31: case 32: case 33:
    return w;
  case -2: case 2: case 3: case 4: case 5: case 6: case 7:
    t = u; break;
  case -58: case -28: case -27: case -25: case -24:
    t = u; break;
  default:
    u = (u8)(u + w); break;
  }
  return (u8)(t + u + w);
}
static u8 sw9(u8 s, u8 a, u8 b)
{
  u8 t = (u8)(a + b);
  u8 u = (u8)(a ^ (b << 1));
  u8 w = (u8)(a - b);
  touch(t);
  switch (s) {
  case 187:
    w = (u8)((u8)(t + u) + 3);  /* fall through */
  case 35: case 36: case 37: case 38: case 39:
    w = (u8)(u + 3);  /* fall through */
  case 48:
    return (u8)(t + 2);
  }
  return (u8)(t + u + w);
}
static u8 sw10(u8 s, u8 a, u8 b)
{
  u8 t = (u8)(a + b);
  u8 u = (u8)(a ^ (b << 1));
  u8 w = (u8)(a - b);
  switch (s) {
  case 23: case 24: case 25: case 26: case 27: case 28: case 29: case 86: case 87: case 88: case 89: case 90: case 91: case 107: case 108: case 109:
    return t;
  case 4: case 5: case 6: case 7: case 8: case 159: case 160: case 161: case 162:
    t = (u8)(t + 1); break;
  case 53: case 57: case 117:
    w = (u8)((u8)(t + u) + 3);  /* fall through */
  case 10: case 11: case 12:
    w = (u8)(w + 3);  /* fall through */
  case 132: case 216:
    return (u8)(t ^ w);
  case 167: case 235: case 236: case 237: case 238: case 239: case 240:
    return w;
  default:
    u = (u8)(u + w); break;
  }
  return (u8)(t + u + w);
}
static u8 sw11(s8 s, u8 a, u8 b)
{
  u8 t = (u8)(a + b);
  u8 u = (u8)(a ^ (b << 1));
  u8 w = (u8)(a - b);
  switch (s) {
  case -97: case -96: case -95: case -94: case -93:
    return t;
  case 13: case 14: case 15: case 16: case 17:
    t = w; break;
  case -106: case -6:
    t = (u8)(u - w); break;
  case 6:
    t = w; break;
  }
  return (u8)(t + u + w);
}
int main(void)
{
  u16 i;
  for (i = 0; i < 256; i++) { va = (u8)i; vb = (u8)(i * 7 + 0); p8(sw0((u8)va, va, vb)); }
  nl();
  for (i = 0; i < 256; i++) { va = (u8)i; vb = (u8)(i * 7 + 1); p8(sw1((u8)va, va, vb)); }
  nl();
  for (i = 0; i < 256; i++) { va = (u8)i; vb = (u8)(i * 7 + 2); p8(sw2((s8)va, va, vb)); }
  nl();
  for (i = 0; i < 256; i++) { va = (u8)i; vb = (u8)(i * 7 + 3); p8(sw3((u8)va, va, vb)); }
  nl();
  for (i = 0; i < 256; i++) { va = (u8)i; vb = (u8)(i * 7 + 4); p8(sw4((u8)va, va, vb)); }
  nl();
  for (i = 0; i < 256; i++) { va = (u8)i; vb = (u8)(i * 7 + 5); p8(sw5((s8)va, va, vb)); }
  nl();
  for (i = 0; i < 256; i++) { va = (u8)i; vb = (u8)(i * 7 + 6); p8(sw6((u8)va, va, vb)); }
  nl();
  for (i = 0; i < 256; i++) { va = (u8)i; vb = (u8)(i * 7 + 7); p8(sw7((u8)va, va, vb)); }
  nl();
  for (i = 0; i < 256; i++) { va = (u8)i; vb = (u8)(i * 7 + 8); p8(sw8((s8)va, va, vb)); }
  nl();
  for (i = 0; i < 256; i++) { va = (u8)i; vb = (u8)(i * 7 + 9); p8(sw9((u8)va, va, vb)); }
  nl();
  for (i = 0; i < 256; i++) { va = (u8)i; vb = (u8)(i * 7 + 10); p8(sw10((u8)va, va, vb)); }
  nl();
  for (i = 0; i < 256; i++) { va = (u8)i; vb = (u8)(i * 7 + 11); p8(sw11((s8)va, va, vb)); }
  nl();
  p8(sink); nl();
  done();
  return 0;
}
