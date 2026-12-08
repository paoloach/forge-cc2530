unsigned char uc_sel;
unsigned int ui_sel;
unsigned char out[4];

__near_func unsigned char c_singles(void)
{
  switch (uc_sel) {
  case 1: out[0] = 1; return 0x11;
  case 5: out[0] = 2; return 0x12;
  case 9: out[0] = 3; return 0x13;
  case 17: out[0] = 4; return 0x14;
  case 33: out[0] = 5; return 0x15;
  case 44: out[0] = 6; return 0x16;
  case 60: out[0] = 7; return 0x17;
  case 77: out[0] = 8; return 0x18;
  case 90: out[0] = 9; return 0x19;
  case 111: out[0] = 10; return 0x1A;
  case 130: out[0] = 11; return 0x1B;
  case 145: out[0] = 12; return 0x1C;
  case 166: out[0] = 13; return 0x1D;
  case 180: out[0] = 14; return 0x1E;
  case 199: out[0] = 15; return 0x1F;
  case 210: out[0] = 16; return 0x20;
  case 222: out[0] = 17; return 0x21;
  case 234: out[0] = 18; return 0x22;
  case 245: out[0] = 19; return 0x23;
  case 255: out[0] = 20; return 0x24;
  default: out[0] = 0xEE; return 0;
  }
}

__near_func unsigned char c_ranges(void)
{
  switch (uc_sel) {
  case 1:
  case 2:
  case 3:
  case 4:
    out[0] = 1; return 0x31;
  case 10:
  case 11:
  case 12:
  case 13:
    out[0] = 2; return 0x32;
  case 20:
  case 21:
  case 22:
  case 23:
  case 24:
  case 25:
    out[0] = 3; return 0x33;
  case 40:
  case 41:
  case 42:
    out[0] = 4; return 0x34;
  case 60:
  case 61:
  case 62:
  case 63:
  case 64:
    out[0] = 5; return 0x35;
  case 80:
  case 81:
  case 82:
  case 83:
  case 84:
  case 85:
  case 86:
  case 87:
    out[0] = 6; return 0x36;
  case 120:
  case 121:
  case 122:
  case 123:
  case 124:
    out[0] = 7; return 0x37;
  case 200:
  case 201:
  case 202:
  case 203:
  case 204:
  case 205:
    out[0] = 8; return 0x38;
  case 240:
  case 241:
  case 242:
  case 243:
  case 244:
  case 245:
  case 246:
    out[0] = 9; return 0x39;
  default: out[0] = 0xEE; return 0;
  }
}

__near_func unsigned char c_mixed(void)
{
  switch (uc_sel) {
  case 0: out[0] = 1; break;
  case 2: out[0] = 2; break;
  case 3: out[0] = 3; break;
  case 8: out[0] = 4; break;
  case 9: out[0] = 5; break;
  case 10: out[0] = 6; break;
  case 30: out[0] = 7; break;
  case 31: out[0] = 8; break;
  case 32: out[0] = 9; break;
  case 50: out[0] = 10; break;
  case 70: out[0] = 11; break;
  case 71: out[0] = 12; break;
  case 72: out[0] = 13; break;
  case 100: out[0] = 14; break;
  case 120: out[0] = 15; break;
  case 121: out[0] = 16; break;
  case 122: out[0] = 17; break;
  case 150: out[0] = 18; break;
  case 180: out[0] = 19; break;
  case 181: out[0] = 20; break;
  case 240: out[0] = 21; break;
  case 254: out[0] = 22; break;
  case 255: out[0] = 23; break;
  default: out[0] = 0xEE; break;
  }
  return out[0];
}

__near_func unsigned char c_fallthrough(void)
{
  out[1] = 0;
  switch (uc_sel) {
  case 1: out[1] += 1;
  case 2: out[1] += 2;
  case 3: out[1] += 4; break;
  case 4: out[1] += 8;
  default: out[1] += 16;
  }
  return out[1];
}

__near_func unsigned int c_uint(void)
{
  switch (ui_sel) {
  case 0x0010: out[2] = 1; return 0x1001;
  case 0x1000: out[2] = 2; return 0x1002;
  case 0x2345: out[2] = 3; return 0x1003;
  case 0x8000: out[2] = 4; return 0x1004;
  case 0xFFFF: out[2] = 5; return 0x1005;
  default: out[2] = 0xEE; return 0;
  }
}
