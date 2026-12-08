#!/bin/sh
# cc1.sh <compiler> <file.c> <outdir>: compile with the GenericApp options, listing in outdir
mkdir -p "$3"
T=$(cd "$(dirname "$0")" && pwd)
ICC8051_INC=$T/../../../../8051/inc ICC8051_A8051=$T/../../../../bin/a8051 \
"$1" "$2" --silent --code_model banked --data_model large --calling_convention xdata_reentrant --core=plain --dptr=16,1 --place_constants=data_rom --nr_virtual_regs 16 -Ohz -e --debug -lA "$3" -lC "$3" -o "$3/$(basename "$2" .c).r51"
