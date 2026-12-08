#include <string.h>

void *memset(void *destination, int value, size_t count)
{
  unsigned char *out = (unsigned char *)destination;

  while (count != 0)
  {
    *out++ = (unsigned char)value;
    --count;
  }
  return destination;
}

char *strcpy(char *destination, const char *source)
{
  char *out = destination;

  while ((*out++ = *source++) != '\0')
  {
  }
  return destination;
}

char *strcat(char *destination, const char *source)
{
  char *out = destination;

  while (*out != '\0')
  {
    ++out;
  }
  while ((*out++ = *source++) != '\0')
  {
  }
  return destination;
}

size_t strlen(const char *string)
{
  size_t length = 0;

  while (*string++ != '\0')
  {
    ++length;
  }
  return length;
}
