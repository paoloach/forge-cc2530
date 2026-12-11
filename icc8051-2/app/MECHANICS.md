# icc8051 (Rust) — how the original behaves and what this rebuild does

Original: IAR C/C++ Compiler V10.20.1.5333 for 8051 (`icc8051_.exe`, 17 MB, EDG front end).
Evidence: two runs of the original on the test command file (`ref/run1`, `ref/run2`, made with
`--IDE2 -f run1.tmp/run2.tmp`, identical to `EW957A.tmp` except the output folders), the
original's runtime-library sources (`8051/src/lib/*.s51`) and Ghidra pseudo-code where an
address is given.

## What changes between two runs of the original (ref/run1 vs ref/run2)
- Console (`--IDE2`): only the paths of the command file and of the output files.
- `.s51` / `.lst`: only the date/time in the header and the paths in "Command line",
  "List file", "Object file". Generated code is byte-identical.
- `.r51`: identical on the same day; across days byte 5 (day of month, `t_beg_pgm` date) and
  the 2-byte checksum at the end change.

## Command line and option files (observed)
- `-f file`: split like a shell line; quotes are removed and text glued to a closing quote is
  part of the argument (`"C:\dir"\` → `C:\dir\`); `//` and `/* */` comments are skipped
  (`f8wCoord.cfg`).
- Header "Command line": every argument as given, quoted only when it contains a space;
  each option file as `-f <path> (<its arguments>)`, no parentheses when it is empty
  (`f8wZCL.cfg`); `--IDE2/--IDE3` are not shown. Word-wrapped at 79 columns with an 8-space
  indent after the comment prefix (`//` in .s51, `#` in .lst).
- Header date: `28/Nov/2026  06:40:39`, right-aligned to column 79.
- `Dptr setup = 1,16` from `--dptr=16,1` (count, size swapped).
- `Calling convention = xdata reentrant` (underscore → space).

## IDE protocol `--IDE2` (observed, ref/run1.stdout; CRLF line ends, last line without newline)
Each record: `$$TOOL_BEGIN $$VERSION "2" <body> $$TOOL_END ` + CRLF, finally ` $$TOOL_EXIT`.
Order: `$$DEP_BEGIN $$FILEPATH` for each option file (top one first), the banner as four
`$$MSG_BEGIN $$MSG_POS "0" "0" "0" "0" $$TYPE "2" $$TXT_BEGIN "…\n"` records (empty line,
product, copyright, licence), one DEP per file opened by the preprocessor in first-open order
(normalised path), `$$OUT_BEGIN` for .s51, .lst, .r51, then `" \n"`, the memory lines, `"\n"`,
`Errors: none`, `Warnings: none`. Backslash, quote and newline are escaped. `--IDE3` uses
version "3" (and adds `$$INC_BEGIN` records in the original).
Diagnostics: `$$MSG_POS "line" "col" "line" "col" $$TYPE "11" $$TAG "Pe020" $$FILEPATH …`
(10 warning, 11 error, 12 fatal). Failure to write: tag `Ms003`
"could not open file "…" for writing" (observed in a failed run).

## Memory and segment summaries (observed)
`" 3 179 bytes of HUGECODE memory"`: thousands grouped with a space, numbers right-aligned to
the widest, memory names padded to the longest, sorted by name; "byte " (padded) for 1 when
others are plural. Segment list in the .lst/.s51 end: `bytes in segment NAME`, sorted (ASCII).
Memory of a segment: BANKED_CODE → HUGECODE, BANK_RELAYS/XDATA_ID → CODE, XDATA_* → XDATA.
The list-file segment header text comes from function 0x873330
("In  segment X, align N, keep-with-next" / ", root").

## Predefined macros
`src/predef.txt` is the original's `--predef_macros` output for the Z-Stack model
(captured in the earlier project); `__DATA_MODEL__`, `__CODE_MODEL__`,
`__CALLING_CONVENTION__`, `__CONSTANT_LOCATION__` are set from the options
(tiny 0, small 1, large 2…; near 1, banked 2, far 3; … xdata_reentrant 4; data 0, data_rom 1,
code 2). Plain `char` is unsigned. System headers: `<8051>\inc\clib\` then `<8051>\inc\`
(found relative to the program, `--system_include_dir`, `ICC8051_INC`, or the standard
IAR folder). `#include "…"` searches the including file's folder first, then `-I` folders.

## Types (IAR 8051)
char 1, short/int 2, long/long long 4, all alignment 1, little-endian data.
Enums use the smallest type that holds all values, preferring signed (observed: an enum
member is written with one MOVX in afRegisterExtended). Pointers: `__xdata`/`__code` 2 bytes,
`__idata`/`__pdata`/`__data` 1 byte, `__generic` 3 bytes (low, high, memory tag:
0x00 xdata, 0x01 idata, 0x80 code — `iar_generic_ptr.s51`). Default pointer memory in the
large model: `__xdata` (`__DEF_PTR_MEM__`). Function pointers 2 bytes; for banked functions
they hold the address of the relay `??f::?relay`.

## Calling convention: banked code, xdata reentrant (observed in ref/run1 AF.s51)
- Parameters, in order, take the first free registers: 1 byte R1..R5; 2 bytes R3:R2 then
  R5:R4; 3 bytes (generic pointer) R3:R2:R1; 4 bytes R5:R4:R3:R2. The rest go on the xdata
  stack, pushed last-first so the first stack parameter is at the lowest address; the caller
  removes them with `?DEALLOC_XSTACK8` (afIncomingData → afBuildMSGIncoming: 12 bytes;
  osal_memcpy: generic `src` pushed as 3 bytes).
- Return: 1 byte R1, 2 bytes R3:R2, 3 bytes R3:R2:R1, 4 bytes R5:R4:R3:R2.
- Callee saves R6, R7, VB, the virtual registers it uses, and DPTR:
  `MOV A,#-(n+8)` / `LCALL ?BANKED_ENTER_XDATA` … `MOV R7,#n` / `LJMP ?BANKED_LEAVE_XDATA`
  (`iar_stack_enter_leave.s51`: A = −(registers + 8) for banked, +7 for `__near_func`).
- Calls to banked functions: `LCALL ??f::?relay`; each defined banked function gets a relay
  in BANK_RELAYS: `LCALL ?BDISPATCH` + `DC24 f`. `__near_func` (Z-Stack `ROOT`) functions
  are called directly and use `?FUNC_ENTER_XDATA`/`?FUNC_LEAVE_XDATA`.
- Locals: `?ALLOC_XSTACK8` (A = −size), addressed with `?XSTACK_DISP0_8` (DPTR = XSP + A),
  freed with `?DEALLOC_XSTACK8` (`iar_stack.s51`). Indirect calls: DPTR = pointer,
  `LCALL ?CALL_IND`.
- Arithmetic helpers: `?US_DIV_MOD`/`?S_DIV_MOD` (R1:R0 / R3:R2), `?UL_DIV_MOD`,
  `?L_DIV_MOD`, `?L_MUL` (R0/R1 point to IDATA operands), generic access
  `?C_GPTR_LOAD`/`?C_GPTR_STORE` (R3:R2:R1).

## Data placement (observed)
Zero-initialised xdata: `XDATA_Z` + `REQUIRE __INIT_XDATA_Z`; initialised: `XDATA_I` (DS) +
`XDATA_ID` initializer `?<Initializer for x>` (emitted after the code) +
`REQUIRE __INIT_XDATA_I`; code in `BANKED_CODE:HUGECODE`, relays in
`BANK_RELAYS:CODE:REORDER`. String literals: `XDATA_ROM_C` (estimated name for
`--place_constants=data_rom`; not present in AF.c).

## What this rebuild does differently
The goal is code at least as small as IAR's, not IAR's exact code: IAR's listings are the
reference for finding where we lag behind, and a form shorter than IAR's is welcome even when IAR
never uses it (for example `CJNE A,#k` for byte comparisons), provided it wins after the outliner
and at the link and passes the tests and the differential fuzz.

- **Generated code is optimised, but not with IAR's exact choices.** Like the original, scalar
  locals and parameters whose address is never taken live in the virtual registers ?V0..
  (the most used first, up to nr_virtual_regs − 4 bytes; in functions with a 32-bit multiply,
  divide or remainder that needs two IDATA areas the locals live at such an operation get at most
  nr_virtual_regs − 8, see "32-bit areas placed by lifetime" below); char arithmetic and comparisons are
  done at 8 bits when C allows it; `x op= c` works at the width of x; constants and register
  variables are loaded straight into argument registers; pointers held in registers load DPTR
  directly; a peephole pass removes back-and-forth moves and jumps over jumps. IAR's
  cross-call subroutines (?SubroutineN), inlining and its exact register allocation are not
  reproduced, so code stays larger (AF.c 5 650 vs 3 179 bytes of HUGECODE, zcl_genericapp.c
  1 528 vs 698, hal_key.c 772 vs 397) and the size lines of the summary differ.
- Values are computed in R2..R5; temporaries use the remaining virtual registers, then the
  xdata frame.
- **Tree rewrites before code generation (`src/merge.rs`, at -Oh; `ICC_NOMERGE` turns them
  off)**, matching what the original's listings show:
  - a constant stored into a bit-field touches only the bytes the field covers, one read,
    `ANL`/`ORL` with folded constants and one write (`MOV A,#c` when it fills the byte);
  - a scalar local initialised with a constant (number, or address of a static object) and
    never changed, address-taken or volatile is replaced by the constant
    (`halDMADesc_t *ch = &dmaCh0;` → `MOV DPTR,#dmaCh0 + 6`);
  - `*(&x + k)` (constant index, constant pointer arithmetic) becomes the member `x + k`:
    a constant place instead of an address computed at run time. Pointer casts are not
    looked through (a cast may add a `volatile` the types do not record);
  - consecutive statements that only store into bytes of non-volatile static objects
    (`x = c`, `x &= c`, `x |= c`, `x = e`/`x |= e` with `e` reading no memory, constants into
    bit-fields; ints split per byte) are combined into one statement per byte, placed at the
    last one: `x = (x & A) | O`, or `x = O` when every bit is known (Z-Stack `HAL_DMA_SET_*`,
    `ZDConfig_UpdateNodeDescriptor`). `do { } while (0)` macro bodies and the live branch of
    `if (constant)` are opened first (a dead branch with a label is kept). Any other
    statement (call, read, label...) ends the run.
  - `volatile` is now recorded for globals, locals, struct members (`has_volatile`) and
    typedefs; objects that are volatile, `__no_init`, absolute (`@`) or SFRs are never merged.
- **Selective inlining** (`inline::candidates`): single-use static functions are inlined only when
  their source-level cost is at most 96, their own locals take at most 24 bytes and the body has no
  loops or switch. The cost is a deliberately simple weighted AST walk, not a prediction of the
  generated instructions; the existing combined-locals limit remains 96. `ICC_INLINE_MAX` changes
  the cost threshold, `ICC_INLINE_ALL` restores the previous inline-all policy and `ICC_INLINE_DBG`
  reports accepted/rejected candidates with cost, locals and reason. On GenericApp this reduced the
  module total from 137 637 to 136 775 and the real link from 235 026 to 234 722 bytes of CODE.
- Locals and register parameters that nothing refers to get no frame space.
- **Light frame** (like the original's `PUSH DPL / PUSH DPH` functions): a function that,
  once optimized, uses no virtual register, R6, R7 or VB, has no frame and no stack
  parameters, and calls only C functions (relays or names; runtime routines are not
  trusted) saves just DPTR, and ends with `LJMP ?ICC_POPDPTR_B` (`_F` near): a shared stub
  `POP DPH / POP DPL / LJMP ?BRET` (`RET`). `ICC_NOLIGHT` turns it off.
- **Increments by one** (`opt::inc_dec`, `ICC_NOINCDEC` off): `MOV A,x / ADD A,#1 / MOV x,A`
  → `INC x` (`DEC x` for `ADD A,#0xff` or `CLR C / SUBB A,#1`), plus `MOV A,x` when A is
  read after; x a register, virtual register, B, DPL or DPH, never an SFR (`INC P1` reads
  the latch). The 16-bit branch forms (`INC lo / MOV A,lo / JNZ / INC hi`, and the
  decrement) exist but are opt-in (`ICC_INC16`): on Z-Stack they cost more than the
  cross-called ADD/ADDC sequences they replace, and their label splits the block.
- **Register allocation after generation** (`opt::vregs_to_regs`, `ICC_NOREGALLOC` off):
  after `use_r6_r7`, each remaining virtual register byte whose value never meets a call or
  another live value in one of R0..R5 is moved there (classic interference on the liveness
  of `analyze`: one written while the other is alive, a copy between them excepted, both
  alive after the frame entry); accesses become register forms (`MOV A,Rn`, `INC Rn`...).
  Its webs (reaching definitions joined by uses) are computed and tried through the unused
  `?V31`; webs read by opaque instructions, address-taken registers (`MOV R0,#?Vn`), inline
  assembly, interrupt functions and `DJNZ` loops are left alone. By default the whole
  register moves at once; web by web (`ICC_RAWEBS`) and sharing R6/R7 (`ICC_RA67`) work but
  measured worse on Z-Stack (code less alike for the cross calls).
- `call_info` knows from the runtime sources what `?BANKED_ENTER_XDATA`/`?FUNC_ENTER_XDATA`
  (reads A, keeps R1..R5; changes A, C, R0, R6, DPTR), `?PUSH_XSTACK_I_*`, `?US_DIV_MOD`,
  `?S_DIV_MOD` and `?CALL_IND` read and change, instead of treating them as opaque.
- **R6/R7 across arithmetic runtimes** (`ICC_NOR67RUNTIME` disables this extension only, not the
  existing `use_r6_r7` or its original runtime whitelist): `?US_DIV_MOD`, `?S_DIV_MOD`,
  `?UL_DIV_MOD`, `?L_DIV_MOD` and `?L_MUL` are admitted to `keeps_r67`. The evidence is in the
  runtime sources for the CLib model in use: `iar_short.s51:51-113,156-253` touches only A, B,
  C and R0..R3, including every signed path through the unsigned division; `iar_long.s51:685-821`
  exchanges and pushes R7/R6 on entry and pops/restores both on the single exit;
  `iar_long.s51:895-967` delegates signed long division to that routine and to `?L_NEG`/`?L_NEG_R1`
  (`iar_long.s51:1078-1096,1207-1225`), none of which names R6/R7; and the whole multiply body
  (`iar_long.s51:97-271`) preserves them while saving/restoring its R2/R3 temporaries. `?L_MOV_X`
  also preserves them (`iar_long.s51:6634-6649`); it is admitted, with `?L_MUL8`, by the 32-bit
  operations on virtual registers below (`ICC_NOLONGVREG`). Other runtimes remain barriers.
  With the extension enabled, `call_info` describes the three long routines as reading R0/R1 and
  the IDATA operands and changing A, B, C, R0/R1 and those operands. Since a call does not encode
  which virtual registers R0/R1 address, all VREGS are conservatively read and overwritten; R2..R7
  and DPTR stay live. The flag also restores the old opaque descriptions for these three routines,
  making the A/B comparison include both parts of the extension. `r67runtime.c` covers volatile
  signed/unsigned 16/32-bit division, remainder and 32-bit multiplication with pointers live after
  the calls. Its active listing assigns pointers to R6/R7 before the arithmetic calls and reloads
  DPTR from them afterwards; the disabled listing does not. In GenericApp, `osal_ConvertUTCTime`
  likewise keeps `tm` in R6/R7 across `?UL_DIV_MOD`. GenericApp falls from 135,908 to 135,793
  module bytes and from 234,037 to 233,905 linked CODE bytes; MyApp falls from 233,797 to 233,688.
- **More tree rewrites** (`merge.rs`): reads of `const` objects whose initializer is in the
  unit become constants (`ICC_NOCONSTREAD`; only integer reads of objects whose own type is
  not a pointer: `const char *p` is not constant); a pointer cast on the address of a local
  is looked through (`((u8 *)&ticks)[2]` is a constant place); values of integer locals are
  followed through straight code (`ICC_NOCPROP`): reads become constants, `x++`, `x op= c`
  and `f(x++)` store constants, values are forgotten at labels, for what loops and switches
  change, and after `if` unless both branches agree; stores into locals nothing reads any
  more are then dropped.
- `gen_bin`: a commutative operation with the constant on the left is turned around
  (`2 * n` becomes a shift, `ICC_NOSWAP` off).
- **Promoted unsigned-byte arithmetic** (`ICC_NONARROW` disables both forms): when two operands
  widened from `unsigned char` (or one widened operand and a constant representable in that type,
  on either side) are divided or take the remainder, the operation uses the unsigned 8-bit
  `DIV AB` path and the wider result is zero-extended. This is exact because both results fit in
  a byte; signed-char operands are excluded. Multiplication is narrowed only by `narrow()` when
  the expression is explicitly or implicitly truncated to one byte: its low byte is then the same,
  but a full promoted `int` product (for example `u16 = a * 14`) retains the 16-bit path. Unsigned
  remainder by a positive power of two also becomes a mask with the constant minus one; signed
  remainder is never changed into a mask. `arithnarrow.c` checks both full results and truncation,
  zero extension, constants on either side, unsigned masks and negative signed remainders.
- **Switch on a byte** (`ICC_NOSWITCH8` off): a promoted byte is compared as a byte, case
  values it cannot hold are dropped, cases in ascending order with A stepped by `DEC A` /
  `ADD A,#-d` and `JZ`, like the original.
- **Sparse byte switches** (`ICC_NOSWITCHSPARSE` disables them): the case values of a byte
  switch, as unsigned bytes (a signed `-1` is 255), are grouped into ranges of consecutive values
  with the same target and single values. When the chain estimate (2 for the final jump, 2/3/4
  for each `JZ` with no step, `DEC A` or `ADD A,#-d`) is at least the table size plus 8, the
  selector goes in A and `LCALL ?UC_SWITCH_SPARSE` is followed by IAR's inline table
  (`iar_switch.s51`, CLib `cl-pli-blxd-1e16x01`): `DB nranges`, `{DB first, DB last, DW label}`,
  `DB nsingles`, `{DB value, DW label}`, `DW default`, ascending, the layout of the original's
  `zclSerializeData`/`zclAnalogDataType` tables. The routine pops the table address, compares
  unsigned (`first <= x <= last`, `x == value`), keeps x in R4 (saved and restored), and returns
  into the label; A, PSW and DPTR change, R0..R7, B and the virtual registers do not.
  `call_info` describes it that way with `stop`; `obj::switch_sparse_targets` gives its table
  labels to liveness, reaching definitions (`webs`, `webs_of`) and `prune_unreachable`; the
  outliner never moves the call (not `movable`) nor the `DB`/`DW` items, and a label after the
  table is not fallen into. It is admitted to `keeps_r67` and to the light frame (DPTR is
  saved there). Margin 8 (0 gains one byte more on GenericApp, -4 loses 13 on MyApp; the
  chain estimate counts every `JZ` short). `switchsparse.c` and the generated
  `switchsparse2.c` (values computed before the switch and read only behind the table) test it.
  GenericApp: modules 135,798 → 135,637, link 233,910 → 233,749 CODE bytes; MyApp
  233,688 → 233,527. 16-bit switches still use the compare chain.
- **32-bit locals in virtual registers** (`ICC_NOLONGRT` off): `x op= c|g`, `x++`, and
  comparisons with a constant or an xdata object use the runtime routines on the registers
  in place (`MOV DPTR,#__Constant_x / MOV R0,#?Vn / LCALL ?L_ADD_X`, `?UL_GE_X`...), with
  the shared constants in XDATA_ROM_C. On Z-Stack this is about neutral in size (the
  constants live in flash too).
- **32-bit multiply, divide and remainder on virtual registers** (`ICC_NOLONGVREG` disables
  all of it; `gen.rs` `long_area_op`, `long_area_assign`, `long_temp_area`, `long_load_area`).
  The original computes these in IDATA areas of four virtual registers (`osal_ConvertUTCTime`,
  `_ltoa`, `halSleep`): `MOV ?V0,?V4..` or `MOV ?V0,R2..` for the left operand,
  `MOV DPTR,#__Constant_15180 / MOV R0,#?V8 / LCALL ?L_MOV_X` for a constant, then
  `MOV R0,#?V0 / MOV R1,#?V8 / LCALL ?UL_DIV_MOD`, reading back only the bytes it needs. The old
  path here loaded both operands into R2..R5 and a temporary, and unless eight virtual registers
  were free pushed all eight bytes onto the hardware stack, computed R0/R1 from SP, read the
  result through `@R0` and restored SP (about 40 bytes more per operation). Conventions, from
  `iar_long.s51` (CLib `cl-pli-blxd-1e16x01`): `?L_MUL` (R0 → destination LSB, R1 → source LSB)
  leaves the product in the destination, only reads the source and saves/restores R2/R3; A, B,
  C, R0, R1 change. `?L_MUL8` multiplies the long at R0 by the byte in R1: A, B, C and R0
  change, R1..R7 do not. `?UL_DIV_MOD` (R0 → dividend, R1 → divisor) leaves the quotient at
  @R0 and the remainder at @R1, pushes and restores R4..R7, restores R0/R1; `?L_DIV_MOD` adds the
  sign handling with `?L_NEG`/`?L_NEG_R1` on the same areas. `?L_MOV_X` copies four bytes from
  XDATA at DPTR to IDATA at R0: A, R0 and DPTR change, nothing else. The forms:
  - `a op b` as an expression (`gen_bin`, 32-bit integer, not a power of two): one temporary area
    for the left operand and one for the right; a 32-bit local in virtual registers is the
    right area of `?L_MUL` as it is (the product is commutative, so it is swapped there). Each
    operand is evaluated before its area is taken, so nested operations (`(day % 3600) / 60`)
    find room. Constants come from the shared `__Constant_x` through `?L_MOV_X` (like the
    original), static XDATA objects through `?L_MOV_X` from their address, 32-bit locals with
    four `MOV ?Vt,?Vx`, anything else through R2..R5. The result is read into R2..R5.
  - `x = a op b`, `x op= b` and `u32 x = a op b;` with `x` a 32-bit local in virtual registers:
    `x` is the result area (left for `*` and `/`, right for `%`) and is loaded last, after the
    operand in the other area has been read, so `x` may appear on either side.
  - a byte constant 1..255 in a product: `MOV R0,#area / MOV R1,#c / LCALL ?L_MUL8`, one area
    (the original does not use it in GenericApp; it is in the same library).
  - functions with a 32-bit `*` (not by a byte constant), `/` or `%` that needs two areas kept
    eight virtual registers for temporaries instead of four (`ICC_LONGVREG_RESERVE`, default 8);
    in GenericApp this moved 2-4 bytes of locals into the XDATA frame in `_ltoa`,
    `osal_ConvertUTCSecs` and `APSME_TCLinkKeyLoad`. This fixed reserve now applies only with
    `ICC_NOLONGAREA` and in unoptimized functions: the areas are placed by the lifetimes of the
    locals instead (next items). Without room for the areas the old path stays.
  `call_info` describes `?L_MOV_X` and `?L_MUL8` like the other long routines (R0/R1/DPTR read,
  all virtual registers conservatively read and overwritten, R1..R7 kept); both are admitted
  to `keeps_r67`. The post-pass allocator already blocks the four bytes behind `MOV R0/R1,#?Vn`.
  The outliner may now move `LCALL ?L_MUL`, `?L_MUL8`, `?UL_DIV_MOD`, `?L_DIV_MOD` and `?L_MOV_X`
  into shared subroutines (leaf routines that only use R0/R1/DPTR and their own pushes, never
  the return address). Measured on GenericApp (82 modules, `-Ohz`): module total 135,637 →
  135,168 (−469); variants: constants as immediates (`ICC_LONGVREG_IMM`, `CLR A`/`MOV ?V,A` for
  zero bytes) +27 against `?L_MOV_X`, without moving the calls in the outliner
  (`ICC_LONGVREG_NOMOVE`) +59, without `?L_MUL8` (`ICC_LONGVREG_NOMUL8`) +63, reserve 4
  instead of 8 +221, 6 +62, 12 +34. Link: GenericApp 233,749 →
  233,527 CODE bytes (−222), CONST 703 → 715 (+12: three more shared constants); MyApp
  233,527 → 233,471 (−56), CONST 377 → 381; DATA (32) and IDATA (192) unchanged in both maps:
  the areas are virtual registers that exist anyway, and the old path's 8 bytes of hardware
  stack per operation are gone (a few functions save one or two more virtual registers on the
  XDATA stack, others fewer). Per function: `_ltoa` 766 → 582 (original 572),
  `osal_ConvertUTCSecs` 497 → 337 (295), `osal_ConvertUTCTime` 494 → 416 (448), `halSleep`
  495 → 436 (317), `APSME_TCLinkKeyLoad` 541 → 506 (531). The link gains are smaller than the
  module gains because `osal_ConvertUTC*` and `halSleep` are not linked in either project and
  `_ltoa` only in GenericApp. `longvreg.c` tests expressions, all `x = a op b`/`x op= b` shapes
  (x on the left, on the right, on both sides, constant on the left, value used), nested
  operations, values living across calls, crowded functions that fall back to the old path,
  signed division with negative operands and the edge values 0, 1, 2^31, 2^32-1.
- **Instructions that do nothing** (`opt::noops`, inside the `optimize` loop so that `redundant`,
  `dead` and `coalesce` clean up after it; `ICC_NOPEEPNOOP` disables it). Rules:
  - `ORL A,#0`, `XRL A,#0`, `ANL A,#0xFF` (immediate without relocation) are removed: A, C, AC and
    OV are unchanged, and the parity flag P is not a stored flag but the parity of A, recomputed
    by the hardware every cycle, so it cannot change either (and the generated code never reads
    PSW). Origin: `branch` in `gen.rs` (the fallback `_ =>` arm, `gen(e)` then `MOV A,R2 /
    ORL A,R3`) for `if (events & 1)` with a 16-bit `events`: the high byte of the AND is the
    constant 0 in R3, `coalesce` folds `MOV R3,#0 ... ORL A,R3` into `ORL A,#0`, leaving
    `MOV A,R6 / ANL A,#1 / ORL A,#0 / JZ` (44 of the 57 follow an `ANL`). The others come from
    byte-wise operations with an identity byte that went through a register (`XRL` in equality
    tests, `ANL A,#0xFF` in casts/masks such as `& 0x0000FF00`).
  - `ADD A,#0` (16/32-bit additions of a constant whose low byte is 0, `x + 0x8000`, `l + 0x10000`):
    removed when C is dead after it; when C is live and its next reader in the same basic block is
    an `ADDC` (nothing in between clobbering C), the `ADD` goes and that `ADDC` becomes the
    `ADD` with the same source (same result and flags, C being 0), which chains (`ADD #0 / ADDC #0
    / ADDC #1` becomes `ADD #1`); otherwise it becomes `CLR C` (1 byte instead of 2). AC/OV are
    never read by the generated code; functions with inline assembly are skipped for this rule.
  - `PUSH A ... POP A` with nothing in between that changes A, accesses memory (the stack pointer
    is a memory direct, so anything not `pure` stops the scan, except `MOVX @DPTR,A`), calls,
    jumps or is a label: both are removed (the byte left above SP is dead). Origin: the 16-bit
    division/remainder in `bin_tmp_acc` (`gen.rs`, `MOV A,hi / PUSH A / MOV A,lo / MOV R0,A /
    POP A / MOV R1,A / LCALL ?US_DIV_MOD`): with virtual-register operands `coalesce` makes the
    middle `MOV R0,?Vn` and leaves the pair; and the one-byte generic load (`?C_GPTR_LOAD / PUSH
    A / POP A`). When the operands were moved to R6/R7 the middle is `MOV A,R6 / MOV R0,A` and the
    pair stays. Loading R0 then R1 in the generator instead (correct, since the operands are R0/R1
    or virtual registers) was measured: modules +3, GenericApp link +3, MyApp link +2 against the
    peephole alone (cross calls), so the generator is unchanged.
  Items inside `DJNZ` loops are never touched (`outline::in_loops`). Measured on GenericApp
  (82 modules, `-Ohz`): the 57 `ORL A,#0`, 40 `ADD A,#0`, 13 `XRL A,#0`, 20 `ANL A,#0xFF` are gone, and the
  listings' `PUSH A` fall from 146 to 131 (the 9 adjacent `PUSH A / POP A` included); module total 135,168 →
  134,719 (−449). Link: GenericApp 233,527 → 233,154 CODE bytes (−373), MyApp 233,471 → 233,116
  (−355); CONST, DATA and IDATA unchanged; no errors or warnings. Per function: `osal_build_uint32`
  177 → 136, `osal_ConvertUTCSecs` 337 → 327 (original 295), `_ltoa` 582 → 576, `_itoa`
  185 → 180, `osal_ConvertUTCTime` 416 → 419 (outliner noise). With the switch the module total
  and both links are byte-for-byte the previous figures. `peepnoop.c` tests `(x & 3) != 0` and
  single-bit tests on 16-bit values, `x + 0x8000`, `x + 0x100`, `x - 0x200`, `| ^ &` with identity
  bytes, `l + 0x10000`, 16-bit division/remainder and a one-byte generic load.
  What remained in `osal_ConvertUTCSecs` (327 vs 295): the fixed reserve of eight virtual registers
  for long temporaries pushed `seconds` (4 bytes) to the XSTACK frame (`?XSTORE_R2345` /
  `?XLOAD`) and the 32-bit additions were inline `ADD/ADDC` chains where the original calls
  `?L_ADD` on IDATA areas (both addressed by the next item: 327 → 304); still open: argument
  shuffles of the generator (`MOV ?V5,R2 / MOV R2,?V4 /
  MOV R1,?V5` for `monthLength(IsLeapYear(..), month)`: the first argument is computed in R2,
  saved, and moved to R1 after the second), `--year` computed in R2/R3 and copied to `?V0/?V1`,
  and the original keeps `year` in R4/R5 across `?US_DIV_MOD` (which preserves them). Also seen:
  `MOV R2,0x6 / MOV 0x0,R2` (R0 := R6 through R2, 20 in GenericApp): `build_mov` has no
  register-to-register form, though `MOV R0,0x6` (bank 0, as elsewhere) would do it in 2 bytes.
- **32-bit areas placed by lifetime, and `?L_ADD`/`?L_SUB` on areas** (`src/lifetime.rs`; `gen.rs`
  `area_alloc`, `areas_fit`, `long_eval_area`, `long_add_assign`, `long_add_area`). Two switches:
  `ICC_NOLONGAREA` turns off the placement by lifetime (back to the fixed reserve of eight),
  `ICC_NOLONGADD` the additions on areas (with both, the module total and both links are
  byte-for-byte the previous figures). Like the original (`osal_ConvertUTCSecs`, which keeps
  `seconds` in `?V4..?V7` for the whole function and uses `?V0..?V3` first for the constant 60 and
  later for `days`), the temporary areas reuse the virtual registers of locals that are dead where
  the operation runs, so the long locals stay in virtual registers.
  - *Lifetimes* (`lifetime.rs`, optimized functions only, so the unoptimized debug locals keep
    their own registers): every statement of the body gets a position in source order (pre-order);
    a local lives from the first to the last position that mentions it, parameters from 0 (the
    prologue). Without backward jumps control only moves forward through the positions, so outside
    that interval a local is either not yet written or never read again. Loops (`while`, `do`,
    `for`, whose conditions and steps belong to the loop statement's own position) and backward
    `goto`s are the backward jumps: an interval that meets a loop is extended over the whole loop,
    until nothing changes. An inlined body is walked at the position of the statement holding the
    call (everything it mentions is live there); the generator keeps that position inside it (the
    plan bodies are clones, not in the position map). A goto to an unknown label or a label
    defined twice gives no lifetimes (every local live everywhere). `Gen::stmt` sets the current
    position from the map and restores the enclosing one afterwards.
  - *Layout* (`function`): the reserve stays four (`ICC_LONGAREA_RESERVE`); the walker also marks
    the positions of the two-area operations, and the locals live at one of them get at most
    nr_virtual_regs − 8 bytes (`ICC_LONGAREA_NEED`), the others the usual nr_virtual_regs − 4,
    chosen by uses as before. The usual order is kept when, at every marked position, the
    registers not held by live locals still hold two disjoint runs of four; otherwise the locals
    live at the operations come first, so the dead ones and the top make one block
    (`ICC_LONGAREA_OPFIRST` forces this order: +19 bytes on the modules).
  - *Areas* (`area_alloc`): an area may not take the temporaries between the locals and `vtop`,
    the areas held, nor the registers of the locals live at the current statement (all locals
    without lifetimes). First choice the lowest free area at or above `vtop` (which then moves
    above it, as before); then the lowest one in registers of dead locals (held in `area_held`,
    a bit mask); when the areas an operation needs do not fit that way, `areas_fit` retries with
    the highest free area above `vtop` (held only; `tmp_alloc` and `vreg_room` step around held
    areas, so ordinary temporaries never land on them). `areas_fit` simulates the allocations
    and undoes them: the choice depends only on the state, which nested operations restore when
    they end, so the real allocations find the same areas; `long_need` adds what an operand
    computed in its area needs, when that fits. The fixed reserve (`ICC_NOLONGAREA`) is the old
    stack of temporaries. Taking dead locals first (`ICC_LONGAREA_DEADFIRST`) costs +52: the
    borrowed registers are address-taken (`MOV R0,#?Vn`) and the post-pass allocator then leaves
    those locals in `?Vn`.
  - When the other operand does not read it, the destination area is loaded first (the order of
    the plain expression), not last (`ICC_LONGAREA_DESTLAST` keeps the old order: +24).
  - `?L_ADD`/`?L_SUB` (`iar_long.s51` of CLib `cl-pli-blxd-1e16x01`, lines 2315 and 2958):
    R0 → destination LSB, R1 → source LSB; the destination gets the sum (`ADD`/`ADDC`) or the
    difference (`CLR C`, `SUBB`), the source is only read; A (the MSB of the result), C, R0 and
    R1 (both end 3 bytes further) change; R2..R7, B and DPTR do not. `?L_ADD_X`, `?L_SUB_X`,
    `?L_AND_X`, `?L_IOR_X`, `?L_XOR_X` (lines 2418, 3101, 3754, 4611, 5295; `?L_SUB_X` is IDATA −
    XDATA through `XCH`) take the source from XDATA at DPTR: A, C (untouched by the logic ones),
    R0 and DPTR change, R1..R7 and B do not. `call_info` describes all seven like the other long
    routines (R0/R1/DPTR read, all virtual registers conservatively read and overwritten), they
    are admitted to `keeps_r67`, and the outliner may move their calls. The `_X` family was
    opaque before (the `ICC_NOLONGRT` path, `x op= c`); describing it alone is worth 25 bytes on
    the modules (`ICC_LONGADD_NOXINFO` keeps it opaque, in `macBackoffTimerRealign`).
  - With `?L_ADD` on areas: an operation computed into an area (`long_eval_area`) is done there
    directly, and a sum or difference with such an operation on a side (`long_chain`) stays
    there: the chain side first (swapped for `+`), then the other operand through `?L_ADD_X`/
    `?L_SUB_X` (constants and XDATA objects), as the source in place (a 32-bit local in virtual
    registers) or through a temporary area and `?L_ADD`/`?L_SUB`. An unsigned byte or word
    widened to 32 bits is loaded as its bytes then `CLR A` and A into the rest, as the original
    does. Used for `x = e` and `u32 x = e;` (x a 32-bit local in virtual registers, e such a
    sum, x not read by e), for `x += e`/`x -= e` when `e` is such a chain or another 32-bit local
    in virtual registers (`e` evaluated into an area first, then `MOV R0,#x / MOV R1,#area /
    LCALL ?L_ADD`; narrower operands are converted to the type of x, the same modulo 2^32;
    constants and XDATA operands keep `?L_ADD_X`), and for the operands of the area operations.
    Doing it for every `x += e` (`ICC_LONGADD_ALL`) costs +5; in expressions whose value goes to
    R2..R5 the sum stays inline (no gain expected: the result has to be read out anyway).
  Measured on GenericApp (82 modules, `-Ohz`): module total 134,719 → 134,653 (−66); placement by
  lifetime alone 134,694 (−25), additions on areas alone 134,710 (−9). Variants: reserve 6
  +23, reserve 8 +45, the others above. A first version that packed the locals as before (by
  uses, reserve four) lost 153: in `_ltoa` the dead locals left no contiguous room and four
  operations fell back to the hardware-stack path (576 → 751); taking the highest free area
  always lost 24 against the hybrid. Link: GenericApp 233,154 → 233,142 CODE bytes (−12; lifetime
  alone −8, additions alone +12), MyApp 233,116 → 233,114 (−2; +2 and 0); CONST (715, 381), DATA
  (32) and IDATA (192) unchanged; no errors or warnings. The link gains are smaller because
  `osal_ConvertUTC*` and `macBackoffTimerRealign` are not linked (the linked part of `OSAL_Clock`
  grows by 5 through the module's shared subroutines). Per function: `osal_ConvertUTCSecs`
  327 → 304 (original 295; `seconds` now stays in `?V4..?V7`, no XDATA frame, the three
  additions use `?L_ADD`),
  `macBackoffTimerRealign` 321 → 296, `APSME_TCLinkKeySync` 369 → 356, `APSME_TCLinkKeyLoad`
  506 → 497 (531), `_ltoa` 576 and `halSleep` 436 unchanged, `osal_ConvertUTCTime` 419 → 479
  but only by the outliner moving shared code into its own subroutines (`OSAL_Clock` falls from
  1,397 to 1,372). `longarea.c` tests long locals live across the operations while short-lived
  locals die, sums and differences around operations (chain on either side, x read by e,
  constants and XDATA operands, byte constants), `x += e`/`x -= e` with bytes, words, locals,
  x read by e and the value used, signed operands, loops whose locals are read before they are
  written in the next iteration, a backward `goto`, `switch`, an inlined callee with its own
  long locals, values across calls and crowded functions that fall back. The differential fuzzer
  rarely produces these shapes (`?L_ADD`/`?L_SUB` in 5 of 800 programs), so
  `tools/gen_longarea.py <seed>` generates random tests of long locals, area operations and
  `+=`/`-=` chains (125 generated tests pass against the reference, besides the 33 regression
  tests and 1,600 fuzz programs, seeds 60000 and 64000).
- **Return values: exits read only the return registers, values built in place** (`ICC_NOG2`
  disables all of it; `ICC_G2NOGEN` keeps only the exit liveness). The generator tells the
  dataflow pass the return size of each function (`opt::set_ret_size`), so `?BANKED_LEAVE_XDATA`,
  `?FUNC_LEAVE_XDATA`, `?BRET` and `RET` read nothing for void, R1 for a byte, R2/R3 for a word,
  R1..R3 for a generic pointer and R2..R5 for a long, instead of R1..R5 always. Copies into R2
  before an exit and dropped call results then die, and R2..R5 are free for the register
  allocator in void and byte functions. On the generator side (`gen_to`, `byte_join_to`), a
  one-byte value built on several paths (`?:`, comparisons, `&&`/`||`, `!`, conversion to bool)
  is computed straight into its destination register, a 3-byte `?:` arm by arm into R1..R3, and
  a call whose result is already where it is wanted (R1, R1..R3: `return f()`, an R1 argument)
  is not moved through R2 (`gen_call_to`, `inline_call(.., to_acc)`). Net −2,397 bytes on the
  GenericApp modules, −1,705 at its link and −1,659 at the MyApp link; the generator part alone is
  −20 / −16. `narrow()` no longer narrows a conversion to `_Bool` (`(_Bool)(a & 6)` returned the
  byte instead of 0/1; the reference compiler has the same bug, so `tests/exec/retdst.c` avoids
  that form).
- **Register arguments with trailing loads** (`ICC_NOG1` disables G1b). After classifying
  arguments for a non-inlined call, the generator takes the trailing register arguments whose
  address and load use only scratch registers and their own ABI slots. This covers locals
  (including XDATA frame slots), globals, fields reached through a virtual-register pointer to
  XDATA or CODE, and same-width integer casts that preserve the loaded bytes. Those arguments
  load straight into their slots. The preceding expression can then use `gen_to` for its own
  slot, including a nested call whose result is already there. Earlier complex arguments still
  use temporaries. The generator keeps evaluation order, including for volatile loads, and
  uses the general path for generic pointer dereferences, bit-fields, SFRs and absolute
  internal RAM objects. `tests/exec/argdst.c` exercises the register slots and evaluation order.
- **Right operand loaded into R4/R5** (`ICC_NOG4` disables G4). In the general expression path
  for 8- and 16-bit addition, subtraction and bitwise operations, the evaluated left operand
  stays in R2/R3 while `load_to` reads a right operand that preserves those registers. The same
  load recognition used for G1b also handles this case, with unsigned byte-to-word extension.
  `bin_alu` emits the arithmetic for both the register form and the temporary path. A test in
  `tests/exec/binrhs.c` covers nested expressions, signed and unsigned sources, XDATA/CODE,
  volatile read order and the generic-pointer fallback. The full form saves 84 bytes on the
  GenericApp modules, 15 at its link and 14 at the MyApp link. Restricting the form to equal-width
  loads yielded 6 and 3 extra bytes at the respective links compared with G1b.
- **Byte comparisons fused during branch layout** (`ICC_NOG7` disables G7). The pass examines
  `XRL A,#k` immediately followed by `JNZ` or `JZ` after outlining. It considers both branch
  successors because `CJNE` keeps the original accumulator and sets carry. The analysis treats
  explicit PSW reads as uses of A and C and leaves parts containing fixed relative branches
  or inline control transfer alone. A short `JNZ` can become one `CJNE`, and a long `JZ` can use
  a `CJNE` over its `LJMP`. Both forms are sized in the same relaxation loop as other branches.
  The existing forms cover short `JZ`, long `JNZ` and comparisons with live A or C.
- The portable xlink writes the CONST segments (XDATA_ROM_C) into `-Ointel-extended,(XDATA)`:
  the differential tests now see the constants in xdata.
- **Recoloring** (`opt::recolor`, opt-in `ICC_RECOLOR_EARLY`): webs of R0..R5 that only
  generator temporaries use (Rn-form instructions, no implicit use) are moved to other
  registers to make room for a virtual register's value. Measured on Z-Stack: about 40% of
  the virtual-register references that stay in `?Vn` are kept out of R0..R5 by temporaries
  only (the rest live across calls), but moving them saves only ~330 bytes without cross
  calls and costs ~390 with them (registers that differ make code less alike for the
  sharing); run after the cross calls it gains next to nothing. What remains of the gap to
  the original comes from the shape of the generated code itself (values computed in
  R2..R5 and copied, locals reread from `?Vn`), which the cross calls then compensate.
- **Tail calls between outlined helpers.** Once outlining and its final peephole pass have
  finished, an outlined helper ending in `LCALL helper` followed by `RET` jumps directly
  to the other helper. The pass knows both labels from the current outliner run and keeps
  the call's address relocation. The callee returns to the first helper's caller, saving
  one byte of code and two bytes of IDATA stack on that path. `ICC_NOHELPERTAIL` disables it.
- **Shared XDATA word access.** The module outliner recognizes its two six-byte leaves that
  load or store an XDATA word through DPTR using R2 for the low byte and R3 for the high
  byte. Their original MOVX sequence leaves DPTR at the high byte. It emits the matching
  definition as `PUBWEAK` in `NEAR_CODE` and retargets the generated calls and tail jumps.
  XLINK can keep one definition of each symbol across modules and code banks.
  `ICC_NOSHAREXDATA16` disables this pass.
- **Direct XDATA stack arguments.** For eligible 2- and 4-byte XDATA objects already in the
  parameter representation, calls use `?PUSH_XSTACK8_X_TWO` or `_FOUR` with the source in
  DPTR. Named globals and XSTACK frame or incoming locals are eligible when safe. The path
  requires a single 16-bit DPTR and excludes volatile and explicitly placed globals, ISR
  code and unoptimized builds. `ICC_NOPUSHXDATA` disables it. On GenericApp the linked CODE
  size falls from 234,722 to 234,609 bytes.
- **XDATA block copy.** `copy_block` uses `?MOVE_LONG8_XDATA_XDATA` for 1–255 byte
  XDATA-to-XDATA copies with a single 16-bit DPTR in optimized non-interrupt functions.
  Zero-length copies are omitted and larger copies and CODE sources retain the existing
  loop. `ICC_NORUNTIMECOPY` disables this optimization. GenericApp linked CODE and the
  module total each fall by 154 bytes. `copyruntime.c` exercises runtime and fallback paths.
- Linux differential tests: `tools/exectest_linux.sh [--tests tests/exec] [--fuzz N --mem N]`
  uses an earlier build (`../../bin/icc8051.ref`, at -On) as the reference, the portable xlink
  (`-Ointel-extended,(SPACE)` support added for this) and the built-in simulator.
- The .s51 is accepted by the IAR assembler a8051 without errors or warnings (tested).
- **Object file (.r51):** the native UBROF writer is not finished. Today the object is made by
  assembling our .s51 with a8051 when it is installed (Windows); on Linux no object is written
  and an error is reported. The UBROF record layout has been partly decoded (record tags
  0x01 t_beg_pgm, 0xBD t_version, 0x53 t_aux, 0x54 t_aux_1, 0xC9 t_key_value with 4-byte
  big-endian lengths, 0xCD t_scoped_name), and `xlib LIST-OBJECT-CODE` dumps of
  a8051's output (`ref/asm/mine_dump.txt`) are the reference for finishing it.
- Not supported (error `Ns001`): floating point, interrupt functions, structs returned by
  value, compound literals, frames over 255 bytes.
- No licence checks.

- **Compound shifts with a constant count.** For valid constant counts, `<<=` and `>>=` use
  `shift_const` on the promoted left-hand type while evaluating the destination once. Other
  counts keep the existing path. `ICC_NOSHIFTASSIGNCONST` disables the optimization. GenericApp
  changes from 234,455 to 234,404 CODE bytes at link and from 136,542 to 136,386 module bytes.
  The extended `shiftcomp.c` exercises signed shifts, volatile objects, bitfields, assignment
  results and destinations with side effects. The 26 execution tests and 800 differential fuzz
  programs passed in the simulator.
