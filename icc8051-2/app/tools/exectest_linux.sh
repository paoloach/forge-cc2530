#!/bin/sh
# Differential execution test on Linux: reference = an earlier build of this compiler
# (EXEC_REF_CC, default ../../../bin/icc8051.ref: the build before the tree rewrites), linked with the portable xlink and CLib, run in sim8051.
# Usage: tools/exectest_linux.sh [exectest options, e.g. --tests tests/exec --fuzz 200]
H=$(cd "$(dirname "$0")/.." && pwd)
R=$(cd "$H/../.." && pwd)
export EXEC_REF_CC="${EXEC_REF_CC:-$R/bin/icc8051.ref}"
export EXEC_XLINK="${EXEC_XLINK:-$R/bin/xlink}"
export EXEC_CLIB="${EXEC_CLIB:-$R/8051/lib/clib/cl-pli-blxd-1e16x01.r51}"
export EXEC_XCL="${EXEC_XCL:-${ZSTACK_ROOT}/Projects/zstack/Tools/CC2530DB/f8w2530.xcl}"
export ICC8051_INC="${ICC8051_INC:-$R/8051/inc}"
export ICC8051_A8051="${ICC8051_A8051:-$R/bin/a8051}"
exec "$H/target/exectest" --new "$H/target/release/icc8051" --work "${EXEC_WORK:-/tmp/icc_exectest}" "$@"
