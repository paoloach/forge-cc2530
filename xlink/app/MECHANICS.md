# xlink (IAR XLINK V6.5.2.97 for 8051) — how the original works and what this rebuild does

Original: `8051\bin\xlink_.exe` (renamed by the user). Evidence: Ghidra pseudo-code of the
original, `xlib LIST-OBJECT-CODE` listings, and reference runs of the original on a copy of
`EWB3E4.tmp` with outputs redirected to `scratch/ref` (map, `.d51`, Intel HEX, IDE output).

## Object format (UBROF)
* Every record kind has a layout recipe in a table at **0x5cefa8** (203 entries of tag, recipe,
  name), read by the generic skipper **0x45ec90**: 01 end of group; 03/04/08/0C 1 byte;
  05/09/0D 2 bytes big endian; 06/0A/0E 4 bytes; 07/0B LEB128; 0F 1 byte; 10/11 LEB128 index;
  12 nested sub-record (sub-tables at **0x5cfc40** for t_type and t_scoped_name); 13/14/15/16 a
  count (byte/u16/u32/LEB) then a group read once and a group repeated *count* times.
  The table is copied into `src/syntax.rs`; the reader reads all 84 objects and 4 libraries of
  the project with record counts identical to xlib's listing.
* t_seg SPA byte: bit 7 NOROOT, bit 5 REORDER, low bits alignment (2^n). Type: low 5 bits memory
  (1 CODE, 2 DATA, 3 XDATA, 4 IDATA, 5 BIT, 7 CONST, 0xF HUGECODE), 0x40 COMMON.
  t_seg_abs parts are always root.
* t_symbol_def2 kinds: 1 PUBLIC_ABS, 2 PUBLIC_REL, 3 LOCAL_ABS, 4 LOCAL_REL, 5 EXTERNAL,
  6 TYPEDEF, 8 REGISTER, 0x17 OPT_AWAY, 0x18 TENTAT_REL (weak), 0x1A INFO, 0x1B AUTO1
  (names from xlib's table).
* Contents are a stack machine replayed after placement: abs bytes, push rel/ext/sfb/sfe/abs/pcr,
  operators, `check min max` (signed 32-bit) with the preceding `t_stack_error` text, `pop_n`
  writes n bytes little endian (pop_8 one byte). `push x; delete_tos` = a reference (REQUIRE).
  `load_ind n` copies the n-th stack entry, QUEST(a,b) / QUEST_VAR choose by a condition.

## Linking rules (derived and checked against the original map/HEX)
* Program modules always load; library modules (t_beg_lib, every module of a -C file) load when
  they define a symbol still missing — the first module in input order wins.
* Weak (PUBWEAK) definitions: the copy in the earliest module of the input is kept; the other
  copies' parts are dropped and references to them redirected.
* Parts kept: root parts of loaded modules, REQUIREs outside parts, the -s entry, -g symbols, and
  everything they reference (transitively). Result: exactly the original's 6 596 parts.
* `-D` values are hexadecimal by default; definitions using later symbols are settled at the end
  (the map lists them newest first). Range numbers are hex too (`08-7F`, `FF`).
* `-Z` sequential: segments in order, parts in module/part order, first free address in the
  ranges, `+size` forces a size, `#` places at the top. `-U` makes two memories share.
* `-P` packed: blocks = a part plus following parts of the same segment and module while the
  part has no REORDER bit (keep-with-next). Blocks are sorted by size, biggest first, with the
  Microsoft C++ `std::sort` algorithm (introsort, ninther pivot, insertion sort under 32), then
  each goes to the first free gap that fits (with alignment) in the ranges, in order.
* `-Q seg=init`: the initializer segment is one block mirroring `seg`; its bytes go there.
* `-M[(a)-(b)]*n+inc=dest`: logical code banks → physical addresses (map, HEX).
* `-e new=old`: references to `old` resolve to `new`.

## Output
* Intel HEX: physical addresses, contiguous runs in 16-byte records, a type-04 record whenever
  the upper 16 bits change, type-05 entry, end record, CRLF.
* With the original's part addresses the HEX is **byte-identical** to the original's.
* Console/IDE: banner, `$$DEP_BEGIN` for option files, banner, `$$OUT_BEGIN` list file, `DEP`
  for every input, `$$OUT_BEGIN` output, `DEP` again, memory summary, `Errors: none`,
  `Warnings: none`, ` $$TOOL_EXIT`. Identical to the original for this project.
* Memory summary identical (229 573 CODE, 32 DATA + 60 absolute, 6 790 XDATA, 192 IDATA,
  8 bits BIT, 1 017 CONST).

## Known differences
* Equal-size packed blocks: tie order differs slightly (the original's sort input order is not
  fully known), so 92 % of parts (6 096 / 6 596) land at the original's address; the rest are
  relays, small constants and the code that moves with them. The image is still a correct link.
* `.d51` (C-SPY debug format): the original writes a large linked UBROF with full source debug
  data; this rebuild writes a smaller valid UBROF program module (code/data bytes as absolute
  segments, runtime model, global symbols). The IAR librarian reads it without errors.
* List file: header, runtime model, module map with entries/locals/refs, packed area names,
  segments in address order and summary follow the original; stack usage lines ("calls direct",
  XSTACK = …) and REF BY of absolute entries are not produced.
* Window: drawn in software (no graphics card needed).
