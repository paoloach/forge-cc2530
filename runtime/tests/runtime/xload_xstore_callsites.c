struct four { unsigned char b[4]; };

struct four sx;
struct four sy;
__code struct four scode = { { 0x11, 0x22, 0x33, 0x44 } };
unsigned char idata_buf[4];
unsigned char xdata_buf[8];
__generic unsigned char *gp;
unsigned long glong;

void set_generic_classes(void)
{
  __xdata unsigned char xv;
  __data unsigned char dv;
  gp = &xv;
  gp = &dv;
  gp = (__generic unsigned char *)&scode.b[0];
}

unsigned char read_generic(void)
{
  return *gp;
}

unsigned long read_generic_long(void)
{
  return *(unsigned long __generic *)gp;
}

void write_generic(unsigned char value)
{
  *gp = value;
}

void copy_four_xdata(void)
{
  sx = sy;
}

void copy_four_code(void)
{
  sy = scode;
}

unsigned long load_long_xdata(void)
{
  return *(unsigned long __xdata *)xdata_buf;
}

void store_long_xdata(unsigned long value)
{
  *(unsigned long __xdata *)xdata_buf = value;
}

unsigned long long_local(unsigned long value)
{
  unsigned long local = value;
  local ^= 0x5A5A5A5AUL;
  return local;
}

void driver(void)
{
  glong = read_generic_long();
  copy_four_xdata();
  copy_four_code();
  xdata_buf[0] = read_generic();
  write_generic(idata_buf[0]);
  xdata_buf[1] = scode.b[1];
  store_long_xdata(glong);
  glong = long_local(glong);
}
