#!/usr/bin/env python3
"""Static checks for runtime/inc/ioCC2530.h.

No compiler is involved: the header is parsed and compared with the register
description it was generated from, the generator is re-run to prove the
committed file is reproducible, and -- when a reference IAR installation is
available -- names and addresses are compared with the reference header.
Nothing of the reference header is copied anywhere: only the names, the
numeric addresses and the set of comment lines are read, and the comment
comparison exists precisely to prove that no comment line is shared.

Checks
------
  file          the header is pure ASCII, has no CR, ends with a newline, and
                carries the include guard exactly once
  parse         every declaration is one of the forms the generator emits;
                nothing is left over, and no name is defined twice
  json          every entry of runtime/tools/cc2530_regs.json is defined with
                the same address / width / bit position, and the header
                defines no symbol that the JSON does not describe
  required      every symbol of the JSON "required" list is defined, and the
                symbols of "required_but_not_defined_by_iocc2530" are not
  determinism   regenerating the header with runtime/tools/gen_iocc2530.py
                gives a byte-identical file
  iar           (informative, skipped without an IAR installation) names and
                addresses against the reference ioCC2530.h; the documented
                gaps are reported but do not fail
  licence       no comment line of the generated header coincides with a
                comment line of the reference header

Environment (all optional, defaults shown):

  IO_HEADER       <repo>/runtime/inc/ioCC2530.h
  IO_JSON         <repo>/runtime/tools/cc2530_regs.json
  IAR_IO_HEADER   <IAR_INC>/ioCC2530.h
  IAR_INC         <repo>/8051/inc

Usage:
    python3 runtime/tests/check_io.py
"""

import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))

HEADER = os.environ.get("IO_HEADER") or os.path.join(
    REPO, "runtime", "inc", "ioCC2530.h")
JSON_PATH = os.environ.get("IO_JSON") or os.path.join(
    REPO, "runtime", "tools", "cc2530_regs.json")
GENERATOR = os.path.join(REPO, "runtime", "tools", "gen_iocc2530.py")

DEFAULT_IAR_INC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "8051", "inc")


def iar_header_path():
    """The reference header, or None when no IAR installation is around."""
    candidates = []
    if os.environ.get("IAR_IO_HEADER"):
        candidates.append(os.environ["IAR_IO_HEADER"])
    if os.environ.get("IAR_INC"):
        candidates.append(os.path.join(os.environ["IAR_INC"], "ioCC2530.h"))
    candidates.append(os.path.join(DEFAULT_IAR_INC, "ioCC2530.h"))
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


# --------------------------------------------------------------------------
# what the header is allowed to contain beyond the JSON
# --------------------------------------------------------------------------

GUARD = "IOCC2530_H"
COLLISION_PREFIX = "XX_"
ALLOWED_MACROS = {"XREG", "PXREG"}

# Documented gaps against the reference header (see runtime/tools/README.md
# and runtime/tools/io_syntax_notes.md).  They are reported, never failed.
IAR_RESERVED_RE = re.compile(r"^_XREG[0-9A-Fa-f]{4}$")
IAR_ONLY_MACROS = {"SFR", "SFRBIT", "SBIT", "VECT"}
DOCUMENTED_ADDRESS_GAPS = {"_NA_SFRB0"}

WIDTHS = {"unsigned char": 8, "unsigned short": 16, "unsigned int": 16}


# --------------------------------------------------------------------------
# reporting

class Report:
    def __init__(self):
        self.checks = 0
        self.failures = []
        self.skipped = []

    def ok(self, msg):
        self.checks += 1
        print("  ok:   " + msg)

    def fail(self, msg):
        self.checks += 1
        self.failures.append(msg)
        print("  FAIL: " + msg)

    def info(self, msg):
        print("  info: " + msg)

    def skip(self, msg):
        self.skipped.append(msg)
        print("  SKIPPED: " + msg)

    def verdict(self, ok, msg, detail=None):
        if ok:
            self.ok(msg)
        else:
            self.fail(msg + ("" if not detail else " -- " + detail))


# --------------------------------------------------------------------------
# parsing of the generated header

def strip_comments(text):
    """Remove /* */ and // comments, keeping the line structure."""
    text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"),
                  text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    return text


def comment_lines(text):
    """The normalised text of every comment line of a file."""
    out = []
    for block in re.findall(r"/\*(.*?)\*/", text, flags=re.S):
        for line in block.splitlines():
            line = line.strip()
            line = re.sub(r"^\*+", "", line).strip()
            if len(line) >= 4:
                out.append(line)
    for line in re.findall(r"//([^\n]*)", text):
        line = line.strip()
        if len(line) >= 4:
            out.append(line)
    return out


def logical_lines(text):
    """Preprocessor lines with their continuations joined."""
    lines, buf = [], ""
    for raw in text.splitlines():
        stripped = raw.rstrip()
        if stripped.endswith("\\"):
            buf += stripped[:-1] + " "
            continue
        lines.append(buf + raw)
        buf = ""
    if buf:
        lines.append(buf)
    return lines


class Definition:
    __slots__ = ("name", "kind", "value", "extra")

    def __init__(self, name, kind, value=None, extra=None):
        self.name = name
        self.kind = kind
        self.value = value
        self.extra = extra

    def __repr__(self):
        return "Definition(%r, %r, %r)" % (self.name, self.kind, self.value)


PLAIN_SFR_RE = re.compile(
    r"__sfr\s+__no_init\s+volatile\s+(unsigned char|unsigned short|unsigned int)"
    r"\s+(\w+)\s*@\s*(0x[0-9A-Fa-f]+)\s*;")
UNION_SFR_RE = re.compile(
    r"__sfr\s+__no_init\s+volatile\s+union\s*\{(.*?)\}\s*@\s*(0x[0-9A-Fa-f]+)\s*;",
    re.S)
BYTE_MEMBER_RE = re.compile(r"unsigned\s+char\s+(\w+)\s*;")
BIT_FIELD_RE = re.compile(r"unsigned\s+char\s+(\w+)\s*:\s*(\d+)\s*;")
DEFINE_RE = re.compile(r"^\s*#\s*define\s+(\w+)(\()?")
XREG_BODY_RE = re.compile(r"^(XREG|PXREG)\s*\(\s*(0x[0-9A-Fa-f]+)\s*\)$")
INT_BODY_RE = re.compile(r"^(0x[0-9A-Fa-f]+|\d+)$")
VECTOR_RE = re.compile(
    r"#\s*define\s+(\w+)\s+(0x[0-9A-Fa-f]+)\s*/\*\s*interrupt\s+(\d+)\s*\*/")


def parse_header(text):
    """Return (definitions, leftovers, problems).

    definitions  list of Definition, in file order
    leftovers    the text left after every recognised construct is removed
    problems     strings describing what could not be understood
    """
    defs = []
    problems = []
    code = strip_comments(text)

    for match in PLAIN_SFR_RE.finditer(code):
        ctype, name, addr = match.groups()
        defs.append(Definition(name, "sfr", int(addr, 16), WIDTHS[ctype]))
    code = PLAIN_SFR_RE.sub("", code)

    for match in UNION_SFR_RE.finditer(code):
        body, addr = match.group(1), int(match.group(2), 16)
        byte = BYTE_MEMBER_RE.search(body)
        if byte is None:
            problems.append("union at 0x%02X has no byte member" % addr)
            continue
        reg = byte.group(1)
        defs.append(Definition(reg, "sfr", addr, 8))
        fields = BIT_FIELD_RE.findall(body)
        if len(fields) != 8:
            problems.append("union %s has %d bit fields, expected 8"
                            % (reg, len(fields)))
        for position, (bit_name, width) in enumerate(fields):
            if int(width) != 1:
                problems.append("bit %s of %s is %s bits wide"
                                % (bit_name, reg, width))
            defs.append(Definition(bit_name, "bit", reg, position))
    code = UNION_SFR_RE.sub("", code)

    vector_numbers = {m.group(1): int(m.group(3)) for m in VECTOR_RE.finditer(text)}

    consumed = set()
    for line in logical_lines(code):
        match = DEFINE_RE.match(line)
        if not match:
            continue
        name, fnlike = match.group(1), match.group(2)
        body = line[match.end(2) if fnlike else match.end(1):].strip()
        consumed.add(line.strip())
        if fnlike:
            defs.append(Definition(name, "macro"))
            continue
        if not body:
            defs.append(Definition(name, "guard"))
            continue
        xreg = XREG_BODY_RE.match(body)
        if xreg:
            kind = "xreg" if xreg.group(1) == "XREG" else "pxreg"
            defs.append(Definition(name, kind, int(xreg.group(2), 16)))
            continue
        if INT_BODY_RE.match(body):
            value = int(body, 16) if body.startswith("0x") else int(body)
            if name.endswith("_SZ"):
                defs.append(Definition(name, "size", value))
            elif name in vector_numbers:
                defs.append(Definition(name, "vector", value,
                                       vector_numbers[name]))
            else:
                defs.append(Definition(name, "const", value))
            continue
        defs.append(Definition(name, "unknown", body))
        problems.append("definition of %s has an unexpected body: %r"
                        % (name, body))

    # what is left must be the include guard and nothing else
    leftovers = []
    for line in logical_lines(code):
        line = line.strip()
        if not line or line in consumed:
            continue
        if line in ("#ifndef %s" % GUARD, "#endif"):
            continue
        leftovers.append(line)

    return defs, leftovers, problems


# --------------------------------------------------------------------------
# parsing of the reference (IAR) header: names and addresses only

def parse_iar_header(text):
    """Name/address model of the reference header (no text is kept)."""
    code = strip_comments(text)
    model = {"sfr": {}, "bit": {}, "xreg": {}, "pxreg": {}, "vector": {},
             "size": {}, "macros": set()}

    for match in re.finditer(
            r"\bSFRBIT\s*\(\s*([A-Za-z_]\w*)\s*,\s*(0x[0-9A-Fa-f]+)\s*,"
            r"\s*([^)]*?)\s*\)", code, re.S):
        name, addr, bits = match.group(1), int(match.group(2), 16), match.group(3)
        names = [b.strip() for b in bits.split(",")]
        if len(names) != 8:
            continue
        model["sfr"][name] = addr
        # the macro takes the bits from bit 7 down to bit 0
        for position, bit_name in enumerate(reversed(names)):
            model["bit"][bit_name] = (name, position)

    for match in re.finditer(
            r"\bSFR\s*\(\s*([A-Za-z_]\w*)\s*,\s*(0x[0-9A-Fa-f]+)\s*\)", code):
        model["sfr"][match.group(1)] = int(match.group(2), 16)

    for line in logical_lines(code):
        match = DEFINE_RE.match(line)
        if not match:
            continue
        name, fnlike = match.group(1), match.group(2)
        body = line[match.end(2) if fnlike else match.end(1):].strip()
        if fnlike:
            model["macros"].add(name)
            continue
        xreg = re.match(r"^(XREG|PXREG)\s*\(\s*(0x[0-9A-Fa-f]+)\s*\)$", body)
        if xreg:
            kind = "xreg" if xreg.group(1) == "XREG" else "pxreg"
            model[kind][name] = int(xreg.group(2), 16)
            continue
        vect = re.match(r"^VECT\s*\(\s*(\d+)\s*,\s*(0x[0-9A-Fa-f]+)\s*\)$", body)
        if vect:
            model["vector"][name] = (int(vect.group(1)), int(vect.group(2), 16))
            continue
        size = re.match(r"^(\d+)$", body)
        if size and name.endswith("_SZ"):
            model["size"][name] = int(size.group(1))
    return model


# --------------------------------------------------------------------------
# checks

def check_file(report, raw, text):
    print("file")
    report.verdict(os.path.isfile(HEADER), "%s exists" % HEADER)
    bad = sorted({b for b in raw if b > 0x7F})
    report.verdict(not bad,
                   "header is pure ASCII (%d bytes)" % len(raw),
                   "non-ASCII bytes %s" % bad[:8])
    report.verdict(b"\r" not in raw, "header has no CR (LF line endings only)")
    report.verdict(raw.endswith(b"\n"), "header ends with a newline")
    guards = [d for d in parse_header(text)[0] if d.kind == "guard"]
    report.verdict(len(guards) == 1 and guards[0].name == GUARD,
                   "include guard %s defined exactly once" % GUARD,
                   "found %s" % [g.name for g in guards])


def check_parse(report, defs, leftovers, problems):
    print("parse")
    kinds = {}
    for d in defs:
        kinds[d.kind] = kinds.get(d.kind, 0) + 1
    report.info("definitions: " + ", ".join(
        "%s %d" % (k, kinds[k]) for k in sorted(kinds)))
    report.verdict(not problems,
                   "every declaration has a form the generator emits",
                   "; ".join(problems[:5]))
    report.verdict(not leftovers,
                   "nothing outside the recognised declarations",
                   "; ".join(leftovers[:5]))

    seen = {}
    dups = []
    for d in defs:
        if d.name in seen:
            dups.append("%s (%s and %s)" % (d.name, seen[d.name], d.kind))
        else:
            seen[d.name] = d.kind
    report.verdict(not dups,
                   "%d names, none defined twice" % len(seen),
                   "; ".join(dups[:8]))
    unknown = [d.name for d in defs if d.kind in ("unknown", "const")]
    report.verdict(not unknown,
                   "no definition outside the SFR/bit/XREG/PXREG/size/vector "
                   "forms", ", ".join(unknown[:8]))
    return seen, kinds


def expected_xreg(data):
    """JSON xreg entries mapped to the symbols the generator emits.

    An XDATA register whose name is already taken by an SFR is emitted with
    the ``XX_`` prefix; the JSON also lists that prefixed alias for the timer 1
    channels, and the two entries describe one register, so a single
    definition is expected.
    """
    taken = set()
    taken |= {v["name"] for v in data["vectors"]}
    taken |= {s["name"] for s in data["sfr"]}
    taken |= {b["name"] for b in data["bits"]}

    expected = {}
    renamed = []
    aliases = 0
    for entry in data["xreg"]:
        name = entry["name"]
        addr = int(entry["addr"], 16)
        symbol = name
        if name in taken:
            symbol = COLLISION_PREFIX + name
            renamed.append(symbol)
        if symbol in expected:
            if expected[symbol] != addr:
                raise SystemExit("JSON: %s at two addresses" % symbol)
            aliases += 1
            continue
        expected[symbol] = addr
    return expected, renamed, aliases


def check_json(report, data, defs):
    print("json")
    by_kind = {}
    for d in defs:
        by_kind.setdefault(d.kind, {})[d.name] = d

    # --- SFR: address and width
    problems = []
    for entry in data["sfr"]:
        name, addr = entry["name"], int(entry["addr"], 16)
        width = entry.get("width", 8)
        got = by_kind.get("sfr", {}).get(name)
        if got is None:
            problems.append("%s missing" % name)
        elif got.value != addr or got.extra != width:
            problems.append("%s at 0x%02X/%d bits, JSON says 0x%02X/%d"
                            % (name, got.value, got.extra, addr, width))
    report.verdict(not problems,
                   "%d/%d SFRs defined with the JSON address and width"
                   % (len(data["sfr"]) - len(problems), len(data["sfr"])),
                   "; ".join(problems[:8]))

    # --- bits: owner and position
    problems = []
    for entry in data["bits"]:
        name = entry["name"]
        got = by_kind.get("bit", {}).get(name)
        if got is None:
            problems.append("%s missing" % name)
        elif got.value != entry["sfr"] or got.extra != entry["bit"]:
            problems.append("%s is %s.%d, JSON says %s.%d"
                            % (name, got.value, got.extra,
                               entry["sfr"], entry["bit"]))
    report.verdict(not problems,
                   "%d/%d bits defined on the right SFR at the right position"
                   % (len(data["bits"]) - len(problems), len(data["bits"])),
                   "; ".join(problems[:8]))

    # --- XREG
    expected, renamed, aliases = expected_xreg(data)
    header_xreg = by_kind.get("xreg", {})
    problems = []
    for symbol, addr in sorted(expected.items()):
        got = header_xreg.get(symbol)
        if got is None:
            problems.append("%s missing" % symbol)
        elif got.value != addr:
            problems.append("%s at 0x%04X, JSON says 0x%04X"
                            % (symbol, got.value, addr))
    report.verdict(not problems,
                   "%d JSON XREG entries covered by %d definitions "
                   "(%d renamed XX_ for an SFR name clash, %d alias entries)"
                   % (len(data["xreg"]), len(expected), len(renamed), aliases),
                   "; ".join(problems[:8]))

    # --- xdata_not_available (also emitted as XREG)
    problems = []
    for entry in data["xdata_not_available"]:
        name, addr = entry["name"], int(entry["addr"], 16)
        got = header_xreg.get(name)
        if got is None:
            problems.append("%s missing" % name)
        elif got.value != addr:
            problems.append("%s at 0x%04X, JSON says 0x%04X"
                            % (name, got.value, addr))
    report.verdict(not problems,
                   "%d/%d CPU-internal SFR mirrors defined at the JSON address"
                   % (len(data["xdata_not_available"]) - len(problems),
                      len(data["xdata_not_available"])),
                   "; ".join(problems[:8]))

    # --- PXREG
    problems = []
    for entry in data["pxreg"]:
        name, addr = entry["name"], int(entry["addr"], 16)
        got = by_kind.get("pxreg", {}).get(name)
        if got is None:
            problems.append("%s missing" % name)
        elif got.value != addr:
            problems.append("%s at 0x%04X, JSON says 0x%04X"
                            % (name, got.value, addr))
    report.verdict(not problems,
                   "%d/%d XDATA block pointers defined at the JSON address"
                   % (len(data["pxreg"]) - len(problems), len(data["pxreg"])),
                   "; ".join(problems[:8]))

    # --- sizes
    problems = []
    for entry in data["sizes"]:
        name, value = entry["name"], entry["value"]
        got = by_kind.get("size", {}).get(name)
        if got is None:
            problems.append("%s missing" % name)
        elif got.value != value:
            problems.append("%s is %d, JSON says %d" % (name, got.value, value))
    report.verdict(not problems,
                   "%d/%d block sizes defined with the JSON value"
                   % (len(data["sizes"]) - len(problems), len(data["sizes"])),
                   "; ".join(problems[:8]))

    # --- vectors
    problems = []
    for entry in data["vectors"]:
        name, addr = entry["name"], int(entry["addr"], 16)
        got = by_kind.get("vector", {}).get(name)
        if got is None:
            problems.append("%s missing" % name)
        elif got.value != addr or got.extra != entry["num"]:
            problems.append("%s is 0x%02X interrupt %s, JSON says 0x%02X "
                            "interrupt %d" % (name, got.value, got.extra,
                                              addr, entry["num"]))
    report.verdict(not problems,
                   "%d/%d interrupt vectors defined with the JSON address and "
                   "number" % (len(data["vectors"]) - len(problems),
                               len(data["vectors"])),
                   "; ".join(problems[:8]))

    # --- nothing in the header that the JSON does not describe
    described = set()
    described |= {s["name"] for s in data["sfr"]}
    described |= {b["name"] for b in data["bits"]}
    described |= set(expected)
    described |= {p["name"] for p in data["pxreg"]}
    described |= {s["name"] for s in data["sizes"]}
    described |= {v["name"] for v in data["vectors"]}
    described |= {e["name"] for e in data["xdata_not_available"]}
    extra = []
    for d in defs:
        if d.name in described or d.name in ALLOWED_MACROS or d.name == GUARD:
            continue
        # the documented exception: an XREG renamed because an SFR owns the name
        if (d.name.startswith(COLLISION_PREFIX)
                and d.name[len(COLLISION_PREFIX):] in described):
            continue
        extra.append("%s (%s)" % (d.name, d.kind))
    report.verdict(not extra,
                   "the header defines nothing the JSON does not describe",
                   ", ".join(extra[:8]))
    return expected


def check_required(report, data, defined):
    print("required")
    missing = [n for n in data.get("required", []) if n not in defined]
    report.verdict(not missing,
                   "%d/%d required symbols are defined"
                   % (len(data.get("required", [])) - len(missing),
                      len(data.get("required", []))),
                   ", ".join(missing[:10]))
    documented = data.get("required_but_not_defined_by_iocc2530", [])
    present = [n for n in documented if n in defined]
    if documented:
        report.verdict(not present,
                       "symbols documented as not defined stay undefined: %s"
                       % ", ".join(documented),
                       "defined anyway: %s" % ", ".join(present))


def check_determinism(report):
    print("determinism")
    if not os.path.isfile(GENERATOR):
        report.fail("generator %s not found" % GENERATOR)
        return
    workdir = tempfile.mkdtemp(prefix="check-io-")
    out = os.path.join(workdir, "ioCC2530.h")
    proc = subprocess.run(
        [sys.executable, GENERATOR, "--json", JSON_PATH, "--out", out],
        capture_output=True, text=True)
    if proc.returncode != 0:
        report.fail("gen_iocc2530.py failed: %s"
                    % (proc.stderr or proc.stdout).strip()[:300])
        return
    with open(out, "rb") as fh:
        regenerated = fh.read()
    with open(HEADER, "rb") as fh:
        committed = fh.read()
    if regenerated == committed:
        report.ok("regenerating the header gives a byte-identical file "
                  "(%d bytes)" % len(committed))
        return
    report.fail("the committed header is not what the generator produces "
                "(%d bytes regenerated, %d committed)"
                % (len(regenerated), len(committed)))
    for index, (a, b) in enumerate(zip(committed.splitlines(),
                                       regenerated.splitlines())):
        if a != b:
            report.info("first difference at line %d:\n"
                        "        committed:   %r\n"
                        "        regenerated: %r" % (index + 1, a, b))
            break


def check_iar(report, defs, data):
    print("iar (names and addresses only)")
    path = iar_header_path()
    if path is None:
        report.skip("no reference ioCC2530.h found (set IAR_IO_HEADER or "
                    "IAR_INC): the name/address comparison is not run")
        return None
    report.info("reference header: %s" % path)
    with open(path, encoding="latin-1") as fh:
        iar_text = fh.read()
    model = parse_iar_header(iar_text)
    report.info("reference header: %d SFR, %d bits, %d XREG, %d PXREG, "
                "%d vectors, %d sizes"
                % (len(model["sfr"]), len(model["bit"]), len(model["xreg"]),
                   len(model["pxreg"]), len(model["vector"]),
                   len(model["size"])))

    ours = {}
    for d in defs:
        ours.setdefault(d.kind, {})[d.name] = d

    documented, unexpected = [], []

    def note(kind, name, detail):
        (documented if _documented(kind, name) else unexpected).append(
            "%s %s: %s" % (kind, name, detail))

    # SFR (plain + bit-addressable)
    for name, addr in sorted(model["sfr"].items()):
        got = ours.get("sfr", {}).get(name)
        if got is None:
            note("sfr", name, "in the reference header, not in ours")
        elif got.value != addr:
            note("sfr", name, "reference 0x%02X, ours 0x%02X" % (addr, got.value))
    for name, got in sorted(ours.get("sfr", {}).items()):
        if name not in model["sfr"]:
            note("sfr", name, "in ours, not in the reference header")

    # bits
    for name, (owner, position) in sorted(model["bit"].items()):
        got = ours.get("bit", {}).get(name)
        if got is None:
            note("bit", name, "in the reference header, not in ours")
        elif got.value != owner or got.extra != position:
            note("bit", name, "reference %s.%d, ours %s.%s"
                 % (owner, position, got.value, got.extra))
    for name in sorted(ours.get("bit", {})):
        if name not in model["bit"]:
            note("bit", name, "in ours, not in the reference header")

    # XREG / PXREG (our XREG set includes the CPU-internal mirrors)
    our_xreg = dict(ours.get("xreg", {}))
    for name, addr in sorted(model["xreg"].items()):
        got = our_xreg.get(name)
        if got is None:
            note("xreg", name, "in the reference header, not in ours")
        elif got.value != addr:
            note("xreg", name, "reference 0x%04X, ours 0x%04X"
                 % (addr, got.value))
    for name in sorted(our_xreg):
        if name not in model["xreg"]:
            note("xreg", name, "in ours, not in the reference header")
    for name, addr in sorted(model["pxreg"].items()):
        got = ours.get("pxreg", {}).get(name)
        if got is None:
            note("pxreg", name, "in the reference header, not in ours")
        elif got.value != addr:
            note("pxreg", name, "reference 0x%04X, ours 0x%04X"
                 % (addr, got.value))
    for name in sorted(ours.get("pxreg", {})):
        if name not in model["pxreg"]:
            note("pxreg", name, "in ours, not in the reference header")

    # vectors and sizes
    for name, (num, addr) in sorted(model["vector"].items()):
        got = ours.get("vector", {}).get(name)
        if got is None:
            note("vector", name, "in the reference header, not in ours")
        elif got.value != addr or got.extra != num:
            note("vector", name, "reference 0x%02X interrupt %d, ours 0x%02X "
                 "interrupt %s" % (addr, num, got.value, got.extra))
    for name, value in sorted(model["size"].items()):
        got = ours.get("size", {}).get(name)
        if got is None:
            note("size", name, "in the reference header, not in ours")
        elif got.value != value:
            note("size", name, "reference %d, ours %d" % (value, got.value))

    # macros
    our_macros = {d.name for d in defs if d.kind == "macro"}
    for name in sorted(model["macros"] - our_macros):
        note("macro", name, "defined by the reference header only")
    for name in sorted(our_macros - model["macros"]):
        note("macro", name, "defined by ours only")

    for item in documented:
        report.info("documented gap -- " + item)
    report.info("%d documented gaps, %d unexpected differences"
                % (len(documented), len(unexpected)))
    report.verdict(not unexpected,
                   "names and addresses agree with the reference header "
                   "apart from the documented gaps",
                   "; ".join(unexpected[:10]))
    return iar_text


def _documented(kind, name):
    if kind == "macro" and name in IAR_ONLY_MACROS:
        return True
    if IAR_RESERVED_RE.match(name):
        return True
    if name in DOCUMENTED_ADDRESS_GAPS:
        return True
    return False


def check_licence(report, raw, text, iar_text):
    print("licence")
    report.verdict(all(b < 0x80 for b in raw),
                   "generated header contains no non-ASCII byte")
    report.verdict(b"\r" not in raw,
                   "generated header contains no CR byte")
    if iar_text is None:
        report.skip("no reference header: the comment-line comparison is "
                    "not run")
        return
    ours = set(comment_lines(text))
    theirs = set(comment_lines(iar_text))
    shared = sorted(ours & theirs)
    report.info("%d distinct comment lines in ours, %d in the reference "
                "header" % (len(ours), len(theirs)))
    report.verdict(not shared,
                   "no comment line of the generated header coincides with a "
                   "comment line of the reference header",
                   "shared: %s" % shared[:6])


# --------------------------------------------------------------------------

def main():
    print("header  : %s" % HEADER)
    print("json    : %s" % JSON_PATH)
    print()

    if not os.path.isfile(HEADER):
        print("header not found")
        return 2
    if not os.path.isfile(JSON_PATH):
        print("register description not found")
        return 2

    with open(HEADER, "rb") as fh:
        raw = fh.read()
    text = raw.decode("ascii", errors="replace")
    with open(JSON_PATH, encoding="utf-8") as fh:
        data = json.load(fh)

    report = Report()
    check_file(report, raw, text)
    print()
    defs, leftovers, problems = parse_header(text)
    defined, _ = check_parse(report, defs, leftovers, problems)
    print()
    check_json(report, data, defs)
    print()
    check_required(report, data, defined)
    print()
    check_determinism(report)
    print()
    iar_text = check_iar(report, defs, data)
    print()
    check_licence(report, raw, text, iar_text)
    print()

    for note in report.skipped:
        print("NOTE: " + note)
    print("checks: %d, failures: %d" % (report.checks, len(report.failures)))
    if report.failures:
        print("\n%d FAILURE(S):" % len(report.failures))
        for item in report.failures:
            print("  - " + item)
        return 1
    print("\nAll checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
