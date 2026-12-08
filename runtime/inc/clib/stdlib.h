/* stdlib.h -- general utilities.
 *
 * GenericApp includes this header from OSAL_Memory.c, which uses size_t (from
 * <sysmac.h>, pulled in below) but calls none of the functions declared here:
 * OSAL manages its own heap through osal_mem_alloc / osal_mem_free. The
 * prototypes are nevertheless provided, because a <stdlib.h> that declared
 * nothing would not be a usable standard header.
 *
 * ---- Note on the heap entry points ---------------------------------------
 *
 * This header declares malloc / calloc / realloc / free directly, as plain
 * external functions in the data model's default memory space. It does not
 * route them through __xdata_malloc / __xdata_calloc / __xdata_realloc /
 * __xdata_free, and it does not define wrapper functions in the header.
 *
 * That is deliberate. The wrapper arrangement only works when the compiler
 * honours `#pragma inline`; the icc8051 in this repository ignores unknown
 * pragmas, so with wrappers in the header every translation unit that
 * includes <stdlib.h> emits its own public malloc / calloc / realloc / free.
 * Today only OSAL_Memory.c includes it, so the baseline links, but a second
 * including unit would produce duplicate public symbols.
 *
 * The baseline evidence that dropping the wrappers changes nothing that
 * matters: the CoordinatorEB / RouterEB / EndDeviceEB link maps contain no
 * malloc, calloc, realloc, free or __xdata_* symbol at all, and the set of
 * CLib modules the baseline pulls in does not include any heap module. The
 * wrappers were dead code that the linker discarded, so removing them removes
 * dead code and nothing else.
 *
 * The one visible consequence is that OSAL_Memory.r51 no longer carries those
 * four unused public functions. That is the intended difference and is the
 * only place where this header intentionally does not reproduce an artifact
 * of the IAR original.
 */

#ifndef _CLIB_STDLIB_H_
#define _CLIB_STDLIB_H_

#ifndef _SYSTEM_BUILD
  #pragma system_include
#endif

#include "sysmac.h"

#ifndef NULL
  #define NULL  ((void *)0)
#endif

/* Hook for overriding the memory space of the pointer parameters and of the
 * returned pointer. Empty by default. */
#ifndef MEMORY_ATTRIBUTE
  #define MEMORY_ATTRIBUTE
#endif

/* ---- Types --------------------------------------------------------------- */

/* Both members are int / long int, matching the widths this ABI uses. */
typedef struct
{
  int  quot;
  int  rem;
} div_t;

typedef struct
{
  long int  quot;
  long int  rem;
} ldiv_t;

/* ---- Constants ----------------------------------------------------------- */

#define EXIT_SUCCESS  0
#define EXIT_FAILURE  1

/* Largest value rand() returns. */
#define RAND_MAX      32767

/* Maximum length of a multibyte character in the current locale. This runtime
 * has no multibyte support, so the limit is one byte. */
#define MB_CUR_MAX    1

/* ---- Storage allocation --------------------------------------------------
 *
 * The pointers are in the data model's default memory space, which tracks
 * --data_model automatically (__xdata, 2 bytes, with --data_model=large).
 */

void *malloc(size_t);
void *calloc(size_t, size_t);
void *realloc(void *, size_t);
void free(void *);

/* ---- Program termination ------------------------------------------------- */

/* exit() never returns, and in the banked code model it is reached with a
 * plain near call rather than through the banked dispatcher, so it is
 * declared __near_func there. */
#if __CODE_MODEL__ == __CM_BANKED__
  __INTRINSIC __NORETURN __near_func void exit(int);
#else
  __INTRINSIC __NORETURN MEMORY_ATTRIBUTE void exit(int);
#endif

__INTRINSIC __NORETURN MEMORY_ATTRIBUTE void abort(void);

/* ---- Numeric conversion -------------------------------------------------- */

/* All of these may set errno, so they are not annotated no_state. */
__FX_READ1 __INTRINSIC MEMORY_ATTRIBUTE
int atoi(const char *);

__FX_READ1 __INTRINSIC MEMORY_ATTRIBUTE
long int atol(const char *);

__FX_READ1 __INTRINSIC MEMORY_ATTRIBUTE
double atof(const char *);

__FX_READ12_NOREAD2 __INTRINSIC MEMORY_ATTRIBUTE
double strtod(const char *, char **);

__FX_READ12_NOREAD2 __INTRINSIC MEMORY_ATTRIBUTE
long int strtol(const char *, char **, int);

__FX_READ12_NOREAD2 __INTRINSIC MEMORY_ATTRIBUTE
unsigned long int strtoul(const char *, char **, int);

/* ---- Pseudo-random sequence ---------------------------------------------- */

__INTRINSIC MEMORY_ATTRIBUTE int  rand(void);
__INTRINSIC MEMORY_ATTRIBUTE void srand(unsigned int);

/* ---- Integer arithmetic -------------------------------------------------- */

__FX_NO_STATE __INTRINSIC MEMORY_ATTRIBUTE int       abs(int);
__FX_NO_STATE __INTRINSIC MEMORY_ATTRIBUTE long int  labs(long int);
__FX_NO_STATE __INTRINSIC MEMORY_ATTRIBUTE div_t     div(int, int);
__FX_NO_STATE __INTRINSIC MEMORY_ATTRIBUTE ldiv_t    ldiv(long int, long int);

/* ---- Searching and sorting ----------------------------------------------- */

__FX_READ12 __INTRINSIC MEMORY_ATTRIBUTE
void *bsearch(const void *, const void *, size_t, size_t,
              int (*)(const void *, const void *));

__INTRINSIC MEMORY_ATTRIBUTE
void qsort(void *, size_t, size_t,
           int (*)(const void *, const void *));

#endif /* _CLIB_STDLIB_H_ */
