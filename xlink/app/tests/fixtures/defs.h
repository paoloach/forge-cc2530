#ifndef DEFS_H
#define DEFS_H
static unsigned char hdr_twice(unsigned char v)
{
  unsigned char r;
  r = v + v;
  return r;
}
#endif
