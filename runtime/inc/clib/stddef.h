/* stddef.h -- size_t, ptrdiff_t, NULL, offsetof and wchar_t.
 *
 * size_t and ptrdiff_t come from <sysmac.h>, which this header pulls in.
 *
 * Measured with icc8051 (--data_model=large): size_t is `unsigned int` and
 * ptrdiff_t is `signed int`, both 2 bytes; a plain pointer is 2 bytes.
 */

#ifndef _CLIB_STDDEF_H_
#define _CLIB_STDDEF_H_

#ifndef _SYSTEM_BUILD
  #pragma system_include
#endif

#include "sysmac.h"

/* A null pointer constant. Spelled as a pointer cast rather than as 0 so that
 * it keeps its pointer type in every context the Z-Stack sources use it in
 * (comparisons against __xdata / __generic pointers, initialisers for pointer
 * members, ...). */
#ifndef NULL
  #define NULL  ((void *)0)
#endif

/* offsetof(type, member)
 *
 * The address-of-a-null-object idiom, reduced to size_t. Verified against
 * icc8051 to be a constant expression: it is accepted in a static
 * initialiser, which mac_pib.c depends on (its macPibAttrT table is a
 * `static const` array of offsetof() values), and it yields the same value as
 * the compiler's __INTADDR__() intrinsic for every member tested, including
 * members of a nested struct and members at offset 0.
 *
 * All alignment in this ABI is 1 (the compiler publishes __CHAR_ALIGN__,
 * __SHORT_ALIGN__, __INT_ALIGN__ and __LONG_ALIGN__ as 1), so there is no
 * padding to compensate for.
 */
#ifndef offsetof
  #define offsetof(type, member)  ((size_t)(&((type *)0)->member))
#endif

/* wchar_t
 *
 * Defined as a macro rather than a typedef so that the `#ifndef wchar_t`
 * guard works: several headers may want to provide it, and a typedef cannot
 * be made idempotent that way. The compiler publishes the underlying type.
 */
#ifndef wchar_t
  #if defined(__WCHAR_T_TYPE__)
    #define wchar_t  __WCHAR_T_TYPE__
  #else
    #define wchar_t  unsigned short
  #endif
#endif

#endif /* _CLIB_STDDEF_H_ */
