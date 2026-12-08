/* math.h -- mathematics.
 *
 * GenericApp includes this header from hal_adc.c (CC2530EB target), which
 * uses nothing from it: the ADC code works in fixed point. The prototypes are
 * nevertheless provided, because a <math.h> that declared nothing would not
 * be a usable standard header, and because the float routines may be wanted
 * by other configurations.
 *
 * Note on types: this ABI has __FLOAT_SIZE__ == __DOUBLE_SIZE__ == 4, so
 * double is a 4 byte type and is not wider than float. HUGE_VAL below is
 * chosen accordingly.
 */

#ifndef _CLIB_MATH_H_
#define _CLIB_MATH_H_

#ifndef _SYSTEM_BUILD
  #pragma system_include
#endif

#include "sysmac.h"

/* Hook for overriding the memory space of the pointer parameters. Empty by
 * default. */
#ifndef MEMORY_ATTRIBUTE
  #define MEMORY_ATTRIBUTE
#endif

/* ---- Constants ----------------------------------------------------------- */

/* Positive infinity for double. When double and float have the same width the
 * largest finite value is the largest float; otherwise it is the largest
 * double. */
#ifndef HUGE_VAL
  #if __FLOAT_SIZE__ == __DOUBLE_SIZE__
    #define HUGE_VAL  3.402823466e+38
  #else
    #define HUGE_VAL  1.7976931348623158e+308
  #endif
#endif

/* ---- Functions -----------------------------------------------------------
 *
 * The routines that can set errno on a domain or range error are annotated
 * with write_errno; the ones that cannot (fabs, floor, ceil) are plain
 * no_state. modf and frexp report through a pointer parameter, which they
 * write and never read.
 */

/* Trigonometric */
__FX_NO_STATE_ERRNO __INTRINSIC MEMORY_ATTRIBUTE double acos(double);
__FX_NO_STATE_ERRNO __INTRINSIC MEMORY_ATTRIBUTE double asin(double);
__FX_NO_STATE_ERRNO __INTRINSIC MEMORY_ATTRIBUTE double atan(double);
__FX_NO_STATE_ERRNO __INTRINSIC MEMORY_ATTRIBUTE double atan2(double, double);
__FX_NO_STATE_ERRNO __INTRINSIC MEMORY_ATTRIBUTE double cos(double);
__FX_NO_STATE_ERRNO __INTRINSIC MEMORY_ATTRIBUTE double sin(double);
__FX_NO_STATE_ERRNO __INTRINSIC MEMORY_ATTRIBUTE double tan(double);

/* Hyperbolic */
__FX_NO_STATE_ERRNO __INTRINSIC MEMORY_ATTRIBUTE double cosh(double);
__FX_NO_STATE_ERRNO __INTRINSIC MEMORY_ATTRIBUTE double sinh(double);
__FX_NO_STATE_ERRNO __INTRINSIC MEMORY_ATTRIBUTE double tanh(double);

/* Exponential and logarithmic */
__FX_NO_STATE_ERRNO __INTRINSIC MEMORY_ATTRIBUTE double exp(double);
__FX_OUT2 __INTRINSIC MEMORY_ATTRIBUTE double frexp(double, int *);
__FX_NO_STATE_ERRNO __INTRINSIC MEMORY_ATTRIBUTE double ldexp(double, int);
__FX_NO_STATE_ERRNO __INTRINSIC MEMORY_ATTRIBUTE double log(double);
__FX_NO_STATE_ERRNO __INTRINSIC MEMORY_ATTRIBUTE double log10(double);
__FX_OUT2 __INTRINSIC MEMORY_ATTRIBUTE double modf(double, double *);

/* Power and remainder */
__FX_NO_STATE_ERRNO __INTRINSIC MEMORY_ATTRIBUTE double pow(double, double);
__FX_NO_STATE_ERRNO __INTRINSIC MEMORY_ATTRIBUTE double sqrt(double);
__FX_NO_STATE_ERRNO __INTRINSIC MEMORY_ATTRIBUTE double fmod(double, double);

/* Nearest integer, absolute value, rounding */
__FX_NO_STATE __INTRINSIC MEMORY_ATTRIBUTE double ceil(double);
__FX_NO_STATE __INTRINSIC MEMORY_ATTRIBUTE double fabs(double);
__FX_NO_STATE __INTRINSIC MEMORY_ATTRIBUTE double floor(double);

#endif /* _CLIB_MATH_H_ */
