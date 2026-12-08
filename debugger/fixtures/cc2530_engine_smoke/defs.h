#ifndef ENGINE_DEFS_H
#define ENGINE_DEFS_H
/* A static function defined in a header: its lines belong to defs.h. */
static unsigned char hdr_inc(unsigned char v)
{
  unsigned char r;
  r = v + 1;
  return r;
}
#endif
