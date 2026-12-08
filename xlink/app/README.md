# xlink — portable 8051 linker (IAR XLINK compatible)

Command line, same as the original:

    xlink --IDE2 -f C:\Users\<user>\AppData\Local\iccTest\EWB3E4.tmp

Reads -f files and .xcl linker files, links IAR UBROF objects and libraries, writes the
`-o` output (UBROF debug file by default; `-Fintel-extended` for Intel HEX, `-Fraw-binary`) and
the `-l` list file. Exit code 0 ok, 2 errors, 3 fatal.

Without arguments it opens a window (drawn in software, no graphics card needed):
pick a command file, **Preview** links without writing anything, **Link** writes the files.
`--screenshot file.png` saves a picture of the window and exits.

## Building a library

    xlink --make-lib lib.r51 a.r51 b.r51
    xlink --make-lib -o lib.r51 a.r51 b.r51

Packs every module of every input, in input order, into one library file. Each `t_beg_pgm`
becomes a `t_beg_lib` and its module checksum is recomputed; the end-of-file marks that
separate the input modules are dropped and a single one is written at the end, so the
linker reads the whole library back. Inputs may hold several modules each, and modules that
are already library modules stay ones. Nothing is written unless the whole library has been
built and read back: an unreadable, truncated or malformed input leaves no output file.
Exit code 0 ok, 2 for an invalid input, 3 for a command line, read or write failure.

Link the result with `-C lib.r51` to load its modules only when a symbol they define is
still missing.

Build: `cargo build --release` (Windows GNU toolchain: `winlibs/` holds a small import library
the window needs; on Linux nothing extra). See MECHANICS.md for how the original works.
