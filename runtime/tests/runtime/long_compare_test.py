#!/usr/bin/env python3
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
WORK = Path(os.environ["RUNTIME_TEST_WORK"]) if os.environ.get("RUNTIME_TEST_WORK") else Path(tempfile.mkdtemp(prefix="cc8051-long-compare."))
A8051 = Path(os.environ.get("ICC8051_A8051", "/tmp/cc8051-baseline-tools/a8051/release/a8051"))
XLINK = Path(os.environ.get("EXEC_XLINK", str(ROOT / "xlink" / "app" / "target" / "release" / "xlink")))
CLIB = Path(os.environ.get("EXEC_CLIB") or Path(__file__).resolve().parents[3] / "8051/lib/clib/cl-pli-blxd-1e16x01.r51")
VALUES = [0, 1, 0xFFFFFFFF, 0x7FFFFFFF, 0x80000000] + [1 << bit for bit in range(1, 31)]
SYMBOLS = ["?L_EQ_X", "?SL_GT_X", "?SL_GE_X", "?UL_GE_X", "?UL_GT", "?UL_GT_C", "?UL_GT_X"]


def step(state):
    low = state & 1
    state >>= 1
    if low:
        state ^= 0xEDB88320
    return state, state & 0xFF


def word(state):
    value = 0
    for index in range(4):
        state, byte = step(state)
        value |= byte << (8 * index)
    return state, value


def signed(value):
    return value - (1 << 32) if value & 0x80000000 else value


def results(left, right):
    return [
        left == right,
        signed(left) > signed(right),
        signed(left) >= signed(right),
        left >= right,
        left > right,
        left > right,
        left > right,
    ]


def make_vectors():
    state = 0xC0DEC0DE
    code_values = []
    for _ in range(256):
        state, value = word(state)
        code_values.append(value)
    lines = []
    for value in code_values:
        lines.append("        DB " + ", ".join(f"0x{(value >> (8 * i)) & 0xFF:02X}" for i in range(4)))
    (WORK / "long_compare_random_vectors.inc").write_text("\n".join(lines) + "\n")

    counts = [0] * 7
    for left in VALUES:
        for right in VALUES:
            counts = [count + int(value) for count, value in zip(counts, results(left, right))]
    state = 0x12345678
    for index in range(10000):
        state, left = word(state)
        state, right = word(state)
        current = results(left, right)
        current[5] = left > code_values[index & 0xFF]
        counts = [count + int(value) for count, value in zip(counts, current)]
    return counts


def run(command, **kwargs):
    print("+", " ".join(str(part) for part in command), flush=True)
    subprocess.run([str(part) for part in command], check=True, **kwargs)


def assemble(source, output, include):
    run([
        A8051, source, "-S", "-D__CORE__=1", "-D__CODE_MODEL__=2",
        "-D__DATA_MODEL__=2", "-D__CALLING_CONVENTION__=4",
        "-D__NUMBER_OF_DPTRS__=1", f"-I{include}", "-o", output,
    ])


def link(name, runtime=None):
    directory = WORK / name
    directory.mkdir(exist_ok=True)
    command = [XLINK, WORK / "long_compare_test.r51"]
    if runtime is None:
        command += ["-C", CLIB]
    else:
        command.append(runtime)
    command += [
        "-s", "test_entry",
        "-Z(CODE)RCODE=0", "-Z(IDATA)TEST_I=0x30", "-Z(XDATA)TEST_X=0x2000",
        "-o", directory / "test.d51",
        f"-Ointel-extended,(CODE)={directory / 'code.hex'}",
        f"-Ointel-extended,(XDATA)={directory / 'xdata.hex'}",
        "-l", directory / "test.map",
    ]
    run(command)
    return directory


def hex_bytes(text):
    return " ".join(f"{byte:02X}" for byte in text.encode())


def main():
    if not CLIB.is_file():
        raise RuntimeError(f"reference CLib not found: {CLIB}")
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    print(f"work directory: {WORK}", flush=True)
    expected_counts = make_vectors()
    assemble(ROOT / "runtime" / "src" / "long_compare.s51", WORK / "long_compare.r51", ROOT / "runtime" / "inc")
    assemble(ROOT / "runtime" / "tests" / "runtime" / "long_compare_test.s51", WORK / "long_compare_test.r51", WORK)
    run(["rustc", "--edition", "2021", "-O", ROOT / "runtime" / "tests" / "runtime" / "long_compare_sim.rs", "-o", WORK / "long_compare_sim"])
    reference = link("reference")
    candidate = link("candidate", WORK / "long_compare.r51")
    outputs = []
    for directory in [reference, candidate]:
        env = dict(os.environ, SIM_STEPS="300000000")
        output = subprocess.check_output([WORK / "long_compare_sim", directory / "code.hex", directory / "xdata.hex"], env=env, text=True)
        outputs.append(output.strip())
        print(f"{directory.name}: {output.strip()}")
    if outputs[0] != outputs[1]:
        raise AssertionError("candidate differs from IAR reference in results or hashed return state")
    raw = bytes.fromhex(outputs[1])
    if len(raw) != 42:
        raise AssertionError(f"expected 42 result bytes, got {len(raw)}")
    records = [raw[index:index + 6] for index in range(0, 42, 6)]
    actual_counts = [record[4] | record[5] << 8 for record in records]
    if actual_counts != expected_counts:
        raise AssertionError(f"condition counts: expected {expected_counts}, got {actual_counts}")
    candidate_map = (candidate / "test.map").read_text(errors="replace")
    reference_map = (reference / "test.map").read_text(errors="replace")
    if "cl-pli-blxd" in candidate_map:
        raise AssertionError("candidate map loads an IAR CLib module")
    if "cl-pli-blxd" not in reference_map:
        raise AssertionError("reference map does not load the IAR CLib")
    if "MODULE, NAME : long_compare\n" not in candidate_map:
        raise AssertionError("candidate map does not identify the new long_compare module")
    for symbol in SYMBOLS:
        if symbol not in candidate_map:
            raise AssertionError(f"public symbol missing from candidate map: {symbol}")
    dump = subprocess.check_output([A8051, "--dump-ubrof", WORK / "long_compare.r51"], text=True)
    for symbol in SYMBOLS:
        if hex_bytes(symbol) not in dump:
            raise AssertionError(f"public symbol missing from new object: {symbol}")
    print(f"PASS: {len(VALUES) ** 2 + 10000} pairs x 7 symbols; counts {actual_counts}; full return-state hashes match IAR")


if __name__ == "__main__":
    try:
        main()
    except (subprocess.CalledProcessError, AssertionError, RuntimeError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        print(f"work directory kept for inspection: {WORK}", file=sys.stderr)
        sys.exit(1)
    else:
        if not os.environ.get("RUNTIME_TEST_WORK"):
            shutil.rmtree(WORK, ignore_errors=True)
