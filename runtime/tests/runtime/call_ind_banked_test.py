#!/usr/bin/env python3
"""T2 hole: a genuine ?CALL_IND through a root-bank relay into a nonzero bank.

The same harness is linked twice:

* candidate: runtime/src/banked_cc2530.s51, runtime/src/xdata_stack.s51 and
  runtime/src/move_long8.s51 (no IAR library module);
* reference: the external IAR CLib, which supplies ?CALL_IND and
  ?BANKED_CODE_SUPPORT (?BDISPATCH/?BRET_FF).

The harness calls ?CALL_IND with DPTR pointing at a relay in the root bank.
The relay dispatches into code that the linker has physically mapped into
bank 1 or bank 2.  Both targets live at the same logical window (0x8000) and
write distinct markers, so a wrong page byte executes the other bank and the
independent expected record fails.  After each call the harness records
?CBANK; that proves the caller bank was restored, not merely that the target
was relocated.

No hardware and no proprietary file is copied into the repository.  The
external CLib is read only through its path.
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
XLINK = Path(os.environ.get("EXEC_XLINK", ROOT / "xlink" / "app" / "target" / "release" / "xlink"))
CLIB = Path(os.environ.get("EXEC_CLIB") or Path(__file__).resolve().parents[3] / "8051/lib/clib/cl-pli-blxd-1e16x01.r51")

HARNESS = TESTS / "call_ind_banked_test.s51"
SIM_SOURCE = TESTS / "banked_cc2530_sim.rs"
BANKED = ROOT / "runtime" / "src" / "banked_cc2530.s51"
XDATA_STACK = ROOT / "runtime" / "src" / "xdata_stack.s51"
MOVE_LONG8 = ROOT / "runtime" / "src" / "move_long8.s51"

CALLER_BANKS = [0x00, 0x01, 0x02, 0x03, 0x7F, 0xFF]
TARGET_BANKS = [1, 2]
EXPECTED = [f"B1B21122EEEE{bank:02X}{bank:02X}" for bank in CALLER_BANKS]

SYMBOL_LINE = re.compile(r"^\s+([?A-Za-z_][?A-Za-z0-9_]*)\s+([0-9A-Fa-f]{8})(?:\s|$)")
SCOPED = re.compile(r"t_scoped_name\s+\S+\s+<01 '([^']*)'")
MODULE_LINE = re.compile(r"^\s*(LIBRARY|PROGRAM) MODULE, NAME : (\S+)", re.MULTILINE)
FILE_LINE = re.compile(r"^\s+FILE NAME : (.+)$", re.MULTILINE)

CANDIDATE_PROGRAMS = ["call_ind_banked_test", "banked_cc2530", "xdata_stack", "move_long8"]
REFERENCE_LIBRARIES = ["?BANKED_CODE_SUPPORT", "?CALL_IND"]


def run(command, **kwargs):
    print("+", " ".join(str(part) for part in command), flush=True)
    subprocess.run([str(part) for part in command], check=True, **kwargs)


def assemble(source, output, include_dir):
    run([
        A8051, source, "-S", "-D__CORE__=1", "-D__CODE_MODEL__=2",
        "-D__DATA_MODEL__=2", "-D__CALLING_CONVENTION__=4",
        "-D__NUMBER_OF_DPTRS__=1", f"-I{include_dir}", "-o", output,
    ])


def placements():
    return [
        "-Z(CODE)RCODE=0x0100",
        "-Z(CODE)CSTART=0x0200",
        "-Z(CODE)BANK1=0x18000-0x1FFFF",
        "-Z(CODE)BANK2=0x28000-0x2FFFF",
        "-M(CODE)0x18000-0x1FFFF=0x8000",
        "-M(CODE)0x28000-0x2FFFF=0x10000",
        "-Z(IDATA)VREG=0x20",
        "-Z(IDATA)TEST_I=0x40",
        "-Z(XDATA)TEST_X=0x2000",
    ]


def link(name, harness_object, extra):
    directory = WORK / name
    directory.mkdir(exist_ok=True)
    command = [XLINK, harness_object] + extra + [
        "-s", "test_entry", "-D?CBANK=0x9F",
    ] + placements() + [
        "-o", directory / "test.d51",
        "-Ointel-extended,(CODE)=" + str(directory / "code.hex"),
        "-Ointel-extended,(XDATA)=" + str(directory / "xdata.hex"),
        "-l", directory / "test.map",
    ]
    run(command)
    return directory


def map_modules(text, kind):
    return {match.group(2) for match in MODULE_LINE.finditer(text)
            if match.group(1) == kind}


def map_file_names(text):
    return [Path(match.group(1).strip()).resolve() for match in FILE_LINE.finditer(text)]


def map_symbols(text):
    symbols = {}
    for line in text.splitlines():
        match = SYMBOL_LINE.match(line)
        if match:
            symbols.setdefault(match.group(1), int(match.group(2), 16))
    return symbols


def check_provenance(reference, candidate, shared_object, free_objects):
    reference_map = (reference / "test.map").read_text(errors="replace")
    candidate_map = (candidate / "test.map").read_text(errors="replace")

    reference_libraries = map_modules(reference_map, "LIBRARY")
    for module in REFERENCE_LIBRARIES:
        if module not in reference_libraries:
            raise AssertionError(
                f"reference map does not load IAR library module {module}")
    reference_programs = map_modules(reference_map, "PROGRAM")
    for module in ("banked_cc2530", "xdata_stack", "move_long8"):
        if module in reference_programs:
            raise AssertionError(
                f"reference map unexpectedly loads candidate module {module}")
    reference_files = set(map_file_names(reference_map))
    if CLIB.resolve() not in reference_files:
        raise AssertionError("reference map does not list the external CLib")
    if shared_object.resolve() not in reference_files:
        raise AssertionError("reference map does not list the shared harness object")
    for object_path in free_objects:
        if object_path.resolve() in reference_files:
            raise AssertionError(
                f"reference map lists free-runtime object {object_path}")

    if "cl-pli-blxd" in candidate_map:
        raise AssertionError("candidate map mentions the IAR CLib")
    if map_modules(candidate_map, "LIBRARY"):
        raise AssertionError(
            "candidate map loads a LIBRARY module: "
            + ", ".join(sorted(map_modules(candidate_map, "LIBRARY"))))
    candidate_programs = map_modules(candidate_map, "PROGRAM")
    for module in CANDIDATE_PROGRAMS:
        if module not in candidate_programs:
            raise AssertionError(f"candidate map does not load {module}")
    candidate_files = set(map_file_names(candidate_map))
    if shared_object.resolve() not in candidate_files:
        raise AssertionError("candidate map does not list the shared harness object")
    for object_path in free_objects:
        if object_path.resolve() not in candidate_files:
            raise AssertionError(
                f"candidate map does not list free-runtime object {object_path}")
    if CLIB.resolve() in candidate_files:
        raise AssertionError("candidate map lists the external CLib")
    print(
        "provenance: reference loads "
        f"{', '.join(sorted(reference_libraries))} from the external CLib; "
        "candidate loads only "
        f"{', '.join(sorted(candidate_programs))}", flush=True)


def check_symbols(banked_object, xdata_object):
    for object_path, required in (
        (banked_object, ("?BDISPATCH", "?BRET")),
        (xdata_object, ("?CALL_IND",)),
    ):
        dump = subprocess.check_output([XLINK, "--dump-ubrof", object_path], text=True)
        names = set(SCOPED.findall(dump))
        missing = [symbol for symbol in required if symbol not in names]
        if missing:
            raise AssertionError(
                f"xlink --dump-ubrof of {object_path} lacks: {', '.join(missing)}")
    print("symbols: free objects export ?CALL_IND, ?BDISPATCH and ?BRET", flush=True)


def read_hex(path):
    memory = {}
    base = 0
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line.startswith(":"):
            continue
        count = int(line[1:3], 16)
        address = int(line[3:7], 16)
        kind = int(line[7:9], 16)
        data = bytes.fromhex(line[9:9 + 2 * count])
        if kind == 0:
            for index, byte in enumerate(data):
                memory[base + address + index] = byte
        elif kind == 1:
            break
        elif kind == 2:
            base = int.from_bytes(data, "big") << 4
        elif kind == 4:
            base = int.from_bytes(data, "big") << 16
    return memory


def check_relays_and_images(directory):
    map_text = (directory / "test.map").read_text(errors="replace")
    symbols = map_symbols(map_text)
    labels = ["relay1", "relay2", "bank1_target", "bank2_target"]
    missing = [label for label in labels if label not in symbols]
    if missing:
        raise AssertionError("map lacks harness labels: " + ", ".join(missing))

    memory = read_hex(directory / "code.hex")
    expected_pages = {"relay1": 1, "relay2": 2}
    images = {}
    for relay, page in expected_pages.items():
        data_address = symbols[relay] + 3  # LCALL ?BDISPATCH is three bytes.
        try:
            low, high, page_byte = (memory[data_address + index] for index in range(3))
        except KeyError as error:
            raise AssertionError(
                f"relay data for {relay} is missing from CODE image: {error}")
        if (low, high) != (0x00, 0x80):
            raise AssertionError(
                f"{relay} low/high is {low:02X}{high:02X}, expected 0080 "
                "(the same logical window for both banks)")
        if page_byte != page:
            raise AssertionError(
                f"{relay} page byte is {page_byte:02X}, expected {page:02X}")
        target = symbols["bank1_target" if page == 1 else "bank2_target"]
        physical = page * 0x8000 + ((high << 8 | low) - 0x8000)
        if physical != target:
            raise AssertionError(
                f"{relay} page {page} resolves to physical {physical:04X}, "
                f"but the map places its target at {target:04X}")
        image = bytes(memory[target + index] for index in range(15))
        images[page] = image

    bank1 = images[1]
    bank2 = images[2]
    if bank1 == bank2:
        raise AssertionError("the two bank images are identical")
    if bank1[3:6] != bytes((0x74, 0xB1, 0xF0)):
        raise AssertionError(
            f"bank1 target does not write 0xB1: {bank1.hex()}")
    if bank2[3:6] != bytes((0x74, 0xB2, 0xF0)):
        raise AssertionError(
            f"bank2 target does not write 0xB2: {bank2.hex()}")
    print(
        "relays: both low/high = 0x8000, pages 1 and 2 resolve to distinct "
        "physical images at 0x8000 and 0x10000; both targets contain their "
        "own marker", flush=True)


def run_image(directory, executable):
    env = dict(os.environ, SIM_STEPS="600000000")
    return subprocess.check_output(
        [str(executable), str(directory / "code.hex"), str(directory / "xdata.hex")],
        env=env, text=True)


def check_output(output, expected, context):
    lines = [line for line in output.splitlines() if line]
    if lines != expected:
        first = next(
            (index for index, (got, want) in enumerate(zip(lines, expected))
             if got != want),
            min(len(lines), len(expected)),
        )
        raise AssertionError(
            f"{context}: line {first + 1} differs; got "
            f"{lines[first] if first < len(lines) else '<missing>'}, expected "
            f"{expected[first] if first < len(expected) else '<missing>'}")


def build_mutated_harness():
    source = HARNESS.read_text()
    if source.count("        DC24 bank1_target") != 1:
        raise AssertionError("cannot retarget relay1 in the harness")
    mutated = source.replace(
        "        DC24 bank1_target", "        DC24 bank2_target", 1)
    directory = WORK / "mutation_relay"
    directory.mkdir(exist_ok=True)
    source_path = directory / "call_ind_banked_test_mutated.s51"
    source_path.write_text(mutated)
    object_path = directory / "call_ind_banked_test_mutated.r51"
    assemble(source_path, object_path, WORK)
    return object_path


def build_mutated_bret():
    source = BANKED.read_text()
    block = "?BRET:\n        POP ?CBANK\n        RET"
    if source.count(block) != 1:
        raise AssertionError("cannot find ?BRET's POP ?CBANK in banked_cc2530.s51")
    mutated = source.replace(block, "?BRET:\n        POP ACC\n        RET", 1)
    directory = WORK / "mutation_bret"
    directory.mkdir(exist_ok=True)
    source_path = directory / "banked_cc2530_mutated.s51"
    source_path.write_text(mutated)
    object_path = directory / "banked_cc2530_mutated.r51"
    assemble(source_path, object_path, ROOT / "runtime" / "inc")
    return object_path


def control_mutations(executable, harness_object, banked_object, xdata_object, move_object):
    results = []

    relay_object = build_mutated_harness()
    relay_dir = link(
        "mutation_relay_candidate", relay_object,
        [banked_object, xdata_object, move_object])
    relay_map = (relay_dir / "test.map").read_text(errors="replace")
    if str(relay_object) not in relay_map:
        raise AssertionError("mutated harness map does not load the mutated object")
    relay_output = run_image(relay_dir, executable)
    relay_lines = [line for line in relay_output.splitlines() if line]
    if relay_lines == EXPECTED:
        raise AssertionError("retargeting relay1 to bank2 was not detected")
    if not relay_lines[0].startswith("00B2"):
        raise AssertionError(
            "retargeting relay1 to bank2 did not execute the wrong bank; "
            f"first record is {relay_lines[0]}")
    results.append("relay1 -> bank2 target")
    print(
        "mutation relay1->bank2: detected; first record "
        f"{relay_lines[0]} shows the wrong bank wrote hits[1]/guards[1]", flush=True)

    bret_object = build_mutated_bret()
    bret_dir = link(
        "mutation_bret_candidate", harness_object,
        [bret_object, xdata_object, move_object])
    bret_map = (bret_dir / "test.map").read_text(errors="replace")
    if str(bret_object) not in bret_map:
        raise AssertionError("mutated ?BRET map does not load the mutated object")
    if str(BANKED) in bret_map:
        raise AssertionError(
            "mutated ?BRET map loads the repository module instead of the copy")
    bret_output = run_image(bret_dir, executable)
    bret_lines = [line for line in bret_output.splitlines() if line]
    if bret_lines == EXPECTED:
        raise AssertionError("dropping POP ?CBANK in ?BRET was not detected")
    if bret_lines[0] != "B1B21122EEEE0102":
        raise AssertionError(
            "dropping POP ?CBANK in ?BRET was not detected; "
            f"first record is {bret_lines[0]}")
    results.append("?BRET POP ?CBANK -> POP ACC")
    print(
        "mutation ?BRET/POP ?CBANK->POP ACC: detected; first record "
        f"{bret_lines[0]} leaves ?CBANK=01/02 instead of restoring 00", flush=True)

    return results


WORK = None


def main():
    global WORK
    if not CLIB.is_file():
        raise RuntimeError(f"reference CLib not found: {CLIB}")
    if os.environ.get("CALL_IND_BANKED_WORK"):
        WORK = Path(os.environ["CALL_IND_BANKED_WORK"])
        WORK.mkdir(parents=True, exist_ok=True)
        cleanup = False
    else:
        WORK = Path(tempfile.mkdtemp(prefix="cc8051-call-ind-banked-"))
        cleanup = True
    try:
        harness_object = WORK / "call_ind_banked_test.r51"
        banked_object = WORK / "banked_cc2530.r51"
        xdata_object = WORK / "xdata_stack.r51"
        move_object = WORK / "move_long8.r51"

        assemble(HARNESS, harness_object, WORK)
        assemble(BANKED, banked_object, ROOT / "runtime" / "inc")
        assemble(XDATA_STACK, xdata_object, ROOT / "runtime" / "inc")
        assemble(MOVE_LONG8, move_object, ROOT / "runtime" / "inc")
        check_symbols(banked_object, xdata_object)

        candidate = link(
            "candidate", harness_object,
            [banked_object, xdata_object, move_object])
        reference = link(
            "reference", harness_object,
            ["-C", CLIB, "-e?BDISPATCH_FF=?BDISPATCH", "-e?BRET_FF=?BRET"])
        check_provenance(
            reference, candidate, harness_object,
            [banked_object, xdata_object, move_object])
        check_relays_and_images(candidate)

        run(["rustc", "--edition", "2021", "-O", SIM_SOURCE,
             "-o", WORK / "call_ind_banked_sim"])
        executable = WORK / "call_ind_banked_sim"

        candidate_output = run_image(candidate, executable)
        reference_output = run_image(reference, executable)
        check_output(candidate_output, EXPECTED, "candidate")
        check_output(reference_output, EXPECTED, "reference")
        if candidate_output != reference_output:
            raise AssertionError(
                "candidate and reference disagree:\n"
                f"candidate:\n{candidate_output}\nreference:\n{reference_output}")

        mutations = control_mutations(
            executable, harness_object, banked_object, xdata_object, move_object)
        digest = hashlib.sha256(candidate_output.encode()).hexdigest()
        print(
            f"PASS: {len(CALLER_BANKS)} caller banks x {len(TARGET_BANKS)} "
            f"nonzero target banks, {len(CALLER_BANKS) * len(TARGET_BANKS)} "
            "?CALL_IND calls per image; candidate == reference == independent "
            f"expected records; caller bank restored; {len(mutations)} control "
            f"mutations detected; output sha256 {digest}")
    finally:
        if cleanup:
            shutil.rmtree(WORK, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
    except (subprocess.CalledProcessError, AssertionError, RuntimeError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        sys.exit(1)
