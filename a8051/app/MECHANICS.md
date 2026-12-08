# a8051 (IAR 8051 assembler V10.20.1.5333) — object format notes

Evidence: reference objects made by the original in `tests/ref/*.r51` (from the Z-Stack
`List_orig/*.s51` files, command `a8051 <full path>.s51 -o <out>.r51 -S`), decoded with
`xlib LIST-OBJECT-CODE` (`tests/loc/*.loc`) and our own `--dump-ubrof` (`tests/dump`).

## Tag numbers (from xlib.exe name table at file offset 0x9f444, stride 8)
01 beg_pgm, 3F end, FF eof, 36 abs_8, 37 abs_16, 38 abs_32, 4A type, 4B seg, 53 aux, 54 aux_1,
5A pop_8, 5B pop_16, 5C pop_32, A4 pop_24, 5D push_ext, 5E push_rel, 5F push_sfb, 60 push_sfe,
61 push_abs, 62 push_pcr, 63 plus, 64 minus, 65 mul, 66 div, 67 mod, 68 and, 69 ior, 6A xor,
6B neg, 6C not, 6D lsl, 6E lsr, 6F swap, 70 copy, 71 load_ind, 73 check, 82..90 GT..LXOR,
91 QUEST(u32,u32), 92 QUEST_VAR, 9C delete_tos, 9D stack_error, AA SHR, AB SHL, B0 sub_def_func,
B1 sub_def_xfunc, BD version, C4 count, C5 seg_abs, C7 org_rel1, C9 key_value, CA frame_size,
CB src_call, CD scoped_name, CE symbol_def2, D4 call_frame_info, DE asm_mode_change.

## Encodings
* numbers: u32 big endian unless noted; segment/extern indexes are LEB128 (sub_424290).
* strings: 1 length byte (truncated to 255, sub_4241f0) + bytes.
* beg_pgm: 01 0B 05 00 dd mm (yyyy-1900) name.  version: BD 0B 01 00 00. aux: 53 00 01.
  aux_1: 54 20 00 " Assembler V10.20.1.5333/W32".
* key_value (RTMODEL): C9 len32 { len32 key, len32 value }.
* scoped_name: CD len32 { 01, len32 name, u32 parent (FFFFFFFF none) }.
* three constant type records: 4A 64 24 00 00 80 50 01 / 4A 65 .. 03 / 4A 66 .. 07.
* seg: 4B (0x80|0x20 REORDER) LEB(segno) (0x20|segtype, 0x60 for COMMON) name.
  seg types: CODE 1, DATA 2, XDATA 3, IDATA 4, CONST 7, HUGECODE 0xF. ROOT is shown by xlib
  from another bit (see code). seg_abs (ASEGN): C5 LEB(segno) 0x42 u32 addr name.
* symbol_def2: CE len32 { kind, LEB(seg or ext idx), u32 value, u32 nameidx, u32 0 }
  kinds: 05 EXTERNAL, 02 PUBLIC_REL, 18 TENTAT_REL (PUBWEAK), 04 LOCAL_REL (FUNCTION on local).
* sub_def_func: B0 u16 findex, FFFF, FFFF, u32 fdef, 00 00; xfunc: B1 u16 findex u32 fdef.
* count: C4 u32. frame_size: CA sno(1) u32 size u16 flags (1 Args, 2 Static overlay).
* src_call: CB u16 caller u16 callee u16 flags. QUIRK: callees are rotated right by one over
  the module (record i gets the callee of FUNCALL i-1, the first gets the last).
* org_rel1: C7 LEB(seg) u32 off. push_rel/ext: LEB idx + u32 off. push_abs/lsr/load_ind u32.
* check: 73 u32 min u32 max. asm_mode_change: DE code (CODE 1, DATA8 0x0A, DATA16 0x0B,
  DATA24 0x0C, DATA32 0x0D).
* call_frame_info: D4 LEB(len) payload. payload kinds 05 NAMES1, 02 COMMON, 03 DATA.
* end: 3F crc16 FF. CRC = CRC-16/ARC (reflected 0xA001, init 0) over all bytes up to and
  including 0x3F, then the 16 bits reversed, written big endian.

## Relocated values (16-bit, e.g. LJMP ext)
push_x; stack_error "\n Number out of range\n File: <src path>, Line: <n> \n Source: <line>\n";
check FFFF8000 0000FFFF; stack_error ""; copy; lsr 8; pop_8; pop_8.
`>>` expands to: load_ind 1; lsr 1; push_abs 7FFFFFFF; and; load_ind 1; push_abs 1; minus;
SHR; swap; QUEST_VAR.

## Ordering
* scoped names: SYMBOL directives first (in order), then other output symbols in symbol_def2 order.
* symbol_def2: local FUNCTION labels first (FUNCTION directive order), then EXTERN/PUBLIC/PUBWEAK
  in declaration order; extern index = order of EXTERN. sub_def_func / xfunc follow each.
* every RSEG/ASEGN/COMMON line opens a new segment part (segno).

## Further rules found while matching all 82 reference objects
* labels are always segment-relative (also in ASEGN segments); rel + const folds into the push_rel
  offset, extern + const does not (push_ext; push_abs N; plus, even for +0).
* 16-bit absolute operands (MOV DPTR,#N, LJMP N) use abs_16 with the bytes high first; DW/DD
  constants use abs_16/abs_32 in memory (little endian) order.
* DB "text" appends a zero byte. Each CODE/DATAn directive re-emits asm_mode_change before the next byte.
* bit operand X.N with X relocatable: push X, 8, mul, N, plus, then the fixed QUEST sequence, pop_8.
* CFI: common default rule = SameValue unless most plain columns are Undefined (flag byte 2 / 0);
  parts of composite resources are always written. Data block changes at one address are written
  CFA frames first, then columns in column order; a change back to the common rule is restore.
  Changes at the block end address are dropped. Picker/Conditional blocks use record kind 6 with a
  flags byte (bit0 conditional, bit1 always) and the condition labels as (1, seg, offset).
  Names and Common records are written just before the first block that uses them.
* messages: pass-1 errors (Bad instruction [40]) print before pass-2 errors (Undefined symbol [50]);
  constants out of range are not reported by the assembler.

## Hand-written sources (chipcon_cstartup.s51 with the IDE's options), verified byte for byte
* unknown options: `Error in command line option '<opt>': No such option`, exit code 3, no banner.
* C preprocessor runs first: #include (own folder, -I folders, then the system folder <bin>\..\inc),
  #define/#undef (object and function-like), #if/#ifdef/#ifndef/#elif/#else/#endif, defined().
  `#error` inside a MACRO body only fires when that line is assembled.
* assembler macros NAME MACRO ... ENDM, called as NAME / NAME() / NAME args (\1..\9), may nest.
  Assembler IF/ELSEIF/ELSE/ENDIF.
* MODULE starts a library module (tag 00), NAME a program module (tag 01). Each module has its own
  CRC; `ENDMOD label` ends with t_end_rel1 (C8 seg offset) instead of 3F; one FF at file end.
  Console: a summary per module, then `Modules: / Total errors: / Total warnings:` when more than one.
* externs never used are not written and take no index.
* LOW/HIGH/BYTE3 of relocatable values: t_get_byte (99) n.  ASEGN without NOROOT: type 0x20|t.
* -r adds: t_debug 52 00; t_file_ref B9 u16 index, u16 length, path, sec min hour day month year-1900
  (file modification time, local time with daylight saving of that date); t_macro 4E name 00 value
  for every object-like #define, sorted; all local labels as LOCAL_REL (first-mention order);
  before each instruction t_new_file BA u16 (when the file changes) and t_src_stat 47
  line 1 line end-column 0F (end column = width with 8-column tabs + 1).
* the quoted source line in range-check messages has its tabs expanded to spaces.

## --IDE2 (how the Embedded Workbench IDE calls the assembler), verified byte for byte
No banner. Every message is one line `$$TOOL_BEGIN $$VERSION "2" ... $$TOOL_END ` + CRLF:
`$$DEP_BEGIN $$FILEPATH "<path>"` for each -f command file, then the source; `$$OUT_BEGIN $$FILEPATH`
for the object; DEP for each included file; diagnostics as `$$COM_BEGIN $$COM_POS "line" "col"
$$TYPE "11" $$TAG "<num>" $$FILEPATH "<file>" $$TXT_BEGIN "Error[n]: text"` (col = caret + 1);
summaries as `$$COM_POS "0" "0" $$TYPE "2" $$TAG "0" $$TXT_BEGIN "Errors:   0\n"`. Ends with
` $$TOOL_EXIT` (no line end). Backslashes and quotes in texts are escaped with a backslash.
A bare END after the last ENDMOD gets its own empty summary (also in plain mode), not counted in
Modules. Plain mode starts with an empty line before the banner; lines end with CRLF on Windows.

## Not implemented
Listing files (-l/-L), cross reference (-x), macro quote characters (-M) other than default.