#!/usr/bin/env python3
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
TESTS = ROOT / "runtime" / "tests" / "runtime"
A8051 = Path(os.environ.get("ICC8051_A8051", "/tmp/cc8051-baseline-tools/a8051/release/a8051"))
XLINK = Path(os.environ.get("EXEC_XLINK", ROOT / "xlink" / "app" / "target" / "release" / "xlink"))
CLIB = Path(os.environ.get("EXEC_CLIB") or Path(__file__).resolve().parents[3] / "8051/lib/clib/cl-pli-blxd-1e16x01.r51")
MODULE = ROOT / "runtime" / "src" / "xload_xstore.s51"
TEMPLATE = TESTS / "xload_xstore_test.s51"

SYMBOLS = ["?XLOAD_R0123", "?XLOAD_R2345", "?XSTORE_R0123", "?XSTORE_R2345", "?C_GPTR_LOAD"]
CHUNK = 800
MASK = (1 << 64) - 1

ALIAS_PAYLOADS = [
    (0x00, 0x00, 0x00, 0x00), (0xFF, 0xFF, 0xFF, 0xFF), (0x55, 0xAA, 0x55, 0xAA),
    (0xAA, 0x55, 0xAA, 0x55), (0x01, 0x02, 0x04, 0x08), (0x10, 0x20, 0x40, 0x80),
    (0xDE, 0xAD, 0xBE, 0xEF), (0x12, 0x34, 0x56, 0x78), (0x78, 0x56, 0x34, 0x12),
    (0x80, 0x40, 0x20, 0x10), (0x00, 0xFF, 0x00, 0xFF), (0xFF, 0x00, 0xFF, 0x00),
]

XSRC = 0x2100
XDEST = 0x2104
GDATA_BASE = 0x80
GDATA_LEN = 128

SELECTORS = list(range(12))
CLASSES = [0, 1, 2, 3, 0x80, 0x81, 0xFE, 0xFF]

DIRECTED = []


def add_vector(values):
    values = tuple(values)
    if values not in DIRECTED:
        DIRECTED.append(values)


for pattern in [(0x00, 0x00, 0x00, 0x00), (0xFF, 0xFF, 0xFF, 0xFF),
                (0x55, 0x55, 0x55, 0x55), (0xAA, 0xAA, 0xAA, 0xAA)]:
    add_vector(pattern)
for position in range(4):
    for bit in range(8):
        vector = [0, 0, 0, 0]
        vector[position] = 1 << bit
        add_vector(vector)
    for bit in range(8):
        vector = [0xFF, 0xFF, 0xFF, 0xFF]
        vector[position] = 0xFF ^ (1 << bit)
        add_vector(vector)
for pattern in [(0x01, 0x02, 0x03, 0x04), (0x10, 0x20, 0x30, 0x40),
                (0xDE, 0xAD, 0xBE, 0xEF), (0x00, 0xFF, 0x00, 0xFF),
                (0xFF, 0x00, 0xFF, 0x00), (0x12, 0x34, 0x56, 0x78),
                (0x78, 0x56, 0x34, 0x12), (0x80, 0x40, 0x20, 0x10),
                (0x7F, 0xBF, 0xDF, 0xEF), (0xFE, 0xFD, 0xFB, 0xF7)]:
    add_vector(pattern)


def splitmix(state):
    state = (state + 0x9E3779B97F4A7C15) & MASK
    z = state
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK
    return state, (z ^ (z >> 31)) & MASK


def make_vectors(count=10000, seed=0x5EEDFA57C0DE1234):
    vectors = []
    for index, payload in enumerate(DIRECTED):
        vectors.append((payload, SELECTORS[index % len(SELECTORS)], CLASSES[index % len(CLASSES)]))
    for selector in SELECTORS:
        for cls in CLASSES:
            vectors.append((DIRECTED[(selector * 7 + cls) % len(DIRECTED)], selector, cls))
    state = seed
    for _ in range(count):
        state, word = splitmix(state)
        payload = tuple((word >> (8 * index)) & 0xFF for index in range(4))
        state, choice = splitmix(state)
        selector = choice % len(SELECTORS)
        cls = (choice >> 32) & 0xFF
        vectors.append((payload, selector, cls))
    return vectors


def run(command, **kwargs):
    print("+", " ".join(str(part) for part in command), flush=True)
    subprocess.run([str(part) for part in command], check=True, **kwargs)


def assemble(source, output, include_dir):
    run([
        A8051, source, "-S", "-D__CORE__=1", "-D__CODE_MODEL__=2",
        "-D__DATA_MODEL__=2", "-D__CALLING_CONVENTION__=4",
        "-D__NUMBER_OF_DPTRS__=1", f"-I{include_dir}", "-o", output,
    ])


def link(name, test_object, module=None):
    directory = name
    directory.mkdir(exist_ok=True)
    command = [XLINK, test_object]
    if module is None:
        command += ["-C", CLIB]
    else:
        command.append(module)
    command += [
        "-s", "test_entry",
        "-Z(CODE)RCODE=0",
        "-Z(IDATA)TEST_I=0x30", "-Z(IDATA)GDATA_I=0x80",
        "-Z(XDATA)TEST_X=0x2000",
        "-o", directory / "test.d51",
        "-Ointel-extended,(CODE)=" + str(directory / "code.hex"),
        "-Ointel-extended,(XDATA)=" + str(directory / "xdata.hex"),
        "-l", directory / "test.map",
    ]
    run(command)
    return directory


def vector_bytes(vectors):
    lines = []
    for payload, selector, cls in vectors:
        data = list(payload) + [selector, cls]
        lines.append("        DB " + ", ".join(f"0x{byte:02X}" for byte in data))
    return "\n".join(lines) + "\n"


def ptr_bytes(payload, selector, table):
    p0, p1, p2, p3 = payload
    if selector == 0:
        return ((p0 & 0x3F), 0x20)
    if selector == 1:
        return (0xFF, 0x20)
    if selector == 2:
        return (0xFF, 0xFF)
    if selector == 3:
        return (0x00, 0x00)
    if selector == 4:
        return (0xFF, 0x00)
    if selector == 5:
        return (0x00, 0x01)
    if selector == 6:
        return ((p1 | 0x80), 0xAB)
    if selector == 7:
        return (0xFF, 0xAB)
    if selector == 8:
        return (p2 & 0x07, 0xAB)
    if selector == 9:
        return (0x08 + (p3 & 0x07), 0xAB)
    if selector == 10:
        address = (table + p0) & 0xFFFF
        return (address & 0xFF, address >> 8)
    address = (table + 0xFF) & 0xFFFF
    return (address & 0xFF, address >> 8)


def gptr_expected(payload, selector, cls, table):
    low, high = ptr_bytes(payload, selector, table)
    if cls == 1:
        address = low
        if GDATA_BASE <= address < GDATA_BASE + GDATA_LEN:
            return ((address - GDATA_BASE) * 53 + 7) & 0xFF
        if address < 8:
            registers = [0xC0, low, high, cls, 0xC4, 0xC5, 0xC6, 0xC7]
            return registers[address]
        return None
    address = (high << 8) | low
    if cls == 0:
        if 0x2000 <= address <= 0x20FF:
            return ((address - 0x2000) * 37 + 11) & 0xFF
        cells = {0xFFFF: 0x5A, 0x0000: 0xC3, 0x00FF: 0x3C, 0x0100: 0xA5}
        return cells.get(address, 0)
    if table <= address <= table + 0xFF:
        return ((address - table) * 29 + 3) & 0xFF
    return None


def parse_record(line):
    if len(line) != 38:
        raise AssertionError(f"unexpected record line length: {len(line)}")
    return bytes.fromhex(line[:8]), bytes.fromhex(line[8:])


def check_record(symbol, payload, selector, cls, result, state, table):
    a, psw, r0, r1, r2, r3, r4, r5, r6, r7, b, dpl, dph, sp, v0 = state
    if sp != 0x09:
        raise AssertionError(f"{symbol}: SP {sp:02X} changed")
    if v0 != 0xD5 or b != 0xC8:
        raise AssertionError(f"{symbol}: B/?V0 clobbered: {state.hex()}")
    payload_bytes = list(payload)
    if symbol == "?XLOAD_R0123":
        if list(result) != payload_bytes:
            raise AssertionError(f"?XLOAD_R0123: result {result.hex()} != payload {payload_bytes}")
        if [r0, r1, r2, r3] != payload_bytes:
            raise AssertionError("?XLOAD_R0123: wrong register set")
        if [r4, r5, r6, r7] != [0xC4, 0xC5, 0xC6, 0xC7] or a != payload_bytes[3]:
            raise AssertionError("?XLOAD_R0123: unexpected state")
        if (dph << 8 | dpl) != XSRC + 3:
            raise AssertionError("?XLOAD_R0123: DPTR does not end on the last byte")
    elif symbol == "?XLOAD_R2345":
        if list(result) != payload_bytes:
            raise AssertionError(f"?XLOAD_R2345: result {result.hex()} != payload {payload_bytes}")
        if [r2, r3, r4, r5] != payload_bytes:
            raise AssertionError("?XLOAD_R2345: wrong register set")
        if [r0, r1] != [0xC0, 0xC1] or [r6, r7] != [0xC6, 0xC7] or a != payload_bytes[3]:
            raise AssertionError("?XLOAD_R2345: unexpected state")
        if (dph << 8 | dpl) != XSRC + 3:
            raise AssertionError("?XLOAD_R2345: DPTR does not end on the last byte")
    elif symbol == "?XSTORE_R0123":
        if list(result) != payload_bytes:
            raise AssertionError(f"?XSTORE_R0123: stored {result.hex()} != payload {payload_bytes}")
        if [r0, r1, r2, r3] != payload_bytes or [r4, r5, r6, r7] != [0xC4, 0xC5, 0xC6, 0xC7]:
            raise AssertionError("?XSTORE_R0123: registers changed")
        if a != payload_bytes[3]:
            raise AssertionError("?XSTORE_R0123: A is not the last stored byte")
        if (dph << 8 | dpl) != XDEST + 3:
            raise AssertionError("?XSTORE_R0123: DPTR does not end on the last byte")
    elif symbol == "?XSTORE_R2345":
        if list(result) != payload_bytes:
            raise AssertionError(f"?XSTORE_R2345: stored {result.hex()} != payload {payload_bytes}")
        if [r0, r1] != [0xC0, 0xC1] or [r2, r3, r4, r5] != payload_bytes or [r6, r7] != [0xC6, 0xC7]:
            raise AssertionError("?XSTORE_R2345: registers changed")
        if a != payload_bytes[3]:
            raise AssertionError("?XSTORE_R2345: A is not the last stored byte")
        if (dph << 8 | dpl) != XDEST + 3:
            raise AssertionError("?XSTORE_R2345: DPTR does not end on the last byte")
    else:
        low, high = ptr_bytes(payload, selector, table)
        if (dph << 8 | dpl) != 0xDEAD:
            raise AssertionError("?C_GPTR_LOAD: DPTR not preserved")
        if [r1, r2, r3] != [low, high, cls]:
            raise AssertionError(
                f"?C_GPTR_LOAD: pointer registers changed: payload {payload} selector {selector} "
                f"class {cls:02X} got {r1:02X}:{r2:02X}:{r3:02X} expected {low:02X}:{high:02X}:{cls:02X}")
        if [r0, r4, r5, r6, r7] != [0xC0, 0xC4, 0xC5, 0xC6, 0xC7]:
            raise AssertionError("?C_GPTR_LOAD: unrelated registers changed")
        if result[1:] != b"\0\0\0":
            raise AssertionError("?C_GPTR_LOAD: result padding is not zero")
        if a != result[0]:
            raise AssertionError("?C_GPTR_LOAD: A does not hold the loaded byte")
        expected = gptr_expected(payload, selector, cls, table)
        if expected is not None and result[0] != expected:
            raise AssertionError(
                f"?C_GPTR_LOAD: class {cls:02X} selector {selector} returned {result[0]:02X}, expected {expected:02X}")


def map_modules(text, kind):
    return {line.split(":", 1)[1].strip() for line in text.splitlines() if f"{kind} MODULE, NAME :" in line}


def run_chunk(vectors, tag):
    (WORK / "xload_xstore_vectors.inc").write_text(vector_bytes(vectors))
    source = TEMPLATE.read_text()
    source = source.replace("@@COUNT_LO@@", str(len(vectors) & 0xFF))
    source = source.replace("@@COUNT_HI@@", str((len(vectors) >> 8) & 0xFF))
    generated = WORK / f"xload_xstore_test_{tag}.s51"
    generated.write_text(source)
    assemble(generated, WORK / f"xload_xstore_test_{tag}.r51", WORK)
    reference = link(WORK / f"reference_{tag}", WORK / f"xload_xstore_test_{tag}.r51")
    candidate = link(WORK / f"candidate_{tag}", WORK / f"xload_xstore_test_{tag}.r51", WORK / "xload_xstore.r51")
    outputs = []
    for directory in (reference, candidate):
        env = dict(os.environ, SIM_STEPS="300000000")
        output = subprocess.check_output(
            [str(WORK / "xload_xstore_sim"), str(directory / "code.hex"), str(directory / "xdata.hex")],
            env=env, text=True)
        outputs.append(output)
    if outputs[0] != outputs[1]:
        for index, (left, right) in enumerate(zip(outputs[0].splitlines(), outputs[1].splitlines())):
            if left != right:
                raise AssertionError(f"candidate differs from IAR reference at record {index}: "
                                     f"reference {left} candidate {right}")
        raise AssertionError("candidate differs from IAR reference in record count")
    reference_map = (reference / "test.map").read_text(errors="replace")
    reference_libraries = map_modules(reference_map, "LIBRARY")
    for symbol in SYMBOLS:
        if symbol not in reference_libraries:
            raise AssertionError(f"reference map does not load IAR module {symbol}")
    if "xload_xstore" in map_modules(reference_map, "PROGRAM"):
        raise AssertionError("reference map contains the candidate module")
    candidate_map = (candidate / "test.map").read_text(errors="replace")
    if "cl-pli-blxd" in candidate_map or map_modules(candidate_map, "LIBRARY"):
        raise AssertionError("candidate map loads an IAR CLib module")
    if "xload_xstore" not in map_modules(candidate_map, "PROGRAM"):
        raise AssertionError("candidate map does not load the new module")
    lines = [line for line in outputs[0].splitlines() if line]
    expected_records = 1 + len(vectors) * len(SYMBOLS) + len(ALIAS_PAYLOADS) * 2
    if len(lines) != expected_records:
        raise AssertionError(f"expected {expected_records} records, got {len(lines)}")
    if len(lines[0]) != 4:
        raise AssertionError(f"unexpected table address header: {lines[0]}")
    table = int(lines[0][0:2], 16) | (int(lines[0][2:4], 16) << 8)
    cursor = 1
    for payload, selector, cls in vectors:
        for symbol in SYMBOLS:
            result, state = parse_record(lines[cursor])
            cursor += 1
            check_record(symbol, payload, selector, cls, result, state, table)
    for payload in ALIAS_PAYLOADS:
        for symbol in ("?XLOAD_R0123", "?XLOAD_R2345"):
            result, state = parse_record(lines[cursor])
            cursor += 1
            if list(result) != list(payload):
                raise AssertionError(f"alias round trip through {symbol} returned {result.hex()}")
            if state[13] != 0x09:
                raise AssertionError("alias: SP changed")
    if cursor != len(lines):
        raise AssertionError("unconsumed records")
    return outputs[0]


def check_exports():
    dump = subprocess.check_output([A8051, "--dump-ubrof", WORK / "xload_xstore.r51"], text=True)
    for symbol in SYMBOLS:
        encoded = f"{len(symbol):02X} " + " ".join(f"{ord(char):02X}" for char in symbol)
        if encoded not in dump:
            raise AssertionError(f"public symbol missing from new object: {symbol}")


def check_mutation(vectors):
    source = MODULE.read_text()
    original = "        MOV R0,A\n        INC DPTR\n        MOVX A,@DPTR\n        MOV R1,A"
    mutated_source = source.replace(original, "        MOV R0,A\n        MOVX A,@DPTR\n        MOV R1,A", 1)
    if mutated_source == source:
        raise AssertionError("mutation control did not change the module source")
    mutated = WORK / "xload_xstore_mutated.s51"
    mutated.write_text(mutated_source)
    assemble(mutated, WORK / "xload_xstore_mutated.r51", ROOT / "runtime" / "inc")
    (WORK / "xload_xstore_vectors.inc").write_text(vector_bytes(vectors))
    template = TEMPLATE.read_text()
    template = template.replace("@@COUNT_LO@@", str(len(vectors) & 0xFF))
    template = template.replace("@@COUNT_HI@@", str((len(vectors) >> 8) & 0xFF))
    generated = WORK / "xload_xstore_test_mut.s51"
    generated.write_text(template)
    assemble(generated, WORK / "xload_xstore_test_mut.r51", WORK)
    reference = link(WORK / "reference_mut", WORK / "xload_xstore_test_mut.r51")
    candidate = link(WORK / "candidate_mut", WORK / "xload_xstore_test_mut.r51", WORK / "xload_xstore_mutated.r51")
    outputs = []
    for directory in (reference, candidate):
        env = dict(os.environ, SIM_STEPS="300000000")
        outputs.append(subprocess.check_output(
            [str(WORK / "xload_xstore_sim"), str(directory / "code.hex"), str(directory / "xdata.hex")],
            env=env, text=True))
    if outputs[0] == outputs[1]:
        raise AssertionError("mutation control was not detected")
    print("mutation control: detected, as expected", flush=True)


WORK = None


def main():
    global WORK
    if not CLIB.is_file():
        raise RuntimeError(f"reference CLib not found: {CLIB}")
    custom = os.environ.get("XLOAD_XSTORE_WORK")
    if custom:
        WORK = Path(custom)
        WORK.mkdir(parents=True, exist_ok=True)
    else:
        WORK = Path(tempfile.mkdtemp(prefix="cc8051-xload-xstore-"))
    try:
        assemble(MODULE, WORK / "xload_xstore.r51", ROOT / "runtime" / "inc")
        run(["rustc", "--edition", "2021", "-O", TESTS / "xload_xstore_sim.rs", "-o", WORK / "xload_xstore_sim"])
        vectors = make_vectors()
        chunks = [vectors[index:index + CHUNK] for index in range(0, len(vectors), CHUNK)]
        digest = hashlib.sha256()
        for chunk_index, chunk in enumerate(chunks):
            print(f"chunk {chunk_index + 1}/{len(chunks)}: {len(chunk)} vectors", flush=True)
            digest.update(run_chunk(chunk, str(chunk_index)).encode())
        check_exports()
        check_mutation(vectors[:200])
        total = (len(vectors) + 12) * len(SYMBOLS) + 12
        print(f"PASS: {len(vectors)} vectors x {len(SYMBOLS)} symbols + 24 alias calls; "
              f"{len(vectors) * len(SYMBOLS) + 24} calls, each comparing the result and the full "
              f"15-byte post-call state; {len(CLASSES)} directed classes and all 256 random class "
              f"bytes; candidate map has no IAR module; shared output sha256 {digest.hexdigest()}")
    finally:
        if not custom:
            shutil.rmtree(WORK, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
    except (subprocess.CalledProcessError, AssertionError, RuntimeError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        sys.exit(1)
