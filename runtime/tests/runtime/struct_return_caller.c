typedef struct
{
  unsigned char a;
  unsigned char b;
  unsigned char c;
  unsigned char d;
} pattern_t;

extern pattern_t make_pattern(unsigned char seed);

__xdata pattern_t probe_out[2];
__xdata unsigned char probe_guard[8];

void probe_run(unsigned char seed)
{
  pattern_t value;
  value = make_pattern(seed);
  probe_out[0] = value;
  probe_out[1].a = 0x5A;
  probe_out[1].b = 0xA5;
  probe_out[1].c = 0x3C;
  probe_out[1].d = 0xC3;
  probe_guard[0] = value.a;
  probe_guard[1] = value.d;
}
