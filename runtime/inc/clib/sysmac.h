/* sysmac.h -- compiler-facing definitions shared by the free CC8051 runtime
 * headers.
 *
 * This file exists so that <stddef.h>, <limits.h>, <string.h>, <stdlib.h> and
 * <math.h> agree with each other and with the compiler's own type model,
 * whatever --data_model / --code_model are in effect.
 *
 * Only the pieces that the other headers in this directory actually consume
 * are defined here. Nothing outside runtime/inc/clib references any macro of
 * this file: the Z-Stack 3.0.2 sources that GenericApp compiles were checked
 * and use none of them.
 *
 * Written from the C standard and from measurements taken with icc8051
 * (V10.20.1.5333 for 8051). See runtime/tests/clib for the probes.
 */

#ifndef _CLIB_SYSMAC_H_
#define _CLIB_SYSMAC_H_

#ifndef _SYSTEM_BUILD
  /* Ask the compiler to treat everything reached from here as a system
   * header, so that diagnostics inside the runtime headers stay quiet. */
  #pragma system_include
#endif

/* These headers are tied to the IAR 8051 ABI (memory-space keywords,
 * __intrinsic, function_effects). Compiling them with anything else would
 * silently produce a different object, so say so instead of failing later in
 * a confusing way. */
#ifndef __IAR_SYSTEMS_ICC__
  #error "The CC8051 runtime headers require an IAR-compatible 8051 compiler (icc8051)."
#endif

/* ---- Fundamental typedefs ------------------------------------------------
 *
 * The compiler publishes the underlying types as predefined macros, so take
 * size_t / ptrdiff_t from there rather than hard-coding them. That keeps the
 * headers correct for every data model: with --data_model=large the
 * predefined values are `unsigned int` and `signed int` (both 16 bit, 2 byte
 * pointers).
 *
 * They live here, and not in <stddef.h>, because IAR's own clib exposes them
 * through this file as well. Code in the wild (Z-Stack included) relies on
 * size_t being reachable from <limits.h> and <string.h>, not only from
 * <stddef.h>. Keeping them here reproduces that transitive availability.
 */
#ifndef __SIZE_T_TYPE__
  #error "The compiler does not publish __SIZE_T_TYPE__; cannot define size_t."
#endif
#ifndef __PTRDIFF_T_TYPE__
  #error "The compiler does not publish __PTRDIFF_T_TYPE__; cannot define ptrdiff_t."
#endif

typedef __SIZE_T_TYPE__    size_t;
typedef __PTRDIFF_T_TYPE__ ptrdiff_t;

/* ---- Declaration qualifiers ---------------------------------------------
 *
 * Spelled once here so the other headers read as plain C.
 */
#define __INTRINSIC  __intrinsic
#define __NORETURN   __noreturn

/* ---- function_effects annotations ----------------------------------------
 *
 * A real IAR 8051 compiler uses these to decide how much state it must
 * preserve around a call. Omitting them would change the generated code even
 * though the prototypes are otherwise identical, so every declaration in
 * <string.h>, <stdlib.h> and <math.h> carries the effect set that describes
 * what the routine actually does.
 *
 * Parameter indices are 1-based and refer to the prototype's parameters.
 *
 *   no_state      touches no internal or external state
 *   write_errno   no state except possibly errno
 *   no_read(n)    never reads through pointer parameter n
 *   no_write(n)   never writes through pointer parameter n
 *   returns n     the result is pointer parameter n
 *   always_returns
 *
 * The icc8051 in this repository parses and ignores `function_effects`
 * (verified: an unknown pragma produces no diagnostic at all), so these
 * annotations cost nothing here while keeping the headers usable with a
 * genuine IAR toolchain.
 */

/* Reads nothing but its arguments and writes nothing but its result. */
#define __FX_NO_STATE \
  _Pragma("function_effects = no_state, always_returns")

/* As above, but may also set errno. */
#define __FX_NO_STATE_ERRNO \
  _Pragma("function_effects = no_state, write_errno, always_returns")

/* Reads parameter 1, never writes through it. May set errno. */
#define __FX_READ1 \
  _Pragma("function_effects = no_write(1), always_returns")

/* Reads parameters 1 and 2, never writes through either. May set errno. */
#define __FX_READ12 \
  _Pragma("function_effects = no_write(1,2), always_returns")

/* Reads parameters 1 and 2; never writes through parameter 2. May set errno. */
#define __FX_READ12_NOREAD2 \
  _Pragma("function_effects = no_write(1), no_read(2), always_returns")

/* Fills parameter 1 and returns it; never reads through parameter 1. */
#define __FX_FILL1_RET1 \
  _Pragma("function_effects = no_state, no_read(1), returns 1, always_returns")

/* Copies parameter 2 into parameter 1 and returns parameter 1. */
#define __FX_COPY_RET1 \
  _Pragma("function_effects = no_state, no_read(1), no_write(2), returns 1, always_returns")

/* Appends parameter 2 to parameter 1 and returns parameter 1. */
#define __FX_APPEND_RET1 \
  _Pragma("function_effects = no_state, no_write(2), returns 1, always_returns")

/* Reads parameter 1 and writes through parameter 2; never reads parameter 2. */
#define __FX_OUT2 \
  _Pragma("function_effects = no_state, no_read(2), always_returns")

/* Has internal state, but never writes through parameter 2. */
#define __FX_STATE_READ2 \
  _Pragma("function_effects = no_write(2), always_returns")

#endif /* _CLIB_SYSMAC_H_ */
