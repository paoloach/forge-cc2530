/* ach_cfi.h -- call frame information for the assembler modules of the
 * runtime.
 *
 * The assembler modules describe how a call changes the machine state with
 * `cfi` directives; a8051 turns them into the call_frame_info records of the
 * object.  Two declarations are needed before any module can open a block:
 *
 *   cfi_names    the register and stack resources a block may talk about;
 *   cfi_common   the state every block starts from.
 *
 * Both are declared below, at file scope, so that a module that opens a block
 * finds them.  They only reach the object if a module actually opens a block.
 *
 * The description covers the configuration GenericApp is built with: one data
 * pointer, a two byte return address, an IDATA machine stack and 16 bit PDATA
 * and XDATA stack pointers.  ach_check_symbols.h refuses the option
 * combinations that would need anything else.
 *
 * The modules use two spellings of the machine stack, CFA_MACHINE and
 * MACHINE_SP; they are defined here because the names of the frames and of
 * the resources are part of what ends up in the object.
 */

#ifndef ACH_CFI_H
#define ACH_CFI_H

#define CFA_MACHINE  CFA_SP
#define MACHINE_SP   SP

/* A rule per register; the four parameter form keeps the list short. */
ACH_CFI_SAME MACRO r1, r2, r3, r4
        cfi \1 SameValue
        cfi \2 SameValue
        cfi \3 SameValue
        cfi \4 SameValue
        ENDM

;--------------------------------------------------------------------------;
; Resources: the order fixes the numbering used by the object records.
;--------------------------------------------------------------------------;

        cfi NAMES cfi_names

        cfi Resource A:8, B:8, PSW:8
        cfi Resource DPTR0:16
        cfi Resource DPL0:8
        cfi Resource DPH0:8
        cfi Resource R0:8, R1:8, R2:8, R3:8, R4:8, R5:8, R6:8, R7:8
        cfi Resource VB:8
        cfi Resource V0:8,  V1:8,  V2:8,  V3:8,  V4:8,  V5:8,  V6:8,  V7:8
        cfi Resource V8:8,  V9:8,  V10:8, V11:8, V12:8, V13:8, V14:8, V15:8
        cfi Resource V16:8, V17:8, V18:8, V19:8, V20:8, V21:8, V22:8, V23:8
        cfi Resource V24:8, V25:8, V26:8, V27:8, V28:8, V29:8, V30:8, V31:8

        cfi Resource PSP16:16, PSPH:8, PSPL:8
        cfi Resource XSP16:16, XSPH:8, XSPL:8
        cfi Resource SP:8

        cfi VirtualResource ?RET:16, ?RET_LOW:8, ?RET_HIGH:8

;--------------------------------------------------------------------------;
; Frames: the machine stack first, it is the one the modules address.
;--------------------------------------------------------------------------;

        cfi StackFrame CFA_SP SP IDATA
        cfi StackFrame CFA_PSP16 PSP16 XDATA
        cfi StackFrame CFA_XSP16 XSP16 XDATA

;--------------------------------------------------------------------------;
; How the wide resources are built out of the byte ones.
;--------------------------------------------------------------------------;

        cfi ResourceParts PSP16 PSPH, PSPL
        cfi ResourceParts XSP16 XSPH, XSPL
        cfi ResourceParts ?RET ?RET_HIGH, ?RET_LOW

        cfi ENDNAMES cfi_names

;--------------------------------------------------------------------------;
; The state a block starts from.
;--------------------------------------------------------------------------;

        cfi COMMON cfi_common USING cfi_names

        cfi CODEALIGN 1
        cfi DATAALIGN -1

        cfi CFA_PSP16 PSP16
        cfi CFA_XSP16 XSP16
        cfi PSPH Undefined
        cfi PSPL Undefined
        cfi XSPH Undefined
        cfi XSPL Undefined

        cfi ?RET CONCAT
        cfi ?RET_LOW  Frame(CFA_SP, 1)
        cfi ?RET_HIGH Frame(CFA_SP, 2)
        cfi CFA_SP SP - 2
        cfi RETURNADDRESS ?RET CODE

        cfi A undefined
        ACH_CFI_SAME B, PSW, DPTR0, DPL0
        ACH_CFI_SAME DPH0, R0, R1, R2
        ACH_CFI_SAME R3, R4, R5, R6
        ACH_CFI_SAME R7, VB, V0, V1
        ACH_CFI_SAME V2, V3, V4, V5
        ACH_CFI_SAME V6, V7, V8, V9
        ACH_CFI_SAME V10, V11, V12, V13
        ACH_CFI_SAME V14, V15, V16, V17
        ACH_CFI_SAME V18, V19, V20, V21
        ACH_CFI_SAME V22, V23, V24, V25
        ACH_CFI_SAME V26, V27, V28, V29
        cfi V30 SameValue
        cfi V31 SameValue

        cfi ENDCOMMON cfi_common

#endif /* ACH_CFI_H */
