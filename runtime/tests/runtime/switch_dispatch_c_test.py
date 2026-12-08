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
ICC = Path(os.environ.get("ICC8051", "/tmp/cc8051-baseline-tools/icc8051/release/icc8051"))
A8051 = Path(os.environ.get("ICC8051_A8051", "/tmp/cc8051-baseline-tools/a8051/release/a8051"))
XLINK = Path(os.environ.get("EXEC_XLINK", ROOT / "xlink" / "app" / "target" / "release" / "xlink"))
CLIB = Path(os.environ.get("EXEC_CLIB") or Path(__file__).resolve().parents[3] / "8051/lib/clib/cl-pli-blxd-1e16x01.r51")
XCL = Path(os.environ.get("EXEC_XCL") or Path.home() / "Z-Stack 3.0.2/Projects/zstack/Tools/CC2530DB/f8w2530.xcl")
MODULE = ROOT / "runtime" / "src" / "switch_dispatch.s51"
CASES = TESTS / "switch_dispatch_cases.c"
TEMPLATE = TESTS / "switch_dispatch_c_test.s51"
STUBS = TESTS / "switch_dispatch_c_stubs.s51"

SYMBOLS = ["?US_SWITCH_DENSE", "?UC_SWITCH_SPARSE",
           "?UC_JMP_IF_IN_RANGE", "?UC_JMP_IF_VALUE"]

CHUNK = 800
RECORD = 48
MASK = (1 << 64) - 1

SINGLES = [1, 5, 9, 17, 33, 44, 60, 77, 90, 111, 130, 145, 166, 180,
           199, 210, 222, 234, 245, 255]

RANGES = []
for first, last, case_id in [(1, 4, 1), (10, 13, 2), (20, 25, 3), (40, 42, 4),
                             (60, 64, 5), (80, 87, 6), (120, 124, 7),
                             (200, 205, 8), (240, 246, 9)]:
    for value in range(first, last + 1):
        RANGES.append((value, case_id, 0x30 + case_id))

MIXED = {
    0: 1, 2: 2, 3: 3, 8: 4, 9: 5, 10: 6, 30: 7, 31: 8, 32: 9, 50: 10,
    70: 11, 71: 12, 72: 13, 100: 14, 120: 15, 121: 16, 122: 17, 150: 18,
    180: 19, 181: 20, 240: 21, 254: 22, 255: 23,
}
UINT = {0x0010: (1, 0x1001), 0x1000: (2, 0x1002), 0x2345: (3, 0x1003),
        0x8000: (4, 0x1004), 0xFFFF: (5, 0x1005)}

LINK_DEFS = [
    "-Z(CODE)RCODE=0",
    "-Z(CODE)NEAR_CODE=0x2000",
    "-Z(IDATA)TEST_I=0x40-0x7F",
    "-Z(DATA)VREG=0x08-0x17",
    "-Z(XDATA)XDATA_Z=0x1000-0x1FFF",
]


def splitmix(state):
    state = (state + 0x9E3779B97F4A7C15) & MASK
    z = state
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK
    return state, (z ^ (z >> 31)) & MASK


def random_vectors(count, seed=0xC0DE5A17C0FFEE42):
    state = seed
    out = []
    for _ in range(count):
        state, value = splitmix(state)
        out.append(value & 0xFFFF)
    return out


def directed_vectors():
    values = set(range(256))
    values.update([0x00FE, 0x00FF, 0x0100, 0x0101, 0x0FFF, 0x1000, 0x1001,
                   0x2344, 0x2345, 0x2346, 0x7FFF, 0x8000, 0x8001, 0xFFFE,
                   0xFFFF])
    values.update(SINGLES)
    values.update(value for value, _, _ in RANGES)
    values.update(MIXED)
    values.update(UINT)
    return sorted(values)


def expected(selector):
    low = selector & 0xFF
    singles = [0] * 4
    if low in SINGLES:
        singles[0] = SINGLES.index(low) + 1
        singles[1] = 0x10 + singles[0]
    else:
        singles[0] = 0xEE
    ranges = [0] * 4
    for value, case_id, ret in RANGES:
        if value == low:
            ranges[0] = case_id
            ranges[1] = ret
            break
    else:
        ranges[0] = 0xEE
    mixed = [0] * 4
    if low in MIXED:
        mixed[0] = MIXED[low]
        mixed[1] = MIXED[low]
    else:
        mixed[0] = 0xEE
        mixed[1] = 0xEE
    if low == 1:
        fall = 7
    elif low == 2:
        fall = 6
    elif low == 3:
        fall = 4
    elif low == 4:
        fall = 24
    else:
        fall = 16
    fallthrough = [0, fall, 0, 0]
    if selector in UINT:
        word_id, word_ret = UINT[selector]
    else:
        word_id, word_ret = 0xEE, 0
    return [
        (0, singles[1], singles[0], 0, 0),
        (1, ranges[1], ranges[0], 0, 0),
        (2, mixed[1], mixed[0], 0, 0),
        (3, fall, fallthrough[0], fallthrough[1], fallthrough[2]),
        (4, word_ret, 0, 0, word_id, 0),
    ]


def run(command, env=None):
    print("+", " ".join(str(part) for part in command), flush=True)
    subprocess.run([str(part) for part in command], check=True, env=env)


def assemble(source, output, include=None):
    command = [A8051, source, "-S", "-D__CORE__=1", "-D__CODE_MODEL__=2",
               "-D__DATA_MODEL__=2", "-D__CALLING_CONVENTION__=4",
               "-D__NUMBER_OF_DPTRS__=1", f"-I{ROOT / 'runtime' / 'inc'}"]
    if include is not None:
        command.append(f"-I{include}")
    command += ["-o", output]
    run(command)


def compile_cases(output, listing):
    run([
        ICC, CASES, "--silent", "-I", ROOT / "runtime" / "inc", "-I", ROOT / "runtime" / "inc" / "clib",
        "--code_model", "banked", "--data_model", "large",
        "--calling_convention", "xdata_reentrant", "--core=plain", "--dptr=16,1",
        "--place_constants=data_rom", "--nr_virtual_regs", "16", "-Ohz", "-e",
        "-lA", listing, "-o", output,
    ], env=dict(os.environ, ICC8051_A8051=str(A8051)))


def link(name, objects, clib):
    directory = WORK / name
    directory.mkdir(exist_ok=True)
    command = [XLINK] + LINK_DEFS + objects
    if clib:
        command += ["-C", CLIB]
    command += ["-s", "test_entry", "-o", directory / "test.d51",
                "-Ointel-extended,(CODE)=" + str(directory / "code.hex"),
                "-Ointel-extended,(XDATA)=" + str(directory / "xdata.hex"),
                "-l", directory / "test.map"]
    run(command)
    return directory


def make_source(vectors):
    lines = [f"        DB 0x{value & 0xFF:02X},0x{(value >> 8) & 0xFF:02X}"
             for value in vectors]
    (WORK / "switch_dispatch_c_vectors.inc").write_text("\n".join(lines) + "\n")
    source = TEMPLATE.read_text()
    source = source.replace("@@COUNT_LO@@", str(len(vectors) & 0xFF))
    source = source.replace("@@COUNT_HI@@", str((len(vectors) >> 8) & 0xFF))
    generated = WORK / "switch_dispatch_c_test_gen.s51"
    generated.write_text(source)
    assemble(generated, WORK / "switch_dispatch_c_test.r51", WORK)


def map_modules(text, kind):
    return {line.split(":", 1)[1].strip() for line in text.splitlines()
            if f"{kind} MODULE, NAME :" in line}


def check(data, vectors):
    if len(data) != len(vectors) * 5 * RECORD:
        raise AssertionError(f"expected {len(vectors) * 5 * RECORD} output bytes, got {len(data)}")
    for vector_index, selector in enumerate(vectors):
        base = vector_index * 5 * RECORD
        for func in range(5):
            record = bytes.fromhex(
                data[base + func * RECORD:base + (func + 1) * RECORD].decode("ascii"))
            func_id, lo, hi, ret_lo, ret_hi, out0, out1, out2, out3 = record[:9]
            state = record[9:]
            if state[13] != 0x2F:
                raise AssertionError(f"selector {selector:04X} function {func}: SP {state[13]:02X}")
            if state[1] & 0x18:
                raise AssertionError(
                    f"selector {selector:04X} function {func}: register bank changed")
            if func_id != func or lo != (selector & 0xFF) or hi != (selector >> 8):
                raise AssertionError(f"selector {selector:04X}: bad record header {record.hex()}")
            expected_ret, expected_out0, expected_out1, expected_out2, expected_out3 = expected(selector)[func]
            actual_ret = ret_lo | (ret_hi << 8)
            if actual_ret != expected_ret:
                raise AssertionError(
                    f"selector {selector:04X} function {func}: expected return "
                    f"{expected_ret:04X}, got {actual_ret:04X}")
            if (out0, out1, out2, out3) != (expected_out0, expected_out1,
                                            expected_out2, expected_out3):
                raise AssertionError(
                    f"selector {selector:04X} function {func}: expected out "
                    f"{expected_out0:02X} {expected_out1:02X} {expected_out2:02X} "
                    f"{expected_out3:02X}, got {out0:02X} {out1:02X} {out2:02X} {out3:02X}")


def run_chunk(vectors, executable, cases_object, stubs_object):
    make_source(vectors)
    reference = link("reference", [WORK / "switch_dispatch_c_test.r51", cases_object,
                                   stubs_object], True)
    candidate = link("candidate", [WORK / "switch_dispatch_c_test.r51", cases_object,
                                   WORK / "switch_dispatch.r51", stubs_object], False)
    outputs = []
    for directory in (reference, candidate):
        output = subprocess.check_output(
            [str(executable), str(directory / "code.hex"), str(directory / "xdata.hex")],
            env=dict(os.environ, SIM_STEPS="300000000"))
        if len(output) >= 200000:
            raise AssertionError(f"simulator output truncated at {len(output)} bytes")
        outputs.append(output)
    if outputs[0] != outputs[1]:
        for index in range(0, min(len(outputs[0]), len(outputs[1])), RECORD):
            if outputs[0][index:index + RECORD] != outputs[1][index:index + RECORD]:
                record = index // RECORD
                raise AssertionError(
                    f"candidate differs at record {record} (selector "
                    f"{vectors[record // 5]:04X}, function {record % 5}): "
                    f"{outputs[0][index:index + RECORD]!r} vs "
                    f"{outputs[1][index:index + RECORD]!r}")
        raise AssertionError("candidate differs from IAR reference")

    reference_map = (reference / "test.map").read_text(errors="replace")
    if "?UC_SWITCH_SPARSE" not in map_modules(reference_map, "LIBRARY"):
        raise AssertionError("reference map does not load the IAR sparse switch module")
    if "switch_dispatch" in map_modules(reference_map, "PROGRAM"):
        raise AssertionError("reference map contains the candidate module")
    candidate_map = (candidate / "test.map").read_text(errors="replace")
    if "cl-pli-blxd" in candidate_map or map_modules(candidate_map, "LIBRARY"):
        raise AssertionError("candidate map loads an IAR CLib module")
    if "switch_dispatch" not in map_modules(candidate_map, "PROGRAM"):
        raise AssertionError("candidate map does not load the new module")
    return outputs[0]


def control_mutation(executable, cases_object, stubs_object):
    source = MODULE.read_text()
    marker = "        XRL A,R4\n"
    if source.count(marker) != 1:
        raise AssertionError("mutation marker not found exactly once in module")
    mutated = WORK / "switch_dispatch_mutated.s51"
    mutated.write_text(source.replace(marker, "        ORL A,R4\n", 1))
    assemble(mutated, WORK / "switch_dispatch_mutated.r51")

    vectors = [0, 1, 5, 9, 17, 255]
    make_source(vectors)
    reference = link("mutation_reference",
                     [WORK / "switch_dispatch_c_test.r51", cases_object, stubs_object], True)
    candidate = link("mutation_candidate",
                     [WORK / "switch_dispatch_c_test.r51", cases_object,
                      WORK / "switch_dispatch_mutated.r51", stubs_object], False)
    reference_output = subprocess.check_output(
        [str(executable), str(reference / "code.hex"), str(reference / "xdata.hex")],
        env=dict(os.environ, SIM_STEPS="300000000"))
    candidate_output = subprocess.check_output(
        [str(executable), str(candidate / "code.hex"), str(candidate / "xdata.hex")],
        env=dict(os.environ, SIM_STEPS="300000000"))
    if candidate_output == reference_output:
        raise AssertionError("control mutation was not detected: the test is too weak")


WORK = None


def main():
    global WORK
    if not CLIB.is_file():
        raise RuntimeError(f"reference CLib not found: {CLIB}")
    custom = os.environ.get("SWITCH_DISPATCH_C_WORK")
    if custom:
        WORK = Path(custom)
        WORK.mkdir(parents=True, exist_ok=True)
    else:
        WORK = Path(tempfile.mkdtemp(prefix="cc8051-switch-dispatch-c-"))
    try:
        assemble(MODULE, WORK / "switch_dispatch.r51")
        dump = subprocess.check_output(
            [A8051, "--dump-ubrof", WORK / "switch_dispatch.r51"], text=True)
        for symbol in SYMBOLS:
            encoded = f"{len(symbol):02X} " + " ".join(f"{ord(char):02X}" for char in symbol)
            if encoded not in dump:
                raise AssertionError(f"public symbol missing from new object: {symbol}")
        assemble(STUBS, WORK / "switch_dispatch_c_stubs.r51")
        compile_cases(WORK / "switch_dispatch_cases.r51", WORK / "switch_dispatch_cases.lst")
        listing = (WORK / "switch_dispatch_cases.lst").read_text(errors="replace")
        if "?UC_SWITCH_SPARSE" not in listing:
            raise AssertionError("the switch-heavy C probe did not emit a sparse table")
        run(["rustc", "--edition", "2021", "-O", TESTS / "switch_dispatch_sim.rs",
             "-o", WORK / "switch_dispatch_sim"])
        executable = WORK / "switch_dispatch_sim"

        directed = directed_vectors()
        random = random_vectors(10000)
        vectors = directed + random
        chunks = [vectors[index:index + CHUNK] for index in range(0, len(vectors), CHUNK)]

        digest = hashlib.sha256()
        for chunk_index, chunk in enumerate(chunks):
            print(f"chunk {chunk_index + 1}/{len(chunks)}: {len(chunk)} selectors", flush=True)
            digest.update(run_chunk(chunk, executable, WORK / "switch_dispatch_cases.r51",
                                    WORK / "switch_dispatch_c_stubs.r51"))

        control_mutation(executable, WORK / "switch_dispatch_cases.r51",
                         WORK / "switch_dispatch_c_stubs.r51")

        print(
            f"PASS: {len(directed)} directed + {len(random)} pseudo-random selectors; "
            f"5 compiled C switch functions per selector; {len(vectors) * 5} calls; "
            f"case body, returned value and written memory checked independently for every call; "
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
