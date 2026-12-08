# forge-cc2530

Portable (Linux/Windows) reimplementation in Rust of the IAR 8051 toolchain, aimed at building
TI Z-Stack 3.0 firmware for the CC2530, plus a debug/flash toolchain for the chip.

This is an independent project, not affiliated with or endorsed by Texas Instruments or IAR
Systems. Their names are used only to say what the tools are compatible with.

| Directory | Content |
|-----------|---------|
| `a8051/app` | 8051 assembler (IAR `.s51` -> UBROF `.r51`) |
| `icc8051-2/app` | C compiler for the 8051 |
| `xlink/app` | linker (UBROF + `.xcl` -> Intel HEX / map / CDB) |
| `genericapp-cmake` | CMake build of Z-Stack GenericApp using the tools above |
| `debugger` | CC2530 debugging (SmartRF04EB probe, CDB symbols, MCP server) |
| `runtime/inc` | free replacement of the IAR include tree (see "Runtime status") |
| `runtime/lib` | `clib-pli-blxd.r51`, the runtime library (build artefact, gitignored) |
| `runtime/inc/clib` | `limits.h`, `math.h`, `stddef.h`, `stdlib.h`, `string.h`, `sysmac.h` |
| `runtime/tools` | `cc2530_regs.json`, `gen_iocc2530.py` (generator of `ioCC2530.h`), `io_syntax_notes.md`, `README.md` |
| `runtime/tests` | `check_io.py`, `asm/test_asm_headers.py`, `clib/test_clib_headers.py`, `io/test_iocc2530.py` |
| `runtime/src` | the twelve accepted runtime modules (C and assembly) |
| `runtime/build.sh` | repeatable C/assembly build and `xlink --make-lib` packaging |
| `runtime/CONTRATTI.md` | ABI and functional contracts of the runtime routines |

## Build

    for d in a8051 icc8051-2 xlink; do (cd $d/app && cargo build --release); done

## GenericApp

    cmake -S genericapp-cmake -B build -DZSTACK_ROOT="/path/to/Z-Stack 3.0.2" -DTOOLS_DIR=<dir with the three binaries>
    cmake --build build

What a GenericApp build needs:

* the Z-Stack 3.0.2 SDK (Texas Instruments), passed with `-DZSTACK_ROOT`. It is the only
  external dependency: download the Z-Stack 3.0.2 installer for CC2530 from TI and pass the SDK
  root, the directory that contains `Components/` and `Projects/`;
* the three tools of this repository, installed in `bin/` (`for d in a8051 icc8051-2 xlink; do
  (cd $d/app && cargo build --release); done`) or passed with `-DTOOLS_DIR=<dir with the three
  binaries>`. In this published copy `bin/` is not populated, so `-DTOOLS_DIR=` is normally
  required;
* the free runtime library `runtime/lib/clib-pli-blxd.r51`, a build artefact produced by
  `runtime/build.sh` (gitignored, so it must be built once before configuring). CMake stops
  with a clear error when it is missing.

No IAR file is needed: `runtime/` replaces the whole `8051/` tree (headers, the banked call
support and the CLib library). The runtime is selected with `-DRUNTIME=`:

* `RUNTIME=free` (default) uses `runtime/inc`, `runtime/src/banked_cc2530.s51` and
  `runtime/lib/clib-pli-blxd.r51`; no path under `8051/` is referenced.
* `RUNTIME=iar` uses a local IAR installation for comparisons, passed with
  `-DIAR_HOME=<IAR 8051 root>` (default `<repo>/../8051`): `${IAR_HOME}/inc`,
  `${IAR_HOME}/src/lib/iar_banked_code_support.s51` and
  `${IAR_HOME}/lib/clib/cl-pli-blxd-1e16x01.r51`.

With `RUNTIME=iar` the link adds the IAR aliases `-e?BCALL_FF=?BCALL -e?BRET_FF=?BRET
-e?BDISPATCH_FF=?BDISPATCH`; with `RUNTIME=free` they are not emitted, because
`banked_cc2530.s51` exports the un-suffixed names the code refers to.

The runtime is a **rewrite from the ABI measured** on the IAR toolchain and on the reference
build, not a copy. No IAR text or binary is in this repository. Where the ABI fixes every
instruction of a leaf routine, its machine code necessarily coincides with the IAR CLib; that
identity is accepted (decision of 2026-12-07) and is stated here explicitly. The differential tests check the measured contract, not originality.

## Runtime status

The headers, their CMake include path and the runtime library are complete and verified: twelve accepted modules are packaged by `runtime/build.sh`.
Everything in `runtime/` is a rewrite from the measured ABI: no IAR text or binary is in this
repository, and `8051/` is not included. Where the ABI forces it, the machine code of the leaf
routines coincides with the IAR CLib; that identity is accepted (decision of 2026-12-07) and
declared in the GenericApp section above.

What exists:

* `runtime/inc/clib/{limits,math,stddef,stdlib,string,sysmac}.h` — C standard headers, written
  from the standard and from the ABI measured on `icc8051`.
* `runtime/inc/ioCC2530.h` — 646 lines, 554 symbols: 130 SFRs (12 of them bit-addressable, in an
  anonymous union), 96 bits, 296 XREG definitions (270 register names plus 26 `_NA_*` mirrors of
  CPU-internal SFRs), 9 PXREG, 5 `*_SZ` block sizes, 18 `*_VECTOR` interrupt vectors. The 173
  symbols the GenericApp build requires are all defined.
* `runtime/inc/iar_common.h` (29 lines) — the name the Z-Stack assembler sources include; it pulls
  in `ach_check_symbols.h` (86 lines) and `ach_cfi.h` (118 lines).
* `runtime/tools/` — the register description, the generator and the notes on the declaration
  syntax `icc8051` accepts.
* `runtime/src/string.c` — C89 implementations of `memset`, `strcpy`, `strcat` and `strlen`,
  verified with 236 simulator checks, including production-flag compilation and a link map that
  confirms calls resolve to the new module.
* `runtime/src/*.s51` — the eleven assembly modules of the library: `long_compare`,
  `long_addsub`, `long_logic`, `xload_xstore`, `short_div_shift`, `long_mul_div`, `move_long8`,
  `switch_dispatch`, `banked_cc2530` (the banked call helpers replacing
  `iar_banked_code_support.s51`), `xdata_stack` and `startup_cc2530`. Each passed a differential
  test against the IAR CLib (result and post-call register/state image) before entering the
  library manifest. `CSTARTUP` and `VIRTUAL_REGISTERS` are not part of the runtime: they come
  from Z-Stack's own `chipcon_cstartup.s51`, which GenericApp already assembles.

Build the runtime library with:

    runtime/build.sh

`ICC8051`, `ICC8051_A8051` and `XLINK` select the tools (default: the repository's `bin/`
directory); `RUNTIME_BUILD_DIR` and `RUNTIME_LIB` override the output paths. Objects go to
`runtime/build/`, the library to `runtime/lib/clib-pli-blxd.r51`. The script builds an explicit
manifest of the twelve accepted modules listed above, so unverified sources are excluded. The
library is a build artefact (gitignored) and replaces the IAR CLib for GenericApp.

`ioCC2530.h` is generated from `runtime/tools/cc2530_regs.json` (data from the CC2530 datasheet
SWRU191D, names cross-checked against the reference header), not edited by hand:

    python3 runtime/tools/gen_iocc2530.py            # rewrites runtime/inc/ioCC2530.h
    python3 runtime/tools/gen_iocc2530.py --check    # report only

Tests:

    python3 runtime/tests/check_io.py               # static checks on ioCC2530.h and its JSON
    python3 runtime/tests/asm/test_asm_headers.py   # differential, assembler headers
    python3 runtime/tests/clib/test_clib_headers.py # selftest + differential, clib headers
    python3 runtime/tests/io/test_iocc2530.py       # differential, ioCC2530.h
    runtime/tests/runtime/run_string_tests.sh       # build, link and simulator tests
    python3 runtime/tests/runtime/<name>_test.py    # differential, one per assembly module

The differential tests need the toolchain binaries, the Z-Stack SDK and an IAR include tree
(paths come from the environment variables documented in each script); they are skipped, loudly,
when one of them is missing.

Results measured on 2026-12-07:

| Test | Result |
|---|---|
| `check_io.py` | 24 checks, 0 failures |
| `asm/test_asm_headers.py` | 9 units (3 assembler modules x 3 configurations), 9/9 objects equal to the ones built with the IAR headers and 9/9 equal to the baseline objects |
| `io/test_iocc2530.py` | 492 units (82 modules x 3 configurations x 2 flag sets), 0 diagnostics, 492/492 listings and 492/492 objects identical to the baseline |
| `clib/test_clib_headers.py` | selftest ok; 486/492 listings identical, the 6 differing units are all `OSAL_Memory` (the four unused heap wrappers the IAR `stdlib.h` emitted are no longer emitted); all 486 object pairs whose listings match are identical, 0 failures |
| `runtime/tests/runtime/run_string_tests.sh` | 236 checks, 0 failures in the 8051 simulator; production object linked with 0 errors and 0 warnings |

Each of the eleven assembly modules has its own differential test in `runtime/tests/runtime/`,
comparing the result and the complete post-call state with the IAR CLib.

The three GenericApp configurations link without any IAR file and are checked by `ctest`.
On a CC2530 board (December 2026) the Coordinator formed a network, the Router joined one and
restored it after reset, and the End Device (built with power saving disabled) joined.

## Known limitations

* Hardware validation is partial: End Device sleep/wake was not tested (`POWER_SAVING` is
  disabled in this build) and its reachability was intermittent; radio load with nested
  interrupts was not tested; GenericApp has no On/Off cluster.
* Joining through some routers of the test network failed, also with a firmware built by the IAR
  toolchain; the cause is unknown.
* `icc8051` does not support returning a `struct` by value.
* `a8051/app/tests/compare.ps1` compares with IAR reference objects, which are not distributed;
  `a8051` has no self-contained tests.
* `icc8051-2/app/tools/zstack/proj.sh` needs a `cmds.txt` that is not included.
* Some tests and tools need external paths: set `ZSTACK_ROOT`, and for the comparisons with IAR
  `IAR_INC`, `EXEC_CLIB` and `BASELINE_DIR` (default for the IAR tree: `8051/` in the repository
  root, which is ignored by git).
* GenericApp starts commissioning from a button (SW2). On a board without it, call
  `bdb_StartCommissioning` at the end of `zclGenericApp_Init` in your copy of the SDK.

## License

See [LICENSE](LICENSE). It is based on the MIT License with one extra condition, so it is not
the MIT License and not an OSI-approved open source license.

* Private, personal, study and hobby use: free, nothing to do.
* Commercial use: also free, but you must notify me within 30 days by opening an issue in this
  repository. No reply or approval is needed. This includes using the tools inside a company
  and shipping firmware linked with the runtime library.
