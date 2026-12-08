/* string.h -- string handling.
 *
 * Prototypes for the C89 string and memory functions. The memory space of the
 * pointer parameters is the compiler's default one for the data model in
 * effect (with --data_model=large a plain pointer is a 2 byte __xdata
 * pointer), so no explicit memory qualifier is spelled out here; MEMORY_ATTRIBUTE
 * below is the hook for overriding that.
 *
 * Every declaration carries the function_effects set that describes what the
 * routine does, plus __intrinsic. Both are ABI annotations: a real IAR 8051
 * compiler uses them to decide how much state to preserve around a call.
 * The icc8051 in this repository parses both and emits ordinary banked calls
 * regardless (verified), so they are inert here.
 *
 * GenericApp references memset, strlen, strcpy and strcat from this header
 * (all from OSAL.c). The remaining prototypes are declared because a
 * <string.h> that only covered those four would not be a usable standard
 * header; an unused prototype costs no code, and the link reports it if some
 * other configuration ever calls one.
 */

#ifndef _CLIB_STRING_H_
#define _CLIB_STRING_H_

#ifndef _SYSTEM_BUILD
  #pragma system_include
#endif

#include "sysmac.h"

#ifndef NULL
  #define NULL  ((void *)0)
#endif

/* Hook for overriding the memory space of the pointer parameters and of the
 * returned pointer. Empty by default. Define it before including this header
 * to place the routines' arguments in a specific memory space. */
#ifndef MEMORY_ATTRIBUTE
  #define MEMORY_ATTRIBUTE
#endif

/* ---- Copying ------------------------------------------------------------- */

__FX_COPY_RET1 __INTRINSIC MEMORY_ATTRIBUTE
void *memcpy(void *, const void *, size_t);

__FX_COPY_RET1 __INTRINSIC MEMORY_ATTRIBUTE
void *memmove(void *, const void *, size_t);

__FX_COPY_RET1 __INTRINSIC MEMORY_ATTRIBUTE
char *strcpy(char *, const char *);

__FX_COPY_RET1 __INTRINSIC MEMORY_ATTRIBUTE
char *strncpy(char *, const char *, size_t);

/* ---- Concatenation ------------------------------------------------------- */

__FX_APPEND_RET1 __INTRINSIC MEMORY_ATTRIBUTE
char *strcat(char *, const char *);

__FX_APPEND_RET1 __INTRINSIC MEMORY_ATTRIBUTE
char *strncat(char *, const char *, size_t);

/* ---- Comparison ---------------------------------------------------------- */

__FX_READ12 __INTRINSIC MEMORY_ATTRIBUTE
int memcmp(const void *, const void *, size_t);

__FX_READ12 __INTRINSIC MEMORY_ATTRIBUTE
int strcmp(const char *, const char *);

__FX_READ12 __INTRINSIC MEMORY_ATTRIBUTE
int strncmp(const char *, const char *, size_t);

__FX_READ12 __INTRINSIC MEMORY_ATTRIBUTE
int strcoll(const char *, const char *);

/* ---- Searching ----------------------------------------------------------- */

__FX_READ1 __INTRINSIC MEMORY_ATTRIBUTE
void *memchr(const void *, int, size_t);

__FX_READ1 __INTRINSIC MEMORY_ATTRIBUTE
char *strchr(const char *, int);

__FX_READ1 __INTRINSIC MEMORY_ATTRIBUTE
char *strrchr(const char *, int);

__FX_READ12 __INTRINSIC MEMORY_ATTRIBUTE
char *strstr(const char *, const char *);

__FX_READ12 __INTRINSIC MEMORY_ATTRIBUTE
char *strpbrk(const char *, const char *);

__FX_READ12 __INTRINSIC MEMORY_ATTRIBUTE
size_t strspn(const char *, const char *);

__FX_READ12 __INTRINSIC MEMORY_ATTRIBUTE
size_t strcspn(const char *, const char *);

/* ---- Length -------------------------------------------------------------- */

__FX_READ1 __INTRINSIC MEMORY_ATTRIBUTE
size_t strlen(const char *);

/* ---- Filling ------------------------------------------------------------- */

__FX_FILL1_RET1 __INTRINSIC MEMORY_ATTRIBUTE
void *memset(void *, int, size_t);

/* ---- Stateful routines ---------------------------------------------------
 *
 * strtok keeps its position between calls and strxfrm may consult locale
 * state, so neither can be annotated no_state. strerror returns a pointer to
 * a message that the implementation owns.
 */

__FX_STATE_READ2 __INTRINSIC MEMORY_ATTRIBUTE
char *strtok(char *, const char *);

__FX_STATE_READ2 __INTRINSIC MEMORY_ATTRIBUTE
size_t strxfrm(char *, const char *, size_t);

__INTRINSIC MEMORY_ATTRIBUTE
char *strerror(int);

#endif /* _CLIB_STRING_H_ */
