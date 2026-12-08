unsigned long left;
unsigned long right;

unsigned long add_values(unsigned long a, unsigned long b)
{
  return a + b;
}

unsigned long sub_values(unsigned long a, unsigned long b)
{
  return a - b;
}

void add_global(void)
{
  left += right;
}

void sub_global(void)
{
  left -= right;
}

unsigned long add_constant(unsigned long value)
{
  value += 0x12345678UL;
  return value;
}

unsigned long sub_constant(unsigned long value)
{
  value -= 0x12345678UL;
  return value;
}

unsigned long add_object(unsigned long value)
{
  value += right;
  return value;
}

unsigned long sub_object(unsigned long value)
{
  value -= right;
  return value;
}

unsigned long increment(unsigned long value)
{
  value++;
  return value;
}

void empty_driver(void)
{
}
