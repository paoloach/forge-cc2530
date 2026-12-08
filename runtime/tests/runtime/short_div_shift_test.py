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
MODULE = ROOT / "runtime" / "src" / "short_div_shift.s51"
TEMPLATE = TESTS / "short_div_shift_test.s51"

SYMBOLS = ["?S_DIV_MOD", "?US_DIV_MOD", "?S_SHL", "?US_SHR"]
CHUNK = 700
RECORD = 38
LINE = RECORD * len(SYMBOLS)
MASK = (1 << 64) - 1

DIRECTED_VALUES = []


def add_directed(value):
    value &= 0xFFFF
    if value not in DIRECTED_VALUES:
        DIRECTED_VALUES.append(value)


for value in [0, 1, 2, 3, 7, 8, 15, 16, 0x00FF, 0x0100, 0x0101, 0x1010,
              0x1234, 0x5555, 0x7FFF, 0x8000, 0x8080, 0xAAAA, 0xABCD,
              0xFF00, 0xFFFE, 0xFFFF]:
    add_directed(value)
for bit in range(16):
    add_directed(1 << bit)
    add_directed(-(1 << bit))

SPECIAL_DIVISORS = [0, 1, 2, 0x7FFF, 0x8000, 0xFFFF]
SHIFT_COUNTS = [0, 1, 2, 7, 8, 9, 15, 16, 17, 31, 32, 33, 63, 127, 255]
PRESERVED = (0x56, 0x78, 0x9A, 0xBC)
ENTRY_A = 0x3C


def splitmix(state):
    state = (state + 0x9E3779B97F4A7C15) & MASK
    z = state
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK
    return state, (z ^ (z >> 31)) & MASK


def random_vectors(count, seed=0x5EEDD1A5C0DE1234):
    state = seed
    vectors = []
    for _ in range(count):
        state, left = splitmix(state)
        state, right = splitmix(state)
        state, shift = splitmix(state)
        vectors.append((left & 0xFFFF, right & 0xFFFF, shift & 0xFF))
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
    for left, right, shift in vectors:
        data = [left & 0xFF, (left >> 8) & 0xFF,
                right & 0xFF, (right >> 8) & 0xFF, shift & 0xFF]
        lines.append("        DB " + ", ".join(f"0x{byte:02X}" for byte in data))
    return "\n".join(lines) + "\n"


def signed16(value):
    return value - 0x10000 if value & 0x8000 else value


def expected_division(symbol, left, right):
    if is_signed_division(symbol):
        dividend = signed16(left)
        divisor = signed16(right)
        if divisor == 0:
            return None
        quotient = abs(dividend) // abs(divisor)
        if (dividend < 0) != (divisor < 0):
            quotient = -quotient
        remainder = dividend - quotient * divisor
        return quotient & 0xFFFF, remainder & 0xFFFF
    if right == 0:
        return None
    return left // right, left % right


def is_signed_division(symbol):
    return symbol == "?S_DIV_MOD"


def expected_shift(symbol, value, count):
    if symbol == "?S_SHL":
        return 0 if count >= 16 else (value << count) & 0xFFFF
    return 0 if count >= 16 else value >> count


def make_test_source(vectors):
    (WORK / "short_div_shift_vectors.inc").write_text(vector_bytes(vectors))
    source = TEMPLATE.read_text()
    source = source.replace("@@COUNT_LO@@", str(len(vectors) & 0xFF))
    source = source.replace("@@COUNT_HI@@", str((len(vectors) >> 8) & 0xFF))
    generated = WORK / "short_div_shift_test_gen.s51"
    generated.write_text(source)
    assemble(generated, WORK / "short_div_shift_test.r51", WORK)


def run_image(directory, executable):
    env = dict(os.environ, SIM_STEPS="300000000")
    return subprocess.check_output(
        [str(executable), str(directory / "code.hex"), str(directory / "xdata.hex")],
        env=env, text=True)


def check_record(symbol, result, state, left, right, shift):
    a, psw, r0, r1, r2, r3, r4, r5, r6, r7, b, dpl, dph, sp, v0 = state
    if (r4, r5, r6, r7) != PRESERVED:
        raise AssertionError(f"{symbol}: preserved registers changed: {state.hex()}")
    if v0 != 0xA5:
        raise AssertionError(f"{symbol}: ?V0 {v0:02X} changed")
    if sp != 0x09:
        raise AssertionError(f"{symbol}: SP {sp:02X} changed")
    if (dpl, dph) != (0x34, 0x12):
        raise AssertionError(f"{symbol}: DPTR {dph:02X}{dpl:02X} changed")
    if symbol in ("?S_SHL", "?US_SHR"):
        if b != 0xDE:
            raise AssertionError(f"{symbol}: B {b:02X} changed")
        if (r1, r2, r3) != (0x5A, 0x12, 0x34):
            raise AssertionError(f"{symbol}: R1-R3 changed: {state.hex()}")
        if a != 0:
            raise AssertionError(f"{symbol}: A {a:02X} is not zero after the shift")
        value = int.from_bytes(result[0:2], "little")
        expected = expected_shift(symbol, left, shift)
        if value != expected:
            raise AssertionError(
                f"{symbol} shift mismatch in {left:04X},{shift:02X}: "
                f"expected {expected:04X}, got {value:04X}")
        if result[2] != 0x5A or result[3] != 0xC3:
            raise AssertionError(
                f"{symbol}: out-of-range write, guards {result[2]:02X}{result[3]:02X}")
        return
    quotient = int.from_bytes(result[0:2], "little")
    remainder = int.from_bytes(result[2:4], "little")
    if (r0, r1, r2, r3) != tuple(result):
        raise AssertionError(f"{symbol}: result is not R0-R3: {state.hex()}")
    expected = expected_division(symbol, left, right)
    if expected is not None and (quotient, remainder) != expected:
        raise AssertionError(
            f"{symbol} division mismatch in {left:04X},{right:04X}: "
            f"expected {expected[0]:04X},{expected[1]:04X}, "
            f"got {quotient:04X},{remainder:04X}")


def map_modules(text, kind):
    return {line.split(":", 1)[1].strip() for line in text.splitlines()
            if f"{kind} MODULE, NAME :" in line}


def run_chunk(vectors, executable):
    make_test_source(vectors)
    reference = link("reference", WORK / "short_div_shift_test.r51")
    candidate = link("candidate", WORK / "short_div_shift_test.r51", WORK / "short_div_shift.r51")
    outputs = []
    for directory in (reference, candidate):
        output = run_image(directory, executable)
        if len(output) >= 200000:
            raise AssertionError(f"simulator output truncated at {len(output)} bytes")
        outputs.append(output)
    if outputs[0] != outputs[1]:
        for index, (left, right, shift) in enumerate(vectors):
            start = index * (LINE + 1)
            if outputs[0][start:start + LINE + 1] != outputs[1][start:start + LINE + 1]:
                raise AssertionError(
                    f"candidate differs from IAR reference for vector "
                    f"{left:04X},{right:04X},{shift:02X}: "
                    f"{outputs[0][start:start + LINE]} vs {outputs[1][start:start + LINE]}")
        raise AssertionError("candidate differs from IAR reference in results or post-call state")

    lines = [line for line in outputs[0].splitlines() if line]
    if len(lines) != len(vectors):
        raise AssertionError(f"expected {len(vectors)} records, got {len(lines)}")
    for vector_index, (left, right, shift) in enumerate(vectors):
        line = lines[vector_index]
        if len(line) != LINE:
            raise AssertionError(f"unexpected record line length: {len(line)}")
        for symbol_index, symbol in enumerate(SYMBOLS):
            record = line[symbol_index * RECORD:(symbol_index + 1) * RECORD]
            result = bytes.fromhex(record[:8])
            state = bytes.fromhex(record[8:])
            check_record(symbol, result, state, left, right, shift)

    reference_map = (reference / "test.map").read_text(errors="replace")
    reference_libraries = map_modules(reference_map, "LIBRARY")
    for module in ("?S_DIV_MOD", "?US_SHR", "?S_SHL"):
        if module not in reference_libraries:
            raise AssertionError(f"reference map does not load IAR module {module}")
    if "short_div_shift" in map_modules(reference_map, "PROGRAM"):
        raise AssertionError("reference map contains the candidate module")
    candidate_map = (candidate / "test.map").read_text(errors="replace")
    if "cl-pli-blxd" in candidate_map or map_modules(candidate_map, "LIBRARY"):
        raise AssertionError("candidate map loads an IAR CLib module")
    if "short_div_shift" not in map_modules(candidate_map, "PROGRAM"):
        raise AssertionError("candidate map does not load the new module")
    return outputs[0]


def control_mutation(executable):
    source = MODULE.read_text()
    marker = "        MOV R2,B\n"
    if source.count(marker) != 1:
        raise AssertionError("mutation marker not found exactly once in module")
    mutated = source.replace(marker, "        NOP\n", 1)
    mutated_path = WORK / "short_div_shift_mutated.s51"
    mutated_path.write_text(mutated)
    assemble(mutated_path, WORK / "short_div_shift_mutated.r51", ROOT / "runtime" / "inc")

    vectors = [(0x0050, 0x0007, 0), (0x0000, 0x0003, 0)]
    make_test_source(vectors)
    reference = link("mutation_reference", WORK / "short_div_shift_test.r51")
    candidate = link("mutation_candidate", WORK / "short_div_shift_test.r51",
                     WORK / "short_div_shift_mutated.r51")
    reference_output = run_image(reference, executable)
    candidate_output = run_image(candidate, executable)
    if candidate_output == reference_output:
        raise AssertionError("control mutation was not detected: the test is too weak")
    candidate_map = (candidate / "test.map").read_text(errors="replace")
    if "short_div_shift" not in map_modules(candidate_map, "PROGRAM"):
        raise AssertionError("mutated candidate map does not load the mutated module")
    return True


WORK = None


def main():
    global WORK
    if not CLIB.is_file():
        raise RuntimeError(f"reference CLib not found: {CLIB}")
    custom = os.environ.get("SHORT_DIV_SHIFT_WORK")
    if custom:
        WORK = Path(custom)
        WORK.mkdir(parents=True, exist_ok=True)
    else:
        WORK = Path(tempfile.mkdtemp(prefix="cc8051-short-div-shift-"))
    try:
        assemble(MODULE, WORK / "short_div_shift.r51", ROOT / "runtime" / "inc")
        run(["rustc", "--edition", "2021", "-O", TESTS / "short_div_shift_sim.rs",
             "-o", WORK / "short_div_shift_sim"])
        executable = WORK / "short_div_shift_sim"

        division = []
        seen = set()
        for left in DIRECTED_VALUES:
            for right in DIRECTED_VALUES:
                key = (left, right, 0)
                if key not in seen:
                    seen.add(key)
                    division.append(key)
        for left in DIRECTED_VALUES:
            for right in SPECIAL_DIVISORS:
                key = (left, right, 0)
                if key not in seen:
                    seen.add(key)
                    division.append(key)
        for left in DIRECTED_VALUES:
            for right in DIRECTED_VALUES:
                key = (right, left, 0)
                if key not in seen:
                    seen.add(key)
                    division.append(key)

        shifts = [(value, 0, count) for value in DIRECTED_VALUES for count in SHIFT_COUNTS]
        random = random_vectors(10000)
        vectors = division + shifts + random
        chunks = [vectors[index:index + CHUNK] for index in range(0, len(vectors), CHUNK)]

        digest = hashlib.sha256()
        for chunk_index, chunk in enumerate(chunks):
            print(f"chunk {chunk_index + 1}/{len(chunks)}: {len(chunk)} vectors", flush=True)
            output = run_chunk(chunk, executable)
            digest.update(output.encode())

        dump = subprocess.check_output([A8051, "--dump-ubrof", WORK / "short_div_shift.r51"], text=True)
        for symbol in SYMBOLS:
            encoded = f"{len(symbol):02X} " + " ".join(f"{ord(char):02X}" for char in symbol)
            if encoded not in dump:
                raise AssertionError(f"public symbol missing from new object: {symbol}")

        control_mutation(executable)

        calls = len(vectors) * len(SYMBOLS)
        print(
            f"PASS: {len(division)} directed division + {len(shifts)} directed shift + "
            f"{len(random)} pseudo-random vectors; {calls} symbol calls; "
            f"full 15-byte post-call state compared for every call; "
            f"candidate map has no IAR module; control mutation detected; "
            f"shared output sha256 {digest.hexdigest()}")
    finally:
        if not custom:
            shutil.rmtree(WORK, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
    except (subprocess.CalledProcessError, AssertionError, RuntimeError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        sys.exit(1)
