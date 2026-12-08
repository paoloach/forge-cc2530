#!/usr/bin/env python3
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
MODULE = ROOT / "runtime" / "src" / "banked_cc2530.s51"
TEMPLATE = TESTS / "banked_cc2530_test.s51"
SIM_SOURCE = TESTS / "banked_cc2530_sim.rs"

SYMBOLS = [
    "?BCALL", "?BRET", "?BDISPATCH",
    "?BANKED_ENTER_XDATA", "?BANKED_LEAVE_XDATA",
]
REFERENCE_SYMBOLS = [
    "?BCALL_FF", "?BRET_FF", "?BDISPATCH_FF",
    "?BANKED_ENTER_XDATA", "?BANKED_LEAVE_XDATA",
]
REFERENCE_MODULES = [
    "?BANKED_CODE_SUPPORT",
    "?BANKED_ENTER_XDATA",
    "?BANKED_LEAVE_XDATA",
]
ALL_CASES = ["ENTER", "LEAVE", "SEQUENCE", "BCALL", "BDISPATCH"]
NV0_CASES = ["ENTER", "BCALL", "BDISPATCH"]

# Link-resolved labels the independent model needs.  They are all exported by
# the test harness (banked_cc2530_test.s51), so their addresses come from the
# map, never from hard-coded values.
ADDRESS_LABELS = [
    "enter_return", "leave_return", "seq_return",
    "bcall_return", "bdispatch_return",
    "bcall_target", "dispatch_target", "dispatch_relay_data",
    "?V0",
]
SYMBOL_LINE = re.compile(r"^\s+([?A-Za-z_][?A-Za-z0-9_]*)\s+([0-9A-Fa-f]{8})(?:\s|$)")

WINDOW_BYTES = 40
STATE_BYTES = 47
RECORD_BYTES = WINDOW_BYTES + STATE_BYTES
LINE_CHARS = RECORD_BYTES * 2
CHUNK_LIMIT = 190_000

PSW_TABLE = [
    0xE4, 0x64, 0xE0, 0x60, 0x84, 0x04, 0x80, 0x00,
    0xEC, 0x6C, 0xE8, 0x68, 0xF4, 0x74, 0xFC, 0x7C,
]
BASES = [0x2018, 0x4000, 0x8000, 0xFFF0, 0x0008]
BANKS = [0x00, 0x01, 0x05, 0x7F, 0x80, 0xFF]
SP_VALUES = [0xD0, 0xD8, 0xE0, 0xE8, 0xF0]
MASK = (1 << 64) - 1

FIELD_LAYOUT = [
    ("a", 1),
    ("psw", 1),
    ("r0", 1), ("r1", 1), ("r2", 1), ("r3", 1),
    ("r4", 1), ("r5", 1), ("r6", 1), ("r7", 1),
    ("b", 1),
    ("dpl", 1), ("dph", 1),
    ("sp", 1),
    ("xsp_lo", 1), ("xsp_hi", 1),
    ("vb", 1),
    ("vregs", 16),
    ("cbank", 1),
    ("ea", 1),
    ("stack", 8),
    ("marker", 1),
    ("relay", 3),
]
FIELD_OFFSETS = {}
_offset = WINDOW_BYTES
for _name, _size in FIELD_LAYOUT:
    FIELD_OFFSETS[_name] = (_offset, _size)
    _offset += _size
assert _offset == RECORD_BYTES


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
        "-Z(IDATA)VREG=0x20",
        "-Z(IDATA)TEST_I=0x40",
        "-Z(XDATA)TEST_X=0x2000",
    ]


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
        data = list(vector)
        if len(data) != 28:
            raise AssertionError("vector record must contain 28 bytes")
        lines.append("        DB " + ", ".join(f"0x{byte:02X}" for byte in data))
    return "\n".join(lines) + "\n"


def make_test_source(vectors, run_leave_sequence):
    (WORK / "banked_cc2530_vectors.inc").write_text(vector_bytes(vectors))
    source = TEMPLATE.read_text()
    source = source.replace("@@COUNT_LO@@", str(len(vectors) & 0xFF))
    source = source.replace("@@COUNT_HI@@", str((len(vectors) >> 8) & 0xFF))
    if run_leave_sequence:
        sequence = "        LCALL run_leave\n        LCALL run_sequence"
    else:
        sequence = ""
    source = source.replace("@@RUN_LEAVE_SEQ@@", sequence)
    generated = WORK / "banked_cc2530_test_gen.s51"
    generated.write_text(source)
    assemble(generated, WORK / "banked_cc2530_test.r51", WORK)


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
    record = {"raw": raw, "window": raw[:WINDOW_BYTES]}
    for name, (offset, size) in FIELD_OFFSETS.items():
        record[name] = raw[offset:offset + size]
    return record


def map_modules(text, kind):
    return {line.split(":", 1)[1].strip() for line in text.splitlines()
            if f"{kind} MODULE, NAME :" in line}


def check_maps(reference, candidate):
    reference_map = (reference / "test.map").read_text(errors="replace")
    libraries = map_modules(reference_map, "LIBRARY")
    for module in REFERENCE_MODULES:
        if module not in libraries:
            raise AssertionError(f"reference map does not load IAR module {module}")
    for symbol in REFERENCE_SYMBOLS:
        if symbol not in reference_map:
            raise AssertionError(f"reference map does not mention {symbol}")
    if "banked_cc2530" in map_modules(reference_map, "PROGRAM"):
        raise AssertionError("reference map loads the candidate module")

    candidate_map = (candidate / "test.map").read_text(errors="replace")
    if "cl-pli-blxd" in candidate_map:
        raise AssertionError("candidate map mentions the IAR CLib")
    if map_modules(candidate_map, "LIBRARY"):
        raise AssertionError("candidate map loads a LIBRARY module")
    if "banked_cc2530" not in map_modules(candidate_map, "PROGRAM"):
        raise AssertionError("candidate map does not load banked_cc2530")
    print(
        f"maps: reference loads {', '.join(sorted(libraries))}; "
        f"candidate loads banked_cc2530 with no LIBRARY module", flush=True)


def check_symbols(object_path):
    # The UBROF dump mode belongs to the linker, not to the assembler: a8051
    # is an assembler and has no --dump-ubrof.  xlink --dump-ubrof writes the
    # symbol table of an object to stdout, where the scoped names are the
    # exported symbols.
    dump = subprocess.check_output([XLINK, "--dump-ubrof", object_path], text=True)
    names = set(re.findall(r"t_scoped_name\s+\S+\s+<01 '([^']*)'", dump))
    missing = [symbol for symbol in SYMBOLS if symbol not in names]
    if missing:
        raise AssertionError(
            "public symbols missing from xlink --dump-ubrof of "
            f"banked_cc2530.r51: {', '.join(missing)}")
    print(
        f"symbols: xlink --dump-ubrof lists {', '.join(SYMBOLS)} "
        f"in banked_cc2530.r51", flush=True)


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
            "link map lacks harness labels needed by the model: "
            + ", ".join(missing))

    memory = read_hex(directory / "code.hex")
    relay_address = symbols["dispatch_relay_data"]
    try:
        relay = bytes(memory[relay_address + index] for index in range(3))
    except KeyError as error:
        raise AssertionError(
            f"relay bytes not present in CODE image at {relay_address:04X}: {error}")
    target = symbols["dispatch_target"]
    if relay[0] != (target & 0xFF) or relay[1] != ((target >> 8) & 0xFF):
        raise AssertionError(
            f"relay low/high {relay[:2].hex()} do not match map "
            f"dispatch_target {target:04X}")
    page = (target >> 15) & 0xFF
    if relay[2] != page:
        raise AssertionError(
            f"linker page byte {relay[2]:02X} does not match bank {page:02X} "
            f"of dispatch_target {target:04X}")
    addresses = {name: symbols[name] for name in ADDRESS_LABELS}
    addresses["relay"] = relay
    return addresses


def record_order(cases):
    order = ["ENTER"]
    if "LEAVE" in cases:
        order += ["LEAVE", "SEQUENCE"]
    order += ["BCALL", "BDISPATCH"]
    if sorted(order) != sorted(cases):
        raise AssertionError(f"case list {cases} does not match records {order}")
    return order


def predict_frame(vector, addrs, case):
    vector = [byte & 0xFF for byte in vector]
    framesize = vector[0]
    old_xsp = vector[1] | (vector[2] << 8)
    nv = framesize - 8
    seed = vector[21]
    vregs = bytes((seed + index) & 0xFF for index in range(16))
    r6 = vector[13]
    r7 = vector[14]
    vb = vector[22]
    dpl = vector[17]
    dph = vector[18]
    if case == "ENTER":
        return_lo, return_hi, bank = vector[5], vector[6], vector[4]
    elif case == "SEQUENCE":
        return_lo = addrs["seq_return"] & 0xFF
        return_hi = (addrs["seq_return"] >> 8) & 0xFF
        bank = vector[4]
    elif case == "LEAVE":
        return_lo = addrs["leave_return"] & 0xFF
        return_hi = (addrs["leave_return"] >> 8) & 0xFF
        bank = vector[4]
        dpl, dph = vector[24], vector[25]
    else:
        raise AssertionError(f"no frame for case {case}")
    frame = [r6, vb] + list(vregs[:nv]) + [r7, return_lo, return_hi, bank, dpl, dph]
    if len(frame) != framesize:
        raise AssertionError(
            f"frame built for {case} has {len(frame)} bytes, expected {framesize}")
    return frame, vregs


def check_model(record, vector, case, addrs, context):
    vector = [byte & 0xFF for byte in vector]
    framesize = vector[0]
    old_xsp = vector[1] | (vector[2] << 8)
    ea = vector[3]
    bank = vector[4]
    r = [vector[7 + index] for index in range(8)]
    b = vector[16]
    dpl0 = vector[17]
    dph0 = vector[18]
    cbank0 = vector[20]
    seed = vector[21]
    vb = vector[22]
    sp = vector[23]
    filler0 = vector[24]
    filler1 = vector[25]
    spare_marker = vector[26]
    nv = framesize - 8
    if not 0 <= nv <= 16:
        raise AssertionError(f"{context}: framesize {framesize} gives nv={nv}")
    base = (old_xsp - framesize) & 0xFFFF
    vregs = bytes((seed + index) & 0xFF for index in range(16))
    window = {(base - 4 + index) & 0xFFFF: index ^ 0x5A for index in range(40)}
    stack = {}
    count = 0

    def fail(message):
        raise AssertionError(f"{context}: {message}")

    def expect_byte(name, want):
        nonlocal count
        got = record[name][0]
        if got != want:
            fail(f"{name} is {got:02X}, expected {want:02X}")
        count += 1

    def expect_bytes(name, want):
        nonlocal count
        got = bytes(record[name])
        want = bytes(want)
        if got != want:
            fail(f"{name} is {got.hex()}, expected {want.hex()}")
        count += 1

    def expect_stack(index, want):
        nonlocal count
        got = record["stack"][index]
        if got != want:
            fail(f"stack above SP [{index}] is {got:02X}, expected {want:02X}")
        count += 1

    xsp = old_xsp
    a_value = 0
    r0_value = r[0]
    r6_value = r[6]
    r7_value = r[7]
    dpl = dpl0
    dph = dph0
    cbank = cbank0
    marker = 0

    predict_window = True
    if case in ("ENTER", "SEQUENCE"):
        enter_lo = addrs["enter_return"] & 0xFF
        enter_hi = (addrs["enter_return"] >> 8) & 0xFF
        if case == "ENTER" and nv == 0:
            # With nv == 0 the frame code runs DJNZ R6 with R6 == 0, i.e. 256
            # iterations: the "frame" overflows into the surrounding XDATA and
            # its bytes depend on idata left by earlier calls, so the window
            # cannot be predicted from the vector alone.  The registers, SP,
            # ?XSP and the return-context bytes on the idata stack are still
            # fully determined by the vector.
            predict_window = False
            window[base] = r[6]
            window[(base + 1) & 0xFFFF] = vb
            xsp = base
            a_value = enter_hi
            r0_value = enter_lo
            r6_value = enter_hi
            advanced = (base + 2 + 256 + 1 + 5) & 0xFFFF
            dpl, dph = advanced & 0xFF, (advanced >> 8) & 0xFF
            cbank = cbank0
            stack.update({
                0: enter_lo, 1: enter_hi, 2: vector[4],
                3: enter_lo, 4: enter_hi, 5: dpl0, 6: dph0,
            })
        elif case == "SEQUENCE" and nv == 0:
            raise AssertionError(
                f"{context}: nv=0 sequence is not produced by the harness")
        else:
            frame, _ = predict_frame(vector, addrs, case)
            for index, value in enumerate(frame):
                window[(base + index) & 0xFFFF] = value
            if case == "ENTER":
                xsp = base
                a_value = enter_hi
                r0_value = enter_lo
                r6_value = enter_hi
                dpl, dph = old_xsp & 0xFF, (old_xsp >> 8) & 0xFF
                cbank = cbank0
                stack.update({
                    0: enter_lo, 1: enter_hi, 2: vector[4],
                    3: enter_lo, 4: enter_hi, 5: dpl0, 6: dph0,
                })
            else:
                leave_lo = addrs["seq_return"] & 0xFF
                leave_hi = (addrs["seq_return"] >> 8) & 0xFF
                xsp = old_xsp
                a_value = dph0
                r0_value = (addrs["?V0"] + nv) & 0xFF
                dpl, dph = dpl0, dph0
                cbank = bank
                stack.update({
                    0: leave_lo, 1: leave_hi, 2: bank, 3: dpl0, 4: dph0,
                })
    elif case == "LEAVE":
        frame, _ = predict_frame(vector, addrs, case)
        for index, value in enumerate(frame):
            window[(base + index) & 0xFFFF] = value
        leave_lo = addrs["leave_return"] & 0xFF
        leave_hi = (addrs["leave_return"] >> 8) & 0xFF
        xsp = old_xsp
        a_value = filler1
        r0_value = (addrs["?V0"] + nv) & 0xFF
        r6_value = r[6]
        r7_value = r[7]
        dpl, dph = filler0, filler1
        cbank = bank
        stack.update({
            0: leave_lo, 1: leave_hi, 2: bank, 3: filler0, 4: filler1,
        })
    elif case == "BCALL":
        # The stub records the bank that the callee actually sees at the
        # frame base, and it preserves A and DPTR, so the post-call record
        # exposes ?BCALL's own outputs.
        window[base] = bank
        bcall_target = addrs["bcall_target"]
        xsp = old_xsp
        a_value = 0
        r0_value = r[0]
        r6_value = r[6]
        r7_value = r[7]
        dpl, dph = bcall_target & 0xFF, (bcall_target >> 8) & 0xFF
        cbank = cbank0
        marker = spare_marker
        return_address = addrs["bcall_return"]
        stack.update({
            0: return_address & 0xFF, 1: (return_address >> 8) & 0xFF,
            2: cbank0,
        })
    elif case == "BDISPATCH":
        target = addrs["dispatch_target"]
        relay = addrs["relay"]
        xsp = old_xsp
        a_value = spare_marker
        r0_value = r[0]
        r6_value = r[6]
        r7_value = r[7]
        dpl = addrs["dispatch_relay_data"] & 0xFF
        dph = (addrs["dispatch_relay_data"] >> 8) & 0xFF
        cbank = cbank0
        marker = spare_marker
        return_address = addrs["bdispatch_return"]
        stack.update({
            0: return_address & 0xFF, 1: (return_address >> 8) & 0xFF,
            2: cbank0, 3: target & 0xFF, 4: (target >> 8) & 0xFF,
        })
    else:
        raise AssertionError(f"unknown case {case}")

    expected_window = bytes(window[(base - 4 + index) & 0xFFFF]
                            for index in range(40))
    if predict_window:
        expect_bytes("window", expected_window)
    else:
        got = bytes(record["window"][:6])
        if got != expected_window[:6]:
            fail(f"window[0:6] is {got.hex()}, expected "
                 f"{expected_window[:6].hex()} (the rest is the nv=0 DJNZ "
                 "overflow and is not predicted from the vector)")
        count += 1
    expect_byte("a", a_value)
    expect_byte("r0", r0_value)
    expect_byte("r1", r[1])
    expect_byte("r2", r[2])
    expect_byte("r3", r[3])
    expect_byte("r4", r[4])
    expect_byte("r5", r[5])
    expect_byte("r6", r6_value)
    expect_byte("r7", r7_value)
    expect_byte("b", b)
    expect_byte("dpl", dpl)
    expect_byte("dph", dph)
    expect_byte("sp", sp)
    expect_byte("xsp_lo", xsp & 0xFF)
    expect_byte("xsp_hi", (xsp >> 8) & 0xFF)
    expect_byte("vb", vb)
    expect_bytes("vregs", vregs)
    expect_byte("cbank", cbank)
    expect_byte("ea", ea)
    expect_byte("marker", marker)
    expect_bytes("relay", addrs["relay"])
    for index in sorted(stack):
        expect_stack(index, stack[index])
    return count


MODEL_ASSERTIONS = 0


def run_chunk(vectors, cases, executable, check_linkage):
    global MODEL_ASSERTIONS
    make_test_source(vectors, "LEAVE" in cases)
    reference = link(
        "reference", WORK / "banked_cc2530_test.r51",
        ["-C", CLIB, "-e?BCALL_FF=?BCALL", "-e?BRET_FF=?BRET",
         "-e?BDISPATCH_FF=?BDISPATCH"])
    candidate = link(
        "candidate", WORK / "banked_cc2530_test.r51",
        [WORK / "banked_cc2530.r51"])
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
        if len(output) >= 200_000:
            raise AssertionError(f"simulator output truncated at {len(output)} bytes")
        outputs.append(output)
    if outputs[0] != outputs[1]:
        lines_a = outputs[0].splitlines()
        lines_b = outputs[1].splitlines()
        index = next((i for i, (a, b) in enumerate(zip(lines_a, lines_b)) if a != b), 0)
        raise AssertionError(
            "candidate differs from IAR reference in results or post-call state; "
            f"first differing line {index + 1}:\nreference: "
            f"{lines_a[index] if index < len(lines_a) else '<missing>'}\n"
            f"candidate: {lines_b[index] if index < len(lines_b) else '<missing>'}")

    order = record_order(cases)
    expected = len(vectors) * len(order)
    for output in outputs:
        lines = [line for line in output.splitlines() if line]
        if len(lines) != expected:
            raise AssertionError(f"expected {expected} records, got {len(lines)}")
        for position, line in enumerate(lines):
            vector_index = position // len(order)
            vector = vectors[vector_index]
            case = order[position % len(order)]
            record = parse_record(line)
            context = (f"vector {vector_index} ({vector}) {case} record")
            MODEL_ASSERTIONS += check_model(
                record, vector, case, candidate_addresses, context)
    return outputs[0]


def make_vector(framesize, old_xsp, ea, bank, ret_lo, ret_hi, r0, r1, r2, r3,
                r4, r5, r6, r7, a, b, dptr_lo, dptr_hi, psw_index, cbank,
                seed, vb, sp, filler0, filler1, marker, spare):
    return [
        framesize, old_xsp & 0xFF, (old_xsp >> 8) & 0xFF, ea, bank, ret_lo, ret_hi,
        r0, r1, r2, r3, r4, r5, r6, r7, a, b, dptr_lo, dptr_hi,
        psw_index, cbank, seed, vb, sp, filler0, filler1, marker, spare,
    ]


def directed_vectors():
    vectors = []
    index = 0
    for nv in range(1, 17):
        framesize = 8 + nv
        for base in BASES:
            for ea in (0, 1):
                for psw_index in range(16):
                    state, value = splitmix(0x1111_0000 + index)
                    vectors.append(make_vector(
                        framesize, base, ea, BANKS[index % len(BANKS)],
                        value & 0xFF, (value >> 8) & 0xFF,
                        0x10 + index, 0x20 + index, 0x30 + index, 0x40 + index,
                        0x50 + index, 0x60 + index, 0x70 + index, 0x80 + index,
                        (value >> 16) & 0xFF, (value >> 24) & 0xFF,
                        (value >> 32) & 0xFF, (value >> 40) & 0xFF,
                        psw_index, BANKS[(index + 2) % len(BANKS)],
                        (value >> 48) & 0xFF, (value >> 56) & 0xFF,
                        SP_VALUES[index % len(SP_VALUES)],
                        (index * 3) & 0xFF, (index * 5) & 0xFF,
                        ((index * 7) + 0x30) & 0xFF, index & 0xFF))
                    index += 1
    return vectors


def nv0_vectors():
    vectors = []
    index = 0
    for base in BASES:
        for ea in (0, 1):
            for psw_index in range(16):
                state, value = splitmix(0x2222_0000 + index)
                vectors.append(make_vector(
                    8, base, ea, BANKS[index % len(BANKS)],
                    value & 0xFF, (value >> 8) & 0xFF,
                    0x10 + index, 0x20 + index, 0x30 + index, 0x40 + index,
                    0x50 + index, 0x60 + index, 0x70 + index, 0x80 + index,
                    (value >> 16) & 0xFF, (value >> 24) & 0xFF,
                    (value >> 32) & 0xFF, (value >> 40) & 0xFF,
                    psw_index, BANKS[(index + 1) % len(BANKS)],
                    (value >> 48) & 0xFF, (value >> 56) & 0xFF,
                    SP_VALUES[index % len(SP_VALUES)],
                    (index * 3) & 0xFF, (index * 5) & 0xFF,
                    ((index * 7) + 0x30) & 0xFF, index & 0xFF))
                index += 1
    return vectors


def random_vectors(count, seed=0x5EED_B4C1_2530_0001):
    state = seed
    vectors = []
    for _ in range(count):
        state, value = splitmix(state)
        nv = 1 + (value % 16)
        framesize = 8 + nv
        old_xsp = BASES[(value >> 4) % len(BASES)]
        ea = (value >> 8) & 1
        bank = (value >> 9) & 0xFF
        ret_lo = (value >> 16) & 0xFF
        ret_hi = (value >> 24) & 0xFF
        state, value2 = splitmix(state)
        r = [(value2 >> (8 * i)) & 0xFF for i in range(8)]
        a = (value2 >> 16) & 0xFF
        b = (value2 >> 24) & 0xFF
        dptr_lo = (value2 >> 32) & 0xFF
        dptr_hi = (value2 >> 40) & 0xFF
        psw_index = (value2 >> 48) & 0x0F
        cbank = (value2 >> 52) & 0xFF
        seed_v = (value2 >> 60) & 0xFF
        state, value3 = splitmix(state)
        vb = value3 & 0xFF
        sp = 0xD0 + ((value3 >> 8) % 0x21)
        filler0 = (value3 >> 16) & 0xFF
        filler1 = (value3 >> 24) & 0xFF
        marker = (value3 >> 32) & 0xFF
        spare = (value3 >> 40) & 0xFF
        vectors.append(make_vector(
            framesize, old_xsp, ea, bank, ret_lo, ret_hi,
            r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7],
            a, b, dptr_lo, dptr_hi, psw_index, cbank,
            seed_v, vb, sp, filler0, filler1, marker, spare))
    return vectors


def chunks(items, size):
    return [items[index:index + size] for index in range(0, len(items), size)]


def chunk_size(cases):
    return max(1, min(600, CHUNK_LIMIT // (len(cases) * (LINE_CHARS + 1))))


def mutate_bcall_nop_bank(text):
    block = (
        "PUSH ?CBANK\n"
        "        MOV ?CBANK,A\n"
        "        CLR A\n"
        "        JMP @A+DPTR"
    )
    if text.count(block) != 1:
        raise AssertionError(
            "?BCALL body not found verbatim; cannot apply the ?CBANK mutation")
    return text.replace(
        block,
        "PUSH ?CBANK\n"
        "        NOP\n"
        "        CLR A\n"
        "        JMP @A+DPTR")


def mutate_enter_drop_inc_dptr(text):
    begin = text.index("?BANKED_ENTER_XDATA:")
    end = text.index("?BANKED_LEAVE_XDATA:")
    region = text[begin:end]
    position = region.find("INC DPTR")
    if position < 0:
        raise AssertionError(
            "no INC DPTR in ?BANKED_ENTER_XDATA; cannot apply the frame mutation")
    mutated_region = region[:position] + "NOP" + region[position + len("INC DPTR"):]
    return text[:begin] + mutated_region + text[end:]


def build_variant_source(name, transform):
    text = MODULE.read_text()
    mutated = transform(text)
    if mutated == text:
        raise AssertionError(f"mutation {name} did not change the source")
    directory = WORK / name
    directory.mkdir(exist_ok=True)
    source = directory / "banked_cc2530_mutated.s51"
    source.write_text(mutated)
    obj = directory / "banked_cc2530_mutated.r51"
    assemble(source, obj, ROOT / "runtime" / "inc")
    return source, obj


def control_mutations(executable):
    vectors = nv0_vectors()[:8]
    make_test_source(vectors, False)
    reference = link(
        "mutation_reference", WORK / "banked_cc2530_test.r51",
        ["-C", CLIB, "-e?BCALL_FF=?BCALL", "-e?BRET_FF=?BRET",
         "-e?BDISPATCH_FF=?BDISPATCH"])
    reference_output = run_image(reference, executable)
    expected = len(vectors) * len(NV0_CASES)
    if len([line for line in reference_output.splitlines() if line]) != expected:
        raise AssertionError("mutation reference produced the wrong record count")

    mutations = [
        ("bcall-mov-cbank-to-nop", "MOV ?CBANK,A -> NOP in ?BCALL",
         mutate_bcall_nop_bank),
        ("enter-drop-inc-dptr",
         "first INC DPTR of the ?BANKED_ENTER_XDATA frame fill -> NOP",
         mutate_enter_drop_inc_dptr),
    ]
    results = []
    for name, description, transform in mutations:
        source, obj = build_variant_source(name, transform)
        candidate = link(
            name + "_candidate", WORK / "banked_cc2530_test.r51", [obj])
        map_text = (candidate / "test.map").read_text(errors="replace")
        if str(obj) not in map_text:
            raise AssertionError(
                f"mutated candidate map does not load the mutated object {obj}")
        if str(MODULE) in map_text:
            raise AssertionError(
                "mutated candidate map loads the repository module instead "
                "of the mutated copy")
        if "banked_cc2530" not in map_modules(map_text, "PROGRAM"):
            raise AssertionError(
                "mutated candidate map does not load the mutated banked_cc2530 module")
        if "cl-pli-blxd" in map_text:
            raise AssertionError("mutated candidate map mentions the IAR CLib")
        output = run_image(candidate, executable)
        if output == reference_output:
            raise AssertionError(
                f"control mutation {name} ({description}) was NOT detected")
        results.append((name, description, source))
        print(f"mutation {name}: detected; {description}; {source}", flush=True)
    return results


WORK = None


def main():
    global WORK
    if not CLIB.is_file():
        raise RuntimeError(f"reference CLib not found: {CLIB}")
    if os.environ.get("BANKED_CC2530_WORK"):
        WORK = Path(os.environ["BANKED_CC2530_WORK"])
        WORK.mkdir(parents=True, exist_ok=True)
        cleanup = False
    else:
        WORK = Path(tempfile.mkdtemp(prefix="cc8051-banked-cc2530-"))
        cleanup = True
    try:
        assemble(MODULE, WORK / "banked_cc2530.r51", ROOT / "runtime" / "inc")
        check_symbols(WORK / "banked_cc2530.r51")
        run(["rustc", "--edition", "2021", "-O", SIM_SOURCE,
             "-o", WORK / "banked_cc2530_sim"])
        executable = WORK / "banked_cc2530_sim"

        directed = directed_vectors()
        nv0 = nv0_vectors()
        random = random_vectors(int(os.environ.get("BANKED_CC2530_RANDOM", "10000")))

        digest = hashlib.sha256()
        linkage_checked = False
        calls = 0

        normal = directed + random
        for group in chunks(normal, chunk_size(ALL_CASES)):
            print(f"chunk: {len(group)} vectors, all five calls", flush=True)
            output = run_chunk(group, ALL_CASES, executable, not linkage_checked)
            linkage_checked = True
            digest.update(output.encode())
            calls += len(group) * len(ALL_CASES)

        for group in chunks(nv0, chunk_size(NV0_CASES)):
            print(f"chunk: {len(group)} nv=0 vectors, enter/bcall/bdispatch", flush=True)
            output = run_chunk(group, NV0_CASES, executable, not linkage_checked)
            linkage_checked = True
            digest.update(output.encode())
            calls += len(group) * len(NV0_CASES)

        mutations = control_mutations(executable)

        print(
            f"PASS: {len(directed)} directed nv=1..16 vectors, "
            f"{len(nv0)} directed nv=0 vectors (leave/sequence omitted), "
            f"{len(random)} pseudo-random vectors; {calls} calls; "
            f"results and full post-call state byte-identical; "
            f"independent model checked {MODEL_ASSERTIONS} assertions with 0 failures; "
            f"{len(mutations)} control mutations detected; "
            f"shared output sha256 {digest.hexdigest()}")
    finally:
        if cleanup:
            shutil.rmtree(WORK, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
    except (subprocess.CalledProcessError, AssertionError, RuntimeError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        sys.exit(1)
