/* ach_check_symbols.h -- the build options the assembler modules of the
 * runtime are assembled with, and the numbers those modules compare them
 * against.
 *
 * a8051 receives five options on its command line (see the ASM_SOURCES rules
 * of genericapp-cmake/CMakeLists.txt):
 *
 *   __CORE__                1 = plain 8051 core
 *   __CODE_MODEL__          1 = near, 2 = banked
 *   __DATA_MODEL__          2 = large
 *   __CALLING_CONVENTION__  4 = xdata reentrant
 *   __NUMBER_OF_DPTRS__     1 = a single data pointer
 *
 * This file produces no code at all.  It does two things:
 *
 *   1. it stops the assembly when one of the five options is missing, so a
 *      module cannot silently be built for the wrong model;
 *   2. it gives the numeric aliases that the assembler sources name in their
 *      #if lines.
 *
 * Only the aliases that the assembler modules of the GenericApp build really
 * name are defined here: __CORE_EXTENDED1__ and __CORE_EXTENDED2__ (the
 * extended cores, named by chipcon_cstartup.s51), __CM_NEAR__ and
 * __CM_BANKED__ (named by chipcon_cstartup.s51 and by the banked call
 * support).  The data model and calling convention aliases are not defined:
 * no assembler module of the build mentions them.
 *
 * The checks at the end of the file describe a single configuration, the one
 * GenericApp is built with.  A module that asks for anything else is rejected
 * instead of being assembled against a description that does not fit it.
 */

#ifndef ACH_CHECK_SYMBOLS_H
#define ACH_CHECK_SYMBOLS_H

#ifndef __CORE__
#error "ach_check_symbols.h: __CORE__ is not defined (pass -D__CORE__=1 for the plain 8051 core)"
#endif

#ifndef __CODE_MODEL__
#error "ach_check_symbols.h: __CODE_MODEL__ is not defined (pass -D__CODE_MODEL__=2 for the banked code model)"
#endif

#ifndef __DATA_MODEL__
#error "ach_check_symbols.h: __DATA_MODEL__ is not defined (pass -D__DATA_MODEL__=2 for the large data model)"
#endif

#ifndef __CALLING_CONVENTION__
#error "ach_check_symbols.h: __CALLING_CONVENTION__ is not defined (pass -D__CALLING_CONVENTION__=4 for xdata reentrant)"
#endif

#ifndef __NUMBER_OF_DPTRS__
#error "ach_check_symbols.h: __NUMBER_OF_DPTRS__ is not defined (pass -D__NUMBER_OF_DPTRS__=1 for one data pointer)"
#endif

/* Core identifiers. */
#define __CORE_EXTENDED1__ 2
#define __CORE_EXTENDED2__ 3

/* Code model identifiers. */
#define __CM_NEAR__   1
#define __CM_BANKED__ 2

/* What the rest of runtime/inc is able to describe.  Anything outside is
 * refused here rather than assembled with a wrong description. */
#if (__CORE__ != 1)
#error "ach_check_symbols.h: only the plain 8051 core (__CORE__=1) is described"
#endif

#if (__NUMBER_OF_DPTRS__ != 1)
#error "ach_check_symbols.h: only one data pointer (__NUMBER_OF_DPTRS__=1) is described; the DPTR select and visibility options are not provided"
#endif

#if defined(__EXTENDED_DPTR__)
#error "ach_check_symbols.h: __EXTENDED_DPTR__ is not described"
#endif

#if defined(__EXTENDED_STACK__)
#error "ach_check_symbols.h: __EXTENDED_STACK__ is not described"
#endif

#if (__CODE_MODEL__ > __CM_BANKED__)
#error "ach_check_symbols.h: code models above the banked one need a three byte return address, which is not described"
#endif

#endif /* ACH_CHECK_SYMBOLS_H */
