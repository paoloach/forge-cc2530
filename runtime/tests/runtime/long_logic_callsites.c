unsigned long left;
unsigned long right;
unsigned char shift_count;

unsigned long and_global(void)
{
  left &= right;
  return left;
}

unsigned long and_constant(unsigned long value)
{
  return value & 0x12345678UL;
}

unsigned long ior_global(void)
{
  left |= right;
  return left;
}

unsigned long ior_constant(unsigned long value)
{
  return value | 0x12345678UL;
}

unsigned int logical_not(unsigned long value)
{
  return !value;
}

unsigned long move_from_object(void)
{
  unsigned long value = right;
  return value;
}

unsigned long move_constant(void)
{
  return 0x12345678UL;
}

void move_to_object(void)
{
  left = right;
}

unsigned long shr_global(unsigned long value)
{
  return value >> shift_count;
}

unsigned long shr_constant(unsigned long value)
{
  return value >> 5;
}

unsigned long shr_constant_byte(unsigned long value)
{
  return value >> 8;
}

void empty_driver(void)
{
}
