typedef __near_func unsigned char (*xdata_near_callback)(unsigned char value);

__xdata unsigned char xdata_probe_input[8];
__xdata unsigned char xdata_probe_output[8];
__xdata unsigned char xdata_probe_value;
__xdata unsigned int xdata_probe_bias;

static __near_func unsigned char xdata_leaf(unsigned char value)
{
  unsigned char local[9];
  unsigned char i;
  for (i = 0; i < sizeof(local); ++i)
    local[i] = (unsigned char)(value + i * 3U);
  value = 0;
  for (i = 0; i < sizeof(local); ++i)
    value ^= local[i];
  return value;
}

__near_func unsigned int xdata_nested(unsigned char value, unsigned int bias)
{
  unsigned char local[8];
  unsigned int total;
  unsigned char i;
  for (i = 0; i < sizeof(local); ++i)
    local[i] = xdata_probe_input[i] ^ (unsigned char)(value + i);
  total = bias;
  for (i = 0; i < sizeof(local); ++i)
    total += (unsigned int)local[i] + xdata_leaf(local[i]);
  return total;
}

__near_func unsigned int xdata_indirect(xdata_near_callback callback,
                                         unsigned char value,
                                         unsigned int bias)
{
  unsigned char local[7];
  unsigned char i;
  for (i = 0; i < sizeof(local); ++i)
    local[i] = callback((unsigned char)(value + i));
  value = 0;
  for (i = 0; i < sizeof(local); ++i)
    value ^= local[i];
  return (unsigned int)xdata_nested(value, bias) + value;
}

__near_func unsigned int xdata_run_callbacks(unsigned char value,
                                              unsigned int bias)
{
  return xdata_indirect(xdata_leaf, value, bias);
}

__near_func void xdata_probe_run(void)
{
  unsigned int total = xdata_run_callbacks(xdata_probe_value, xdata_probe_bias);
  xdata_probe_output[0] = (unsigned char)total;
  xdata_probe_output[1] = (unsigned char)(total >> 8);
  xdata_probe_output[2] = 0x5A;
}

__interrupt void xdata_probe_isr(void)
{
  unsigned char local[5];
  unsigned char i;
  for (i = 0; i < sizeof(local); ++i)
    local[i] = xdata_probe_input[i];
  for (i = 0; i < sizeof(local); ++i)
    xdata_probe_output[i] = (unsigned char)(local[i] + i);
}
