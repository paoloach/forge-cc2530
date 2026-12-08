#!/usr/bin/env python3
"""Differential test for the first half of phase 2, group 6 (xdata stack).

The same harness is linked twice: once against the IAR CLib (reference) and
once against runtime/src/xdata_stack.s51 plus runtime/src/move_long8.s51
(candidate).  Each vector executes one call and prints a fixed 151 byte
record (two xdata windows, full post-call state, IDATA windows and the bytes
observed by the ?CALL_IND targets).  The two outputs must match byte for
byte.

Two further checks run on top of the differential comparison:

* an independent Python model recomputes every record of both images from the
  vector alone (final state and the bytes the call wrote in the two xdata
  windows), and
* control mutations are applied to a temporary copy of the module, linked as
  a candidate image and required to change the output, which proves the
  comparison is sensitive to the code under test.
"""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
TESTS = ROOT / "runtime" / "tests" / "runtime"
A8051 = Path(os.environ.get("ICC8051_A8051", "/tmp/cc8051-baseline-tools/a8051/release/a8051"))
XLINK = Path(os.environ.get("EXEC_XLINK", ROOT / "xlink" / "app" / "target" / "release" / "xlink"))
CLIB = Path(os.environ.get("EXEC_CLIB") or Path(__file__).resolve().parents[3] / "8051/lib/clib/cl-pli-blxd-1e16x01.r51")
MODULE = ROOT / "runtime" / "src" / "xdata_stack.s51"
MOVE_MODULE = ROOT / "runtime" / "src" / "move_long8.s51"
BANKED_MODULE = ROOT / "runtime" / "src" / "banked_cc2530.s51"
TEMPLATE = TESTS / "xdata_stack_test.s51"
SIM_SOURCE = TESTS / "xdata_stack_sim.rs"

VECTOR_SIZE = 27
CHUNK = 600
WINDOW = 48
RECORD_BYTES = 151
LINE_CHARS = RECORD_BYTES * 2
OUTPUT_LIMIT = 200_000
MASK = (1 << 64) - 1

# Scope of this test: the exported names of group 6, first half.
SCOPE = [
    "?ALLOC_XSTACK8",
    "?DEALLOC_XSTACK8",
    "?ADD_XSTACK_DISP0_8",
    "?XSTACK_DISP0_8",
    "?XSTACK_DISP100_8",
    "?XSTACK_DISP101_8",
    "?XSTACK_DISP102_8",
    "?XSTACK_DISP103_8",
    "?CALL_IND",
    "?PUSH_XSTACK_I",
    "?PUSH_XSTACK_I_ONE",
    "?PUSH_XSTACK_I_TWO",
    "?PUSH_XSTACK_I_THREE",
    "?PUSH_XSTACK_I_FOUR",
    "?PUSH_XSTACK8_X",
    "?PUSH_XSTACK8_X_ONE",
    "?PUSH_XSTACK8_X_TWO",
    "?PUSH_XSTACK8_X_THREE",
    "?PUSH_XSTACK8_X_FOUR",
]

# Harness labels read from the xlink map, never hard-coded.  The four
# virtual-register/stack symbols are needed by the independent model: their
# addresses select where the harness stores ?V0..?V15, ?VB, ?XSP and
# ?RESET_CODE_BANK inside the shared DATA/IDATA space.
ADDRESS_LABELS = [
    "near_target", "near_return", "bank_relay", "bank_relay_data",
    "bank_target", "bank_return", "vectors",
    "?V0", "?VB", "?XSP", "?RESET_CODE_BANK",
]

# Case ids understood by the harness jump table.
ALLOC, DEALLOC, ADD = 0, 1, 2
DISP0, DISP100, DISP101, DISP102, DISP103 = 3, 4, 5, 6, 7
PUSH_I, PUSH_I_ONE, PUSH_I_TWO, PUSH_I_THREE, PUSH_I_FOUR = 8, 9, 10, 11, 12
PUSH_X, PUSH_X_ONE, PUSH_X_TWO, PUSH_X_THREE, PUSH_X_FOUR = 13, 14, 15, 16, 17
CALL_NEAR, CALL_BANK = 18, 19
SEQ = 20
CASE_COUNT = 21

PUSH_I_CASES = {PUSH_I, PUSH_I_ONE, PUSH_I_TWO, PUSH_I_THREE, PUSH_I_FOUR}
PUSH_X_CASES = {PUSH_X, PUSH_X_ONE, PUSH_X_TWO, PUSH_X_THREE, PUSH_X_FOUR}
PUSH_VARIANT_N = {PUSH_I_ONE: 1, PUSH_I_TWO: 2, PUSH_I_THREE: 3, PUSH_I_FOUR: 4,
                  PUSH_X_ONE: 1, PUSH_X_TWO: 2, PUSH_X_THREE: 3, PUSH_X_FOUR: 4}

# Field offsets inside a 27 byte vector (keep in sync with the harness EQU
# block).
F_CASE, F_A, F_N, F_XSPL, F_XSPH, F_EA, F_PSW, F_R = 0, 1, 2, 3, 4, 5, 6, 7
F_B, F_DPLL, F_DPHH, F_SP, F_ISRC, F_SEED = 15, 16, 17, 18, 19, 20
F_HEADL, F_HEADH, F_TAILL, F_TAILH = 21, 22, 23, 24
F_CBANK, F_VB = 25, 26

# Fixed record layout, starting after the two 48 byte xdata windows.
FIELD_LAYOUT = [
    ("window_head", WINDOW),
    ("window_tail", WINDOW),
    ("a", 1), ("psw", 1),
    ("r0", 1), ("r1", 1), ("r2", 1), ("r3", 1),
    ("r4", 1), ("r5", 1), ("r6", 1), ("r7", 1),
    ("b", 1), ("dpl", 1), ("dph", 1), ("sp", 1),
    ("xsp", 2),
    ("vb", 1),
    ("vregs", 16),
    ("cbank", 1),
    ("ea", 1),
    ("stack", 8),
    ("isrc_bytes", 8),
    ("observed", 4),
]
FIELD_OFFSETS = {}
_offset = 0
for _name, _size in FIELD_LAYOUT:
    FIELD_OFFSETS[_name] = (_offset, _size)
    _offset += _size
assert _offset == RECORD_BYTES

PSW_TABLE = [
    0xE4, 0x64, 0xE0, 0x60, 0x84, 0x04, 0x80, 0x00,
    0xEC, 0x6C, 0xE8, 0x68, 0xF4, 0x74, 0xFC, 0x7C,
]
PSW_INDICES = [0, 3, 5, 7, 8, 10, 12, 14]

# ?XSP bases: low, baseline, zero, top and a wrapping low base.
XSP_BASES = [0x0001, 0x0401, 0x0000, 0xFFFF, 0x0080]
RANDOM_XSP_BASES = XSP_BASES + [0xFF02, 0x2010, 0x1234]
SP_VALUES = [0xE0, 0xE8, 0xF0]

A_ALLOC = [0, 1, 2, 127, 128, 254, 255]
A_DEALLOC = [0, 1, 2, 127, 128, 254, 255]
A_DISP = [0, 1, 2, 127, 128, 254, 255]
PUSH_SIZES = [0, 1, 2, 3, 4, 127, 128, 254, 255]
RANDOM_PUSH_SIZES = [0, 1, 2, 3, 4, 7, 8, 16, 32, 64, 96, 127, 128, 200, 254, 255]

# XDATA source bases that never touch the output port at 0x7000/0x7001.
XSOURCE_BASES = [0x2000, 0x2100, 0x2400, 0x3000, 0x4000, 0x1000,
                 0xFFE0, 0xFFF0, 0x0000, 0x6000]

MODULE_RE = re.compile(r"^\s*(LIBRARY|PROGRAM) MODULE, NAME : (\S+)")
SYMBOL_LINE = re.compile(
    r"^\s+([?A-Za-z_][?A-Za-z0-9_]*)\s+([0-9A-Fa-f]{8})(?:\s|$)")
HEX_LINE = re.compile(r"^\s+([0-9A-Fa-f]{8})\b")


def splitmix(state):
    state = (state + 0x9E3779B97F4A7C15) & MASK
    z = state
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK
    return state, (z ^ (z >> 31)) & MASK


def run(command, **kwargs):
    print("+", " ".join(str(part) for part in command), flush=True)
    subprocess.run([str(part) for part in command], check=True, **kwargs)


def assemble(source, output, include_dir):
    run([
        A8051, source, "-S", "-D__CORE__=1", "-D__CODE_MODEL__=2",
        "-D__DATA_MODEL__=2", "-D__CALLING_CONVENTION__=4",
        "-D__NUMBER_OF_DPTRS__=1", f"-I{include_dir}", "-o", output,
    ])


def placements():
    return [
        "-Z(CODE)RCODE=0",
        "-Z(CODE)CSTART=0x0100",
        "-Z(DATA)VREG=0x20",
        "-Z(IDATA)TEST_I=0x40",
        "-Z(XDATA)TEST_X=0x2000",
    ]


def reference_extra():
    return [
        "-C", CLIB,
        "-e?BCALL_FF=?BCALL", "-e?BRET_FF=?BRET",
        "-e?BDISPATCH_FF=?BDISPATCH",
    ]


def candidate_extra():
    return [WORK / "xdata_stack.r51", WORK / "move_long8.r51",
            WORK / "banked_cc2530.r51"]


def link(name, test_object, extra):
    directory = WORK / name
    directory.mkdir(exist_ok=True)
    command = [XLINK, test_object] + extra + [
        "-s", "test_entry", "-D?CBANK=0x9F",
    ] + placements() + [
        "-o", directory / "test.d51",
        "-Ointel-extended,(CODE)=" + str(directory / "code.hex"),
        "-Ointel-extended,(XDATA)=" + str(directory / "xdata.hex"),
        "-l", directory / "test.map",
    ]
    run(command)
    return directory


def vector_bytes(vectors):
    lines = []
    for vector in vectors:
        if len(vector) != VECTOR_SIZE:
            raise AssertionError(f"vector has {len(vector)} bytes, expected {VECTOR_SIZE}")
        lines.append("        DB " + ", ".join(f"0x{byte:02X}" for byte in vector))
    return "\n".join(lines) + "\n"


def make_test_source(vectors):
    (WORK / "xdata_stack_vectors.inc").write_text(vector_bytes(vectors))
    source = TEMPLATE.read_text()
    source = source.replace("@@COUNT_LO@@", str(len(vectors) & 0xFF))
    source = source.replace("@@COUNT_HI@@", str((len(vectors) >> 8) & 0xFF))
    generated = WORK / "xdata_stack_test_gen.s51"
    generated.write_text(source)
    assemble(generated, WORK / "xdata_stack_test.r51", WORK)


def run_image(directory, executable):
    env = dict(os.environ, SIM_STEPS="600000000")
    return subprocess.check_output(
        [str(executable), str(directory / "code.hex"), str(directory / "xdata.hex")],
        env=env, text=True)


def parse_record(line):
    if len(line) != LINE_CHARS:
        raise AssertionError(
            f"record line has {len(line)} characters, expected {LINE_CHARS}")
    raw = bytes.fromhex(line)
    record = {"raw": raw}
    for name, (offset, size) in FIELD_OFFSETS.items():
        record[name] = raw[offset:offset + size]
    return record


def map_modules(text, kind):
    return {line.split(":", 1)[1].strip() for line in text.splitlines()
            if f"{kind} MODULE, NAME :" in line}


def map_definitions(text):
    """Return {symbol: module} for symbols defined with an address."""
    definitions = {}
    module = None
    kind = None
    pending = None
    for line in text.splitlines():
        match = MODULE_RE.match(line)
        if match:
            kind, module = match.group(1), match.group(2)
            pending = None
            continue
        stripped = line.strip()
        if not stripped:
            continue
        tokens = stripped.split()
        if pending is not None:
            address = HEX_LINE.match(line)
            if address:
                definitions[pending] = (module, kind)
                pending = None
                continue
            pending = None
        first = tokens[0]
        if first.startswith("?") or first in ADDRESS_LABELS:
            if len(tokens) >= 2 and re.fullmatch(r"[0-9A-Fa-f]{8}", tokens[1]):
                definitions[first] = (module, kind)
            else:
                pending = first
    return definitions


def check_maps(reference, candidate):
    reference_map = (reference / "test.map").read_text(errors="replace")
    definitions = map_definitions(reference_map)
    missing = []
    for symbol in SCOPE:
        entry = definitions.get(symbol)
        if entry is None or entry[1] != "LIBRARY":
            missing.append(symbol)
    if missing:
        raise AssertionError(
            "reference map does not define these symbols in an IAR library "
            f"module: {', '.join(missing)}")
    library_modules = map_modules(reference_map, "LIBRARY")
    if not library_modules:
        raise AssertionError(
            "reference map contains no IAR LIBRARY module at all; the symbol "
            "check would be vacuous")
    if "xdata_stack" in map_modules(reference_map, "PROGRAM"):
        raise AssertionError("reference map loads the candidate xdata_stack module")
    if "xdata_stack.r51" in reference_map:
        raise AssertionError(
            "reference map mentions the candidate xdata_stack object file")

    candidate_map = (candidate / "test.map").read_text(errors="replace")
    if "cl-pli-blxd" in candidate_map:
        raise AssertionError("candidate map mentions the IAR CLib")
    libraries = map_modules(candidate_map, "LIBRARY")
    if libraries:
        raise AssertionError(
            "candidate map loads a LIBRARY module: " + ", ".join(sorted(libraries)))
    programs = map_modules(candidate_map, "PROGRAM")
    for required in ("xdata_stack", "move_long8", "banked_cc2530"):
        if required not in programs:
            raise AssertionError(f"candidate map does not load {required}")
        if f"{required}.r51" not in candidate_map:
            raise AssertionError(
                f"candidate map has no FILE NAME line for {required}.r51")
    print(
        f"maps: reference resolves all {len(SCOPE)} symbols in "
        f"{len(library_modules)} IAR LIBRARY modules and loads no xdata_stack; "
        f"candidate loads {', '.join(sorted(name for name in programs if name != 'xdata_stack_test'))} "
        f"with no LIBRARY module", flush=True)


def check_symbols(object_path):
    dump = subprocess.check_output([XLINK, "--dump-ubrof", object_path], text=True)
    if "t_beg_pgm" not in dump or "'xdata_stack'" not in dump:
        raise AssertionError(
            "xlink --dump-ubrof did not dump the xdata_stack module; the "
            "symbol check would be inspecting the wrong file")
    names = set(re.findall(r"t_scoped_name\s+\S+\s+<01 '([^']*)'", dump))
    if not names:
        raise AssertionError("xlink --dump-ubrof listed no scoped names")
    missing = [symbol for symbol in SCOPE if symbol not in names]
    if missing:
        raise AssertionError(
            "xlink --dump-ubrof of xdata_stack.r51 lacks: " + ", ".join(missing))
    sentinel = "?__XDATA_STACK_MODEL_SENTINEL__"
    if sentinel in names:
        raise AssertionError(
            "xlink --dump-ubrof symbol parser matched a non-existent name")
    print(
        f"symbols: xlink --dump-ubrof dumped module xdata_stack and lists all "
        f"{len(SCOPE)} scoped symbols (out of {len(names)} scoped names)",
        flush=True)


def read_hex(path):
    memory = {}
    base = 0
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line.startswith(":"):
            continue
        count = int(line[1:3], 16)
        address = int(line[3:7], 16)
        kind = int(line[7:9], 16)
        data = bytes.fromhex(line[9:9 + 2 * count])
        if kind == 0:
            for index, byte in enumerate(data):
                memory[(base + address + index) & 0xFFFF] = byte
        elif kind == 1:
            break
        elif kind == 2:
            base = (int.from_bytes(data, "big") << 4) & 0xFFFF
        elif kind == 4:
            base = (int.from_bytes(data, "big") << 16) & 0xFFFF
    return memory


def link_addresses(directory):
    map_text = (directory / "test.map").read_text(errors="replace")
    symbols = {}
    for line in map_text.splitlines():
        match = SYMBOL_LINE.match(line)
        if match:
            symbols.setdefault(match.group(1), int(match.group(2), 16))
    missing = [name for name in ADDRESS_LABELS if name not in symbols]
    if missing:
        raise AssertionError(
            "link map lacks harness labels needed by the driver: " + ", ".join(missing))

    memory = read_hex(directory / "code.hex")
    relay_address = symbols["bank_relay_data"]
    try:
        relay = bytes(memory[relay_address + index] for index in range(3))
    except KeyError as error:
        raise AssertionError(
            f"relay bytes not present in CODE image at {relay_address:04X}: {error}")
    target = symbols["bank_target"]
    if relay[0] != (target & 0xFF) or relay[1] != ((target >> 8) & 0xFF):
        raise AssertionError(
            f"relay low/high {relay[:2].hex()} do not match map bank_target {target:04X}")
    page = (target >> 15) & 0xFF
    if relay[2] != page:
        raise AssertionError(
            f"linker page byte {relay[2]:02X} does not match bank {page:02X} "
            f"of bank_target {target:04X}")
    addresses = {name: symbols[name] for name in ADDRESS_LABELS}
    addresses["relay"] = relay
    return addresses


def range_hits_output(address, length):
    for index in range(length):
        if ((address + index) & 0xFFFF) in (0x7000, 0x7001):
            return True
    return False


# ---------------------------------------------------------------------------
# Independent Python model.
#
# Every prediction below is derived from the vector bytes and from the link
# map only.  Nothing is compared with the reference image, so the model is a
# real second implementation of the documented behaviour rather than another
# differential run.  Bytes that cannot be predicted from the vector alone
# (stale IDATA stack/scratch and the xdata bytes copied from them) are left
# unpredicted and counted; every other byte must match in both images.
# ---------------------------------------------------------------------------

CASE_NAMES = {
    ALLOC: "?ALLOC_XSTACK8", DEALLOC: "?DEALLOC_XSTACK8",
    ADD: "?ADD_XSTACK_DISP0_8", DISP0: "?XSTACK_DISP0_8",
    DISP100: "?XSTACK_DISP100_8", DISP101: "?XSTACK_DISP101_8",
    DISP102: "?XSTACK_DISP102_8", DISP103: "?XSTACK_DISP103_8",
    PUSH_I: "?PUSH_XSTACK_I", PUSH_I_ONE: "?PUSH_XSTACK_I_ONE",
    PUSH_I_TWO: "?PUSH_XSTACK_I_TWO", PUSH_I_THREE: "?PUSH_XSTACK_I_THREE",
    PUSH_I_FOUR: "?PUSH_XSTACK_I_FOUR", PUSH_X: "?PUSH_XSTACK8_X",
    PUSH_X_ONE: "?PUSH_XSTACK8_X_ONE", PUSH_X_TWO: "?PUSH_XSTACK8_X_TWO",
    PUSH_X_THREE: "?PUSH_XSTACK8_X_THREE", PUSH_X_FOUR: "?PUSH_XSTACK8_X_FOUR",
    CALL_NEAR: "?CALL_IND/near", CALL_BANK: "?CALL_IND/banked",
    SEQ: "LIFO sequence",
}


def parity(value):
    return bin(value & 0xFF).count("1") & 1


def add_flags(a, v, carry):
    total = a + v + carry
    result = total & 0xFF
    c = 1 if total > 0xFF else 0
    ac = 1 if ((a & 0x0F) + (v & 0x0F) + carry) > 0x0F else 0
    ov = 1 if ((~(a ^ v) & (a ^ result) & 0x80) != 0) else 0
    return result, c, ac, ov


def sub_flags(a, v, carry):
    result = (a - v - carry) & 0xFF
    c = 1 if (a - v - carry) < 0 else 0
    ac = 1 if ((a & 0x0F) - (v & 0x0F) - carry) < 0 else 0
    ov = 1 if (((a ^ v) & (a ^ result) & 0x80) != 0) else 0
    return result, c, ac, ov


def with_flags(psw, c, ac, ov):
    return (psw & ~0xC4) | (0x80 if c else 0) | (0x40 if ac else 0) | \
        (0x04 if ov else 0)


class Model:
    def __init__(self, addresses):
        self.v0 = addresses["?V0"]
        self.vb = addresses["?VB"]
        self.xsp = addresses["?XSP"]
        self.reset_bank = addresses["?RESET_CODE_BANK"]
        self.near_target = addresses["near_target"]
        self.bank_relay_data = addresses["bank_relay_data"]
        self.bank_page = (addresses["bank_target"] >> 15) & 0xFF

    def idata(self, address, live_regs, xsp_now, seed, vb, bank_base):
        """Return (known, value) for one IDATA byte before capture_state."""
        address &= 0xFF
        if self.v0 <= address < self.v0 + 16:
            return True, (seed + (address - self.v0)) & 0xFF
        if address == self.vb:
            return True, vb
        if address == self.xsp:
            return True, xsp_now & 0xFF
        if address == self.xsp + 1:
            return True, (xsp_now >> 8) & 0xFF
        if address == self.reset_bank:
            return True, 0
        if 0x80 <= address <= 0xFF:
            return True, (seed + 0x3B + (address - 0x80) * 0x1B) & 0xFF
        if 0x78 <= address <= 0x7F:
            return True, 0
        if bank_base <= address < bank_base + 8:
            return True, live_regs[address - bank_base] & 0xFF
        # Other register banks, the harness scratch at 0x40..0x77 and the
        # stale IDATA stack below the initial SP 0x34 are not derivable from
        # the vector alone.
        return False, None

    def predict(self, vector):
        case = vector[F_CASE]
        av = vector[F_A]
        nv = vector[F_N]
        xsp0 = vector[F_XSPL] | (vector[F_XSPH] << 8)
        ea = vector[F_EA]
        pswi = vector[F_PSW]
        seed = vector[F_SEED]
        isrc = vector[F_ISRC]
        sp = vector[F_SP]
        dptr0 = vector[F_DPLL] | (vector[F_DPHH] << 8)
        cbank = vector[F_CBANK]
        vb = vector[F_VB]
        regs = list(vector[F_R:F_R + 8])
        b = vector[F_B]
        psw_init = PSW_TABLE[pswi]
        bank_base = ((psw_init >> 3) & 3) * 8

        if case in (ALLOC, ADD):
            new_xsp = (xsp0 + av - 256) & 0xFFFF
        elif case == DEALLOC:
            new_xsp = (xsp0 + av) & 0xFFFF
        elif case in PUSH_I_CASES:
            count = av if case == PUSH_I else PUSH_VARIANT_N[case]
            new_xsp = (xsp0 - push_size(count)) & 0xFFFF
        elif case in PUSH_X_CASES:
            count = av if case == PUSH_X else PUSH_VARIANT_N[case]
            new_xsp = (xsp0 - count) & 0xFFFF
        else:
            new_xsp = xsp0

        # The window anchor is exactly the one the vector generator used;
        # for the LIFO sequence it is the lowest xsp reached, not the final
        # one, because make_vector anchors on new_xsp().
        if case in (ALLOC, ADD):
            anchor = (xsp0 + av - 256) & 0xFFFF
        elif case == DEALLOC:
            anchor = (xsp0 + av) & 0xFFFF
        elif case in PUSH_I_CASES:
            count = av if case == PUSH_I else PUSH_VARIANT_N[case]
            anchor = (xsp0 - push_size(count)) & 0xFFFF
        elif case in PUSH_X_CASES:
            count = av if case == PUSH_X else PUSH_VARIANT_N[case]
            anchor = (xsp0 - push_size(count)) & 0xFFFF
        elif case == SEQ:
            n1 = (nv & 0x0F) + 1
            n2 = ((av >> 4) & 0x0F) + 1
            anchor = (xsp0 - (n1 + 2 + n2)) & 0xFFFF
        else:
            anchor = xsp0
        head_base = (anchor - 8) & 0xFFFF
        tail_base = (xsp0 - 40) & 0xFFFF
        if (vector[F_HEADL] | (vector[F_HEADH] << 8)) != head_base:
            raise AssertionError(
                f"driver vector head anchor {vector[F_HEADL] | (vector[F_HEADH] << 8):04X} "
                f"disagrees with model {head_base:04X}")
        if (vector[F_TAILL] | (vector[F_TAILH] << 8)) != tail_base:
            raise AssertionError(
                f"driver vector tail anchor {vector[F_TAILL] | (vector[F_TAILH] << 8):04X} "
                f"disagrees with model {tail_base:04X}")

        # XDATA base image: head fill, then tail fill, then (for PUSH_X) the
        # source fill.  A later write wins, exactly like the harness.
        memory = {}
        unknown = set()

        def put(address, value):
            address &= 0xFFFF
            if value is None:
                unknown.add(address)
                memory.pop(address, None)
            else:
                unknown.discard(address)
                memory[address] = value & 0xFF

        for index in range(WINDOW):
            put(head_base + index, (index ^ seed) & 0xFF)
        for index in range(WINDOW):
            put(tail_base + index, (index ^ ((seed + 0x55) & 0xFF)) & 0xFF)
        if case in PUSH_X_CASES:
            count = av if case == PUSH_X else PUSH_VARIANT_N[case]
            for index in range(push_size(count)):
                put(dptr0 + index, (index ^ ((seed + 0x77) & 0xFF)) & 0xFF)

        final_a = None
        final_psw = psw_init
        final_dptr = dptr0
        final_regs = list(regs)
        observed = [0xFF, 0xFF, 0xFF, 0xFF]

        if case in (ALLOC, ADD):
            _, c, ac, ov = add_flags(av, xsp0 & 0xFF, 0)
            final_psw = with_flags(psw_init, c, ac, ov)
            final_a = new_xsp & 0xFF
            if case == ADD:
                final_dptr = new_xsp
        elif case == DEALLOC:
            # PUSH PSW / ... / POP PSW restores every flag; A is the new low
            # byte of ?XSP.
            final_a = new_xsp & 0xFF
        elif case in (DISP0, DISP100, DISP101, DISP102, DISP103):
            low, carry_low, _, _ = add_flags(av, xsp0 & 0xFF, 0)
            high, c, ac, ov = add_flags(0, (xsp0 >> 8) & 0xFF, carry_low)
            final_psw = with_flags(psw_init, c, ac, ov)
            final_a = high
            if case == DISP0:
                final_dptr = (xsp0 + av) & 0xFFFF
            elif case == DISP100:
                final_regs[0], final_regs[1] = low, high
            elif case == DISP101:
                final_regs[2], final_regs[3] = low, high
            elif case == DISP102:
                final_regs[4], final_regs[5] = low, high
            else:
                final_regs[6], final_regs[7] = low, high
        elif case in PUSH_I_CASES:
            count = av if case == PUSH_I else PUSH_VARIANT_N[case]
            size = push_size(count)
            _, c, ac, ov = add_flags((-count) & 0xFF, xsp0 & 0xFF, 0)
            final_psw = with_flags(psw_init, c, ac, ov)
            final_a = regs[2]
            final_dptr = xsp0
            live = list(regs)
            live[0] = isrc
            live[2] = count & 0xFF
            r0, r2 = isrc, count & 0xFF
            for index in range(size):
                known, value = self.idata(r0, live, new_xsp, seed, vb, bank_base)
                put(new_xsp + index, value if known else None)
                r0 = (r0 + 1) & 0xFF
                r2 = (r2 - 1) & 0xFF
                live[0], live[2] = r0, r2
            final_regs[0] = (isrc + size) & 0xFF
        elif case in PUSH_X_CASES:
            count = av if case == PUSH_X else PUSH_VARIANT_N[case]
            size = push_size(count)
            _, c, ac, ov = sub_flags(xsp0 & 0xFF, count, 0)
            final_psw = with_flags(psw_init, c, ac, ov)
            final_a = regs[4]
            final_dptr = (dptr0 + size) & 0xFFFF
            # ?MOVE_LONG8_XDATA_XDATA copies from low to high address.
            for index in range(size):
                source = (dptr0 + index) & 0xFFFF
                if source in unknown or source not in memory:
                    put(new_xsp + index, None)
                else:
                    put(new_xsp + index, memory[source])
            final_regs = list(regs)
        elif case in (CALL_NEAR, CALL_BANK):
            if case == CALL_NEAR:
                final_a = 0
                final_dptr = self.near_target
                observed = [0, self.near_target & 0xFF,
                            (self.near_target >> 8) & 0xFF, cbank]
            else:
                final_a = self.bank_page
                final_dptr = self.bank_relay_data
                observed = [self.bank_page, self.bank_relay_data & 0xFF,
                            (self.bank_relay_data >> 8) & 0xFF, self.bank_page]
            final_regs = list(regs)
        elif case == SEQ:
            n1 = (nv & 0x0F) + 1
            n2 = ((av >> 4) & 0x0F) + 1
            new1 = (xsp0 - n1) & 0xFFFF
            new2 = (new1 - 2) & 0xFFFF
            new3 = (new2 - n2) & 0xFFFF
            live = list(regs)
            live[0] = isrc
            for index in range(2):
                known, value = self.idata((isrc + index) & 0xFF, live,
                                          new1, seed, vb, bank_base)
                put(new2 + index, value if known else None)
            put(new3, seed)
            # C/AC/OV come from the ?XSTACK_DISP0_8 of the sequence with A=0:
            # the low addition 0 + low cannot carry, so the high add is
            # 0 + high + 0.
            high, c, ac, ov = add_flags(0, (new3 >> 8) & 0xFF, 0)
            final_psw = with_flags(psw_init, c, ac, ov)
            final_a = xsp0 & 0xFF
            final_dptr = new3
            final_regs[0] = (isrc + 2) & 0xFF
        else:
            raise AssertionError(f"unknown case id {case}")

        final_psw = (final_psw & 0xFE) | parity(final_a)

        def window(base):
            values = []
            for index in range(WINDOW):
                address = (base + index) & 0xFFFF
                values.append(memory.get(address))
            return values

        stack_values = []
        for index in range(8):
            known, value = self.idata((sp - 8 + index) & 0xFF, final_regs,
                                      new_xsp, seed, vb, bank_base)
            stack_values.append(value if known else None)
        source_values = []
        for index in range(-4, 4):
            known, value = self.idata((isrc + index) & 0xFF, final_regs,
                                      new_xsp, seed, vb, bank_base)
            source_values.append(value if known else None)

        return {
            "a": final_a, "psw": final_psw, "b": b,
            "dpl": final_dptr & 0xFF, "dph": (final_dptr >> 8) & 0xFF,
            "sp": sp, "xsp": new_xsp, "vb": vb, "cbank": cbank, "ea": ea,
            "regs": final_regs,
            "vregs": [(seed + index) & 0xFF for index in range(16)],
            "observed": observed,
            "window_head": window(head_base),
            "window_tail": window(tail_base),
            "stack": stack_values,
            "isrc_bytes": source_values,
        }


def check_model_record(record, prediction, image_name, record_number, vector):
    """Assert one record against the model; return (assertions, unknown)."""
    case_name = CASE_NAMES[vector[F_CASE]]

    def fail(field, got, expected):
        raise AssertionError(
            f"independent model mismatch for the {image_name} image, "
            f"record {record_number} ({case_name}): {field} is "
            f"0x{got:02X} but the model requires 0x{expected:02X}")

    assertions = 0
    scalar = [
        ("a", record["a"][0], prediction["a"]),
        ("psw", record["psw"][0], prediction["psw"]),
        ("b", record["b"][0], prediction["b"]),
        ("dpl", record["dpl"][0], prediction["dpl"]),
        ("dph", record["dph"][0], prediction["dph"]),
        ("sp", record["sp"][0], prediction["sp"]),
        ("xsp", record["xsp"][0] | (record["xsp"][1] << 8), prediction["xsp"]),
        ("vb", record["vb"][0], prediction["vb"]),
        ("cbank", record["cbank"][0], prediction["cbank"]),
        ("ea", record["ea"][0], prediction["ea"]),
    ]
    for name, got, expected in scalar:
        if got != expected:
            fail(name, got, expected)
        assertions += 1
    for index in range(8):
        got = record[f"r{index}"][0]
        expected = prediction["regs"][index]
        if got != expected:
            fail(f"r{index}", got, expected)
        assertions += 1
    for index in range(16):
        got = record["vregs"][index]
        expected = prediction["vregs"][index]
        if got != expected:
            fail(f"?V{index}", got, expected)
        assertions += 1
    for index in range(4):
        got = record["observed"][index]
        expected = prediction["observed"][index]
        if got != expected:
            fail(f"observed[{index}]", got, expected)
        assertions += 1
    unknown_bytes = 0
    for field in ("window_head", "window_tail", "stack", "isrc_bytes"):
        got_bytes = record[field]
        expected_values = prediction[field]
        for index, expected in enumerate(expected_values):
            if expected is None:
                unknown_bytes += 1
                continue
            got = got_bytes[index]
            if got != expected:
                fail(f"{field}[{index}]", got, expected)
            assertions += 1
    return assertions, unknown_bytes


def biased_size(a):
    """?ALLOC_XSTACK8 / ?ADD_XSTACK_DISP0_8: A = (256 - n) & 0xFF."""
    size = (-a) & 0xFF
    return 256 if size == 0 else size


def push_size(n):
    return 256 if n == 0 else n


def sequence_sizes(n_field, a_field):
    return (n_field & 0x0F) + 1, ((a_field >> 4) & 0x0F) + 1


def new_xsp(case, a_field, n_field, xsp):
    if case in (ALLOC, ADD):
        return (xsp - biased_size(a_field)) & 0xFFFF
    if case == DEALLOC:
        return (xsp + a_field) & 0xFFFF
    if case in PUSH_I_CASES or case in PUSH_X_CASES:
        return (xsp - push_size(n_field)) & 0xFFFF
    if case == SEQ:
        n1, n2 = sequence_sizes(n_field, a_field)
        return (xsp - (n1 + 2 + n2)) & 0xFFFF
    return xsp


def push_i_source(n, sp, seed_value):
    """Choose an IDATA source whose printed window is deterministic.

    The simulator models 256 bytes of indirect IDATA.  Bytes above SP are
    written by the nested LCALLs of the routine under test and contain
    link-dependent return addresses.  The printed 8 byte source window must
    avoid them and must avoid the harness scratch that capture_state writes
    after the call; it may use the stable harness stack/unused bytes, or the
    vector-dependent pattern at 0x80..0xff.  For frames that fit in the 247
    byte complement of the stack region the whole source range is placed
    there; for the largest frames the volatile destination offsets are put
    in the middle, between the two printed destination windows.
    """
    span = push_size(n)
    volatile = {(sp + offset) & 0xFF for offset in range(1, 10)}

    def allowed(address):
        if 0x34 <= address <= 0x3F or 0x78 <= address <= 0x7F:
            return True
        return 0x80 <= address <= 0xFF and address not in volatile

    def window_ok(isrc):
        return all(allowed((isrc + offset) & 0xFF) for offset in range(-4, 4))

    if span <= 169:
        choices = []
        for offset in range(248 - span):
            isrc = (sp + 10 + offset) & 0xFF
            if window_ok(isrc):
                choices.append(isrc)
        if not choices:
            raise AssertionError(f"no safe IDATA source for n={n} sp={sp:02X}")
        return choices[seed_value % len(choices)]

    choices = []
    for middle in range(40, span - 48):
        isrc = ((sp + 1) - middle) & 0xFF
        if window_ok(isrc):
            choices.append(isrc)
    if not choices:
        raise AssertionError(f"no central IDATA source for n={n} sp={sp:02X}")
    return choices[seed_value % len(choices)]


def choose_xsource(xsp, n, seed_value):
    target = (xsp - push_size(n)) & 0xFFFF
    if seed_value & 1:
        delta = ((seed_value >> 1) % 49) - 24
        base = (target + delta) & 0xFFFF
    else:
        base = XSOURCE_BASES[(seed_value >> 1) % len(XSOURCE_BASES)]
    length = push_size(n)
    if range_hits_output(base, length):
        base = XSOURCE_BASES[0]
    if range_hits_output(base, length):
        raise AssertionError("no safe xdata source base")
    return base


def make_registers(seed_value, source=None):
    registers = [(0x11 * index + seed_value + 0x20) & 0xFF for index in range(8)]
    if source is not None:
        registers[0] = source
    return registers


def make_vector(case, a_field, n_field, xsp, ea, pswi, registers, b,
                dptr, sp, isrc, seed_value, cbank, vb):
    if case in PUSH_I_CASES or case == SEQ:
        registers = list(registers)
        registers[0] = isrc
    target = new_xsp(case, a_field, n_field, xsp)
    head = (target - 8) & 0xFFFF
    tail = (xsp - 40) & 0xFFFF
    if range_hits_output(head, WINDOW):
        raise AssertionError(f"head window at {head:04X} touches the output port")
    if range_hits_output(tail, WINDOW):
        raise AssertionError(f"tail window at {tail:04X} touches the output port")
    vector = [
        case, a_field & 0xFF, n_field & 0xFF, xsp & 0xFF, (xsp >> 8) & 0xFF,
        ea & 1, pswi & 0x0F,
    ]
    vector += [value & 0xFF for value in registers]
    vector += [
        b & 0xFF, dptr & 0xFF, (dptr >> 8) & 0xFF, sp & 0xFF, isrc & 0xFF,
        seed_value & 0xFF,
        head & 0xFF, (head >> 8) & 0xFF, tail & 0xFF, (tail >> 8) & 0xFF,
        cbank & 0xFF, vb & 0xFF,
    ]
    if len(vector) != VECTOR_SIZE:
        raise AssertionError("internal vector layout error")
    return vector


def directed_vectors():
    vectors = []
    counter = 0

    def emit(case, a_field, n_field, xsp, ea, pswi, source=None, sp=None,
             dptr_override=None, seed_override=None):
        nonlocal counter
        state, value = splitmix(0xD1EC7ED5EED0000 + counter)
        counter += 1
        seed_value = (value >> 24) & 0xFF if seed_override is None else seed_override
        sp_value = SP_VALUES[(value >> 8) % len(SP_VALUES)] if sp is None else sp
        isrc = 0x90
        if case in PUSH_I_CASES or case == SEQ:
            isrc = push_i_source(n_field if case != SEQ else 2, sp_value, seed_value)
        dptr = (value >> 16) & 0xFFFF
        if case in PUSH_X_CASES:
            dptr = choose_xsource(xsp, n_field, seed_value)
        if dptr_override is not None:
            dptr = dptr_override
        registers = make_registers((value >> 32) & 0xFF, isrc)
        b = (value >> 40) & 0xFF
        cbank = (value >> 48) & 0xFF
        vb = (value >> 56) & 0xFF
        vectors.append(make_vector(
            case, a_field, n_field, xsp, ea, pswi, registers, b, dptr,
            sp_value, isrc, seed_value, cbank, vb))

    for case in (ALLOC, ADD):
        for a_field in A_ALLOC:
            for xsp in XSP_BASES:
                for ea in (0, 1):
                    for pswi in PSW_INDICES:
                        emit(case, a_field, biased_size(a_field) & 0xFF, xsp, ea, pswi)

    for a_field in A_DEALLOC:
        for xsp in XSP_BASES:
            for ea in (0, 1):
                for pswi in PSW_INDICES:
                    emit(DEALLOC, a_field, a_field, xsp, ea, pswi)

    for case in (DISP0, DISP100, DISP101, DISP102, DISP103):
        for a_field in A_DISP:
            for xsp in XSP_BASES:
                for ea in (0, 1):
                    for pswi in PSW_INDICES:
                        emit(case, a_field, 0, xsp, ea, pswi)

    for case in (PUSH_I, PUSH_X):
        for n_field in PUSH_SIZES:
            a_field = n_field & 0xFF
            for xsp in XSP_BASES:
                for ea in (0, 1):
                    for pswi in PSW_INDICES:
                        emit(case, a_field, n_field, xsp, ea, pswi)

    for case in (PUSH_I_ONE, PUSH_I_TWO, PUSH_I_THREE, PUSH_I_FOUR,
                 PUSH_X_ONE, PUSH_X_TWO, PUSH_X_THREE, PUSH_X_FOUR):
        n_field = PUSH_VARIANT_N[case]
        for xsp in XSP_BASES:
            for ea in (0, 1):
                for pswi in PSW_INDICES:
                    emit(case, n_field, n_field, xsp, ea, pswi)

    for case in (CALL_NEAR, CALL_BANK):
        for xsp in XSP_BASES:
            for ea in (0, 1):
                for pswi in PSW_INDICES:
                    emit(case, 0, 0, xsp, ea, pswi)

    # LIFO sequence, small and wrapping bases.
    for xsp in XSP_BASES:
        for ea in (0, 1):
            for pswi in (0, 8, 12, 14):
                state, value = splitmix(0x5EED5EED0000 + xsp + pswi)
                n1 = 1 + (value & 0x07)
                n2 = 1 + ((value >> 4) & 0x07)
                emit(SEQ, ((n2 - 1) & 0x0F) << 4, (n1 - 1) & 0x0F,
                     xsp, ea, pswi)

    # Directed xdata overlap and wrap for ?PUSH_XSTACK8_X.
    for xsp, n_field in ((0x2000, 4), (0x2000, 8), (0x0001, 8),
                         (0xFFFF, 8), (0x0080, 4)):
        target = (xsp - push_size(n_field)) & 0xFFFF
        for delta in (-3, -2, -1, 0, 1, 2, 3, 8, -8):
            emit(PUSH_X, n_field, n_field, xsp, 0, 0,
                 dptr_override=(target + delta) & 0xFFFF)

    # Directed wrapping IDATA sources for ?PUSH_XSTACK_I.
    for xsp, n_field in ((0x0001, 255), (0xFFFF, 255), (0x0080, 128),
                         (0x0401, 254), (0x0000, 0)):
        state, value = splitmix(0xF00D0000 + xsp + n_field)
        sp_value = 0xE0
        isrc = push_i_source(n_field, sp_value, (value >> 8) & 0xFF)
        registers = make_registers(value & 0xFF, isrc)
        vectors.append(make_vector(
            PUSH_I, n_field, n_field, xsp, 0, 0, registers, value & 0xFF,
            0x2000, sp_value, isrc, (value >> 8) & 0xFF,
            (value >> 16) & 0xFF, (value >> 24) & 0xFF))

    return vectors


def random_vectors(count, seed=0x5EED_57AC_6000_0001):
    state = seed
    vectors = []
    for _ in range(count):
        state, value = splitmix(state)
        case = value % CASE_COUNT
        state, value2 = splitmix(state)
        xsp = RANDOM_XSP_BASES[(value2 >> 3) % len(RANDOM_XSP_BASES)]
        ea = (value2 >> 8) & 1
        pswi = (value2 >> 9) & 0x0F
        sp_value = SP_VALUES[(value2 >> 13) % len(SP_VALUES)]
        seed_value = (value2 >> 17) & 0xFF
        a_field = 0
        n_field = 0
        isrc = 0x90
        if case in (ALLOC, ADD):
            a_field = (value2 >> 20) & 0xFF
            n_field = biased_size(a_field) & 0xFF
        elif case == DEALLOC:
            a_field = (value2 >> 20) & 0xFF
            n_field = a_field
        elif case in (DISP0, DISP100, DISP101, DISP102, DISP103):
            a_field = (value2 >> 20) & 0xFF
        elif case in PUSH_I_CASES or case in PUSH_X_CASES:
            if case in PUSH_VARIANT_N:
                n_field = PUSH_VARIANT_N[case]
            else:
                n_field = RANDOM_PUSH_SIZES[(value2 >> 20) % len(RANDOM_PUSH_SIZES)]
            a_field = n_field & 0xFF
        elif case == SEQ:
            n1 = 1 + ((value2 >> 20) & 0x0F)
            n2 = 1 + ((value2 >> 24) & 0x0F)
            n_field = (n1 - 1) & 0x0F
            a_field = ((n2 - 1) & 0x0F) << 4
        if case in PUSH_I_CASES or case == SEQ:
            isrc = push_i_source(n_field if case != SEQ else 2, sp_value, seed_value)
        dptr = (value2 >> 28) & 0xFFFF
        if case in PUSH_X_CASES:
            dptr = choose_xsource(xsp, n_field, seed_value)
        registers = make_registers((value2 >> 40) & 0xFF, isrc)
        b = (value2 >> 48) & 0xFF
        cbank = (value2 >> 56) & 0xFF
        vb = ((value >> 32) & 0xFF)
        vectors.append(make_vector(
            case, a_field, n_field, xsp, ea, pswi, registers, b, dptr,
            sp_value, isrc, seed_value, cbank, vb))
    return vectors


def sample_fields(case):
    if case in (ALLOC, ADD):
        return 1
    if case == DEALLOC:
        return 1
    if case == SEQ:
        return 7
    return 1


def run_chunk(vectors, executable, check_linkage):
    make_test_source(vectors)
    reference = link("reference", WORK / "xdata_stack_test.r51", reference_extra())
    candidate = link("candidate", WORK / "xdata_stack_test.r51", candidate_extra())
    if check_linkage:
        check_maps(reference, candidate)

    reference_addresses = link_addresses(reference)
    candidate_addresses = link_addresses(candidate)
    for name in ADDRESS_LABELS + ["relay"]:
        if reference_addresses[name] != candidate_addresses[name]:
            raise AssertionError(
                f"reference and candidate disagree on harness label {name}: "
                f"{reference_addresses[name]} vs {candidate_addresses[name]}")

    outputs = []
    for directory in (reference, candidate):
        output = run_image(directory, executable)
        if len(output) >= OUTPUT_LIMIT:
            raise AssertionError(f"simulator output truncated at {len(output)} bytes")
        outputs.append(output)
    if outputs[0] != outputs[1]:
        lines_a = outputs[0].splitlines()
        lines_b = outputs[1].splitlines()
        index = next((i for i, (a, b) in enumerate(zip(lines_a, lines_b)) if a != b), 0)
        raise AssertionError(
            "candidate differs from the IAR reference; first differing line "
            f"{index + 1}:\nreference: {lines_a[index] if index < len(lines_a) else '<missing>'}\n"
            f"candidate: {lines_b[index] if index < len(lines_b) else '<missing>'}")

    lines = [line for line in outputs[0].splitlines() if line]
    if len(lines) != len(vectors):
        raise AssertionError(f"expected {len(vectors)} records, got {len(lines)}")
    calls = 0
    for index, line in enumerate(lines):
        record = parse_record(line)
        calls += sample_fields(vectors[index][F_CASE])
        if len(record["raw"]) != RECORD_BYTES:
            raise AssertionError("record has the wrong length")

    # Independent model, applied to every record of BOTH images.  It is not
    # a second diff: each value is recomputed from the vector and the link
    # map before it is compared with the image that produced the record.
    model = Model(reference_addresses)
    assertions = 0
    unknown = 0
    for image_name, output in (("reference", outputs[0]),
                               ("candidate", outputs[1])):
        image_lines = [line for line in output.splitlines() if line]
        if len(image_lines) != len(vectors):
            raise AssertionError(
                f"{image_name} image produced {len(image_lines)} records, "
                f"expected {len(vectors)}")
        for index, line in enumerate(image_lines):
            record = parse_record(line)
            prediction = model.predict(vectors[index])
            record_assertions, record_unknown = check_model_record(
                record, prediction, image_name, index + 1, vectors[index])
            assertions += record_assertions
            unknown += record_unknown
    return outputs[0], calls, assertions, unknown


WORK = None


def mutation_vectors(selector, limit=8):
    vectors = [vector for vector in directed_vectors() if selector(vector)]
    if not vectors:
        raise AssertionError("mutation selected no vectors")
    return vectors[:limit]


def run_mutation(name, old_fragment, new_fragment, selector):
    """Apply one mutation to a temporary copy and prove it is observable.

    The mutated source lives under WORK, never in the repository.  The image
    is linked as a candidate (no IAR library) and its map must load the
    mutated object file.  The output of the mutated image must differ from
    the IAR reference output, while the unmutated candidate must still match
    it, so the difference is caused by the mutation alone.
    """
    directory = WORK / "mutations" / name
    directory.mkdir(parents=True, exist_ok=True)
    source_text = MODULE.read_text()
    occurrences = source_text.count(old_fragment)
    if occurrences != 1:
        raise AssertionError(
            f"mutation {name}: the target fragment occurs {occurrences} "
            "times in runtime/src/xdata_stack.s51, expected exactly once")
    mutated_source = directory / "xdata_stack_mutated.s51"
    mutated_source.write_text(source_text.replace(old_fragment, new_fragment))
    mutated_object = directory / "xdata_stack_mutated.r51"
    assemble(mutated_source, mutated_object, ROOT / "runtime" / "inc")

    vectors = mutation_vectors(selector)
    make_test_source(vectors)
    reference = link(f"mut_{name}_ref", WORK / "xdata_stack_test.r51",
                     reference_extra())
    original = link(f"mut_{name}_orig", WORK / "xdata_stack_test.r51",
                    candidate_extra())
    mutated = link(
        f"mut_{name}_mut", WORK / "xdata_stack_test.r51",
        [mutated_object, WORK / "move_long8.r51",
         WORK / "banked_cc2530.r51"])

    map_text = (mutated / "test.map").read_text(errors="replace")
    if str(mutated_object) not in map_text:
        raise AssertionError(
            f"mutation {name}: the mutated map does not load the mutated "
            f"object {mutated_object}")
    if "xdata_stack" not in map_modules(map_text, "PROGRAM"):
        raise AssertionError(
            f"mutation {name}: the mutated map does not load an xdata_stack "
            "PROGRAM module")
    if str(MODULE) in map_text:
        raise AssertionError(
            f"mutation {name}: the mutated map loads the repository module "
            "instead of the temporary copy")

    reference_output = run_image(reference, WORK / "xdata_stack_sim")
    original_output = run_image(original, WORK / "xdata_stack_sim")
    mutated_output = run_image(mutated, WORK / "xdata_stack_sim")
    if original_output != reference_output:
        raise AssertionError(
            f"mutation {name}: the unmutated candidate already differs from "
            "the reference on the mutation vector set")
    if mutated_output == reference_output:
        raise AssertionError(
            f"mutation {name}: the mutated image is byte-identical to the "
            "reference, the mutation is not observable")
    reference_lines = reference_output.splitlines()
    mutated_lines = mutated_output.splitlines()
    index = next((i for i, (a, b) in enumerate(zip(reference_lines,
                                                   mutated_lines)) if a != b), 0)
    print(
        f"mutation {name}: detected on {len(vectors)} vectors; first "
        f"difference at record {index + 1} (reference vs mutated); mutated "
        f"map loads {mutated_object.name}", flush=True)
    return name, len(vectors), index + 1


def main():
    global WORK
    if not CLIB.is_file():
        raise RuntimeError(f"reference CLib not found: {CLIB}")
    custom = os.environ.get("XDATA_STACK_WORK")
    if custom:
        WORK = Path(custom)
        WORK.mkdir(parents=True, exist_ok=True)
        cleanup = False
    else:
        WORK = Path(tempfile.mkdtemp(prefix="cc8051-xdata-stack-"))
        cleanup = True
    try:
        assemble(MODULE, WORK / "xdata_stack.r51", ROOT / "runtime" / "inc")
        assemble(MOVE_MODULE, WORK / "move_long8.r51", ROOT / "runtime" / "inc")
        assemble(BANKED_MODULE, WORK / "banked_cc2530.r51", ROOT / "runtime" / "inc")
        check_symbols(WORK / "xdata_stack.r51")
        run(["rustc", "--edition", "2021", "-O", SIM_SOURCE,
             "-o", WORK / "xdata_stack_sim"])
        executable = WORK / "xdata_stack_sim"

        directed = directed_vectors()
        random = random_vectors(int(os.environ.get("XDATA_STACK_RANDOM", "10000")))
        vectors = directed + random
        if len(random) < 10000:
            raise AssertionError("the random vector count must be at least 10000")
        chunks = [vectors[index:index + CHUNK] for index in range(0, len(vectors), CHUNK)]

        digest = hashlib.sha256()
        calls = 0
        model_assertions = 0
        unknown_bytes = 0
        linkage_checked = False
        for chunk_index, chunk in enumerate(chunks):
            print(f"chunk {chunk_index + 1}/{len(chunks)}: {len(chunk)} vectors", flush=True)
            output, chunk_calls, chunk_assertions, chunk_unknown = run_chunk(
                chunk, executable, not linkage_checked)
            linkage_checked = True
            digest.update(output.encode())
            calls += chunk_calls
            model_assertions += chunk_assertions
            unknown_bytes += chunk_unknown

        mutations = []

        def alloc_borrow(vector):
            return (vector[F_CASE] == ALLOC and vector[F_EA] == 0
                    and vector[F_XSPL] + vector[F_A] <= 0xFF)

        mutations.append(run_mutation(
            "alloc_missing_borrow_decrement",
            "        MOV ?XSP,A\n"
            "        JC xs_alloc_done\n"
            "        DEC ?XSP+1\n",
            "        MOV ?XSP,A\n"
            "        JC xs_alloc_done\n"
            "        NOP\n",
            alloc_borrow))

        def push_i_nonzero(vector):
            case = vector[F_CASE]
            if case not in PUSH_I_CASES:
                return False
            count = PUSH_VARIANT_N[case] if case in PUSH_VARIANT_N else vector[F_A]
            return count >= 1

        mutations.append(run_mutation(
            "push_i_missing_negate",
            "        CPL A\n"
            "        INC A\n"
            "        LCALL ?ADD_XSTACK_DISP0_8\n",
            "        NOP\n"
            "        INC A\n"
            "        LCALL ?ADD_XSTACK_DISP0_8\n",
            push_i_nonzero))

        print(
            f"PASS: {len(directed)} directed + {len(random)} pseudo-random vectors; "
            f"{calls} calls; reference and candidate output byte-identical; "
            f"candidate map has no IAR library module and loads xdata_stack, "
            f"move_long8 and banked_cc2530; all {len(SCOPE)} scoped symbols in "
            f"xlink --dump-ubrof; independent model checked {model_assertions} "
            f"record fields in both images ({unknown_bytes} bytes not "
            f"predictable from the vector alone); {len(mutations)} control "
            f"mutations detected; shared output sha256 {digest.hexdigest()}")
    finally:
        if cleanup:
            shutil.rmtree(WORK, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
    except (subprocess.CalledProcessError, AssertionError, RuntimeError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        sys.exit(1)
