/* selftest.c -- compile-time and call-site checks for runtime/inc/clib.
 *
 * Compiled by test_clib_headers.py with the same options GenericApp uses
 * (--code_model banked --data_model large --calling_convention
 * xdata_reentrant --core=plain --dptr=16,1 --place_constants=data_rom
 * --nr_virtual_regs 16 -Ohz --debug -e).
 *
 * Every check is either a compile-time assertion (a negative array size
 * fails to compile) or a call to a declared routine. Nothing here needs to
 * link: the point is that the headers declare the right things with the right
 * types and qualifiers, so that a real translation unit can use them.
 *
 * The assertions encode what was measured with icc8051 V10.20.1.5333 and what
 * the Z-Stack 3.0.2 sources depend on.
 */

#include <limits.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <sysmac.h>

/* ---- Compile-time assertion helper ---------------------------------------
 *
 * A negative array size is a hard error, so a false condition stops the
 * build. The array is never defined, only declared.
 */
#define ASSERT(name, cond)  extern char clib_assert_##name[(cond) ? 1 : -1]

/* ---- Fundamental type model ---------------------------------------------- */

ASSERT(char_is_one_byte,     sizeof(char) == 1);
ASSERT(short_is_two_bytes,   sizeof(short) == 2);
ASSERT(int_is_two_bytes,     sizeof(int) == 2);
ASSERT(long_is_four_bytes,   sizeof(long) == 4);
ASSERT(longlong_is_four,     sizeof(long long) == 4);
ASSERT(double_is_four_bytes, sizeof(double) == 4);

/* Plain char is unsigned in this ABI. Z-Stack's hal_types.h uint8 is
 * `unsigned char` and is unaffected, but code that relies on char being
 * signed would break silently, so pin it down. */
ASSERT(char_is_unsigned,     ((char)-1) > 0);

/* Pointers: 2 bytes in the large data model, 3 for a generic pointer. */
ASSERT(ptr_is_two_bytes,     sizeof(void *) == 2);
ASSERT(xdata_ptr_is_two,     sizeof(void __xdata *) == 2);
ASSERT(code_ptr_is_two,      sizeof(void __code *) == 2);
ASSERT(generic_ptr_is_three, sizeof(void __generic *) == 3);
ASSERT(data_ptr_is_one,      sizeof(void __data *) == 1);
ASSERT(idata_ptr_is_one,     sizeof(void __idata *) == 1);
ASSERT(func_ptr_is_two,      sizeof(void (*)(void)) == 2);

/* ---- size_t / ptrdiff_t / wchar_t ---------------------------------------- */

ASSERT(size_t_is_two_bytes,  sizeof(size_t) == 2);
ASSERT(size_t_is_unsigned,   ((size_t)-1) > 0);
ASSERT(size_t_max_is_ffff,   (size_t)0xffffu == (size_t)-1);
ASSERT(ptrdiff_is_two_bytes, sizeof(ptrdiff_t) == 2);
ASSERT(ptrdiff_is_signed,    ((ptrdiff_t)-1) < 0);
ASSERT(wchar_is_two_bytes,   sizeof(wchar_t) == 2);

/* ---- NULL ---------------------------------------------------------------- */

/* NULL must be a null pointer constant of pointer type, not the integer 0:
 * Z-Stack compares it against __xdata and __generic pointers and uses it to
 * initialise pointer members. */
ASSERT(null_is_pointer_type, sizeof(NULL) == sizeof(void *));
ASSERT(null_is_zero,         ((void *)NULL) == (void *)0);

/* ---- limits.h ------------------------------------------------------------ */

ASSERT(char_bit_is_8,    CHAR_BIT == 8);

ASSERT(schar_min,        SCHAR_MIN == (-128));
ASSERT(schar_max,        SCHAR_MAX == 127);
ASSERT(uchar_max,        UCHAR_MAX == 255);
ASSERT(char_min_is_0,    CHAR_MIN == 0);
ASSERT(char_max_is_255,  CHAR_MAX == 255);
ASSERT(mb_len_max,       MB_LEN_MAX == 1);

ASSERT(shrt_min,         SHRT_MIN == (-32767 - 1));
ASSERT(shrt_max,         SHRT_MAX == 32767);
ASSERT(ushrt_max,        USHRT_MAX == 0xffffu);

/* OSAL.h selects the width of osal_offsetof from this comparison:
 *     #if ( UINT_MAX == 65535 )      -> 16 bit
 * Z-Stack is built for the 16 bit case, so it must hold. */
ASSERT(int_min,          INT_MIN == (-32767 - 1));
ASSERT(int_max,          INT_MAX == 32767);
ASSERT(uint_max_is_65535, UINT_MAX == 65535);

ASSERT(long_min,         LONG_MIN == (-2147483647L - 1));
ASSERT(long_max,         LONG_MAX == 2147483647L);
ASSERT(ulong_max,        ULONG_MAX == 0xffffffffUL);

ASSERT(llong_min,        LLONG_MIN == (-2147483647LL - 1));
ASSERT(llong_max,        LLONG_MAX == 2147483647LL);
ASSERT(ullong_max,       ULLONG_MAX == 0xffffffffULL);

/* ---- stddef.h: offsetof --------------------------------------------------
 *
 * Two things have to hold: offsetof must be usable in a static initialiser
 * (mac_pib.c builds a `static const` table of offsetof values), and it must
 * agree with the compiler's own __INTADDR__() intrinsic.
 *
 * All alignment in this ABI is 1, so a struct laid out char/int/long/array
 * has no padding and the offsets are simply 0, 1, 3, 7.
 */
struct clib_probe_s
{
  char     a;
  int      b;
  long     c;
  char     d[7];
};

struct clib_probe_outer
{
  char               pad;
  struct clib_probe_s inner;
};

static const unsigned int clib_offsetof_table[4] =
{
  offsetof(struct clib_probe_s, a),
  offsetof(struct clib_probe_s, b),
  offsetof(struct clib_probe_s, c),
  offsetof(struct clib_probe_s, d)
};

ASSERT(offsetof_a_is_0, offsetof(struct clib_probe_s, a) == 0);
ASSERT(offsetof_b_is_1, offsetof(struct clib_probe_s, b) == 1);
ASSERT(offsetof_c_is_3, offsetof(struct clib_probe_s, c) == 3);
ASSERT(offsetof_d_is_7, offsetof(struct clib_probe_s, d) == 7);
ASSERT(offsetof_nested,  offsetof(struct clib_probe_outer, inner.c) == 4);

/* Agreement with __INTADDR__(), which is what an IAR clib offsetof uses. */
ASSERT(offsetof_matches_intaddr_a,
       offsetof(struct clib_probe_s, a) == __INTADDR__((&((struct clib_probe_s *)0)->a)));
ASSERT(offsetof_matches_intaddr_b,
       offsetof(struct clib_probe_s, b) == __INTADDR__((&((struct clib_probe_s *)0)->b)));
ASSERT(offsetof_matches_intaddr_c,
       offsetof(struct clib_probe_s, c) == __INTADDR__((&((struct clib_probe_s *)0)->c)));
ASSERT(offsetof_matches_intaddr_d,
       offsetof(struct clib_probe_s, d) == __INTADDR__((&((struct clib_probe_s *)0)->d)));
ASSERT(offsetof_matches_intaddr_nested,
       offsetof(struct clib_probe_outer, inner.c) ==
         __INTADDR__((&((struct clib_probe_outer *)0)->inner.c)));

/* The result must be size_t, not a pointer. */
ASSERT(offsetof_type_is_size_t,
       sizeof(offsetof(struct clib_probe_s, c)) == sizeof(size_t));

/* ---- stdlib.h ------------------------------------------------------------ */

ASSERT(div_t_layout,   sizeof(div_t) == 2 * sizeof(int));
ASSERT(ldiv_t_layout,  sizeof(ldiv_t) == 2 * sizeof(long));
ASSERT(rand_max,       RAND_MAX == 32767);
ASSERT(exit_success,   EXIT_SUCCESS == 0);
ASSERT(exit_failure,   EXIT_FAILURE == 1);
ASSERT(mb_cur_max,     MB_CUR_MAX == 1);

/* ---- math.h -------------------------------------------------------------- */

/* double is 4 bytes here, so HUGE_VAL is the largest float value. Only the
 * type is asserted: this compiler rejects a floating comparison inside an
 * array-size constant expression. */
ASSERT(huge_val_is_double, sizeof(HUGE_VAL) == sizeof(double));

/* ---- Call sites ----------------------------------------------------------
 *
 * Calling every declared routine does three things: it proves the prototypes
 * are complete and usable, it checks that the function_effects and
 * __intrinsic annotations do not prevent a call, and it confirms the argument
 * and result types are what a caller would expect. Nothing needs to link.
 */

static int clib_compare(const void *lhs, const void *rhs)
{
  return (int)((const char *)lhs - (const char *)rhs);
}

/* Declared, not defined: this only has to compile. */
extern void clib_sink(void *, char *, size_t, int, long, double);

void clib_call_everything(void *dst, const void *src, char *text,
                          const char *ctext, size_t n)
{
  void   *vp;
  char   *cp;
  size_t  sz;
  int     i;
  long    l;
  double  d;
  div_t   dv;
  ldiv_t  ldv;

  /* string.h -- copying and concatenation */
  vp = memcpy(dst, src, n);
  vp = memmove(dst, src, n);
  cp = strcpy(text, ctext);
  cp = strncpy(text, ctext, n);
  cp = strcat(text, ctext);
  cp = strncat(text, ctext, n);

  /* string.h -- comparison and searching */
  i  = memcmp(dst, src, n);
  i  = strcmp(text, ctext);
  i  = strncmp(text, ctext, n);
  i  = strcoll(text, ctext);
  vp = memchr(dst, i, n);
  cp = strchr(text, i);
  cp = strrchr(text, i);
  cp = strstr(text, ctext);
  cp = strpbrk(text, ctext);
  sz = strspn(text, ctext);
  sz = strcspn(text, ctext);

  /* string.h -- length, filling, stateful */
  sz = strlen(ctext);
  vp = memset(dst, i, n);
  cp = strtok(text, ctext);
  sz = strxfrm(text, ctext, n);
  cp = strerror(i);

  /* stdlib.h -- allocation */
  vp = malloc(n);
  vp = calloc(n, n);
  vp = realloc(vp, n);
  free(vp);

  /* stdlib.h -- conversion */
  i = atoi(ctext);
  l = atol(ctext);
  d = atof(ctext);
  d = strtod(ctext, &cp);
  l = strtol(ctext, &cp, 10);
  l = (long)strtoul(ctext, &cp, 10);

  /* stdlib.h -- random and integer arithmetic */
  i   = rand();
  srand((unsigned int)n);
  i   = abs(i);
  l   = labs(l);

  /* div() and ldiv() are declared by <stdlib.h> but deliberately not called
   * here: this compiler rejects returning a struct in general
   * (Error[Ns001] "returning a struct is not supported by this compiler"),
   * so no caller can use them whatever the header says. The typedefs are
   * still exercised by filling the objects in. */
  dv.quot  = i;
  dv.rem   = 3;
  ldv.quot = l;
  ldv.rem  = 3L;
  i       += dv.quot + dv.rem;
  l       += ldv.quot + ldv.rem;

  /* stdlib.h -- searching and sorting */
  vp = bsearch(src, dst, n, n, clib_compare);
  qsort(dst, n, n, clib_compare);

  /* math.h */
  d = acos(d);
  d = asin(d);
  d = atan(d);
  d = atan2(d, d);
  d = cos(d);
  d = sin(d);
  d = tan(d);
  d = cosh(d);
  d = sinh(d);
  d = tanh(d);
  d = exp(d);
  d = frexp(d, &i);
  d = ldexp(d, i);
  d = log(d);
  d = log10(d);
  d = modf(d, &d);
  d = pow(d, d);
  d = sqrt(d);
  d = fmod(d, d);
  d = ceil(d);
  d = fabs(d);
  d = floor(d);

  /* Reference the results so the calls cannot be optimised away as dead. */
  clib_sink(vp, cp, sz, i, l, d);
}

/* exit() and abort() never return, so they are called from a function that
 * the compiler must accept as not falling through. */
void clib_terminate(int code)
{
  if (code < 0)
  {
    abort();
  }
  exit(code);
}

/* Keep the offsetof table referenced. */
unsigned int clib_first_offset(void)
{
  return clib_offsetof_table[0];
}
