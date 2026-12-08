/* iar_common.h -- entry point of the assembler side of the runtime headers.
 *
 * The assembler modules of the runtime (and the Z-Stack startup module
 * chipcon_cstartup.s51) include this file by name; it pulls in the two
 * headers that make up the assembler interface:
 *
 *   ach_check_symbols.h   the build options and the numbers the modules
 *                         compare them with;
 *   ach_cfi.h             the call frame information resources and the
 *                         state a block starts from.
 *
 * The name of this file is the one the assembler sources ask for; everything
 * it needs lives in the ach_* files.
 */

#ifndef ACH_IAR_COMMON_H
#define ACH_IAR_COMMON_H

#include "ach_check_symbols.h"
#include "ach_cfi.h"

/* EXTERNS_FOR_ALL_DPTR_SYMBOLS names the data pointer registers a module has
 * to see when the target has more than one of them.  With a single data
 * pointer there is nothing to name and the macro expands to nothing, which is
 * what the modules of the GenericApp build get. */
EXTERNS_FOR_ALL_DPTR_SYMBOLS MACRO
        ENDM

#endif /* ACH_IAR_COMMON_H */
