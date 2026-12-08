#!/bin/sh
set -eu

RUNTIME_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
REPO_DIR=$(CDPATH= cd -- "$RUNTIME_DIR/.." && pwd)
BUILD_DIR=${RUNTIME_BUILD_DIR:-"$RUNTIME_DIR/build"}
LIB_OUT=${RUNTIME_LIB:-"$RUNTIME_DIR/lib/clib-pli-blxd.r51"}
ICC8051=${ICC8051:-"$REPO_DIR/bin/icc8051"}
ICC8051_A8051=${ICC8051_A8051:-"$REPO_DIR/bin/a8051"}
XLINK=${XLINK:-"$REPO_DIR/bin/xlink"}
export ICC8051_A8051

for tool in "$ICC8051" "$ICC8051_A8051" "$XLINK"; do
    if [ ! -x "$tool" ]; then
        echo "tool not executable: $tool" >&2
        exit 2
    fi
done

mkdir -p "$BUILD_DIR/obj" "$(dirname -- "$LIB_OUT")"
set --

C_SOURCES="string.c"
ASM_SOURCES="long_compare.s51 long_addsub.s51 long_logic.s51 xload_xstore.s51 short_div_shift.s51 long_mul_div.s51 move_long8.s51 switch_dispatch.s51 banked_cc2530.s51 xdata_stack.s51 startup_cc2530.s51"

for name in $C_SOURCES; do
    src="$RUNTIME_DIR/src/$name"
    if [ ! -f "$src" ]; then
        echo "runtime source not found: $src" >&2
        exit 2
    fi
    obj="$BUILD_DIR/obj/${name%.c}.r51"
    "$ICC8051" "$src" --silent \
        -I "$RUNTIME_DIR/inc" -I "$RUNTIME_DIR/inc/clib" \
        --code_model banked --data_model large \
        --calling_convention xdata_reentrant \
        --core=plain --dptr=16,1 --place_constants=data_rom \
        --nr_virtual_regs 16 -Ohz -e -o "$obj"
    set -- "$@" "$obj"
done

for name in $ASM_SOURCES; do
    src="$RUNTIME_DIR/src/$name"
    if [ ! -f "$src" ]; then
        echo "runtime source not found: $src" >&2
        exit 2
    fi
    obj="$BUILD_DIR/obj/${name%.s51}.r51"
    "$ICC8051_A8051" "$src" -S \
        -D__CORE__=1 -D__CODE_MODEL__=2 -D__DATA_MODEL__=2 \
        -D__CALLING_CONVENTION__=4 -D__NUMBER_OF_DPTRS__=1 \
        "-I$RUNTIME_DIR/inc" -o "$obj"
    set -- "$@" "$obj"
done

if [ "$#" -eq 0 ]; then
    echo "no runtime sources in $RUNTIME_DIR/src" >&2
    exit 2
fi

"$XLINK" --make-lib "$LIB_OUT" "$@"
printf '%s\n' "$LIB_OUT"
