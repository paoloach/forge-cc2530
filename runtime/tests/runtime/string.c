#include "t.h"
#include <string.h>

#define DATA_SIZE 514
#define FILL_BYTE 0x6d
#define BEFORE_BYTE 0xa7
#define AFTER_BYTE 0x5d

struct Buffer
{
  char before;
  char data[DATA_SIZE];
  char after;
};

static struct Buffer destination;
static struct Buffer source;
static u16 checks;
static u16 failures;

static void expect(u16 id, int condition)
{
  ++checks;
  if (!condition)
  {
    ++failures;
    p16(id);
  }
}

static void fill_buffer(struct Buffer *buffer)
{
  u16 i;

  buffer->before = BEFORE_BYTE;
  buffer->after = AFTER_BYTE;
  for (i = 0; i < DATA_SIZE; ++i)
  {
    buffer->data[i] = FILL_BYTE;
  }
}

static void make_string(struct Buffer *buffer, u16 length, u16 salt)
{
  u16 i;

  fill_buffer(buffer);
  for (i = 0; i < length; ++i)
  {
    buffer->data[i] = (char)(1 + ((i + salt) % 251));
  }
  buffer->data[length] = '\0';
}

static void test_memset(void)
{
  static const u16 lengths[4] = { 0, 1, 255, 256 };
  static const int values[2] = { 0x00, 0xff };
  u16 length_index;
  u16 value_index;
  u16 i;
  u16 length;
  u16 id;
  int content_ok;
  void *result;

  for (value_index = 0; value_index < 2; ++value_index)
  {
    for (length_index = 0; length_index < 4; ++length_index)
    {
      length = lengths[length_index];
      id = (u16)(0x1000 + value_index * 0x100 + length_index * 0x10);
      fill_buffer(&destination);
      result = memset(destination.data, values[value_index], length);
      expect(id, result == (void *)destination.data);
      content_ok = 1;
      for (i = 0; i < length; ++i)
      {
        if ((unsigned char)destination.data[i] != (unsigned char)values[value_index])
        {
          content_ok = 0;
        }
      }
      expect((u16)(id + 1), content_ok);
      expect((u16)(id + 2), (unsigned char)destination.data[length] == FILL_BYTE);
      expect((u16)(id + 3), (unsigned char)destination.before == BEFORE_BYTE);
      expect((u16)(id + 4), (unsigned char)destination.after == AFTER_BYTE);
    }
  }
}

static void test_strlen(void)
{
  static const u16 lengths[4] = { 0, 1, 255, 256 };
  u16 index;
  u16 length;
  u16 id;

  for (index = 0; index < 4; ++index)
  {
    length = lengths[index];
    id = (u16)(0x2000 + index * 0x10);
    make_string(&source, length, 3);
    expect(id, strlen(source.data) == length);
    expect((u16)(id + 1), source.data[length] == '\0');
    expect((u16)(id + 2), (unsigned char)source.data[length + 1] == FILL_BYTE);
    expect((u16)(id + 3), (unsigned char)source.before == BEFORE_BYTE);
    expect((u16)(id + 4), (unsigned char)source.after == AFTER_BYTE);
  }
}

static void test_strcpy(void)
{
  static const u16 lengths[4] = { 0, 1, 255, 256 };
  u16 index;
  u16 length;
  u16 i;
  u16 id;
  int content_ok;
  char *result;

  for (index = 0; index < 4; ++index)
  {
    length = lengths[index];
    id = (u16)(0x3000 + index * 0x10);
    make_string(&source, length, 7);
    fill_buffer(&destination);
    result = strcpy(destination.data, source.data);
    expect(id, result == destination.data);
    content_ok = 1;
    for (i = 0; i < length; ++i)
    {
      if (destination.data[i] != source.data[i])
      {
        content_ok = 0;
      }
    }
    expect((u16)(id + 1), content_ok);
    expect((u16)(id + 2), destination.data[length] == '\0');
    expect((u16)(id + 3), (unsigned char)destination.data[length + 1] == FILL_BYTE);
    expect((u16)(id + 4), (unsigned char)destination.before == BEFORE_BYTE);
    expect((u16)(id + 5), (unsigned char)destination.after == AFTER_BYTE);
    expect((u16)(id + 6), (unsigned char)source.before == BEFORE_BYTE);
    expect((u16)(id + 7), (unsigned char)source.after == AFTER_BYTE);
  }
}

static void test_strcat(void)
{
  static const u16 lengths[4] = { 0, 1, 255, 256 };
  u16 first_index;
  u16 second_index;
  u16 first_length;
  u16 second_length;
  u16 total;
  u16 i;
  u16 id;
  int first_ok;
  int second_ok;
  char *result;

  for (first_index = 0; first_index < 4; ++first_index)
  {
    for (second_index = 0; second_index < 4; ++second_index)
    {
      first_length = lengths[first_index];
      second_length = lengths[second_index];
      total = first_length + second_length;
      id = (u16)(0x4000 + first_index * 0x100 + second_index * 0x10);
      make_string(&destination, first_length, 13);
      make_string(&source, second_length, 29);
      result = strcat(destination.data, source.data);
      expect(id, result == destination.data);
      first_ok = 1;
      for (i = 0; i < first_length; ++i)
      {
        if (destination.data[i] != (char)(1 + ((i + 13) % 251)))
        {
          first_ok = 0;
        }
      }
      expect((u16)(id + 1), first_ok);
      second_ok = 1;
      for (i = 0; i < second_length; ++i)
      {
        if (destination.data[first_length + i] != source.data[i])
        {
          second_ok = 0;
        }
      }
      expect((u16)(id + 2), second_ok);
      expect((u16)(id + 3), destination.data[total] == '\0');
      expect((u16)(id + 4), (unsigned char)destination.data[total + 1] == FILL_BYTE);
      expect((u16)(id + 5), (unsigned char)destination.before == BEFORE_BYTE);
      expect((u16)(id + 6), (unsigned char)destination.after == AFTER_BYTE);
      expect((u16)(id + 7), (unsigned char)source.before == BEFORE_BYTE);
      expect((u16)(id + 8), (unsigned char)source.after == AFTER_BYTE);
    }
  }
}

int main(void)
{
  checks = 0;
  failures = 0;
  test_memset();
  test_strlen();
  test_strcpy();
  test_strcat();
  p16(checks);
  p16(failures);
  nl();
  done();
  return 0;
}
