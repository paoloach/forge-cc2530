# Debug record fixtures

- `ubrof_debug_lines.r51` was assembled with `a8051 -r` from a file containing
  `NOP` on assembler line 4 and `MOV A,#1` on line 5.
- `ubrof_debug_c.r51` was assembled with `a8051 -r` from the adjacent `.s51`.
  The test replaces the recorded assembler path with the fixture path.
- `icc_debug_sample.r51` and `icc_debug_sample.r51.s51` were generated from
  `icc_debug_sample.c` by this project's compiler and assembler with `--debug`,
  plain core, banked code, large data, xdata-reentrant calls, 16 virtual
  registers. The recorded paths are test placeholders and are replaced for
  lookup where necessary. They demonstrate the compiler's explicit C markers;
  they are not a `.cdb` or evidence of complete optimized-source debugging.
- `optimized_sample.r51`, `optimized_sample.r51.s51`, `optimized_sample.c` and `defs.h`
  were generated with `icc8051 optimized_sample.c --debug --core=plain --dptr=16,1
  --data_model=small --code_model=near --calling_convention=idata_reentrant
  --nr_virtual_regs 8 -Oh`: optimized code with inlined callees (a `static` function
  defined earlier in the file and a header function), several return sites reached
  through shared `?ICC_LEAVE_*` stubs, file `static` objects and non-scalar globals.
