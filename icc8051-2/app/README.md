# icc8051 in Rust

A command-line 8051 C compiler for Windows and Linux that accepts the IAR icc8051 V10.20
command line (including the IDE's `--IDE2 -f <command file>`), prints the same console/IDE
output and writes `.s51`, `.lst` and `.r51` files with the same structure. It is aimed at the
TI Z-Stack configuration: banked code model, large data model, xdata-reentrant calling
convention, 16 virtual registers.

## Build

```
cargo build --release
```

No third-party crates. The program is `target/release/icc8051` (`.exe` on Windows).

## Use

```
icc8051 --IDE2 -f C:\Users\...\EW957A.tmp
icc8051 AF.c -D X=1 -I inc\ -lA List -lC List -o Obj -e --debug --core=plain --dptr=16,1 \
        --data_model=large --code_model=banked --calling_convention=xdata_reentrant \
        --place_constants=data_rom --nr_virtual_regs 16 -Ohz
```

The library headers (`inc\clib`) are taken from the IAR folder next to the program
(`<8051>\bin\icc8051.exe` → `<8051>\inc`), from `--system_include_dir`, or from the
`ICC8051_INC` environment variable (on Linux, copy the IAR `8051/inc` folder and point to it).

`--screenshot <file.png>` saves a picture of the console text (no window is opened).

## Test against the original

`tools/run_af.ps1` compiles Z-Stack `AF.c` with the test command file, writing into
`ref/mine`; the original's two runs are in `ref/run1` and `ref/run2`.

See `MECHANICS.md` for the observed behaviour and the current limits (code is not IAR's
optimised code; the native object-file writer is not finished).

## Experimental source debug metadata

With `--debug`, the compiler retains a sidecar named `<object-basename>.r51.s51`; the
object's UBROF assembler source records refer to that file. The sidecar includes
`ICC8051-DEBUG-FILE` and `ICC8051-DEBUG-LINE` comments. Their paths and line
numbers come from preprocessor token locations; the first file is the main
translation unit and subsequent file markers represent included files. The
ordinary human-readable assembler and C listings still show the main file.

For debugging global variables, the sidecar also emits
`ICC8051-DEBUG-GLOBAL <hex-name> <type> <size> <hex-file>` for public defined or
tentative scalar `char`, `short`, `int`, `long`, and `float` objects. Types use
SDCC-style codes (`SC`, `SI`, `SL`, `SF`, with signedness) and names and paths
are hex-encoded UTF-8. Addresses and memory spaces are deliberately omitted:
the linker must resolve them after placement. Static globals, unresolved
`extern`, absolute `@` objects, pointers, arrays, aggregates, enums, `bool` and
`long long` are excluded from this initial subset; they must not be inferred
from these markers. The file is the source location retained on the compiler's
global definition; it can differ from other declarations of the same symbol.

The metadata does not make all optimized code source-debuggable: the current
inliner removes line markers from inlined bodies, and optimization/outlining
can move or combine statements. The preprocessor currently ignores `#line`, so
reported file names and lines are physical input locations. CDB production and
eligibility checks belong to the linker; marker presence alone does not assert
that a function can be debugged accurately.

`python3 tools/test_debug_includes.py` checks included-file switches and checks
that assembler instructions/directives match with and without `--debug` for
`-On` and `-Ohz`. `python3 tools/test_debug_globals.py` checks scalar markers,
provenance, exclusions and generated-code equivalence. Both require the release
compiler and assembler binaries built in their standard project locations.
