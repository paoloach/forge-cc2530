typedef struct
{
  unsigned char a;
  unsigned char b;
  unsigned char c;
  unsigned char d;
} pattern_t;

pattern_t make_pattern(unsigned char seed)
{
  pattern_t value;
  value.a = (unsigned char)(seed + 1U);
  value.b = (unsigned char)(seed + 2U);
  value.c = (unsigned char)(seed + 3U);
  value.d = (unsigned char)(seed + 4U);
  return value;
}
