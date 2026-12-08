#!/usr/bin/env python3
"""T2 hole: struct return through the xdata_reentrant frame (OPEN).

The production compiler is asked to compile a producer and a caller that
return and receive a 4-byte struct by value.  The expected ABI would pass a
hidden result pointer and copy the fields through the xdata frame; the test
would then check the patterned fields, the surrounding XDATA guards and the
XSP/SP balance.

icc8051 rejects both sides during semantic analysis and writes no object, so
there is nothing to link or simulate.  This file preserves the concise
reproduction and asserts the exact diagnostics.  It does not implement
compiler support and does not claim that the T2 hole is closed.
"""
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
TESTS = ROOT / "runtime" / "tests" / "runtime"
ICC8051 = Path(os.environ.get("ICC8051", "/tmp/cc8051-baseline-tools/icc8051/release/icc8051"))
A8051 = Path(os.environ.get("ICC8051_A8051", "/tmp/cc8051-baseline-tools/a8051/release/a8051"))

PRODUCER = TESTS / "struct_return_producer.c"
CALLER = TESTS / "struct_return_caller.c"

PRODUCTION_FLAGS = [
    "--silent",
    "--code_model", "banked",
    "--data_model", "large",
    "--calling_convention", "xdata_reentrant",
    "--core=plain",
    "--dptr=16,1",
    "--place_constants=data_rom",
    "--nr_virtual_regs", "16",
    "-Ohz",
    "-e",
    f"-I{ROOT / 'runtime' / 'inc'}",
    f"-I{ROOT / 'runtime' / 'inc' / 'clib'}",
]


def compile_source(source, output):
    command = [
        ICC8051, source, *PRODUCTION_FLAGS, "-o", output,
    ]
    print("+", " ".join(str(part) for part in command), flush=True)
    result = subprocess.run(
        [str(part) for part in command],
        env=dict(os.environ, ICC8051_A8051=str(A8051)),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    print(result.stdout, end="", flush=True)
    return result


def check_case(name, source, expected_diagnostic, output):
    if output.exists():
        output.unlink()
    result = compile_source(source, output)
    if result.returncode == 0:
        raise AssertionError(
            f"{name}: the compiler accepted a struct return; the T2 hole is "
            "no longer a pure unsupported case and needs the full field/frame "
            "test")
    if output.exists():
        raise AssertionError(
            f"{name}: the compiler failed but still wrote {output}")
    if expected_diagnostic not in result.stdout:
        raise AssertionError(
            f"{name}: expected diagnostic {expected_diagnostic!r} not found")
    print(
        f"OPEN: {name}: {expected_diagnostic}; no object emitted", flush=True)


def main():
    if not ICC8051.is_file():
        raise RuntimeError(f"compiler not found: {ICC8051}")
    if not A8051.is_file():
        raise RuntimeError(f"assembler not found: {A8051}")

    work = Path(os.environ.get("STRUCT_RETURN_WORK", "/tmp/kilo/struct_return_unsupported"))
    work.mkdir(parents=True, exist_ok=True)

    check_case(
        "producer",
        PRODUCER,
        "returning a struct is not supported by this compiler",
        work / "struct_return_producer.r51",
    )
    check_case(
        "caller",
        CALLER,
        "this struct expression is not supported by this compiler",
        work / "struct_return_caller.r51",
    )
    print(
        "OPEN: struct return through the xdata_reentrant frame remains "
        "unsupported; no hidden-result-pointer/frame object can be produced "
        "with these production flags")


if __name__ == "__main__":
    try:
        main()
    except (subprocess.CalledProcessError, AssertionError, RuntimeError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        sys.exit(1)
