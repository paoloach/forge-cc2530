#!/bin/sh
# proj.sh <outdir>: compile the 82 GenericApp CoordinatorEB modules with the compiler under test
# (NEWCC, default target/release/icc8051), listings in <outdir>, and print the module code total
# next to IAR's (List_orig). Command lines in cmds.txt come from the genericapp-cmake build
# (it needs build/icc8051.opts there: run cmake once).
T=$(cd "$(dirname "$0")" && pwd)
O="${ZSTACK_ROOT}/Projects/zstack/HomeAutomation/GenericApp/CC2530DB/List_orig"
NEW="${NEWCC:-$T/../../target/release/icc8051}"
export ICC8051_A8051="${ICC8051_A8051:-$T/../../../../bin/a8051}"
D=$1; rm -rf "$D"; mkdir -p "$D"
while read -r c; do src=$(echo "$c" | sed 's/^[^"]*"\([^"]*\)".*/\1/'); n=$(basename "$src" .c)
  c2=$(echo "$c" | sed "s|^[^ ]*icc8051 |$NEW |; s| -o [^ ]*| -lA $D -lC $D -o $D/$n.r51|")
  eval "$c2" >/dev/null 2>&1 || echo "FAIL $n"
done < "$T/cmds.txt"
python3 "$T/cmp.py" "$O" "$D" | head -1
