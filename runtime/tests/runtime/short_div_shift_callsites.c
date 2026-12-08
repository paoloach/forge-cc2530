int s_left;
int s_right;
unsigned int u_left;
unsigned int u_right;

__data int ds_left;
__data int ds_right;
__data unsigned int du_left;
__data unsigned int du_right;

unsigned char shift_left;
unsigned char shift_right;
__data unsigned char dshift_left;
__data unsigned char dshift_right;

int s_div_globals(void)
{
  return s_left / s_right;
}

int s_mod_globals(void)
{
  return s_left % s_right;
}

unsigned int u_div_globals(void)
{
  return u_left / u_right;
}

unsigned int u_mod_globals(void)
{
  return u_left % u_right;
}

int s_div_locals(int a, int b)
{
  return a / b;
}

int s_mod_locals(int a, int b)
{
  return a % b;
}

unsigned int u_div_locals(unsigned int a, unsigned int b)
{
  return a / b;
}

unsigned int u_mod_locals(unsigned int a, unsigned int b)
{
  return a % b;
}

int s_div_idata(void)
{
  return ds_left / ds_right;
}

int s_mod_idata(void)
{
  return ds_left % ds_right;
}

unsigned int u_div_idata(void)
{
  return du_left / du_right;
}

unsigned int u_mod_idata(void)
{
  return du_left % du_right;
}

int s_div_constant(int value)
{
  return value / 7;
}

int s_mod_constant(int value)
{
  return value % 7;
}

unsigned int u_div_constant(unsigned int value)
{
  return value / 7u;
}

unsigned int u_mod_constant(unsigned int value)
{
  return value % 7u;
}

int s_div_power_of_two(int value)
{
  return value / 16;
}

unsigned int u_div_power_of_two(unsigned int value)
{
  return value / 16u;
}

unsigned int u_div_constant_255(unsigned int value)
{
  return value / 255u;
}

int s_shl_variable(int value)
{
  return value << shift_left;
}

int s_shl_idata(int value)
{
  return value << dshift_left;
}

unsigned int u_shr_variable(unsigned int value)
{
  return value >> shift_right;
}

unsigned int u_shr_idata(unsigned int value)
{
  return value >> dshift_right;
}

unsigned int u_shr_constant_1(unsigned int value)
{
  return value >> 1;
}

unsigned int u_shr_constant_7(unsigned int value)
{
  return value >> 7;
}

unsigned int u_shr_constant_8(unsigned int value)
{
  return value >> 8;
}

unsigned int u_shr_constant_15(unsigned int value)
{
  return value >> 15;
}

unsigned int u_shr_constant_16(unsigned int value)
{
  return value >> 16;
}

unsigned int u_shl_constant_1(unsigned int value)
{
  return value << 1;
}

unsigned int u_shl_constant_8(unsigned int value)
{
  return value << 8;
}

unsigned int u_shl_constant_15(unsigned int value)
{
  return value << 15;
}

unsigned int u_shl_constant_16(unsigned int value)
{
  return value << 16;
}

int s_shl_constant_1(int value)
{
  return value << 1;
}

int s_shl_constant_8(int value)
{
  return value << 8;
}

void shift_assign(void)
{
  u_left >>= shift_right;
  s_left <<= shift_left;
}

void empty_driver(void)
{
}
