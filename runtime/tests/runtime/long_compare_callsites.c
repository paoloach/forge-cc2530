unsigned long u_left;
unsigned long u_right;
signed long s_left;
signed long s_right;

unsigned char ugt_x(void)
{
  unsigned long value = u_left;
  return value > u_right;
}

unsigned char uge_x(void)
{
  unsigned long value = u_left;
  return value >= u_right;
}

unsigned char ueq_x(void)
{
  unsigned long value = u_left;
  return value == u_right;
}

unsigned char sgt_x(void)
{
  signed long value = s_left;
  return value > s_right;
}

unsigned char sge_x(void)
{
  signed long value = s_left;
  return value >= s_right;
}

unsigned char ugt_idata(unsigned long a, unsigned long b)
{
  return a > b;
}

unsigned char ugt_const(void)
{
  unsigned long value = u_left;
  return value > 0x12345678UL;
}

void empty_driver(void)
{
}
