#!/usr/bin/env python3
"""Generate ``runtime/inc/ioCC2530.h`` from ``cc2530_regs.json``.

Where the data comes from
-------------------------
``cc2530_regs.json`` (same directory as this script) is the single source of
truth.  It lists, for the Texas Instruments CC2530 (8051 core, 2.4 GHz IEEE
802.15.4 radio, up to 256 kB flash):

``sfr``                  special function registers, direct addresses 0x80-0xFF
``bits``                 the individual bits of the bit-addressable SFRs
``xreg``                 registers mapped only in XDATA (0x6000-0x7FFF)
``pxreg``                pointers to XDATA areas/arrays (base of a block)
``sizes``                sizes in bytes of the blocks behind the ``pxreg``s
``vectors``              interrupt vector names, numbers and addresses
``xdata_not_available``  CPU-internal SFRs that have no XDATA mirror
``required``             symbols the GenericApp build needs (checked here)

Register names, addresses and bit positions are taken from the CC2530
datasheet (SWru191D, "CC2530 Second Generation System-on-Chip Solution for
2.4 GHz IEEE 802.15.4 / ZigBee Applications", register overview and per-
peripheral register descriptions).  The JSON additionally records the symbol
spelling that existing CC2530 sources expect, so names and addresses were
cross-checked against the register map shipped with the reference IAR
toolchain; no text of that header is reproduced here.  The comments emitted
in the generated header are the ``note`` fields of the JSON.

How to regenerate
-----------------
    python3 runtime/tools/gen_iocc2530.py                # default paths
    python3 runtime/tools/gen_iocc2530.py --json X --out Y

The output is deterministic: the same JSON always produces a byte-identical
header (lists are emitted in JSON order, all padding is computed from the
data, no timestamps or host paths are written).

Syntax constraints
------------------
Only declaration forms that ``icc8051`` is known to accept are emitted; they
are documented, with the measurements behind them, in
``runtime/tools/io_syntax_notes.md``:

* a plain 8-bit SFR is ``__sfr __no_init volatile unsigned char N @ addr;``
* a bit-addressable SFR is an *anonymous* union placed at the address, byte
  member first (that member name is what the assembler symbol is derived
  from), followed by an anonymous struct of eight one-bit ``unsigned char``
  fields ordered bit 0 .. bit 7.  The members of an anonymous union object
  declared at file scope are visible as ordinary identifiers, so both the
  register and its bits are used without a prefix;
* an XDATA register is the macro ``XREG(addr)`` indexing a null ``__xdata``
  pointer; a pointer to a register block is ``PXREG(addr)``.  Objects placed
  in XDATA with ``@`` do not produce the same code and are not used;
* union members become global identifiers, so a name may be declared only
  once in the header.  An XDATA register whose name is already taken by an
  SFR is emitted with an ``XX_`` prefix.
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_JSON = os.path.join(HERE, "cc2530_regs.json")
DEFAULT_OUT = os.path.normpath(os.path.join(HERE, "..", "inc", "ioCC2530.h"))

GUARD = "IOCC2530_H"
COLLISION_PREFIX = "XX_"

BANNER = """\
/*
 * ioCC2530.h - register definitions for the Texas Instruments CC2530:
 * an 8051-based system-on-chip with a 2.4 GHz IEEE 802.15.4 radio and up to
 * 256 kB of flash.
 *
 * GENERATED FILE - do not edit it by hand.
 * Written by runtime/tools/gen_iocc2530.py from runtime/tools/cc2530_regs.json;
 * regenerate with:  python3 runtime/tools/gen_iocc2530.py
 *
 * Names, addresses and bit positions come from the CC2530 datasheet (SWRU191D)
 * as recorded in the JSON, which also carries the symbol spelling expected by
 * existing CC2530 sources.  The comments are the descriptions stored in the
 * JSON.  Declaration forms are the ones icc8051 accepts; see
 * runtime/tools/io_syntax_notes.md.
 */
"""


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def hexs(text):
    """Normalise a JSON address string to an upper-case C literal."""
    value = int(text, 16)
    return "0x%02X" % value if value < 0x100 else "0x%04X" % value


def pad(text, width):
    return text + " " * (width - len(text))


class Emitter:
    """Collects the header lines and the set of names it defines."""

    def __init__(self):
        self.lines = []
        self.defined = {}
        self.address = {}

    def line(self, text=""):
        self.lines.append(text)

    def define(self, name, kind):
        """Record a defined name; refuse to define the same name twice."""
        if name in self.defined:
            raise SystemExit("name %r defined twice (%s and %s)"
                             % (name, self.defined[name], kind))
        self.defined[name] = kind


def emit_macros(out):
    out.line()
    out.line("/* XDATA register access: an index into a null __xdata pointer, and")
    out.line(" * a pointer to a register block.  The two shapes generate different")
    out.line(" * instruction sequences and are not interchangeable. */")
    out.line("#define XREG(addr)   ((unsigned char volatile __xdata *) 0)[addr]")
    out.line("#define PXREG(addr)  ((unsigned char volatile __xdata *) (addr))")


def emit_vectors(out, vectors):
    out.line()
    out.line("/* Interrupt vectors: the address the vector table entry points to. */")
    width = max(len(v["name"]) for v in vectors)
    for vec in vectors:
        out.define(vec["name"], "vector")
        out.line("#define %s %s  /* interrupt %d */"
                 % (pad(vec["name"], width), hexs(vec["addr"]), vec["num"]))


def emit_sfrs(out, sfrs, bits):
    """Plain SFRs, and unions for the SFRs that own bits."""
    bits_by_sfr = {}
    for bit in bits:
        bits_by_sfr.setdefault(bit["sfr"], {})[bit["bit"]] = bit["name"]

    plain = [s for s in sfrs if s["name"] not in bits_by_sfr]
    bitwise = [s for s in sfrs if s["name"] in bits_by_sfr]

    out.line()
    out.line("/* Special function registers, direct addresses 0x80-0xFF. */")

    if plain:
        width = max(len(s["name"]) for s in plain)
        for reg in plain:
            out.define(reg["name"], "sfr")
            out.line("__sfr __no_init volatile unsigned char %s @ %s;  /* %s */"
                     % (pad(reg["name"], width), hexs(reg["addr"]), reg["note"]))

    if bitwise:
        out.line()
        out.line("/* Bit-addressable SFRs: the byte view comes first so that the")
        out.line(" * assembler symbol of the object is derived from the register")
        out.line(" * name, then one one-bit field per bit, bit 0 first.  Every")
        out.line(" * member is a global identifier, hence the unique names. */")
        for reg in bitwise:
            name = reg["name"]
            addr = int(reg["addr"], 16)
            if addr % 8 or addr < 0x80:
                raise SystemExit("SFR %s at %s owns bits but is not "
                                 "bit-addressable" % (name, reg["addr"]))
            fields = bits_by_sfr[name]
            if sorted(fields) != list(range(8)):
                raise SystemExit("SFR %s does not have all eight bits" % name)
            out.define(name, "sfr")
            for index in range(8):
                out.define(fields[index], "bit")
            out.line("__sfr __no_init volatile union {")
            out.line("  unsigned char %s;" % name)
            out.line("  struct {")
            for index in range(8):
                out.line("    unsigned char %s : 1;" % fields[index])
            out.line("  };")
            out.line("} @ %s;  /* %s */" % (hexs(reg["addr"]), reg["note"]))


def emit_xregs(out, xregs):
    """XDATA registers.

    An XDATA register may carry the same name as an SFR (the datasheet maps
    some SFRs a second time in XDATA).  Such an entry is emitted with an
    ``XX_`` prefix, and when the JSON also lists that prefixed alias - as it
    does for the timer 1 channels that exist in both spaces - the two entries
    describe one register and only one definition is written.
    """
    out.line()
    out.line("/* Registers mapped only in XDATA (0x6000-0x7FFF). */")
    width = max(len(x["name"]) for x in xregs)
    renamed = []
    for reg in xregs:
        name = reg["name"]
        addr = hexs(reg["addr"])
        kind = out.defined.get(name)
        if kind == "xreg":
            # The JSON lists this register twice, once under the plain name
            # and once under the prefixed alias; write a single definition.
            if out.address[name] != addr:
                raise SystemExit("%s defined at %s and %s"
                                 % (name, out.address[name], addr))
            continue
        if kind is not None:
            name = COLLISION_PREFIX + name
            renamed.append(name)
            if name in out.defined:
                raise SystemExit("%s is already defined (%s)"
                                 % (name, out.defined[name]))
        out.define(name, "xreg")
        out.address[name] = addr
        out.line("#define %s XREG(%s)  /* %s */"
                 % (pad(name, width), addr, reg["note"]))
    return renamed


def emit_pxregs(out, pxregs):
    out.line()
    out.line("/* Pointers to XDATA register blocks. */")
    width = max(len(p["name"]) for p in pxregs)
    for reg in pxregs:
        out.define(reg["name"], "pxreg")
        out.line("#define %s PXREG(%s)  /* %s */"
                 % (pad(reg["name"], width), hexs(reg["addr"]), reg["note"]))


def emit_sizes(out, sizes):
    out.line()
    out.line("/* Size in bytes of the blocks behind the pointers above. */")
    width = max(len(s["name"]) for s in sizes)
    for size in sizes:
        out.define(size["name"], "size")
        out.line("#define %s %d" % (pad(size["name"], width), size["value"]))


def emit_not_available(out, entries):
    out.line()
    out.line("/* CPU-internal SFRs with no XDATA mirror.  The addresses are the")
    out.line(" * XDATA image of the SFR page; the names say they must not be used. */")
    width = max(len(e["name"]) for e in entries)
    for entry in entries:
        out.define(entry["name"], "xdata_not_available")
        out.line("#define %s XREG(%s)  /* %s */"
                 % (pad(entry["name"], width), hexs(entry["addr"]), entry["note"]))


def build(data):
    out = Emitter()
    out.line(BANNER.rstrip("\n"))
    out.line()
    out.line("#ifndef %s" % GUARD)
    out.line("#define %s" % GUARD)

    emit_macros(out)
    emit_vectors(out, data["vectors"])
    emit_sfrs(out, data["sfr"], data["bits"])
    renamed = emit_xregs(out, data["xreg"])
    emit_pxregs(out, data["pxreg"])
    emit_sizes(out, data["sizes"])
    emit_not_available(out, data["xdata_not_available"])

    out.line()
    out.line("#endif /* %s */" % GUARD)
    return out, renamed


def check_required(data, out):
    """Every symbol the build needs must be defined by the emitted header."""
    missing = [name for name in data.get("required", [])
               if name not in out.defined]
    return missing


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", default=DEFAULT_JSON,
                        help="input register description (default: %(default)s)")
    parser.add_argument("--out", default=DEFAULT_OUT,
                        help="header to write (default: %(default)s)")
    parser.add_argument("--check", action="store_true",
                        help="do not write anything, only report")
    args = parser.parse_args(argv)

    data = load(args.json)
    out, renamed = build(data)

    missing = check_required(data, out)
    if missing:
        raise SystemExit("required symbols not defined: %s" % ", ".join(missing))

    text = "\n".join(out.lines) + "\n"
    if not args.check:
        directory = os.path.dirname(os.path.abspath(args.out))
        if directory and not os.path.isdir(directory):
            os.makedirs(directory)
        with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)

    kinds = {}
    for kind in out.defined.values():
        kinds[kind] = kinds.get(kind, 0) + 1
    print("%s: %d symbols defined" % (args.out, len(out.defined)))
    for kind in ("sfr", "bit", "xreg", "pxreg", "size", "vector",
                 "xdata_not_available"):
        print("  %-22s %d" % (kind, kinds.get(kind, 0)))
    print("  %-22s %d" % ("required present", len(data.get("required", []))))
    if renamed:
        print("  renamed for collision: %s" % ", ".join(renamed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
