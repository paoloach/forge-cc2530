/* limits.h -- implementation limits of the integer types.
 *
 * Every value is taken from the compiler's predefined macros, so the header
 * cannot drift from the actual type model. Measured with icc8051:
 *
 *   char        1 byte, UNSIGNED (plain char has range 0..255)
 *   short       2 bytes
 *   int         2 bytes
 *   long        4 bytes
 *   long long   4 bytes
 *
 * Z-Stack 3.0.2 uses UINT_MAX from this header (OSAL.h picks the width of
 * osal_offsetof from it); the remaining macros are provided because a
 * <limits.h> that only defined UINT_MAX would not be a usable standard
 * header. Defining extra macros cannot change any generated code.
 */

#ifndef _CLIB_LIMITS_H_
#define _CLIB_LIMITS_H_

#ifndef _SYSTEM_BUILD
  #pragma system_include
#endif

#include "sysmac.h"

#ifndef __CHAR_MAX__
  #error "The compiler does not publish the integer limits; cannot build <limits.h>."
#endif

/* Number of bits in the smallest object that is not a bit-field. */
#ifdef __CHAR_BITS__
  #define CHAR_BIT  __CHAR_BITS__
#else
  #define CHAR_BIT  8
#endif

/* signed char / unsigned char / plain char.
 *
 * __CHAR_MIN__ and __CHAR_MAX__ describe plain char, which is unsigned here,
 * so CHAR_MIN is 0 and CHAR_MAX is 255. Code that needs a signed byte must
 * ask for `signed char` explicitly.
 */
#define SCHAR_MIN  __SIGNED_CHAR_MIN__
#define SCHAR_MAX  __SIGNED_CHAR_MAX__
#define UCHAR_MAX  __UNSIGNED_CHAR_MAX__
#define CHAR_MIN   __CHAR_MIN__
#define CHAR_MAX   __CHAR_MAX__

/* Maximum length of a multibyte character. This runtime has no multibyte
 * support, so the limit is one byte. */
#define MB_LEN_MAX  1

#define SHRT_MIN   __SIGNED_SHORT_MIN__
#define SHRT_MAX   __SIGNED_SHORT_MAX__
#define USHRT_MAX  __UNSIGNED_SHORT_MAX__

#define INT_MIN    __SIGNED_INT_MIN__
#define INT_MAX    __SIGNED_INT_MAX__
#define UINT_MAX   __UNSIGNED_INT_MAX__

#define LONG_MIN   __SIGNED_LONG_MIN__
#define LONG_MAX   __SIGNED_LONG_MAX__
#define ULONG_MAX  __UNSIGNED_LONG_MAX__

/* C99 requires these; long long is 4 bytes in this ABI, the same width as
 * long. */
#define LLONG_MIN   __SIGNED_LONG_LONG_MIN__
#define LLONG_MAX   __SIGNED_LONG_LONG_MAX__
#define ULLONG_MAX  __UNSIGNED_LONG_LONG_MAX__

#endif /* _CLIB_LIMITS_H_ */
