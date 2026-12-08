# a8051 in Rust

A console 8051 assembler that reads IAR-style assembly (`.s51`, as written by the IAR C compiler)
and writes the same UBROF object (`.r51`) as IAR a8051 V10.20.1.5333.

Build: `cargo build --release` (Windows or Linux, no dependencies).

Use it like the original:

    a8051 source.s51 -o out.r51 [-S]

* `-o file` object file (default: `<source>.r51` in the current folder), `-Opath` output folder,
  `-S` silent, `-ws` warnings give exit code 1, `-f file` extra options, `ASM8051` environment variable.
* Exit code 0 on success, 2 when there are errors.
* The object holds the date of assembly, like the original. Set `A8051_DATE=dd/mm/yyyy` to fix it
  (useful when comparing with objects made on another day).
* Error texts stored in the object contain the full path of the source file, as in the original.

Checks: `tests/compare.ps1` assembles the 82 Z-Stack test files and compares them byte for byte
with the original's objects in `tests/ref` (all 82 identical). `a8051 --dump-ubrof file.r51` prints
the records of an object.
