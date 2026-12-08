unsigned long left;
unsigned long right;
unsigned char shift_count;

unsigned long mul_globals(void)
{
  return left * right;
}

unsigned long mul_params(unsigned long a, unsigned long b)
{
  return a * b;
}

unsigned long mul_constant(unsigned long value)
{
  return value * 0x12345678UL;
}

void mul_assign_global(void)
{
  left *= right;
}

unsigned long mul_object(unsigned long value)
{
  return value * right;
}

unsigned long mul_power_of_two(unsigned long value)
{
  return value * 16;
}

long neg_global(void)
{
  return -(long)left;
}

long neg_param(long value)
{
  return -value;
}

void neg_assign_global(void)
{
  left = (unsigned long)-(long)left;
}

unsigned long shl_variable(unsigned long value, unsigned char count)
{
  return value << count;
}

unsigned long shl_constant(unsigned long value)
{
  return value << 7;
}

unsigned long shl_global_count(void)
{
  return left << shift_count;
}

unsigned long shl_24(unsigned long value)
{
  return value << 24;
}

unsigned long div_globals(void)
{
  return left / right;
}

unsigned long mod_globals(void)
{
  return left % right;
}

void div_assign_global(void)
{
  left /= right;
}

unsigned long div_constant(unsigned long value)
{
  return value / 10;
}

unsigned long mod_constant(unsigned long value)
{
  return value % 7;
}

unsigned long div_params(unsigned long a, unsigned long b)
{
  return a / b;
}

unsigned long mod_object(unsigned long value)
{
  return value % right;
}

void empty_driver(void)
{
}
