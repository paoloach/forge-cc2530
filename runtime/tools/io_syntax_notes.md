# Register (SFR / bit / XREG) declaration syntax accepted by `icc8051`

Measured, not assumed. Every statement below was produced by compiling probes with
`/tmp/cc8051-baseline-tools/icc8051/release/icc8051` (object emission delegated to
`a8051` through `ICC8051_A8051`) using the GenericApp option set:

```
--code_model banked --data_model large --calling_convention xdata_reentrant
--core=plain --dptr=16,1 --place_constants=data_rom --nr_virtual_regs 16 -e
-Ohz --debug -lA <listing> -o <object>
```

The reference for "identical code" is the same compiler fed with the IAR
`ioCC2530.h` (read-only, `-I <repo>/8051/inc`).
Comparison is on the normalised assembler listing (banner, option block, module
name and the source-echo comment lines removed; everything else — `ASEGN` blocks,
`PUBWEAK` list, `SYMBOL` records, instructions, segment size summary — compared
verbatim) and, secondarily, on the `a8051 --dump-ubrof` record dump.

## 1. Templates

### (a) 8-bit SFR

```c
__sfr __no_init volatile unsigned char NAME @ 0xADDR;
```

* `__sfr` is what makes the access a *direct* one. With only `volatile unsigned
  char NAME @ 0xADDR;` the object defaults to `__xdata` and the access becomes
  `MOV DPTR,#addr / MOVX` — not equivalent.
* `__data __no_init volatile unsigned char NAME @ 0xADDR;` gives byte-identical
  code for a plain byte register, but it does **not** enable bit addressing
  (see (b)), so use `__sfr` everywhere.
* `__no_init` and `volatile` are accepted and change nothing measurable for an
  `@`-placed object; keep them (they are what the reference declarations use).
* `@` needs a *constant* expression. A non-constant `@` is silently ignored: the
  object is allocated in `XDATA_N` with no diagnostic. Always emit a literal.
* An `__sfr` declaration without `@` (and without `#pragma location=`) is
  silently an ordinary `XDATA` object. So is `extern __sfr ...;`.
* Emitted form: `PUBWEAK NAME` + `ASEGN SFR_AN:DATA:NOROOT,0ADDRH` +
  `NAME: DATA8 / DS 1`; accesses are `MOV <direct>,...`.

### (b) Bit-addressable SFR (byte + individual bits)

An **anonymous** union object placed at the address, byte member first:

```c
__sfr __no_init volatile union {
  unsigned char NAME;                 /* byte view, must be the FIRST member */
  struct {
    unsigned char BIT0 : 1;            /* bit 0 */
    unsigned char BIT1 : 1;
    unsigned char BIT2 : 1;
    unsigned char BIT3 : 1;
    unsigned char BIT4 : 1;
    unsigned char BIT5 : 1;
    unsigned char BIT6 : 1;
    unsigned char BIT7 : 1;            /* bit 7 */
  };
} @ 0xADDR;
```

* The members of an anonymous struct/union object declared at file scope become
  visible as plain identifiers, so the register is used as `NAME` and the bits as
  `BITn`, with no prefix.
* The generated symbol is `_A_<name of the first member>` (`PUBWEAK _A_P0`,
  label `_A_P0:` in the `ASEGN`). Byte member first ⇒ `_A_NAME`; bit struct first
  ⇒ `_A_BIT0`. To stay listing-identical with the reference header, keep the byte
  member first and keep the object anonymous.
* A *named* object (`... union { ... } NAMEU @ 0xADDR;`) also gets bit
  addressing (`NAMEU.bits.BIT0`), but the symbol becomes `NAMEU`, so the listing
  differs from the reference. Use the anonymous form.
* Bit addressing (`SETB 0x80.0`, `CLR`, `MOV C,0x80.0`, `MOV 0x80.0,C`,
  `JNC`/`JC` on the bit) is produced **only** when all of these hold:
  * the base object is `__sfr` (not `__data`, not `__bdata`),
  * it has an `@` address,
  * the byte holding the field is at `0x80..0xFF` and its address is a multiple
    of 8 (i.e. genuinely bit-addressable),
  * the field is `unsigned` and exactly **one** bit wide.
  Anything else silently degrades to read-modify-write on the byte
  (`MOV A,0x80 / ANL A,#0xfe / ORL A,#0x1 / MOV 0x80,A`), which is what a
  non-bit-addressable address or a `signed`/multi-bit field produces.
* Names must be unique across the whole header: they are bound in the file scope,
  and a repeated bit name silently shadows the earlier one (last declaration
  wins, no diagnostic).

### (c) 8-bit XREG (external register in xdata)

```c
#define XREG(addr)   ((unsigned char volatile __xdata *) 0)[addr]
```

* The "index a null `__xdata` pointer" shape is the one that reproduces the
  reference code exactly, including the extra `MOV R3,#<high byte>` next to
  `MOV DPTR,#addr`.
* A pointer value instead of an index is used for the "pointer to register" case:

```c
#define PXREG(addr)  ((unsigned char volatile __xdata *) (addr))
```

  which generates `MOV R3,#0x78 / MOV DPL,#0x0 / MOV DPH,R3 / MOVX A,@DPTR`.
  The two shapes are **not** interchangeable: using the cast shape where the
  index shape is expected (or vice versa) changes the instruction sequence.
* `__xdata __no_init volatile unsigned char NAME @ 0xADDR;` (an object placed in
  xdata) compiles and is close, but it is *not* identical: the
  `MOV R3,#<high byte>` is missing and the operand order of one `MOV` differs.
  Do not use it for XREG.
* `volatile` in these two macros changes nothing measurable in the generated
  code for the probes used; keep it anyway.

### (d) 16-bit SFR

There is no `__sfr16`. A two-byte register is declared as a 16-bit `__sfr`:

```c
__sfr __no_init volatile unsigned short NAME @ 0xADDR;
```

Little-endian, byte `0xADDR` = low byte, `0xADDR+1` = high byte; accesses are two
direct accesses (`MOV 0x82,R2 / MOV 0x83,R3`) and one `ASEGN SFR_AN` covering
both bytes. `unsigned int` behaves the same (2 bytes).

### (e) Pragmas / segments

None needed. For every *used* `@`-placed object whose memory is
`__sfr`/`__data`/`__bdata` the compiler emits `ASEGN SFR_AN:DATA:NOROOT,<addr>`
by itself, sorted by address, plus `PUBWEAK`. Registers that are declared but
never referenced produce **nothing at all** (no `ASEGN`, no `PUBWEAK`, no
segment bytes). `#pragma location="SEGNAME"` in front of an `@` object is
ignored (still `ASEGN SFR_AN`).

## 2. What the compiler accepts

Memory/placement keywords (single source of truth: `is_mem_kw` in
`icc8051-2/app/src/parse.rs`): `__data __idata __bdata __pdata __xdata
__ixdata __xdata_rom __generic __code __sfr __bit`.

Other declaration keywords: `__no_init`, `__root`, `volatile` (and
`__volatile__`), `const`, `__interrupt`, `__intrinsic`, `__noreturn`,
`__packed`, `__near_func`, `__far_func`, `__banked_func`, `__tiny_func`,
`__ramfunc`, `__monitor`, `__task`, `__nounwind`, `__overlay_near_func`.

Pragmas understood by the parser: `vector=`, `location=<number>`,
`location="<segment>"`, `required=`, `optimize=`. Every other pragma — including
`language=save/extended/restore` — is accepted and silently ignored, with no
diagnostic. `_Pragma("location=0x86")` works as well.

Placement: `@ <constant>` after the declarator, and `@ <constant>` after an
anonymous `struct`/`union` object. `#pragma location=<number>` before the
declaration is equivalent to `@ <number>`.

## 3. Reference-header forms that must not be emitted (and their translation)

| form | status | translation |
| --- | --- | --- |
| `__sfr16` | **not supported** — `Error[Pe077]: this declaration has no storage class or type specifier` | `__sfr __no_init volatile unsigned short NAME @ addr;` |
| `__bit` (bit variable / bit register) | accepted as a memory keyword but **wrong**: it yields a *byte* access, emits no `ASEGN`/`PUBWEAK` for an `@` object, and a non-`@` one lands in `XDATA_Z` | use a one-bit `unsigned char` field inside an `__sfr` union (template (b)) |
| `__far`, `__near` on an object | **not supported** — `Error[Pe077]` | not needed for this target |
| `SBIT(name, addr)` | the reference header defines it empty for C; it declares no bit at all | if a bit must be declared, use template (b) |
| named union object (`... } NAME @ addr;`) | compiles, bit addressing works, but the symbol is `NAME` instead of `_A_<first member>` | use the anonymous form |
| `@` with a non-constant expression | silently ignored (object goes to `XDATA_N`) | always a literal / constant expression |
| `__sfr` without an address, `extern __sfr` | silently an ordinary `XDATA` object | always give the address |
| plain `volatile unsigned char R @ addr;` (no `__sfr`) | `MOV DPTR`/`MOVX` access | add `__sfr` (or `__data` for a byte-only register) |

## 4. Caveats measured on the compiler itself (same for reference and ours)

* Direct addresses `0x00..0x07` are treated as `R0..R7`: the read becomes
  `MOV A,Rn` and the store is dropped. Addresses `0xE0` (A) and `0xF0` (B) lose
  the store entirely (`R = 0x10;` emits only the load of the immediate), and the
  read-modify-write form at `0xE0` loses the store too. A register declared at
  one of those addresses is therefore unsafe to write. This is identical with the
  reference header, so it is not a difference to fix — just do not rely on
  writes to those addresses.
* Two names at the same address both get their own `ASEGN` block; no diagnostic.
* Repeating the same declaration twice in one translation unit is accepted and
  merged.

## 5. Evidence

Probes (scratch, `/tmp/kilo/io`):

* `probe0.c` — one 8-bit `__sfr`; listing shows `ASEGN SFR_AN:DATA:NOROOT,081H`,
  `PUBWEAK`, `MOV 0x81,R2`, `MOV R2,0x81`.
* `body.c` + `cand_a.c` / `cand_c.c` — 25 functions covering SFR read/write/RMW,
  bit set/clear/read/assign-from-variable/condition/toggle/bit-to-bit, `EA`
  save/restore, XREG read/write/RMW and PXREG read/write, against
  `base.c` (`#include <ioCC2530.h>` + same body). **Listings identical.**
  `cand_a` uses `((volatile unsigned char __xdata *) 0)[addr]`, `cand_c` uses
  `((unsigned char volatile __xdata *) 0)[addr]` and a parenthesised PXREG
  argument — both identical to the reference.
* `cand_b.c` — same body with XREG declared as `__xdata ... @ addr`: 3 residual
  instruction differences (missing `MOV R3,#0x61`, one operand order). Rejected.
* `cand_d.c` — XREG/PXREG without `volatile`: identical to the reference.
* Full-chip differential (`mkprobe.py`, `full_iar.c` vs `full_mine.c`): all 118
  plain SFRs, all 12 bit-addressable SFRs (96 bit names), all 312 XREG macros and
  all 9 PXREG macros of the chip, 1694 probe functions (read, write, RMW, bit
  set/clear/assign/test for every symbol). **Listings identical**; the UBROF
  dumps differ only in the module name, the module CRC that covers it, and the
  temporary-file path embedded in the assembler's diagnostic strings.
* Variant matrix (`v/*.c`): qualifier/keyword variants, `__data` vs `__sfr` bit
  fields, named vs anonymous union, non-bit-addressable address, multi-bit and
  signed fields, `__bit`, `__sfr16`, `__far`, `__near`, `__root`,
  `#pragma location=<n>`, `#pragma location="SEG"`, `_Pragma`, non-constant `@`,
  duplicate declarations, duplicate bit names, member ordering.

Conclusion: the reference header's C branch needs **no translation at all** — the
compiler accepts it verbatim — and the templates in section 1 reproduce its code
exactly for every register of the chip.
