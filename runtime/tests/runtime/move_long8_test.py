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
MODULE = ROOT / "runtime" / "src" / "move_long8.s51"
TEMPLATE = TESTS / "move_long8_test.s51"

XDATA_XDATA = "?MOVE_LONG8_XDATA_XDATA"
XDATA_IDATA = "?MOVE_LONG8_XDATA_IDATA"
SYMBOLS = [XDATA_XDATA, XDATA_IDATA]

CHUNK = 600
RESULT = 12
STATE = 15
RECORD = RESULT + STATE
LINE = RECORD * 2 + 1
MASK = (1 << 64) - 1

MARK_R1 = 0x5A
MARK_R2 = 0x12
MARK_R3 = 0x34
MARK_R4 = 0x56
MARK_R5 = 0x78
MARK_R6 = 0x9A
MARK_R7 = 0xBC
MARK_B = 0xDE
MARK_V0 = 0xA5
MARK_R0_XX = 0x3C
PSW_TABLE = [0xE4, 0x64, 0xE0, 0x60, 0x84, 0x04, 0x80, 0x00]

ISRC = [0x80, 0x90, 0xA0, 0xB0, 0xC0, 0xD0, 0xE0, 0xF0, 0xF8]
WIN_BASES = [0x2000, 0x2100, 0x2400, 0x3000, 0x4000, 0x1000, 0xFFE8, 0xFFF8, 0x0000]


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


def link(name, test_object, module=None):
    directory = WORK / name
    directory.mkdir(exist_ok=True)
    command = [XLINK, test_object]
    if module is None:
        command += ["-C", CLIB]
    else:
        command.append(module)
    command += [
        "-s", "test_entry",
        "-Z(CODE)RCODE=0", "-Z(IDATA)TEST_I=0x30", "-Z(XDATA)TEST_X=0x2000",
        "-o", directory / "test.d51",
        "-Ointel-extended,(CODE)=" + str(directory / "code.hex"),
        "-Ointel-extended,(XDATA)=" + str(directory / "xdata.hex"),
        "-l", directory / "test.map",
    ]
    run(command)
    return directory


def vector_bytes(vectors):
    lines = []
    for pattern, src_off, dst_off, win_base, isrc in vectors:
        data = list(pattern) + [src_off, dst_off, win_base & 0xFF,
                                (win_base >> 8) & 0xFF, isrc]
        lines.append("        DB " + ", ".join(f"0x{byte:02X}" for byte in data))
    return "\n".join(lines) + "\n"


def make_test_source(vectors):
    (WORK / "move_long8_vectors.inc").write_text(vector_bytes(vectors))
    source = TEMPLATE.read_text()
    source = source.replace("@@COUNT_LO@@", str(len(vectors) & 0xFF))
    source = source.replace("@@COUNT_HI@@", str((len(vectors) >> 8) & 0xFF))
    generated = WORK / "move_long8_test_gen.s51"
    generated.write_text(source)
    assemble(generated, WORK / "move_long8_test.r51", WORK)


def run_image(directory, executable):
    env = dict(os.environ, SIM_STEPS="600000000")
    return subprocess.check_output(
        [str(executable), str(directory / "code.hex"), str(directory / "xdata.hex")],
        env=env, text=True)


def model(pattern, src_off, dst_off, win_base, symbol):
    base = win_base & 0xFFFF
    memory = {}
    for index in range(48):
        memory[(base - 8 + index) & 0xFFFF] = (0x80 + index) & 0xFF
    src = (base + src_off) & 0xFFFF
    dst = (base + dst_off) & 0xFFFF
    if symbol == XDATA_XDATA:
        for index, byte in enumerate(pattern):
            memory[(src + index) & 0xFFFF] = byte
        for index in range(8):
            memory[(dst + index) & 0xFFFF] = memory[(src + index) & 0xFFFF]
    else:
        for index, byte in enumerate(pattern):
            memory[(dst + index) & 0xFFFF] = byte
    result = [memory[(dst - 2) & 0xFFFF], memory[(dst - 1) & 0xFFFF]]
    result += [memory[(dst + index) & 0xFFFF] for index in range(8)]
    result += [memory[(dst + 8) & 0xFFFF], memory[(dst + 9) & 0xFFFF]]
    return bytes(result), src, dst


def parity(value):
    return bin(value & 0xFF).count("1") & 1


def expected_psw(vector_index, symbol_index, a_exit):
    table = PSW_TABLE[(3 * vector_index + symbol_index) & 7]
    return (table & 0xFE) | parity(a_exit)


def check_record(symbol, vector, vector_index, symbol_index, record):
    pattern, src_off, dst_off, win_base, isrc = vector
    result = bytes.fromhex(record[:RESULT * 2])
    state = bytes.fromhex(record[RESULT * 2:RECORD * 2])
    expected, src, dst = model(pattern, src_off, dst_off, win_base, symbol)
    if result != expected:
        raise AssertionError(
            f"{symbol} vector {vector_index}: result {result.hex()} != {expected.hex()} "
            f"(pattern={bytes(pattern).hex()} src_off={src_off} dst_off={dst_off} "
            f"base={win_base:04X})")
    a, psw, r0, r1, r2, r3, r4, r5, r6, r7, b, dpl, dph, sp, v0 = state
    a_exit = 0 if symbol == XDATA_XDATA else MARK_R2
    if a != a_exit:
        raise AssertionError(f"{symbol}: A {a:02X} != {a_exit:02X}")
    want_psw = expected_psw(vector_index, symbol_index, a_exit)
    if psw != want_psw:
        raise AssertionError(f"{symbol}: PSW {psw:02X} != {want_psw:02X}")
    if sp != 0x09:
        raise AssertionError(f"{symbol}: SP {sp:02X} changed")
    if (r1, r3, r6, r7, b, v0) != (MARK_R1, MARK_R3, MARK_R6, MARK_R7, MARK_B, MARK_V0):
        raise AssertionError(f"{symbol}: preserved registers changed: {state.hex()}")
    if r2 != MARK_R2:
        raise AssertionError(f"{symbol}: R2 {r2:02X} is not preserved")
    if symbol == XDATA_XDATA:
        if (dpl, dph) != ((src + 8) & 0xFF, ((src + 8) >> 8) & 0xFF):
            raise AssertionError(
                f"{symbol}: DPTR {dph:02X}{dpl:02X} != advanced source")
        if r0 != MARK_R0_XX:
            raise AssertionError(f"{symbol}: R0 {r0:02X} is not preserved")
        if (r4, r5) != ((dst + 8) & 0xFF, ((dst + 8) >> 8) & 0xFF):
            raise AssertionError(f"{symbol}: R4:R5 not advanced to destination")
    else:
        if (dpl, dph) != ((dst + 8) & 0xFF, ((dst + 8) >> 8) & 0xFF):
            raise AssertionError(
                f"{symbol}: DPTR {dph:02X}{dpl:02X} != advanced destination")
        if r0 != (isrc + 8) & 0xFF:
            raise AssertionError(f"{symbol}: R0 {r0:02X} not advanced")
        if (r4, r5) != (MARK_R4, MARK_R5):
            raise AssertionError(f"{symbol}: R4/R5 not preserved")


def map_modules(text, kind):
    return {line.split(":", 1)[1].strip() for line in text.splitlines()
            if f"{kind} MODULE, NAME :" in line}


def run_chunk(vectors, executable):
    make_test_source(vectors)
    reference = link("reference", WORK / "move_long8_test.r51")
    candidate = link("candidate", WORK / "move_long8_test.r51", WORK / "move_long8.r51")
    outputs = []
    for directory in (reference, candidate):
        output = run_image(directory, executable)
        if len(output) >= 200000:
            raise AssertionError(f"simulator output truncated at {len(output)} bytes")
        outputs.append(output)
    if outputs[0] != outputs[1]:
        raise AssertionError("candidate differs from IAR reference in results or post-call state")

    lines = [line for line in outputs[0].splitlines() if line]
    if len(lines) != 2 * len(vectors):
        raise AssertionError(f"expected {2 * len(vectors)} records, got {len(lines)}")
    for vector_index, vector in enumerate(vectors):
        for symbol_index, symbol in enumerate(SYMBOLS):
            record = lines[2 * vector_index + symbol_index]
            if len(record) != LINE - 1:
                raise AssertionError(f"unexpected record line length: {len(record)}")
            check_record(symbol, vector, vector_index, symbol_index, record)

    reference_map = (reference / "test.map").read_text(errors="replace")
    reference_libraries = map_modules(reference_map, "LIBRARY")
    for symbol in SYMBOLS:
        if symbol not in reference_libraries:
            raise AssertionError(f"reference map does not load IAR module {symbol}")
    if "move_long8" in map_modules(reference_map, "PROGRAM"):
        raise AssertionError("reference map contains the candidate module")
    candidate_map = (candidate / "test.map").read_text(errors="replace")
    if "cl-pli-blxd" in candidate_map or map_modules(candidate_map, "LIBRARY"):
        raise AssertionError("candidate map loads an IAR CLib module")
    if "move_long8" not in map_modules(candidate_map, "PROGRAM"):
        raise AssertionError("candidate map does not load the new module")
    return outputs[0]


def directed_vectors():
    patterns = [
        bytes(8),
        bytes([0xFF] * 8),
        bytes([0x55] * 8),
        bytes([0xAA] * 8),
        bytes([0x00, 0xFF, 0x00, 0xFF, 0x00, 0xFF, 0x00, 0xFF]),
        bytes([0xFF, 0x00, 0xFF, 0x00, 0xFF, 0x00, 0xFF, 0x00]),
        bytes([0x01, 0x23, 0x45, 0x67, 0x89, 0xAB, 0xCD, 0xEF]),
        bytes([0xEF, 0xCD, 0xAB, 0x89, 0x67, 0x45, 0x23, 0x01]),
        bytes([(index * 0x11) & 0xFF for index in range(8)]),
        bytes([0xF0 | index for index in range(8)]),
        bytes([0x80 + index for index in range(8)]),
    ]
    for bit in range(64):
        value = 1 << bit
        patterns.append(bytes((value >> (8 * index)) & 0xFF for index in range(8)))
        inverse = value ^ ((1 << 64) - 1)
        patterns.append(bytes((inverse >> (8 * index)) & 0xFF for index in range(8)))

    vectors = []
    isrc_index = 0
    for pattern in patterns:
        for delta in range(-7, 8):
            vectors.append((pattern, 8, 8 + delta, 0x2000, ISRC[isrc_index % len(ISRC)]))
            isrc_index += 1

    boundaries = [
        (0, 0, 0x2000), (0, 8, 0x2000), (8, 0, 0x2000), (0, 15, 0x2000),
        (15, 0, 0x2000), (2, 0, 0x2000), (0, 2, 0x2000),
        (0, 0, 0xFFE8), (0, 8, 0xFFE8), (8, 0, 0xFFE8), (0, 15, 0xFFE8),
        (15, 1, 0xFFE8), (7, 7, 0xFFE8),
        (0, 0, 0xFFF8), (7, 0, 0xFFF8), (0, 8, 0xFFF8), (8, 0, 0xFFF8),
        (0, 0, 0xFFF0), (15, 15, 0xFFF0),
        (0, 0, 0x0000), (0, 8, 0x0000), (8, 0, 0x0000), (15, 15, 0x0000),
    ]
    for pattern in patterns[:12]:
        for src_off, dst_off, win_base in boundaries:
            vectors.append((pattern, src_off, dst_off, win_base,
                            ISRC[isrc_index % len(ISRC)]))
            isrc_index += 1
    return vectors


def random_vectors(count, seed=0x5EED10C1C0DE1234):
    state = seed
    vectors = []
    for _ in range(count):
        pattern = []
        for _ in range(8):
            state, value = splitmix(state)
            pattern.append(value & 0xFF)
        state, value = splitmix(state)
        src_off = (value >> 8) % 16
        dst_off = (value >> 16) % 16
        win_base = WIN_BASES[value % len(WIN_BASES)]
        state, value = splitmix(state)
        isrc = ISRC[(value >> 4) % len(ISRC)]
        vectors.append((bytes(pattern), src_off, dst_off, win_base, isrc))
    return vectors


def control_mutation(executable):
    source = MODULE.read_text()
    marker = "        INC R0\n"
    if source.count(marker) < 1:
        raise AssertionError("mutation marker not found in module")
    mutated = source.replace(marker, "        NOP\n", 1)
    mutated_path = WORK / "move_long8_mutated.s51"
    mutated_path.write_text(mutated)
    assemble(mutated_path, WORK / "move_long8_mutated.r51", ROOT / "runtime" / "inc")

    vectors = [
        (bytes([0x10, 0x21, 0x32, 0x43, 0x54, 0x65, 0x76, 0x87]), 8, 8, 0x2000, 0x80),
        (bytes([0xF0, 0xE1, 0xD2, 0xC3, 0xB4, 0xA5, 0x96, 0x87]), 8, 3, 0x2000, 0xF8),
        (bytes([0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80]), 0, 8, 0xFFE8, 0x90),
    ]
    make_test_source(vectors)
    reference = link("mutation_reference", WORK / "move_long8_test.r51")
    candidate = link("mutation_candidate", WORK / "move_long8_test.r51",
                     WORK / "move_long8_mutated.r51")
    reference_output = run_image(reference, executable)
    candidate_output = run_image(candidate, executable)
    if candidate_output == reference_output:
        raise AssertionError("control mutation was not detected: the test is too weak")
    candidate_map = (candidate / "test.map").read_text(errors="replace")
    if "move_long8" not in map_modules(candidate_map, "PROGRAM"):
        raise AssertionError("mutated candidate map does not load the mutated module")
    return True


WORK = None


def main():
    global WORK
    if not CLIB.is_file():
        raise RuntimeError(f"reference CLib not found: {CLIB}")
    custom = os.environ.get("MOVE_LONG8_WORK")
    if custom:
        WORK = Path(custom)
        WORK.mkdir(parents=True, exist_ok=True)
    else:
        WORK = Path(tempfile.mkdtemp(prefix="cc8051-move-long8-"))
    try:
        assemble(MODULE, WORK / "move_long8.r51", ROOT / "runtime" / "inc")
        run(["rustc", "--edition", "2021", "-O", TESTS / "move_long8_sim.rs",
             "-o", WORK / "move_long8_sim"])
        executable = WORK / "move_long8_sim"

        directed = directed_vectors()
        random = random_vectors(10000)
        vectors = directed + random
        chunks = [vectors[index:index + CHUNK] for index in range(0, len(vectors), CHUNK)]

        digest = hashlib.sha256()
        for chunk_index, chunk in enumerate(chunks):
            print(f"chunk {chunk_index + 1}/{len(chunks)}: {len(chunk)} vectors", flush=True)
            output = run_chunk(chunk, executable)
            digest.update(output.encode())

        dump = subprocess.check_output([A8051, "--dump-ubrof", WORK / "move_long8.r51"], text=True)
        for symbol in SYMBOLS:
            encoded = f"{len(symbol):02X} " + " ".join(f"{ord(char):02X}" for char in symbol)
            if encoded not in dump:
                raise AssertionError(f"public symbol missing from new object: {symbol}")

        control_mutation(executable)

        calls = len(vectors) * len(SYMBOLS)
        print(
            f"PASS: {len(directed)} directed + {len(random)} pseudo-random vectors; "
            f"{calls} symbol calls; result bytes and full 15-byte post-call state "
            f"compared for every call; candidate map has no IAR module; "
            f"control mutation detected; shared output sha256 {digest.hexdigest()}")
    finally:
        if not custom:
            shutil.rmtree(WORK, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
    except (subprocess.CalledProcessError, AssertionError, RuntimeError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        sys.exit(1)
