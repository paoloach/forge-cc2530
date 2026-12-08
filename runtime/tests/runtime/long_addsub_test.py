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
MODULE = ROOT / "runtime" / "src" / "long_addsub.s51"
TEMPLATE = TESTS / "long_addsub_test.s51"

SYMBOLS = ["?L_ADD", "?L_ADD_X", "?L_ADD_TO_X", "?L_SUB", "?L_SUB_X", "?L_SUB_FROM_X"]
CHUNK = 800
MASK = (1 << 64) - 1

POWERS = [1 << bit for bit in range(32)]
DIRECTED_VALUES = []
for value in [0, 1, 0xFFFFFFFF, 0x7FFFFFFF, 0x80000000] + POWERS + [
    0xFF000000, 0x00FF0000, 0x0000FF00, 0x000000FF, 0x01010101, 0x80808080,
]:
    if value not in DIRECTED_VALUES:
        DIRECTED_VALUES.append(value)

PRESERVED = {
    "R2": 0x12, "R3": 0x34, "R4": 0x56, "R5": 0x78,
    "R6": 0x9A, "R7": 0xBC, "B": 0xDE, "?V0": 0xA5,
}


def splitmix(state):
    state = (state + 0x9E3779B97F4A7C15) & MASK
    z = state
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK
    return state, (z ^ (z >> 31)) & MASK


def random_pairs(count, seed=0x5EEDADD5C0DE1234):
    state = seed
    pairs = []
    for _ in range(count):
        state, left = splitmix(state)
        state, right = splitmix(state)
        pairs.append((left & 0xFFFFFFFF, right & 0xFFFFFFFF))
    return pairs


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
        "-Z(CODE)RCODE=0", "-Z(IDATA)TEST_I=0x30", "-Z(XDATA)TEST_X=0x2000",
        "-o", directory / "test.d51",
        "-Ointel-extended,(CODE)=" + str(directory / "code.hex"),
        "-Ointel-extended,(XDATA)=" + str(directory / "xdata.hex"),
        "-l", directory / "test.map",
    ]
    run(command)
    return directory


def vector_bytes(pairs):
    lines = []
    for left, right in pairs:
        data = [left & 0xFF, (left >> 8) & 0xFF, (left >> 16) & 0xFF, (left >> 24) & 0xFF,
                right & 0xFF, (right >> 8) & 0xFF, (right >> 16) & 0xFF, (right >> 24) & 0xFF]
        lines.append("        DB " + ", ".join(f"0x{byte:02X}" for byte in data))
    return "\n".join(lines) + "\n"


def expected_results(left, right):
    add = (left + right) & 0xFFFFFFFF
    sub = (left - right) & 0xFFFFFFFF
    return [add, add, add, sub, sub, sub]


def parse_records(output):
    lines = output.splitlines()
    pairs = [line for line in lines if line]
    records = []
    for line in pairs:
        if len(line) != 228:
            raise AssertionError(f"unexpected record line length: {len(line)}")
        pair = []
        for index in range(6):
            fields = line[index * 38:(index + 1) * 38]
            result = bytes.fromhex(fields[:8])
            state = bytes.fromhex(fields[8:])
            pair.append((result, state))
        records.append(pair)
    return records


def check_record(symbol, index, result, state, left, right):
    expected = expected_results(left, right)[index]
    actual = int.from_bytes(result, "little")
    if actual != expected:
        raise AssertionError(
            f"{symbol} result mismatch in pair {left:08X},{right:08X}: expected {expected:08X}, got {actual:08X}")
    a, psw, r0, r1, r2, r3, r4, r5, r6, r7, b, dpl, dph, sp, v0 = state
    if (r2, r3, r4, r5, r6, r7, b, v0) != tuple(PRESERVED.values()):
        raise AssertionError(f"{symbol}: preserved registers changed: {state.hex()}")
    if a != result[3]:
        raise AssertionError(f"{symbol}: A {a:02X} is not the high result byte {result[3]:02X}")
    if sp != 0x09:
        raise AssertionError(f"{symbol}: SP {sp:02X} changed")
    if symbol in ("?L_ADD_X", "?L_ADD_TO_X", "?L_SUB_X", "?L_SUB_FROM_X") and r1 != 0x5A:
        raise AssertionError(f"{symbol}: R1 {r1:02X} is not preserved")


def run_chunk(pairs, alias=False):
    (WORK / "long_addsub_vectors.inc").write_text(vector_bytes(pairs))
    source = TEMPLATE.read_text()
    source = source.replace("@@COUNT_LO@@", str(len(pairs) & 0xFF))
    source = source.replace("@@COUNT_HI@@", str((len(pairs) >> 8) & 0xFF))
    source = source.replace("@@ALIAS_PHASE@@", "        LCALL alias_phase" if alias else "")
    source = source.replace("@@ALIAS_ROUTINES@@", "")
    generated = WORK / "long_addsub_test_gen.s51"
    generated.write_text(source)
    assemble(generated, WORK / "long_addsub_test.r51", WORK)
    reference = link(WORK / "reference", WORK / "long_addsub_test.r51")
    candidate = link(WORK / "candidate", WORK / "long_addsub_test.r51", WORK / "long_addsub.r51")
    outputs = []
    for directory in (reference, candidate):
        env = dict(os.environ, SIM_STEPS="300000000")
        output = subprocess.check_output(
            [str(WORK / "long_addsub_sim"), str(directory / "code.hex"), str(directory / "xdata.hex")],
            env=env, text=True)
        outputs.append(output)
    if outputs[0] != outputs[1]:
        raise AssertionError("candidate differs from IAR reference in results or post-call state")
    if alias:
        lines = [line for line in outputs[0].splitlines() if line]
        expected_alias = 8 * 7 * 2
        if len(lines) != expected_alias:
            raise AssertionError(f"expected {expected_alias} alias records, got {len(lines)}")
        for line in lines:
            if len(line) != 38:
                raise AssertionError(f"unexpected alias record length: {len(line)}")
    else:
        records = parse_records(outputs[0])
        if len(records) != len(pairs):
            raise AssertionError(f"expected {len(pairs)} records, got {len(records)}")
        for pair_index, (left, right) in enumerate(pairs):
            for symbol_index, symbol in enumerate(SYMBOLS):
                result, state = records[pair_index][symbol_index]
                check_record(symbol, symbol_index, result, state, left, right)
    def map_modules(text, kind):
        return {line.split(":", 1)[1].strip() for line in text.splitlines() if f"{kind} MODULE, NAME :" in line}

    reference_map = (reference / "test.map").read_text(errors="replace")
    reference_libraries = map_modules(reference_map, "LIBRARY")
    expected_modules = ["?L_ADD", "?L_SUB"] if alias else SYMBOLS
    for symbol in expected_modules:
        if symbol not in reference_libraries:
            raise AssertionError(f"reference map does not load IAR module {symbol}")
    if "long_addsub" in map_modules(reference_map, "PROGRAM"):
        raise AssertionError("reference map contains the candidate module")
    candidate_map = (candidate / "test.map").read_text(errors="replace")
    if "cl-pli-blxd" in candidate_map or map_modules(candidate_map, "LIBRARY"):
        raise AssertionError("candidate map loads an IAR CLib module")
    if "long_addsub" not in map_modules(candidate_map, "PROGRAM"):
        raise AssertionError("candidate map does not load the new module")
    return outputs[0]


WORK = None


def main():
    global WORK
    if not CLIB.is_file():
        raise RuntimeError(f"reference CLib not found: {CLIB}")
    custom = os.environ.get("LONG_ADDSUB_WORK")
    if custom:
        WORK = Path(custom)
        WORK.mkdir(parents=True, exist_ok=True)
    else:
        WORK = Path(tempfile.mkdtemp(prefix="cc8051-long-addsub-"))
    try:
        assemble(MODULE, WORK / "long_addsub.r51", ROOT / "runtime" / "inc")
        run(["rustc", "--edition", "2021", "-O", TESTS / "long_addsub_sim.rs", "-o", WORK / "long_addsub_sim"])
        directed = [(left, right) for left in DIRECTED_VALUES for right in DIRECTED_VALUES]
        random = random_pairs(10000)
        chunks = [(directed[index:index + CHUNK], False) for index in range(0, len(directed), CHUNK)]
        chunks += [(random[index:index + CHUNK], False) for index in range(0, len(random), CHUNK)]
        chunks.append(([], True))
        digest = hashlib.sha256()
        for chunk_index, (chunk, alias) in enumerate(chunks):
            label = "alias" if alias else f"{len(chunk)} pairs"
            print(f"chunk {chunk_index + 1}/{len(chunks)}: {label}", flush=True)
            digest.update(run_chunk(chunk, alias).encode())
        dump = subprocess.check_output([A8051, "--dump-ubrof", WORK / "long_addsub.r51"], text=True)
        for symbol in SYMBOLS:
            encoded = f"{len(symbol):02X} " + " ".join(f"{ord(char):02X}" for char in symbol)
            if encoded not in dump:
                raise AssertionError(f"public symbol missing from new object: {symbol}")
        total = (len(directed) + len(random)) * len(SYMBOLS)
        print(f"PASS: {len(directed)} directed + {len(random)} pseudo-random pairs; "
              f"{total} calls; 112 overlapping-operand alias calls; "
              f"full 15-byte post-call state compared for every call; "
              f"candidate map has no IAR module; shared output sha256 {digest.hexdigest()}")
    finally:
        if not custom:
            shutil.rmtree(WORK, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
    except (subprocess.CalledProcessError, AssertionError, RuntimeError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        sys.exit(1)
