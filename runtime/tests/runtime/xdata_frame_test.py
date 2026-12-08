#!/usr/bin/env python3
"""Differential test for the second half of phase 2, group 6 (xdata frames).

?FUNC_ENTER_XDATA / ?FUNC_LEAVE_XDATA and
?INTERRUPT_ENTER_XSP / ?INTERRUPT_LEAVE_XSP are exercised by synthetic
ENTER/LEAVE pairs and by a compiled C probe.  The same harness and probe are
linked twice: against the IAR CLib (reference) and against
runtime/src/xdata_stack.s51 plus runtime/src/move_long8.s51 (candidate).

Every vector runs one frame scenario and prints two fixed 140 byte records
(the state after the ENTER part and after the LEAVE part, or two identical
records for a single call).  The candidate output must equal the reference
byte for byte.

The independent Python model and the control mutation are intentionally not
part of this file; vector generation, chunking, record parsing and the field
layout are kept separate so they can be added later.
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
ICC8051 = Path(os.environ.get("ICC8051", "/tmp/cc8051-baseline-tools/icc8051/release/icc8051"))
XLINK = Path(os.environ.get("EXEC_XLINK", ROOT / "xlink" / "app" / "target" / "release" / "xlink"))
CLIB = Path(os.environ.get("EXEC_CLIB") or Path(__file__).resolve().parents[3] / "8051/lib/clib/cl-pli-blxd-1e16x01.r51")
MODULE = ROOT / "runtime" / "src" / "xdata_stack.s51"
MOVE_MODULE = ROOT / "runtime" / "src" / "move_long8.s51"
PROBE = TESTS / "xdata_stack_callsites.c"
TEMPLATE = TESTS / "xdata_frame_test.s51"
SIM_RS = TESTS / "xdata_frame_sim.rs"

VECTOR_SIZE = 46
FRAME_WINDOW = 64
PROBE_WINDOW = 32
RECORD_BYTES = FRAME_WINDOW + PROBE_WINDOW + 14 + 2 + 1 + 16 + 1 + 8 + 2
LINE_CHARS = RECORD_BYTES * 2
RECORDS_PER_VECTOR = 2
OUTPUT_LIMIT = 200_000
CHUNK = min(600, 190_000 // (RECORDS_PER_VECTOR * (LINE_CHARS + 1)))
MASK = (1 << 64) - 1

SCOPE = [
    "?FUNC_ENTER_XDATA",
    "?FUNC_LEAVE_XDATA",
    "?INTERRUPT_ENTER_XSP",
    "?INTERRUPT_LEAVE_XSP",
]

PROBE_SCOPE = [
    "?ALLOC_XSTACK8",
    "?DEALLOC_XSTACK8",
    "?CALL_IND",
    "?XSTACK_DISP0_8",
    "?V0", "?V1", "?V2", "?V3", "?V4", "?V5",
    "__INIT_XDATA_Z",
] + SCOPE

# Harness labels read from the xlink map, never hard-coded.
ADDRESS_LABELS = [
    "vectors",
    "dead_func_body", "dead_irq_body",
    "func_enter_after", "func_leave_after", "func_seq_after",
    "irq_enter_after", "irq_leave_after", "irq_seq_after",
    "nest_func_outer_after", "nest_func_inner_after",
    "nest_irq_outer_after", "nest_irq_inner_after",
    "fii_irq_after", "fii_func_after", "alloc_after",
    "isr_main_after", "isr_entry", "probe_run_after", "probe_isr_after",
    # The independent model needs the LCALL continuation addresses and a few
    # harness/scene cells; they are exported in the generated copy of the
    # template so the addresses still come from the xlink map.
    "?V0",
    "xdata_probe_input", "xdata_probe_output",
    "xdata_probe_value", "xdata_probe_bias",
    "func_seq_mid", "irq_seq_mid",
    "nest_func_outer_enter", "nest_func_inner_enter",
    "nest_irq_outer_enter", "nest_irq_inner_enter",
    "fii_irq_enter", "fii_func_enter", "alloc_enter", "isr_main_enter",
    "st_stack",
]

MODEL_PUBLIC_LABELS = [
    "func_seq_mid", "irq_seq_mid",
    "nest_func_outer_enter", "nest_func_inner_enter",
    "nest_irq_outer_enter", "nest_irq_inner_enter",
    "fii_irq_enter", "fii_func_enter", "alloc_enter", "isr_main_enter",
    "st_stack",
]

FUNC_ENTER, FUNC_LEAVE, FUNC_SEQ = 0, 1, 2
IRQ_ENTER, IRQ_LEAVE, IRQ_SEQ = 3, 4, 5
FUNC_NEST2, IRQ_NEST2, FUNC_IN_IRQ = 6, 7, 8
ALLOC_IN_FUNC, ISR_LIVE, PROBE_RUN = 9, 10, 11
CASE_COUNT = 12

CASE_NAMES = {
    FUNC_ENTER: "func_enter", FUNC_LEAVE: "func_leave", FUNC_SEQ: "func_seq",
    IRQ_ENTER: "irq_enter", IRQ_LEAVE: "irq_leave", IRQ_SEQ: "irq_seq",
    FUNC_NEST2: "func_nest2", IRQ_NEST2: "irq_nest2",
    FUNC_IN_IRQ: "func_in_irq", ALLOC_IN_FUNC: "alloc_in_func",
    ISR_LIVE: "isr_live", PROBE_RUN: "probe_run",
}

# Calls into the module under test made directly by each scenario.  The probe
# scenario counts its two entry points; their internal calls are made by the
# compiler-generated code.
CASE_CALLS = {
    FUNC_ENTER: 1, FUNC_LEAVE: 1, FUNC_SEQ: 2,
    IRQ_ENTER: 1, IRQ_LEAVE: 1, IRQ_SEQ: 2,
    FUNC_NEST2: 4, IRQ_NEST2: 4, FUNC_IN_IRQ: 4,
    ALLOC_IN_FUNC: 4, ISR_LIVE: 5, PROBE_RUN: 2,
}

F_CASE, F_NV1, F_NV2, F_XSPL, F_XSPH, F_EA, F_PSWI = 0, 1, 2, 3, 4, 5, 6
F_R = 7
F_B, F_DPLL, F_DPHH = 15, 16, 17
F_V0 = 18
F_VB, F_SP, F_ALLOC, F_ISRNV, F_SAVED, F_SEED = 34, 35, 36, 37, 38, 39
F_BASEL, F_BASEH = 40, 41
F_PROBEVAL, F_PROBEBL, F_PROBEBH, F_RESERVED = 42, 43, 44, 45

FIELD_LAYOUT = [
    ("frame_window", FRAME_WINDOW),
    ("probe_window", PROBE_WINDOW),
    ("a", 1), ("psw", 1),
    ("r0", 1), ("r1", 1), ("r2", 1), ("r3", 1),
    ("r4", 1), ("r5", 1), ("r6", 1), ("r7", 1),
    ("b", 1), ("dpl", 1), ("dph", 1), ("sp", 1),
    ("xsp", 2),
    ("vb", 1),
    ("vregs", 16),
    ("ea", 1),
    ("stack", 8),
    ("case", 1),
    ("isr_count", 1),
]
FIELD_OFFSETS = {}
_offset = 0
for _name, _size in FIELD_LAYOUT:
    FIELD_OFFSETS[_name] = (_offset, _size)
    _offset += _size
assert _offset == RECORD_BYTES, (_offset, RECORD_BYTES)

PSW_TABLE = [
    0xE4, 0x64, 0xE0, 0x60, 0x84, 0x04, 0x80, 0x00,
    0xEC, 0x6C, 0xE8, 0x68, 0xF4, 0x74, 0xFC, 0x7C,
]
PSW_INDICES = [0, 3, 5, 7, 8, 10, 12, 14]
PSW_RANDOM = list(range(16))

# Bases are frame bases, not ?XSP inputs; make_vector derives ?XSP from the
# frame size.  None of these windows (base-32..base+31) touches 0x7000/1.
BASES = [0x0401, 0x0001, 0x2018, 0x4000, 0xFFF0]
RANDOM_BASES = BASES + [0x8000, 0x1234, 0x5000, 0x6000, 0x1000, 0x0080, 0x00FF]
SP_VALUES = [0xE0, 0xE8, 0xF0]

MODULE_RE = re.compile(r"^\s*(LIBRARY|PROGRAM) MODULE, NAME : (\S+)")
SYMBOL_LINE = re.compile(
    r"^\s+([?A-Za-z_][?A-Za-z0-9_]*)\s+([0-9A-Fa-f]{8})(?:\s|$)")
HEX_LINE = re.compile(r"^\s+([0-9A-Fa-f]{8})\b")
SCOPED = re.compile(r"t_scoped_name\s+\S+\s+<01 '([^']*)'")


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


def compile_probe(source, output):
    run([
        ICC8051, source, "--silent",
        "--code_model", "banked", "--data_model", "large",
        "--calling_convention", "xdata_reentrant",
        "--core=plain", "--dptr=16,1", "--place_constants=data_rom",
        "--nr_virtual_regs", "16", "-Ohz", "-e",
        f"-I{ROOT / 'runtime' / 'inc'}", f"-I{ROOT / 'runtime' / 'inc' / 'clib'}",
        "-o", output,
    ], env=dict(os.environ, ICC8051_A8051=str(A8051)))


def placements():
    return [
        "-Z(CODE)RESET=0",
        "-Z(CODE)IVECT=0x000B",
        "-Z(CODE)RCODE=0x0100",
        "-Z(CODE)NEAR_CODE=0x7000",
        "-Z(DATA)VREG=0x20",
        "-Z(IDATA)TEST_I=0x48",
        "-Z(XDATA)XDATA_Z=0x1F00",
    ]


def link(name, extra):
    directory = WORK / name
    directory.mkdir(exist_ok=True)
    command = [XLINK, WORK / "xdata_frame_test.r51",
               WORK / "xdata_stack_callsites.r51"] + extra + [
        "-s", "test_entry",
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
    (WORK / "xdata_frame_vectors.inc").write_text(vector_bytes(vectors))
    source = TEMPLATE.read_text()
    source = source.replace("@@COUNT_LO@@", str(len(vectors) & 0xFF))
    source = source.replace("@@COUNT_HI@@", str((len(vectors) >> 8) & 0xFF))
    source = source.replace(
        "        NAME xdata_frame_test",
        "        NAME xdata_frame_test\n        PUBLIC "
        + ",".join(MODEL_PUBLIC_LABELS))
    generated = WORK / "xdata_frame_test_gen.s51"
    generated.write_text(source)
    assemble(generated, WORK / "xdata_frame_test.r51", WORK)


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
            "reference map does not define these frame symbols in an IAR "
            f"library module: {', '.join(missing)}")
    if "xdata_stack" in map_modules(reference_map, "PROGRAM"):
        raise AssertionError("reference map loads the candidate xdata_stack module")
    reference_libraries = map_modules(reference_map, "LIBRARY")

    candidate_map = (candidate / "test.map").read_text(errors="replace")
    if "cl-pli-blxd" in candidate_map:
        raise AssertionError("candidate map mentions the IAR CLib")
    libraries = map_modules(candidate_map, "LIBRARY")
    if libraries:
        raise AssertionError(
            "candidate map loads a LIBRARY module: " + ", ".join(sorted(libraries)))
    programs = map_modules(candidate_map, "PROGRAM")
    for required in ("xdata_stack", "move_long8"):
        if required not in programs:
            raise AssertionError(f"candidate map does not load {required}")
    if "xdata_stack_callsites" not in programs:
        raise AssertionError("candidate map does not load the compiled C probe")
    print(
        "maps: reference loads frame symbols from IAR library modules "
        f"({', '.join(sorted(reference_libraries))}); candidate loads "
        f"{', '.join(sorted(programs))} with no LIBRARY module", flush=True)


def check_symbols(object_path):
    dump = subprocess.check_output([XLINK, "--dump-ubrof", object_path], text=True)
    names = set(SCOPED.findall(dump))
    missing = [symbol for symbol in SCOPE if symbol not in names]
    if missing:
        raise AssertionError(
            "xlink --dump-ubrof of xdata_stack.r51 lacks: " + ", ".join(missing))
    print(f"symbols: xlink --dump-ubrof lists all {len(SCOPE)} frame symbols", flush=True)


def check_probe_symbols(object_path):
    dump = subprocess.check_output([XLINK, "--dump-ubrof", object_path], text=True)
    names = set(SCOPED.findall(dump))
    present = [symbol for symbol in PROBE_SCOPE if symbol in names]
    missing = [symbol for symbol in SCOPE if symbol not in names]
    if missing:
        raise AssertionError(
            "the compiled probe does not reference: " + ", ".join(missing))
    print("probe: compiled C object references " + ", ".join(present), flush=True)


MUTATION_FUNC = "func_enter_incdptr"
MUTATION_IRQ = "interrupt_leave_movpsw"


def mutation_region(source, start_marker, end_marker):
    start = source.index(start_marker)
    end = source.index(end_marker, start)
    return start, end


def mutate_module(label):
    source = MODULE.read_text()
    if label == MUTATION_FUNC:
        start, end = mutation_region(
            source, "?FUNC_ENTER_XDATA:", "?FUNC_LEAVE_XDATA:")
        mutated, count = re.subn(r"^        INC DPTR$", "        NOP",
                                 source[start:end], count=1, flags=re.M)
        description = "?FUNC_ENTER_XDATA frame fill: INC DPTR -> NOP"
    elif label == MUTATION_IRQ:
        start, end = mutation_region(
            source, "?INTERRUPT_LEAVE_XSP:", "?PUSH_XSTACK_I_FOUR:")
        mutated, count = re.subn(r"^        MOV PSW,A$", "        NOP",
                                 source[start:end], count=1, flags=re.M)
        description = "?INTERRUPT_LEAVE_XSP: MOV PSW,A -> NOP"
    else:
        raise AssertionError(f"unknown mutation {label}")
    if count != 1:
        raise AssertionError(
            f"mutation {label} matched {count} instructions, expected exactly one")
    mutated_source = source[:start] + mutated + source[end:]
    directory = WORK / f"mutation_{label}"
    directory.mkdir(exist_ok=True)
    source_path = directory / "xdata_stack.s51"
    source_path.write_text(mutated_source)
    object_path = directory / "xdata_stack.r51"
    assemble(source_path, object_path, ROOT / "runtime" / "inc")
    return object_path, description


def check_mutated_map(directory, object_path):
    text = (directory / "test.map").read_text(errors="replace")
    if "cl-pli-blxd" in text:
        raise AssertionError("mutated candidate map still mentions the IAR CLib")
    libraries = map_modules(text, "LIBRARY")
    if libraries:
        raise AssertionError(
            "mutated candidate map loads a LIBRARY module: "
            + ", ".join(sorted(libraries)))
    expected = object_path.resolve()
    file_names = []
    for line in text.splitlines():
        if "FILE NAME :" in line:
            file_names.append(Path(line.split(":", 1)[1].strip()).resolve())
    if expected not in file_names:
        raise AssertionError(
            "mutated candidate map does not list the mutated object "
            f"{expected} in a FILE NAME line; it lists: "
            + ", ".join(str(path) for path in file_names))
    if "PROGRAM MODULE, NAME : xdata_stack" not in text:
        raise AssertionError(
            "mutated candidate map does not load the mutated xdata_stack module")


def run_image_bytes(directory, executable):
    env = dict(os.environ, SIM_STEPS="600000000")
    completed = subprocess.run(
        [str(executable), str(directory / "code.hex"), str(directory / "xdata.hex")],
        env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return completed.stdout, completed.returncode


def run_mutation(vectors, label, executable):
    object_path, description = mutate_module(label)
    make_test_source(vectors)
    reference = link(f"mutation_{label}_ref", ["-C", CLIB])
    candidate = link(f"mutation_{label}_cand", [
        object_path, WORK / "move_long8.r51",
    ])
    check_mutated_map(candidate, object_path)
    reference_output, _ = run_image_bytes(reference, executable)
    mutated_output, mutated_status = run_image_bytes(candidate, executable)
    if reference_output == mutated_output:
        raise AssertionError(
            f"mutation {label} ({description}) is not observable: the mutated "
            "candidate output still equals the IAR reference")
    differing = sum(
        1 for a, b in zip(reference_output.splitlines(),
                          mutated_output.splitlines()) if a != b)
    if mutated_status != 0:
        detail = "; the mutated image also stopped early (status " \
            f"{mutated_status}), so the difference is visible as a truncated run"
    else:
        detail = ""
    print(
        f"mutation {label}: {description}; mutated candidate differs from the "
        f"IAR reference on {differing} of {RECORDS_PER_VECTOR * len(vectors)} "
        f"records and the map FILE NAME line points at the mutated object{detail}",
        flush=True)
    return description, differing


def run_mutations(executable):
    directed = directed_vectors()
    func_vectors = [v for v in directed if v[F_CASE] == FUNC_ENTER][:96]
    # A bare INTERRUPT_LEAVE is entered with the live PSW equal to the PSW the
    # harness preloaded in the frame, so dropping MOV PSW,A would be invisible.
    # Drive INTERRUPT_ENTER then INTERRUPT_LEAVE (IRQ_SEQ) so the live PSW is
    # the flags left by ENTER while the frame still holds the vector PSW.
    irq_vectors = [v for v in directed if v[F_CASE] == IRQ_SEQ][:96]
    results = []
    results.append(run_mutation(func_vectors, MUTATION_FUNC, executable))
    results.append(run_mutation(irq_vectors, MUTATION_IRQ, executable))
    return results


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
    return {name: symbols[name] for name in ADDRESS_LABELS}


def range_hits_output(address, length):
    for index in range(length):
        if ((address + index) & 0xFFFF) in (0x7000, 0x7001):
            return True
    return False


def make_registers(seed_value):
    return [(0x11 * index + seed_value + 0x20) & 0xFF for index in range(8)]


def frame_size(case, nv):
    if case in (FUNC_ENTER, FUNC_LEAVE, FUNC_SEQ, FUNC_NEST2, ALLOC_IN_FUNC, ISR_LIVE):
        return 7 + nv
    if case in (IRQ_ENTER, IRQ_LEAVE, IRQ_SEQ, IRQ_NEST2, FUNC_IN_IRQ):
        return 13 + nv
    return 0


def xsp_for(case, base, nv):
    if case == PROBE_RUN:
        return 0x3000
    if case in (FUNC_LEAVE, IRQ_LEAVE):
        return base
    return (base + frame_size(case, nv)) & 0xFFFF


def make_vector(case, nv1, nv2, base, ea, pswi, sp, alloc, isr_nv,
                saved_a, seed_value, probe_val, probe_blo, probe_bhi):
    if case == PROBE_RUN:
        base = 0x3000
    if range_hits_output((base - 32) & 0xFFFF, FRAME_WINDOW):
        raise AssertionError(f"frame window at base {base:04X} touches the output port")
    if nv1 == 0 and case in (FUNC_ENTER, IRQ_ENTER):
        if range_hits_output(base, frame_size(case, 0) + 256):
            raise AssertionError(
                f"nv=0 frame overflow at base {base:04X} touches the output port")
    xsp = xsp_for(case, base, nv1)
    registers = make_registers(seed_value)
    vector = [0] * VECTOR_SIZE
    vector[F_CASE] = case
    vector[F_NV1] = nv1 & 0xFF
    vector[F_NV2] = nv2 & 0xFF
    vector[F_XSPL] = xsp & 0xFF
    vector[F_XSPH] = (xsp >> 8) & 0xFF
    vector[F_EA] = ea & 1
    vector[F_PSWI] = pswi & 0x0F
    for index, value in enumerate(registers):
        vector[F_R + index] = value & 0xFF
    vector[F_B] = (seed_value * 3 + 0x11) & 0xFF
    vector[F_DPLL] = (seed_value * 5 + 0x22) & 0xFF
    vector[F_DPHH] = (seed_value * 7 + 0x33) & 0xFF
    for index in range(16):
        vector[F_V0 + index] = (seed_value + index) & 0xFF
    vector[F_VB] = (seed_value * 9 + 0x44) & 0xFF
    vector[F_SP] = sp & 0xFF
    vector[F_ALLOC] = alloc & 0xFF
    vector[F_ISRNV] = isr_nv & 0xFF
    vector[F_SAVED] = saved_a & 0xFF
    vector[F_SEED] = seed_value & 0xFF
    vector[F_BASEL] = base & 0xFF
    vector[F_BASEH] = (base >> 8) & 0xFF
    vector[F_PROBEVAL] = probe_val & 0xFF
    vector[F_PROBEBL] = probe_blo & 0xFF
    vector[F_PROBEBH] = probe_bhi & 0xFF
    vector[F_RESERVED] = 0
    if len(vector) != VECTOR_SIZE:
        raise AssertionError("internal vector layout error")
    return vector


def directed_vectors():
    vectors = []

    def emit(case, nv1, nv2, base, ea, pswi, alloc=1, isr_nv=1,
             saved_a=0x5A, seed_value=0, probe=None):
        state, value = splitmix(0x1D4A7A000000 + len(vectors) * 0x9E3779B1)
        seed = (value >> 24) & 0xFF if seed_value == 0 else seed_value
        sp = SP_VALUES[(value >> 8) % len(SP_VALUES)]
        if probe is None:
            probe = ((value >> 16) & 0xFF, (value >> 32) & 0xFF, (value >> 40) & 0xFF)
        vectors.append(make_vector(
            case, nv1, nv2, base, ea, pswi, sp, alloc, isr_nv,
            saved_a, seed, probe[0], probe[1], probe[2]))

    for nv in range(1, 17):
        for base in BASES:
            for ea in (0, 1):
                for pswi in PSW_INDICES:
                    for case in (FUNC_ENTER, FUNC_LEAVE, FUNC_SEQ,
                                 IRQ_ENTER, IRQ_LEAVE, IRQ_SEQ):
                        emit(case, nv, nv, base, ea, pswi)

    # The frame-size edge case: nv = 0 for ENTER only.
    for base in BASES:
        for ea in (0, 1):
            for pswi in PSW_INDICES:
                emit(FUNC_ENTER, 0, 0, base, ea, pswi)
                emit(IRQ_ENTER, 0, 0, base, ea, pswi)

    for case in (FUNC_NEST2, IRQ_NEST2, FUNC_IN_IRQ):
        for base in BASES:
            for ea in (0, 1):
                for pswi in (0, 8, 12, 14):
                    for nv1, nv2 in ((1, 1), (1, 16), (16, 1), (8, 9), (16, 16)):
                        emit(case, nv1, nv2, base, ea, pswi)

    for base in BASES:
        for ea in (0, 1):
            for pswi in (0, 8, 12, 14):
                for nv in (1, 2, 8, 16):
                    for alloc in (1, 2, 8, 16):
                        emit(ALLOC_IN_FUNC, nv, alloc, base, ea, pswi, alloc=alloc)

    for base in BASES:
        for pswi in (0, 8, 12, 14):
            for nv in (1, 4, 16):
                for isr_nv in (1, 2, 8, 16):
                    emit(ISR_LIVE, nv, isr_nv, base, 1, pswi, isr_nv=isr_nv)

    for ea in (0, 1):
        for pswi in PSW_INDICES:
            for seed_value in (0x11, 0x5A, 0xA5, 0xEE):
                emit(PROBE_RUN, 0, 0, 0x3000, ea, pswi,
                     seed_value=seed_value, probe=(seed_value, seed_value ^ 0x3C,
                                                  seed_value ^ 0xC3))
    return vectors


def random_vectors(count, seed=0x5EED_F2A3_E000_0001):
    state = seed
    vectors = []
    for _ in range(count):
        state, value = splitmix(state)
        case = value % CASE_COUNT
        state, value2 = splitmix(state)
        nv1 = 1 + ((value2 >> 4) & 0x0F)
        nv2 = 1 + ((value2 >> 8) & 0x0F)
        base = RANDOM_BASES[(value2 >> 12) % len(RANDOM_BASES)]
        ea = (value2 >> 17) & 1
        if case in (ISR_LIVE, PROBE_RUN):
            ea = 1
        pswi = (value2 >> 18) & 0x0F
        sp = SP_VALUES[(value2 >> 22) % len(SP_VALUES)]
        alloc = 1 + ((value2 >> 24) & 0x0F)
        isr_nv = 1 + ((value2 >> 28) & 0x0F)
        saved_a = (value2 >> 32) & 0xFF
        seed_value = (value2 >> 40) & 0xFF
        probe_val = (value2 >> 48) & 0xFF
        probe_blo = (value >> 16) & 0xFF
        probe_bhi = (value >> 24) & 0xFF
        vectors.append(make_vector(
            case, nv1, nv2, base, ea, pswi, sp, alloc, isr_nv,
            saved_a, seed_value, probe_val, probe_blo, probe_bhi))
    return vectors


def sample_fields(case):
    return CASE_CALLS[case]


# ---------------- independent Python model ----------------
# Everything below recomputes each record from the vector and the addresses read
# from the xlink map.  It never inspects the candidate or the IAR reference code.
def parity_byte(v):
    return bin(v & 0xFF).count("1") & 1

def fill_idata(addr, seed):
    return (seed + 0x3B + ((addr - 0x80) & 0xFF) * 0x1B) & 0xFF

class BankRegs:
    def __init__(self, state):
        self.state = state
    def __getitem__(self, index):
        return self.state.banks[self.state.bank][index]
    def __setitem__(self, index, value):
        self.state.banks[self.state.bank][index] = value

class _S:
    pass

class Window:
    def __init__(self, base, seed):
        self.start = (base - 32) & 0xFFFF
        self.bytes = [(i ^ ((seed + 0x55) & 0xFF)) & 0xFF for i in range(64)]
    def idx(self, addr):
        d = (addr - self.start) & 0xFFFF
        if not 0 <= d < 64:
            raise AssertionError(
                f"model frame address {addr:04X} outside the 64-byte window")
        return d
    def write(self, addr, value):
        self.bytes[self.idx(addr)] = value
    def read(self, addr):
        return self.bytes[self.idx(addr)]
    def put(self, base, data):
        for j, b in enumerate(data):
            self.write((base + j) & 0xFFFF, b)
    def read_frame(self, base, size):
        return [self.read((base + j) & 0xFFFF) for j in range(size)]

def add_live_frame(window, live, base, data):
    idx = {(base + j - window.start) & 0xFFFF for j in range(len(data))}
    for other_base, other_size, other_idx in live:
        if idx & other_idx:
            raise AssertionError(
                f"model frames overlap: {base:04X}/{len(data)} and "
                f"{other_base:04X}/{other_size}")
    window.put(base, data)
    live.append((base, len(data), idx))

def me_state(vector, banks):
    s = _S()
    s.banks = banks
    psw = PSW_TABLE[vector[F_PSWI] & 0x0F]
    s.psw = psw
    s.bank = (psw >> 3) & 3
    s.selected_bank = s.bank
    s.r = BankRegs(s)
    seed = vector[F_SEED]
    # prepare() runs its loops with PSW=0, so bank 0 ends with R0=64, R1=seed+0x55,
    # R2=0; then the vector's registers are loaded into the selected bank.
    banks[0][0] = 0x40
    banks[0][1] = (seed + 0x55) & 0xFF
    banks[0][2] = 0
    banks[s.bank] = list(vector[F_R:F_R + 8])
    s.b = vector[F_B]
    s.dpl = vector[F_DPLL]
    s.dph = vector[F_DPHH]
    s.v = list(vector[F_V0:F_V0 + 16])
    s.vb = vector[F_VB]
    s.sp = vector[F_SP]
    s.xsp = vector[F_XSPL] | (vector[F_XSPH] << 8)
    s.ea = vector[F_EA] & 1
    s.a = 0
    s.case = vector[F_CASE]
    s.isr_count = 0
    s.nv1 = vector[F_NV1]
    s.nv2 = vector[F_NV2]
    s.alloc = vector[F_ALLOC]
    s.isr_nv = vector[F_ISRNV]
    s.saved_a = vector[F_SAVED]
    s.seed = seed
    s.base = vector[F_BASEL] | (vector[F_BASEH] << 8)
    s.probe_val = vector[F_PROBEVAL]
    s.probe_blo = vector[F_PROBEBL]
    s.probe_bhi = vector[F_PROBEBH]
    s.irq_frame_bank = {}
    return s

def me_capture(s):
    # capture_state ends with MOV PSW,#0: flags cleared and register bank 0.
    s.psw = 0
    s.bank = 0

def me_print_clobber(s, st_stack, isr_count=0):
    s.r[0] = (st_stack + 8) & 0xFF
    s.r[1] = 0x1F
    s.r[2] = 0
    s.r[3] = isr_count & 0x0F
    s.b = isr_count & 0xFF
    s.psw = None  # print_nibble leaves unpredictable flags, but the bank stays


def me_vreg_spill_byte(index, s, base):
    # R0 walks DATA from ?V0; the do-while DJNZ counter is 256 when nv=0, so the
    # loop reads DATA 0x20..0xFF and then 0x00..0x1F.  Only the first three
    # harness cells are derivable; the rest include the live idata stack.
    addr = (0x20 + index) & 0xFF
    if 0x20 <= addr <= 0x2F:
        return (s.seed + (addr - 0x20)) & 0xFF
    if addr == 0x30:
        return s.vb
    if addr == 0x31:
        return base & 0xFF
    if addr == 0x32:
        return (base >> 8) & 0xFF
    return None

def me_write_visible(win, addr, value):
    d = (addr - win.start) & 0xFFFF
    if d < 64:
        win.bytes[d] = value

def me_func_enter_zero(s, win, target, cont):
    old = s.xsp
    base = (old - 7) & 0xFFFF
    me_write_visible(win, base, s.r[6])
    me_write_visible(win, (base + 1) & 0xFFFF, s.vb)
    for j in range(256):
        me_write_visible(win, (base + 2 + j) & 0xFFFF,
                         me_vreg_spill_byte(j, s, base))
    s.xsp = base
    dptr = (base + 263) & 0xFFFF
    s.dpl = dptr & 0xFF
    s.dph = (dptr >> 8) & 0xFF
    s.a = (cont >> 8) & 0xFF
    s.r[6] = (cont >> 8) & 0xFF
    s.r[0] = cont & 0xFF
    s.psw = None
    return base

def me_irq_enter_zero(s, win):
    old = s.xsp
    base = (old - 13) & 0xFFFF
    for i in range(4):
        me_write_visible(win, (base + i) & 0xFFFF, s.r[i])
    for j in range(256):
        me_write_visible(win, (base + 4 + j) & 0xFFFF,
                         me_vreg_spill_byte(j, s, base))
    s.xsp = base
    dptr = (base + 269) & 0xFFFF
    s.dpl = dptr & 0xFF
    s.dph = (dptr >> 8) & 0xFF
    s.a = s.b
    s.r[0] = 0
    s.r[1] = 0x20
    s.psw = None
    return base

def me_func_enter(s, win, live, nv, target, cont):
    if nv == 0:
        return me_func_enter_zero(s, win, target, cont)
    old = s.xsp
    size = 7 + nv
    base = (old - size) & 0xFFFF
    frame = [s.r[6], s.vb] + s.v[:nv] + [
        s.r[7], target & 0xFF, (target >> 8) & 0xFF, s.dpl, s.dph]
    add_live_frame(win, live, base, frame)
    s.xsp = base
    s.dpl = old & 0xFF
    s.dph = (old >> 8) & 0xFF
    s.a = (cont >> 8) & 0xFF
    s.r[6] = (cont >> 8) & 0xFF
    s.r[0] = cont & 0xFF
    s.psw = None
    return base

def me_func_leave(s, win, nv, base, v0_address):
    size = 7 + nv
    f = win.read_frame(base, size)
    s.r[6] = f[0]
    s.vb = f[1]
    for i in range(nv):
        s.v[i] = f[2 + i]
    s.r[7] = f[2 + nv]
    s.xsp = (base + size) & 0xFFFF
    s.dpl = f[5 + nv]
    s.dph = f[6 + nv]
    s.a = f[6 + nv]
    s.r[0] = (v0_address + nv) & 0xFF


def me_irq_enter(s, win, live, nv):
    if nv == 0:
        return me_irq_enter_zero(s, win)
    old = s.xsp
    size = 13 + nv
    base = (old - size) & 0xFFFF
    if s.psw is None:
        saved_psw = None
    else:
        saved_psw = (s.psw & 0xFE) | parity_byte((-size) & 0xFF)
    frame = [s.r[0], s.r[1], s.r[2], s.r[3]] + s.v[:nv] + [
        s.r[4], s.r[5], s.r[6], s.r[7], s.dph, s.dpl, saved_psw, s.vb, s.b]
    add_live_frame(win, live, base, frame)
    s.irq_frame_bank[base] = s.bank
    s.xsp = base
    s.dpl = old & 0xFF
    s.dph = (old >> 8) & 0xFF
    s.a = s.b
    s.r[0] = 0
    s.r[1] = (s.v0_address + nv) & 0xFF
    s.psw = None
    return base

def me_irq_leave(s, win, nv, base, saved_a, frame_bank=None):
    size = 13 + nv
    f = win.read_frame(base, size)
    # Registers are restored into the bank that is active on entry ...
    s.r[0] = f[0]
    s.r[1] = f[1]
    s.r[2] = f[2]
    s.r[3] = f[3]
    for i in range(nv):
        s.v[i] = f[4 + i]
    s.r[4] = f[4 + nv]
    s.r[5] = f[5 + nv]
    s.r[6] = f[6 + nv]
    s.r[7] = f[7 + nv]
    s.dph = f[8 + nv]
    s.dpl = f[9 + nv]
    frame_psw = f[10 + nv]
    s.vb = f[11 + nv]
    s.b = f[12 + nv]
    s.xsp = (base + size) & 0xFFFF
    s.a = saved_a
    # ... then MOV PSW,A selects the saved register bank, and the late
    # POP ACC / MOV R0,A writes the stashed frame R0 into that new bank.
    if frame_bank is None:
        frame_bank = s.irq_frame_bank.get(base, s.bank)
    s.bank = frame_bank
    s.r[0] = f[0]
    s.psw = frame_psw

def me_preload_func(win, base, vector, nv, target):
    frame = [vector[F_R + 6], vector[F_VB]] + \
        list(vector[F_V0:F_V0 + nv]) + [
        vector[F_R + 7], target & 0xFF, (target >> 8) & 0xFF,
        vector[F_DPLL], vector[F_DPHH]]
    win.put(base, frame)

def me_preload_irq(win, base, vector, nv):
    frame = list(vector[F_R:F_R + 4]) + list(vector[F_V0:F_V0 + nv]) + \
        list(vector[F_R + 4:F_R + 8]) + [
        vector[F_DPHH], vector[F_DPLL],
        PSW_TABLE[vector[F_PSWI] & 0x0F],
        vector[F_VB], vector[F_B]]
    win.put(base, frame)

def me_stack(sp, seed, sp_base, target):
    out = []
    for i in range(8):
        addr = (sp - 8 + i) & 0xFFFF
        if target is not None and addr == ((sp_base + 1) & 0xFFFF):
            out.append(target & 0xFF)
        elif target is not None and addr == ((sp_base + 2) & 0xFFFF):
            out.append((target >> 8) & 0xFF)
        else:
            out.append(fill_idata(addr, seed))
    return out

def me_snapshot(s, win, sp, sp_base, target=None):
    d = {}
    d["frame_window"] = list(win.bytes)
    d["a"] = s.a
    if s.psw is None:
        d["psw"] = None
    else:
        d["psw"] = (s.psw & 0xFE) | parity_byte(s.a)
    for i in range(8):
        d[f"r{i}"] = s.r[i]
    d["b"] = s.b
    d["dpl"] = s.dpl
    d["dph"] = s.dph
    d["sp"] = sp
    d["xsp"] = [s.xsp & 0xFF, (s.xsp >> 8) & 0xFF]
    d["vb"] = s.vb
    d["vregs"] = list(s.v[:16])
    d["ea"] = s.ea
    d["stack"] = me_stack(sp, s.seed, sp_base, target)
    d["case"] = s.case
    d["isr_count"] = s.isr_count
    return d

def me_probe_run(inp, value, bias):
    def leaf(v):
        loc = [(v + i * 3) & 0xFF for i in range(9)]
        r = 0
        for x in loc:
            r ^= x
        return r
    def nested(v, b):
        loc = [inp[i] ^ ((v + i) & 0xFF) for i in range(8)]
        total = b
        for i in range(8):
            total = (total + loc[i] + leaf(loc[i])) & 0xFFFF
        return total
    def indirect(cb, v, b):
        loc = [cb((v + i) & 0xFF) for i in range(7)]
        x = 0
        for y in loc:
            x ^= y
        return (nested(x & 0xFF, b) + x) & 0xFFFF
    return indirect(leaf, value, bias)

def me_probe_isr(inp):
    return [(inp[i] + i) & 0xFF for i in range(5)]

class ProbeMem:
    def __init__(self, addrs):
        self.base = addrs["xdata_probe_input"]
        self.inp_off = addrs["xdata_probe_input"] - self.base
        self.out_off = addrs["xdata_probe_output"] - self.base
        self.val_off = addrs["xdata_probe_value"] - self.base
        self.bias_off = addrs["xdata_probe_bias"] - self.base
        self.bytes = [0] * 32
    def window(self):
        return list(self.bytes)

def me_predict(vector, addrs, probe, banks):
    case = vector[F_CASE]
    s = me_state(vector, banks)
    s.v0_address = addrs["?V0"]
    sp_base = vector[F_SP]
    win = Window(s.base, s.seed)
    live = []
    nv1, nv2 = s.nv1, s.nv2
    A = addrs

    if case == PROBE_RUN:
        for i in range(8):
            probe.bytes[probe.inp_off + i] = (i ^ s.seed) & 0xFF
        probe.bytes[probe.val_off] = s.probe_val
        probe.bytes[probe.bias_off] = s.probe_blo
        probe.bytes[probe.bias_off + 1] = s.probe_bhi
        inp = [(i ^ s.seed) & 0xFF for i in range(8)]
        total = me_probe_run(inp, s.probe_val,
                             s.probe_blo | (s.probe_bhi << 8))
        if s.selected_bank == 0:
            probe.bytes[probe.out_off + 0] = total & 0xFF
            probe.bytes[probe.out_off + 1] = (total >> 8) & 0xFF
        else:
            # xdata_probe_run runs in the vector's register bank; the compiled
            # probe's register-bank interaction is not derivable from the vector.
            probe.bytes[probe.out_off + 0] = None
            probe.bytes[probe.out_off + 1] = None
        probe.bytes[probe.out_off + 2] = 0x5A
        rec0 = {"probe_window": probe.window(), "sp": sp_base,
                "xsp": [0x00, 0x30], "ea": s.ea, "case": case, "isr_count": 0}
        for i, value in enumerate(me_probe_isr(inp)):
            probe.bytes[probe.out_off + i] = value
        rec1 = {"probe_window": probe.window(), "sp": sp_base,
                "xsp": [0x00, 0x30], "ea": s.ea, "case": case, "isr_count": 0}
        # The compiled probe runs in bank 0 and leaves its registers behind;
        # those leftovers are not derivable from this vector.
        banks[0] = [None] * 8
        return [rec0, rec1]

    if case == FUNC_ENTER:
        me_func_enter(s, win, live, nv1, A["dead_func_body"], A["func_enter_after"])
        rec0 = me_snapshot(s, win, sp_base, sp_base)
        rec1 = me_snapshot(s, win, sp_base, sp_base)
    elif case == FUNC_LEAVE:
        me_preload_func(win, s.base, vector, nv1, A["func_leave_after"])
        s.r[2] = 0
        s.xsp = s.base
        me_func_leave(s, win, nv1, s.base, s.v0_address)
        rec0 = me_snapshot(s, win, sp_base, sp_base)
        rec1 = me_snapshot(s, win, sp_base, sp_base)
    elif case == FUNC_SEQ:
        me_func_enter(s, win, live, nv1, A["func_seq_after"], A["func_seq_mid"])
        rec0 = me_snapshot(s, win, sp_base, sp_base)
        me_capture(s)
        me_print_clobber(s, A["st_stack"])
        me_func_leave(s, win, nv1, s.base, s.v0_address)
        rec1 = me_snapshot(s, win, sp_base, sp_base)
    elif case == IRQ_ENTER:
        me_irq_enter(s, win, live, nv1)
        rec0 = me_snapshot(s, win, sp_base + 3, sp_base, A["dead_irq_body"])
        rec1 = me_snapshot(s, win, sp_base + 3, sp_base, A["dead_irq_body"])
    elif case == IRQ_LEAVE:
        me_preload_irq(win, s.base, vector, nv1)
        s.r[2] = 0
        s.xsp = s.base
        bank = (PSW_TABLE[vector[F_PSWI] & 0x0F] >> 3) & 3
        me_irq_leave(s, win, nv1, s.base, s.saved_a, bank)
        rec0 = me_snapshot(s, win, sp_base, sp_base)
        rec1 = me_snapshot(s, win, sp_base, sp_base)
    elif case == IRQ_SEQ:
        me_irq_enter(s, win, live, nv1)
        rec0 = me_snapshot(s, win, sp_base + 3, sp_base, A["irq_seq_after"])
        me_capture(s)
        me_print_clobber(s, A["st_stack"])
        me_irq_leave(s, win, nv1, s.base, s.saved_a)
        rec1 = me_snapshot(s, win, sp_base, sp_base)
    elif case == FUNC_NEST2:
        me_func_enter(s, win, live, nv1, A["nest_func_outer_after"],
                      A["nest_func_outer_enter"])
        rec0 = me_snapshot(s, win, sp_base, sp_base)
        me_capture(s)
        me_print_clobber(s, A["st_stack"])
        s.dpl = vector[F_DPLL]
        s.dph = vector[F_DPHH]
        outer = s.base
        me_func_enter(s, win, live, nv2, A["nest_func_inner_after"],
                      A["nest_func_inner_enter"])
        me_func_leave(s, win, nv2, (outer - (7 + nv2)) & 0xFFFF, s.v0_address)
        me_func_leave(s, win, nv1, outer, s.v0_address)
        rec1 = me_snapshot(s, win, sp_base, sp_base)
    elif case == IRQ_NEST2:
        me_irq_enter(s, win, live, nv1)
        rec0 = me_snapshot(s, win, sp_base + 3, sp_base, A["nest_irq_outer_after"])
        me_capture(s)
        me_print_clobber(s, A["st_stack"])
        s.dpl = vector[F_DPLL]
        s.dph = vector[F_DPHH]
        outer = s.base
        me_irq_enter(s, win, live, nv2)
        me_irq_leave(s, win, nv2, (outer - (13 + nv2)) & 0xFFFF, s.saved_a)
        me_irq_leave(s, win, nv1, outer, s.saved_a)
        rec1 = me_snapshot(s, win, sp_base, sp_base)
    elif case == FUNC_IN_IRQ:
        me_irq_enter(s, win, live, nv1)
        rec0 = me_snapshot(s, win, sp_base + 3, sp_base, A["fii_irq_after"])
        me_capture(s)
        me_print_clobber(s, A["st_stack"])
        s.dpl = vector[F_DPLL]
        s.dph = vector[F_DPHH]
        outer = s.base
        me_func_enter(s, win, live, nv2, A["fii_func_after"], A["fii_func_enter"])
        me_func_leave(s, win, nv2, (outer - (7 + nv2)) & 0xFFFF, s.v0_address)
        me_irq_leave(s, win, nv1, outer, s.saved_a)
        rec1 = me_snapshot(s, win, sp_base, sp_base)
    elif case == ALLOC_IN_FUNC:
        me_func_enter(s, win, live, nv1, A["alloc_after"], A["alloc_enter"])
        rec0 = me_snapshot(s, win, sp_base, sp_base)
        me_capture(s)
        me_print_clobber(s, A["st_stack"])
        s.xsp = (s.xsp - s.alloc) & 0xFFFF
        s.xsp = (s.xsp + s.alloc) & 0xFFFF
        me_func_leave(s, win, nv1, s.base, s.v0_address)
        rec1 = me_snapshot(s, win, sp_base, sp_base)
    elif case == ISR_LIVE:
        me_func_enter(s, win, live, nv1, A["isr_main_after"], A["isr_main_enter"])
        s.ea = 1
        s.dpl, s.dph = 0x02, 0x70
        s.a = 0x0B
        main_base = s.base
        isr_base = (s.xsp - (13 + s.isr_nv)) & 0xFFFF
        me_irq_enter(s, win, live, s.isr_nv)
        s.isr_count = 1
        s.dpl, s.dph = 0x02, 0x70
        me_irq_leave(s, win, s.isr_nv, isr_base, 0x0B)
        s.a = s.isr_count
        rec0 = me_snapshot(s, win, sp_base, sp_base)
        me_capture(s)
        me_print_clobber(s, A["st_stack"], s.isr_count)
        me_func_leave(s, win, nv1, main_base, s.v0_address)
        rec1 = me_snapshot(s, win, sp_base, sp_base)
    else:
        raise AssertionError(f"model: unknown case {case}")
    return [rec0, rec1]

def compare(vectors, recs, addrs):
    assert len(recs) == 2 * len(vectors)
    probe = ProbeMem(addrs)
    banks = [[0] * 8 for _ in range(4)]
    count = 0
    for vi, v in enumerate(vectors):
        preds = me_predict(v, addrs, probe, banks)
        for ri in (0, 1):
            rec = recs[2 * vi + ri]
            pred = preds[ri]
            for field, exp in pred.items():
                actual = rec[field]
                if isinstance(exp, list):
                    for k, e in enumerate(exp):
                        if e is None:
                            continue
                        count += 1
                        if actual[k] != e:
                            raise AssertionError(
                                f"MISMATCH vec {vi} case {CASE_NAMES.get(v[F_CASE])} "
                                f"rec {ri} {field}[{k}] exp {e:02X} got {actual[k]:02X}\n"
                                f" vec {bytes(v).hex()}")
                else:
                    if exp is None:
                        continue
                    count += 1
                    if actual[0] != exp:
                        raise AssertionError(
                            f"MISMATCH vec {vi} case {CASE_NAMES.get(v[F_CASE])} "
                            f"rec {ri} {field} exp {exp:02X} got {actual[0]:02X}\n"
                            f" vec {bytes(v).hex()}")
    return count

def run_chunk(vectors, executable, check_linkage):
    make_test_source(vectors)
    reference = link("reference", ["-C", CLIB])
    candidate = link("candidate", [
        WORK / "xdata_stack.r51", WORK / "move_long8.r51",
    ])
    if check_linkage:
        check_maps(reference, candidate)

    reference_addresses = link_addresses(reference)
    candidate_addresses = link_addresses(candidate)
    for name in ADDRESS_LABELS:
        if reference_addresses[name] != candidate_addresses[name]:
            raise AssertionError(
                f"reference and candidate disagree on harness label {name}: "
                f"{reference_addresses[name]:04X} vs {candidate_addresses[name]:04X}")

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
    if len(lines) != RECORDS_PER_VECTOR * len(vectors):
        raise AssertionError(
            f"expected {RECORDS_PER_VECTOR * len(vectors)} records, got {len(lines)}")
    calls = 0
    for vector in vectors:
        calls += sample_fields(vector[F_CASE])

    # Recompute every record of both images from the vector and the map.
    model_assertions = 0
    for image_name, output, addresses in (
            ("reference", outputs[0], reference_addresses),
            ("candidate", outputs[1], candidate_addresses)):
        image_lines = [line for line in output.splitlines() if line]
        if len(image_lines) != RECORDS_PER_VECTOR * len(vectors):
            raise AssertionError(
                f"{image_name} produced {len(image_lines)} records, expected "
                f"{RECORDS_PER_VECTOR * len(vectors)}")
        records = [parse_record(line) for line in image_lines]
        try:
            model_assertions += compare(vectors, records, addresses)
        except AssertionError as error:
            raise AssertionError(f"{image_name}: {error}")
    return outputs[0], calls, model_assertions


WORK = None


def main():
    global WORK
    if not CLIB.is_file():
        raise RuntimeError(f"reference CLib not found: {CLIB}")
    if not ICC8051.is_file():
        raise RuntimeError(f"icc8051 not found: {ICC8051}")
    custom = os.environ.get("XDATA_FRAME_WORK")
    if custom:
        WORK = Path(custom)
        WORK.mkdir(parents=True, exist_ok=True)
        cleanup = False
    else:
        WORK = Path(tempfile.mkdtemp(prefix="cc8051-xdata-frame-"))
        cleanup = True
    try:
        assemble(MODULE, WORK / "xdata_stack.r51", ROOT / "runtime" / "inc")
        assemble(MOVE_MODULE, WORK / "move_long8.r51", ROOT / "runtime" / "inc")
        compile_probe(PROBE, WORK / "xdata_stack_callsites.r51")
        check_symbols(WORK / "xdata_stack.r51")
        check_probe_symbols(WORK / "xdata_stack_callsites.r51")
        run(["rustc", "--edition", "2021", "-O", SIM_RS, "-o", WORK / "xdata_frame_sim"])
        executable = WORK / "xdata_frame_sim"

        print("control mutations:", flush=True)
        mutation_results = run_mutations(executable)

        directed = directed_vectors()
        random = random_vectors(int(os.environ.get("XDATA_FRAME_RANDOM", "10000")))
        vectors = directed + random
        if len(random) < 10000:
            raise AssertionError("the random vector count must be at least 10000")
        chunks = [vectors[index:index + CHUNK]
                  for index in range(0, len(vectors), CHUNK)]

        digest = hashlib.sha256()
        calls = 0
        model_assertions = 0
        linkage_checked = False
        for chunk_index, chunk in enumerate(chunks):
            print(f"chunk {chunk_index + 1}/{len(chunks)}: {len(chunk)} vectors", flush=True)
            output, chunk_calls, chunk_model = run_chunk(
                chunk, executable, not linkage_checked)
            linkage_checked = True
            digest.update(output.encode())
            calls += chunk_calls
            model_assertions += chunk_model
            print(
                f"  model: {chunk_model} derivable field assertions checked "
                f"(total {model_assertions})", flush=True)

        print(
            f"PASS: {len(directed)} directed + {len(random)} pseudo-random vectors; "
            f"{RECORDS_PER_VECTOR * len(vectors)} records; {calls} module calls; "
            f"reference and candidate output byte-identical; reference map uses "
            f"IAR library frame modules and no xdata_stack; candidate map has no "
            f"IAR library module and loads xdata_stack plus move_long8; all four "
            f"frame symbols in xlink --dump-ubrof; compiled C probe linked, run and "
            f"compared; independent model checked {model_assertions} derivable "
            f"field assertions on both images; control mutations "
            f"{', '.join(label for label, _ in mutation_results)} each detected; "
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
