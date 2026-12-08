# runtime/tools

## `cc2530_regs.json`

Machine-readable description of the CC2530 register map: special function
registers, the bits of the bit-addressable ones, the registers that exist only
in XDATA, the pointers to XDATA blocks with their sizes, the interrupt
vectors, and the CPU-internal SFRs that have no XDATA mirror.  It also carries
the list `required`, i.e. the symbols the GenericApp build needs.

Provenance of the data:

* names, addresses, bit positions and block sizes come from the CC2530
  datasheet (SWRU191D), register overview and per-peripheral descriptions;
* the symbol spelling was cross-checked against the register map shipped with
  the reference IAR toolchain, so that existing CC2530 sources keep compiling;
  nothing of that header is reproduced in the JSON or in the generated header;
* the `note` fields are our own descriptions, in Italian, taken from the
  datasheet register summaries.

The scripts that produced the JSON are **not** part of this repository: they
read the datasheet text and the reference header, and the reference header is
not redistributable here.  The JSON is the input of record; edit it by hand
(or regenerate it elsewhere) and keep it sorted as it is now.

## `gen_iocc2530.py`

Writes `runtime/inc/ioCC2530.h` from `cc2530_regs.json`.

```
python3 runtime/tools/gen_iocc2530.py                # default paths
python3 runtime/tools/gen_iocc2530.py --json X --out Y
python3 runtime/tools/gen_iocc2530.py --check        # report only
```

The output is deterministic: the same JSON always gives a byte-identical
header.  The script aborts if a name would be defined twice or if a symbol of
`required` is missing, and it renames an XDATA register whose name is already
taken by an SFR by prefixing it with `XX_`.

The declaration forms it emits, and why they are the ones used, are described
in `io_syntax_notes.md`.

## `io_syntax_notes.md`

Measured syntax of `icc8051` for SFR, bit and XDATA register declarations,
with the experiments behind each statement.
