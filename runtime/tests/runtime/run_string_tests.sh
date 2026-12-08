#!/bin/sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
CC=${ICC8051:-/tmp/cc8051-baseline-tools/icc8051/release/icc8051}
A8051=${ICC8051_A8051:-/tmp/cc8051-baseline-tools/a8051/release/a8051}
XLINK=${EXEC_XLINK:-/tmp/cc8051-baseline-tools/xlink/release/xlink}
CLIB=${EXEC_CLIB:-$(cd "$(dirname "$0")/../../.." && pwd)/8051/lib/clib/cl-pli-blxd-1e16x01.r51}
XCL=${EXEC_XCL:-$HOME/Z-Stack 3.0.2/Projects/zstack/Tools/CC2530DB/f8w2530.xcl}
WORK=$(mktemp -d "${TMPDIR:-/tmp}/cc8051-runtime-string.XXXXXX")
trap 'rm -rf "$WORK"' EXIT HUP INT TERM

rustc --edition 2021 -O "$ROOT/icc8051-2/app/tools/exectest.rs" -o "$WORK/exectest"
mkdir -p "$WORK/run"
ln -s "$ROOT/runtime/tests/runtime/include/stdio.h" "$WORK/run/stdio.h"
ln -s "$ROOT"/runtime/inc/clib/*.h "$WORK/run/"

export EXEC_REF_CC="$CC"
export EXEC_XLINK="$XLINK"
export EXEC_CLIB="$CLIB"
export EXEC_XCL="$XCL"
export ICC8051_A8051="$A8051"

"$WORK/exectest" --new "$CC" --tests "$ROOT/runtime/tests/runtime" \
  --work "$WORK/run" --only string

mkdir -p "$WORK/runtime"
"$CC" "$ROOT/runtime/src/string.c" --silent \
  -I "$ROOT/runtime/inc" -I "$ROOT/runtime/inc/clib" \
  --code_model banked --data_model large \
  --calling_convention xdata_reentrant --core=plain --dptr=16,1 \
  --place_constants=data_rom --nr_virtual_regs 16 -e -Ohz --debug \
  -lA "$WORK/runtime/string.s51" -o "$WORK/runtime/string.r51"

sed "2s|.*|\"$WORK/runtime/string.r51\"|" \
  "$WORK/run/string/new/link.xcl" > "$WORK/run/string/new/production.xcl"
"$XLINK" -f "$WORK/run/string/new/production.xcl" \
  -l "$WORK/run/string/new/production.map"
rustc --edition 2021 -O "$ROOT/runtime/tests/runtime/sim_hex.rs" -o "$WORK/sim_hex"
SIM_OUTPUT=$("$WORK/sim_hex" "$WORK/run/string/new/code.hex" \
  "$WORK/run/string/new/xdata.hex")
printf '%s\n' "$SIM_OUTPUT"
EXPECTED='00ec 0000 
END'
[ "$SIM_OUTPUT" = "$EXPECTED" ]
