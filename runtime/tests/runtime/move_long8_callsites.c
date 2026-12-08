struct eight { unsigned char b[8]; };

__xdata struct eight xa;
__xdata struct eight xb;
__data struct eight da;
__data struct eight db;
__xdata unsigned char xbuf[16];
__data unsigned char ibuf[16];
__xdata struct eight *xp;
__data struct eight *ip;
__xdata struct eight xarray[3];

unsigned char eight_byte_param(unsigned char prefix, struct eight value)
{
  return prefix + value.b[3];
}

void xdata_to_idata(void)
{
  da = xa;
}

void idata_to_xdata(void)
{
  xb = db;
}

void xdata_to_xdata(void)
{
  xb = xa;
}

void idata_to_idata(void)
{
  db = da;
}

void xdata_to_idata_field(void)
{
  da.b[2] = xa.b[5];
}

void through_pointer(void)
{
  *ip = *xp;
}

void pointer_to_local(void)
{
  struct eight local = *xp;
  *ip = local;
}

void local_to_xdata(void)
{
  struct eight local;
  unsigned char i;
  for (i = 0; i < 8; i++)
    local.b[i] = i;
  xb = local;
}

unsigned char call_eight_byte_param(void)
{
  return eight_byte_param(1, xa);
}

void copy_array_element(void)
{
  xb = xarray[2];
}

void copy_buffer_to_struct(void)
{
  xa = *(struct eight __xdata *)&xbuf[4];
}

void copy_struct_from_idata_buffer(void)
{
  da = *(struct eight __data *)&ibuf[3];
}

void driver(void)
{
  xdata_to_idata();
  idata_to_xdata();
  xdata_to_xdata();
  idata_to_idata();
  xdata_to_idata_field();
  through_pointer();
  pointer_to_local();
  local_to_xdata();
  call_eight_byte_param();
  copy_array_element();
  copy_buffer_to_struct();
  copy_struct_from_idata_buffer();
}
