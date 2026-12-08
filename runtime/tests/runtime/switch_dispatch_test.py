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
MODULE = ROOT / "runtime" / "src" / "switch_dispatch.s51"
TEMPLATE = TESTS / "switch_dispatch_test.s51"

SYMBOLS = ["?US_SWITCH_DENSE", "?UC_SWITCH_SPARSE",
           "?UC_JMP_IF_IN_RANGE", "?UC_JMP_IF_VALUE"]
CHUNK = 420
RECORD = 34
MASK = (1 << 64) - 1

DENSE = [
    ("dv0", 0x0000, list(range(0, 8))),
    ("dv1", 0x00FE, list(range(0x00FE, 0x0103))),
    ("dv2", 0xFF00, list(range(0xFF00, 0xFF20))),
    ("dv3", 0x8000, [0x8000]),
    ("dv4", 0x1234, list(range(0x1234, 0x1237))),
    ("dv5", 0x0100, list(range(0x0100, 0x0110))),
    ("dv6", 0xFF00, list(range(0xFF00, 0xFFFF))),
]
SPARSE = [
    ("sv0", [(1, 3), (10, 12)], [20, 40, 0xFF]),
    ("sv1", [], [0, 1, 2, 128, 255]),
    ("sv2", [(0, 9), (250, 255)], []),
    ("sv3", [], []),
    ("sv4", [(7, 7), (20, 24)], [3, 30, 200]),
    ("sv5", [(0, 255)], []),
    ("sv6", [], [255]),
]
PHASES = [("dense", base, cases) for _, base, cases in DENSE]
PHASES += [("sparse", ranges, singles) for _, ranges, singles in SPARSE]

PRESERVED_SPARSE = (0x5A, 0x12, 0x34, 0x56, 0x78, 0x9A, 0xBC)


def splitmix(state):
    state = (state + 0x9E3779B97F4A7C15) & MASK
    z = state
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK
    return state, (z ^ (z >> 31)) & MASK


def random_vectors(count, seed=0x5EED5A17C0DE1234):
    state = seed
    vectors = []
    for _ in range(count):
        state, value = splitmix(state)
        vectors.append(value & 0xFFFF)
    return vectors


def directed_vectors():
    values = set()
    for value in [0, 1, 2, 3, 4, 7, 8, 0x00FE, 0x00FF, 0x0100, 0x0101,
                  0x1233, 0x1234, 0x1236, 0x1237, 0x7FFE, 0x7FFF, 0x8000,
                  0x8001, 0xFEFE, 0xFEFF, 0xFF00, 0xFF01, 0xFF1F, 0xFF20,
                  0xFF7F, 0xFF80, 0xFFFE, 0xFFFF]:
        values.add(value)
    for value in range(256):
        values.add(value)
    for _, base, cases in DENSE:
        span = cases[-1] - cases[0]
        for delta in (-2, -1, 0, 1, span - 1, span, span + 1, span + 2):
            values.add((base + delta) & 0xFFFF)
        for case in cases:
            values.add(case)
    for _, ranges, singles in SPARSE:
        for first, last in ranges:
            for delta in (-1, 0, 1):
                values.add((first + delta) & 0xFF)
            for delta in (-1, 0, 1):
                values.add((last + delta) & 0xFF)
        for value in singles:
            for delta in (-1, 0, 1):
                values.add((value + delta) & 0xFF)
    values.update([0xEEEE, 0xABCD, 0x5555, 0xAAAA])
    return sorted(values)


def expected_case(phase_index, selector):
    kind, first, second = PHASES[phase_index]
    if kind == "dense":
        base, cases = first, second
        span = cases[-1] - cases[0]
        if base <= selector <= base + span:
            return (selector - base + 1) & 0xFF
        return 0xEE
    ranges, singles = first, second
    low = selector & 0xFF
    for index, (start, end) in enumerate(ranges):
        if start <= low <= end:
            return index + 1
    for index, value in enumerate(singles):
        if value == low:
            return len(ranges) + index + 1
    return 0xEE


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
        "-Z(CODE)RCODE=0", "-Z(IDATA)TEST_I=0x30",
        "-o", directory / "test.d51",
        "-Ointel-extended,(CODE)=" + str(directory / "code.hex"),
        "-Ointel-extended,(XDATA)=" + str(directory / "xdata.hex"),
        "-l", directory / "test.map",
    ]
    run(command)
    return directory


def vector_bytes(vectors):
    lines = []
    for value in vectors:
        lines.append(f"        DB 0x{value & 0xFF:02X},0x{(value >> 8) & 0xFF:02X}")
    return "\n".join(lines) + "\n"


def make_test_source(vectors):
    (WORK / "switch_dispatch_vectors.inc").write_text(vector_bytes(vectors))
    source = TEMPLATE.read_text()
    source = source.replace("@@COUNT_LO@@", str(len(vectors) & 0xFF))
    source = source.replace("@@COUNT_HI@@", str((len(vectors) >> 8) & 0xFF))
    generated = WORK / "switch_dispatch_test_gen.s51"
    generated.write_text(source)
    assemble(generated, WORK / "switch_dispatch_test.r51", WORK)


def run_image(directory, executable):
    env = dict(os.environ, SIM_STEPS="300000000")
    return subprocess.check_output(
        [str(executable), str(directory / "code.hex"), str(directory / "xdata.hex")],
        env=env)


def map_modules(text, kind):
    return {line.split(":", 1)[1].strip() for line in text.splitlines()
            if f"{kind} MODULE, NAME :" in line}


def check_records(data, vectors):
    if len(data) != len(vectors) * len(PHASES) * RECORD:
        raise AssertionError(
            f"expected {len(vectors) * len(PHASES) * RECORD} output bytes, got {len(data)}")
    for vector_index, selector in enumerate(vectors):
        base = vector_index * len(PHASES) * RECORD
        for phase_index in range(len(PHASES)):
            text = data[base + phase_index * RECORD:base + (phase_index + 1) * RECORD]
            record = bytes.fromhex(text.decode("ascii"))
            variant, case_id = record[0], record[1]
            state = record[2:]
            if variant != phase_index:
                raise AssertionError(
                    f"selector {selector:04X} phase {phase_index}: record tag {variant}")
            expected = expected_case(phase_index, selector)
            if case_id != expected:
                raise AssertionError(
                    f"selector {selector:04X} phase {phase_index}: expected case "
                    f"{expected:02X}, got {case_id:02X}")
            a, psw, r0, r1, r2, r3, r4, r5, r6, r7, b, dpl, dph, sp, v0 = state
            if sp != 0x07:
                raise AssertionError(
                    f"selector {selector:04X} phase {phase_index}: SP {sp:02X}")
            if v0 != 0xA5:
                raise AssertionError(
                    f"selector {selector:04X} phase {phase_index}: ?V0 {v0:02X}")
            if psw & 0x18:
                raise AssertionError(
                    f"selector {selector:04X} phase {phase_index}: register bank changed")
            if PHASES[phase_index][0] == "dense":
                if (r1, r2, r3, r4, r5, r6, r7) != PRESERVED_SPARSE:
                    raise AssertionError(
                        f"selector {selector:04X} phase {phase_index}: dense preserved "
                        f"registers changed: {state.hex()}")
                if r0 != 0x32:
                    raise AssertionError(
                        f"selector {selector:04X} phase {phase_index}: dense R0 {r0:02X}")
                if b == 0xDE:
                    raise AssertionError(
                        f"selector {selector:04X} phase {phase_index}: dense did not use B")
            else:
                if (r0, r1, r2, r3, r4, r5, r6, r7) != (0x31,) + PRESERVED_SPARSE:
                    raise AssertionError(
                        f"selector {selector:04X} phase {phase_index}: sparse preserved "
                        f"registers changed: {state.hex()}")
                if b != 0xDE:
                    raise AssertionError(
                        f"selector {selector:04X} phase {phase_index}: sparse B {b:02X}")


def run_chunk(vectors, executable):
    make_test_source(vectors)
    reference = link("reference", WORK / "switch_dispatch_test.r51")
    candidate = link("candidate", WORK / "switch_dispatch_test.r51",
                     WORK / "switch_dispatch.r51")
    outputs = []
    for directory in (reference, candidate):
        output = run_image(directory, executable)
        if len(output) >= 200000:
            raise AssertionError(f"simulator output truncated at {len(output)} bytes")
        outputs.append(output)
    if outputs[0] != outputs[1]:
        for index in range(0, min(len(outputs[0]), len(outputs[1])), RECORD):
            if outputs[0][index:index + RECORD] != outputs[1][index:index + RECORD]:
                record = index // RECORD
                raise AssertionError(
                    f"candidate differs at record {record} (selector "
                    f"{vectors[record // len(PHASES)]:04X}, phase "
                    f"{record % len(PHASES)}): "
                    f"{outputs[0][index:index + RECORD]!r} vs "
                    f"{outputs[1][index:index + RECORD]!r}")
        raise AssertionError("candidate differs from IAR reference in results or post-call state")
    check_records(outputs[0], vectors)

    reference_map = (reference / "test.map").read_text(errors="replace")
    reference_libraries = map_modules(reference_map, "LIBRARY")
    for symbol in ("?US_SWITCH_DENSE", "?UC_SWITCH_SPARSE"):
        if symbol not in reference_libraries:
            raise AssertionError(f"reference map does not load IAR module {symbol}")
    if "switch_dispatch" in map_modules(reference_map, "PROGRAM"):
        raise AssertionError("reference map contains the candidate module")
    candidate_map = (candidate / "test.map").read_text(errors="replace")
    if "cl-pli-blxd" in candidate_map or map_modules(candidate_map, "LIBRARY"):
        raise AssertionError("candidate map loads an IAR CLib module")
    if "switch_dispatch" not in map_modules(candidate_map, "PROGRAM"):
        raise AssertionError("candidate map does not load the new module")
    return outputs[0]


def control_mutation(executable):
    source = MODULE.read_text()
    marker = "        JC sd_outside\n"
    if source.count(marker) != 1:
        raise AssertionError("mutation marker not found exactly once in module")
    mutated = source.replace(marker, "        JNC sd_outside\n", 1)
    mutated_path = WORK / "switch_dispatch_mutated.s51"
    mutated_path.write_text(mutated)
    assemble(mutated_path, WORK / "switch_dispatch_mutated.r51", ROOT / "runtime" / "inc")

    vectors = [0, 1, 0xFFFE, 0xFFFF, 0x8000, 0x1234]
    make_test_source(vectors)
    reference = link("mutation_reference", WORK / "switch_dispatch_test.r51")
    candidate = link("mutation_candidate", WORK / "switch_dispatch_test.r51",
                     WORK / "switch_dispatch_mutated.r51")
    reference_output = run_image(reference, executable)
    candidate_output = run_image(candidate, executable)
    if candidate_output == reference_output:
        raise AssertionError("control mutation was not detected: the test is too weak")
    candidate_map = (candidate / "test.map").read_text(errors="replace")
    if "switch_dispatch" not in map_modules(candidate_map, "PROGRAM"):
        raise AssertionError("mutated candidate map does not load the mutated module")


WORK = None


def main():
    global WORK
    if not CLIB.is_file():
        raise RuntimeError(f"reference CLib not found: {CLIB}")
    custom = os.environ.get("SWITCH_DISPATCH_WORK")
    if custom:
        WORK = Path(custom)
        WORK.mkdir(parents=True, exist_ok=True)
    else:
        WORK = Path(tempfile.mkdtemp(prefix="cc8051-switch-dispatch-"))
    try:
        assemble(MODULE, WORK / "switch_dispatch.r51", ROOT / "runtime" / "inc")
        run(["rustc", "--edition", "2021", "-O", TESTS / "switch_dispatch_sim.rs",
             "-o", WORK / "switch_dispatch_sim"])
        executable = WORK / "switch_dispatch_sim"

        directed = directed_vectors()
        random = random_vectors(10000)
        vectors = directed + random
        chunks = [vectors[index:index + CHUNK] for index in range(0, len(vectors), CHUNK)]

        digest = hashlib.sha256()
        for chunk_index, chunk in enumerate(chunks):
            print(f"chunk {chunk_index + 1}/{len(chunks)}: {len(chunk)} vectors", flush=True)
            digest.update(run_chunk(chunk, executable))

        dump = subprocess.check_output([A8051, "--dump-ubrof", WORK / "switch_dispatch.r51"], text=True)
        for symbol in SYMBOLS:
            encoded = f"{len(symbol):02X} " + " ".join(f"{ord(char):02X}" for char in symbol)
            if encoded not in dump:
                raise AssertionError(f"public symbol missing from new object: {symbol}")

        control_mutation(executable)

        calls = len(vectors) * len(PHASES)
        print(
            f"PASS: {len(directed)} directed + {len(random)} pseudo-random selectors; "
            f"{len(PHASES)} table shapes per selector; {calls} dispatches; "
            f"dispatched target checked independently for every call; "
            f"17-byte record (target and full post-call state) compared for every call; "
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
