#include <string.h>

unsigned char uc_sel;
unsigned int ui_sel;
unsigned char out_byte;

static unsigned char idata_sel;
static unsigned char xdata_sel;

unsigned char dense_byte(void)
{
  switch (uc_sel) {
  case 0: out_byte = 0; break;
  case 1: out_byte = 1; break;
  case 2: out_byte = 2; break;
  case 3: out_byte = 3; break;
  case 4: out_byte = 4; break;
  case 5: out_byte = 5; break;
  case 6: out_byte = 6; break;
  case 7: out_byte = 7; break;
  case 8: out_byte = 8; break;
  case 9: out_byte = 9; break;
  case 10: out_byte = 10; break;
  case 11: out_byte = 11; break;
  case 12: out_byte = 12; break;
  case 13: out_byte = 13; break;
  case 14: out_byte = 14; break;
  case 15: out_byte = 15; break;
  case 16: out_byte = 16; break;
  case 17: out_byte = 17; break;
  case 18: out_byte = 18; break;
  case 19: out_byte = 19; break;
  default: out_byte = 0xEE; break;
  }
  return out_byte;
}

unsigned char sparse_byte(void)
{
  switch (uc_sel) {
  case 1: out_byte = 1; break;
  case 5: out_byte = 2; break;
  case 9: out_byte = 3; break;
  case 17: out_byte = 4; break;
  case 33: out_byte = 5; break;
  case 44: out_byte = 6; break;
  case 60: out_byte = 7; break;
  case 77: out_byte = 8; break;
  case 90: out_byte = 9; break;
  case 111: out_byte = 10; break;
  case 130: out_byte = 11; break;
  case 145: out_byte = 12; break;
  case 166: out_byte = 13; break;
  case 180: out_byte = 14; break;
  case 199: out_byte = 15; break;
  case 210: out_byte = 16; break;
  case 222: out_byte = 17; break;
  case 234: out_byte = 18; break;
  case 245: out_byte = 19; break;
  case 255: out_byte = 20; break;
  default: out_byte = 0xEE; break;
  }
  return out_byte;
}

unsigned char sparse_low_min(void)
{
  switch (uc_sel) {
  case 7: return 1;
  case 15: return 2;
  case 23: return 3;
  case 31: return 4;
  case 39: return 5;
  case 47: return 6;
  case 55: return 7;
  case 63: return 8;
  case 71: return 9;
  case 79: return 10;
  case 87: return 11;
  case 95: return 12;
  case 103: return 13;
  case 111: return 14;
  case 119: return 15;
  case 127: return 16;
  case 135: return 17;
  case 143: return 18;
  case 151: return 19;
  case 159: return 20;
  default: return 0;
  }
}

unsigned char sparse_high_only(void)
{
  switch (uc_sel) {
  case 128: return 1;
  case 160: return 2;
  case 192: return 3;
  case 200: return 4;
  case 208: return 5;
  case 216: return 6;
  case 224: return 7;
  case 232: return 8;
  case 240: return 9;
  case 248: return 10;
  case 249: return 11;
  case 250: return 12;
  case 251: return 13;
  case 252: return 14;
  case 253: return 15;
  case 254: return 16;
  case 255: return 17;
  default: return 0;
  }
}

unsigned char single_case(void)
{
  switch (uc_sel) {
  case 42: return 1;
  default: return 0;
  }
}

unsigned char empty_switch(void)
{
  switch (uc_sel) {
  default: return 0;
  }
}

unsigned char selector_in_idata(void)
{
  idata_sel = uc_sel;
  switch (idata_sel) {
  case 1: return 1;
  case 5: return 5;
  case 9: return 9;
  case 17: return 17;
  case 33: return 33;
  case 44: return 44;
  case 60: return 60;
  case 77: return 77;
  case 90: return 90;
  case 111: return 111;
  case 130: return 130;
  case 145: return 145;
  case 166: return 166;
  case 180: return 180;
  case 199: return 199;
  case 210: return 210;
  case 222: return 222;
  case 234: return 234;
  case 245: return 245;
  case 255: return 255;
  default: return 0;
  }
}

unsigned char selector_in_xdata(void)
{
  xdata_sel = uc_sel;
  switch (xdata_sel) {
  case 1: return 1;
  case 5: return 5;
  case 9: return 9;
  case 17: return 17;
  case 33: return 33;
  case 44: return 44;
  case 60: return 60;
  case 77: return 77;
  case 90: return 90;
  case 111: return 111;
  case 130: return 130;
  case 145: return 145;
  case 166: return 166;
  case 180: return 180;
  case 199: return 199;
  case 210: return 210;
  case 222: return 222;
  case 234: return 234;
  case 245: return 245;
  case 255: return 255;
  default: return 0;
  }
}

unsigned char fallthrough_switch(void)
{
  unsigned char value = 0;
  switch (uc_sel) {
  case 1: value += 1;
  case 2: value += 2;
  case 3: value += 4; break;
  case 4: value += 8;
  default: value += 16;
  }
  return value;
}

unsigned int dense_word(void)
{
  switch (ui_sel) {
  case 100: return 1;
  case 101: return 2;
  case 102: return 3;
  case 103: return 4;
  case 104: return 5;
  case 105: return 6;
  case 106: return 7;
  case 107: return 8;
  case 108: return 9;
  case 109: return 10;
  case 110: return 11;
  case 111: return 12;
  case 112: return 13;
  case 113: return 14;
  case 114: return 15;
  case 115: return 16;
  case 116: return 17;
  case 117: return 18;
  case 118: return 19;
  case 119: return 20;
  default: return 0;
  }
}

unsigned int sparse_word(void)
{
  switch (ui_sel) {
  case 0x0010: return 1;
  case 0x1000: return 2;
  case 0x2345: return 3;
  case 0x8000: return 4;
  case 0xFFFF: return 5;
  default: return 0;
  }
}
