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
MODULE = ROOT / "runtime" / "src" / "long_logic.s51"
TEMPLATE = TESTS / "long_logic_test.s51"

SYMBOLS = ["?L_AND_X", "?L_AND_TO_X", "?L_IOR", "?L_NOT",
           "?L_MOV_X", "?L_MOV_C", "?L_MOV_TO_X", "?UL_SHR"]
CHUNK = 600
MASK = (1 << 64) - 1
RECORD = 38
LINE = RECORD * len(SYMBOLS)

POWERS = [1 << bit for bit in range(32)]
DIRECTED_VALUES = []
for value in [0, 1, 0xFFFFFFFF, 0x7FFFFFFF, 0x80000000] + POWERS + [
    0xFF000000, 0x00FF0000, 0x0000FF00, 0x000000FF, 0x01010101, 0x80808080,
]:
    if value not in DIRECTED_VALUES:
        DIRECTED_VALUES.append(value)

SHIFT_COUNTS = [0, 1, 7, 8, 15, 16, 23, 24, 31, 32, 33, 63, 64, 255]

PRESERVED = (0x12, 0x34, 0x56, 0x78, 0x9A, 0xBC, 0xDE, 0xA5)
ENTRY_A = 0x3C


def splitmix(state):
    state = (state + 0x9E3779B97F4A7C15) & MASK
    z = state
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK
    return state, (z ^ (z >> 31)) & MASK


def random_vectors(count, seed=0x5EED10C1C0DE1234):
    state = seed
    vectors = []
    for _ in range(count):
        state, left = splitmix(state)
        state, right = splitmix(state)
        state, shift = splitmix(state)
        vectors.append((left & 0xFFFFFFFF, right & 0xFFFFFFFF, shift & 0xFF))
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
        data = [left & 0xFF, (left >> 8) & 0xFF, (left >> 16) & 0xFF, (left >> 24) & 0xFF,
                right & 0xFF, (right >> 8) & 0xFF, (right >> 16) & 0xFF, (right >> 24) & 0xFF,
                shift & 0xFF]
        lines.append("        DB " + ", ".join(f"0x{byte:02X}" for byte in data))
    return "\n".join(lines) + "\n"


def expected_result(symbol, left, right, shift):
    if symbol in ("?L_AND_X", "?L_AND_TO_X"):
        return left & right
    if symbol == "?L_IOR":
        return left | right
    if symbol == "?L_NOT":
        return (~left) & 0xFFFFFFFF
    if symbol in ("?L_MOV_X", "?L_MOV_C"):
        return right
    if symbol == "?L_MOV_TO_X":
        return left
    if symbol == "?UL_SHR":
        return 0 if shift >= 32 else left >> shift
    raise AssertionError(symbol)


def expected_a(symbol, left, right, result):
    if symbol in ("?L_AND_X", "?L_AND_TO_X", "?L_IOR"):
        return result >> 24
    if symbol in ("?L_MOV_X", "?L_MOV_C"):
        return right >> 24
    if symbol == "?L_MOV_TO_X":
        return left >> 24
    if symbol == "?L_NOT":
        return ENTRY_A
    if symbol == "?UL_SHR":
        return 0
    raise AssertionError(symbol)


def make_test_source(vectors, alias=False):
    (WORK / "long_logic_vectors.inc").write_text(vector_bytes(vectors))
    source = TEMPLATE.read_text()
    source = source.replace("@@COUNT_LO@@", str(len(vectors) & 0xFF))
    source = source.replace("@@COUNT_HI@@", str((len(vectors) >> 8) & 0xFF))
    source = source.replace("@@ALIAS_PHASE@@", "        LCALL alias_phase" if alias else "")
    generated = WORK / "long_logic_test_gen.s51"
    generated.write_text(source)
    assemble(generated, WORK / "long_logic_test.r51", WORK)


def run_image(directory, executable):
    env = dict(os.environ, SIM_STEPS="300000000")
    return subprocess.check_output(
        [str(executable), str(directory / "code.hex"), str(directory / "xdata.hex")],
        env=env, text=True)


def check_record(symbol, result, state, left, right, shift):
    expected = expected_result(symbol, left, right, shift)
    actual = int.from_bytes(result, "little")
    if actual != expected:
        raise AssertionError(
            f"{symbol} result mismatch in {left:08X},{right:08X},{shift:02X}: "
            f"expected {expected:08X}, got {actual:08X}")
    a, psw, r0, r1, r2, r3, r4, r5, r6, r7, b, dpl, dph, sp, v0 = state
    if (r2, r3, r4, r5, r6, r7, b, v0) != PRESERVED:
        raise AssertionError(f"{symbol}: preserved registers changed: {state.hex()}")
    if symbol != "?L_IOR" and r1 != 0x5A:
        raise AssertionError(f"{symbol}: R1 {r1:02X} is not preserved")
    if a != expected_a(symbol, left, right, actual):
        raise AssertionError(
            f"{symbol}: A {a:02X} is not the expected byte "
            f"{expected_a(symbol, left, right, actual):02X}")
    if sp != 0x09:
        raise AssertionError(f"{symbol}: SP {sp:02X} changed")
    if symbol == "?L_IOR" and (dpl, dph) != (0x34, 0x12):
        raise AssertionError(f"{symbol}: DPTR {dph:02X}{dpl:02X} is not preserved")
    if symbol == "?L_NOT" and (dpl, dph) != (0x78, 0x56):
        raise AssertionError(f"{symbol}: DPTR {dph:02X}{dpl:02X} is not preserved")
    if symbol == "?UL_SHR" and (dpl, dph) != (0xBC, 0x9A):
        raise AssertionError(f"{symbol}: DPTR {dph:02X}{dpl:02X} is not preserved")


def map_modules(text, kind):
    return {line.split(":", 1)[1].strip() for line in text.splitlines()
            if f"{kind} MODULE, NAME :" in line}


def run_chunk(vectors, executable, alias=False):
    make_test_source(vectors, alias)
    reference = link("reference", WORK / "long_logic_test.r51")
    candidate = link("candidate", WORK / "long_logic_test.r51", WORK / "long_logic.r51")
    outputs = []
    for directory in (reference, candidate):
        output = run_image(directory, executable)
        if len(output) >= 200000:
            raise AssertionError(f"simulator output truncated at {len(output)} bytes")
        outputs.append(output)
    if outputs[0] != outputs[1]:
        raise AssertionError("candidate differs from IAR reference in results or post-call state")

    lines = [line for line in outputs[0].splitlines() if line]
    if alias:
        expected_lines = 8 * 7
        if len(lines) != expected_lines:
            raise AssertionError(f"expected {expected_lines} alias records, got {len(lines)}")
        for line in lines:
            if len(line) != RECORD:
                raise AssertionError(f"unexpected alias record length: {len(line)}")
    else:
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
    for symbol in SYMBOLS:
        if symbol not in reference_libraries:
            raise AssertionError(f"reference map does not load IAR module {symbol}")
    if "long_logic" in map_modules(reference_map, "PROGRAM"):
        raise AssertionError("reference map contains the candidate module")
    candidate_map = (candidate / "test.map").read_text(errors="replace")
    if "cl-pli-blxd" in candidate_map or map_modules(candidate_map, "LIBRARY"):
        raise AssertionError("candidate map loads an IAR CLib module")
    if "long_logic" not in map_modules(candidate_map, "PROGRAM"):
        raise AssertionError("candidate map does not load the new module")
    return outputs[0]


def control_mutation(executable):
    source = MODULE.read_text()
    marker = "        MOV @R0,A\n"
    if source.count(marker) < 1:
        raise AssertionError("mutation marker not found in module")
    mutated = source.replace(marker, "        NOP\n", 1)
    mutated_path = WORK / "long_logic_mutated.s51"
    mutated_path.write_text(mutated)
    assemble(mutated_path, WORK / "long_logic_mutated.r51", ROOT / "runtime" / "inc")

    vectors = [(0xF0F0F0F0, 0x0F0F0F0F, 0), (0xFFFFFFFF, 0x00000000, 5)]
    make_test_source(vectors)
    reference = link("mutation_reference", WORK / "long_logic_test.r51")
    candidate = link("mutation_candidate", WORK / "long_logic_test.r51", WORK / "long_logic_mutated.r51")
    reference_output = run_image(reference, executable)
    candidate_output = run_image(candidate, executable)
    if candidate_output == reference_output:
        raise AssertionError("control mutation was not detected: the test is too weak")
    candidate_map = (candidate / "test.map").read_text(errors="replace")
    if "long_logic" not in map_modules(candidate_map, "PROGRAM"):
        raise AssertionError("mutated candidate map does not load the mutated module")
    return True


WORK = None


def main():
    global WORK
    if not CLIB.is_file():
        raise RuntimeError(f"reference CLib not found: {CLIB}")
    custom = os.environ.get("LONG_LOGIC_WORK")
    if custom:
        WORK = Path(custom)
        WORK.mkdir(parents=True, exist_ok=True)
    else:
        WORK = Path(tempfile.mkdtemp(prefix="cc8051-long-logic-"))
    try:
        assemble(MODULE, WORK / "long_logic.r51", ROOT / "runtime" / "inc")
        run(["rustc", "--edition", "2021", "-O", TESTS / "long_logic_sim.rs",
             "-o", WORK / "long_logic_sim"])
        executable = WORK / "long_logic_sim"

        directed = [(left, right, 0) for left in DIRECTED_VALUES for right in DIRECTED_VALUES]
        directed += [(value, 0, shift) for value in DIRECTED_VALUES for shift in SHIFT_COUNTS]
        random = random_vectors(10000)
        vectors = directed + random
        chunks = [(vectors[index:index + CHUNK], False) for index in range(0, len(vectors), CHUNK)]
        chunks.append(([], True))

        digest = hashlib.sha256()
        for chunk_index, (chunk, alias) in enumerate(chunks):
            label = "alias" if alias else f"{len(chunk)} vectors"
            print(f"chunk {chunk_index + 1}/{len(chunks)}: {label}", flush=True)
            output = run_chunk(chunk, executable, alias)
            digest.update(output.encode())

        dump = subprocess.check_output([A8051, "--dump-ubrof", WORK / "long_logic.r51"], text=True)
        for symbol in SYMBOLS:
            encoded = f"{len(symbol):02X} " + " ".join(f"{ord(char):02X}" for char in symbol)
            if encoded not in dump:
                raise AssertionError(f"public symbol missing from new object: {symbol}")

        control_mutation(executable)

        calls = len(vectors) * len(SYMBOLS)
        alias_calls = 8 * 7
        print(
            f"PASS: {len(directed)} directed + {len(random)} pseudo-random vectors; "
            f"{calls} symbol calls; {alias_calls} overlapping-operand alias calls; "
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
