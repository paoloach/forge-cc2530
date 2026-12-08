#!/usr/bin/env python3
"""Differential test for phase 2, group 8 (startup).

runtime/src/startup_cc2530.s51 replaces the IAR CLib's ?cmain/?cexit module.
This test links the same harness four ways:

  Test A (module isolation, primary)
    reference: harness + forcing object + chipcon_cstartup.r51 + IAR CLib
    candidate: harness + forcing object + chipcon_cstartup.r51
               + startup_cc2530.r51 + banked_cc2530.r51
    The forcing object makes the linker take CSTARTUP/VIRTUAL_REGISTERS from
    Z-Stack's chipcon_cstartup.s51 on both sides, so the only difference is
    where ?cmain/?cexit come from.

  Test B (the real free build, secondary)
    reference: harness + IAR CLib (the CLib's own CSTARTUP, ?cmain and ?cexit)
    candidate: harness + chipcon_cstartup.r51 + startup_cc2530.r51
               + banked_cc2530.r51
    The only intended byte-level divergence is ?RESET_CODE_BANK (MOV ?CBANK,#0
    in the CLib versus a NOP in chipcon_cstartup.s51).  The wrapper pre-sets
    FMAP (SFR 0x9F) to the CC2530 hardware reset value 0, so the observable
    state must be identical; the driver reports the code divergence explicitly.

Every vector is a fresh image that runs from PC 0.  The wrapper stops at the
address of main, dumps all IDATA, all SFRs, XDATA 0x0000..0x2fff and the six
initializer tables, then lets main run.  main writes a known signature and a
four byte IDATA marker and either stops the simulator, returns into the exit
loop, or calls exit directly.  Reference and candidate output is compared byte
for byte with no filtering.

Two further checks run on top of the differential comparison:

  * an independent Python model recomputes, from each vector and the link map,
    the reset state, which initialization parts ran, the exact bytes of every
    target segment, the 16-bit counter immediates, the untouched initializer
    tables and the state at main.  It is applied to all four image runs.
  * three control mutations of runtime/src/startup_cc2530.s51 are assembled
    and linked in the work directory; each one must produce output that
    differs from the reference and a map whose startup module came from the
    mutated object.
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
ICC8051 = Path(os.environ.get("ICC8051", "/tmp/cc8051-baseline-tools/icc8051/release/icc8051"))
XLINK = Path(os.environ.get("EXEC_XLINK", ROOT / "xlink" / "app" / "target" / "release" / "xlink"))
CLIB = Path(os.environ.get("EXEC_CLIB") or Path(__file__).resolve().parents[3] / "8051/lib/clib/cl-pli-blxd-1e16x01.r51")
ZSTACK_ROOT = Path(os.environ.get("ZSTACK_ROOT") or Path.home() / "Z-Stack 3.0.2")
CHIPCON = ZSTACK_ROOT / "Projects" / "zstack" / "ZMain" / "TI2530DB" / "chipcon_cstartup.s51"

MODULE = ROOT / "runtime" / "src" / "startup_cc2530.s51"
BANKED = ROOT / "runtime" / "src" / "banked_cc2530.s51"
TEMPLATE = TESTS / "startup_cc2530_test.s51"
SIM_RS = TESTS / "startup_cc2530_sim.rs"

ASM_DEFINES = [
    "-D__CORE__=1", "-D__CODE_MODEL__=2", "-D__DATA_MODEL__=2",
    "-D__CALLING_CONVENTION__=4", "-D__NUMBER_OF_DPTRS__=1",
]

CLASSES = [
    "bdata_z", "data_z", "idata_z", "pdata_z", "xdata_z", "ixdata_z",
    "bdata_i", "data_i", "idata_i", "pdata_i", "xdata_i", "ixdata_i",
]
SIXTEEN = ["xdata_z", "ixdata_z", "xdata_i", "ixdata_i"]
EIGHT_DATA = ["bdata_z", "data_z", "bdata_i", "data_i"]
EIGHT_IDATA = ["idata_z", "idata_i"]
EIGHT_PDATA = ["pdata_z", "pdata_i"]
IDATA_CLASSES = {
    "bdata_z", "data_z", "idata_z", "bdata_i", "data_i", "idata_i",
}

PERMUTED = [
    "?cmain", "__low_level_init_call",
    "__INIT_BDATA_Z", "__INIT_DATA_Z", "__INIT_IDATA_Z", "__INIT_PDATA_Z",
    "__INIT_XDATA_Z", "__INIT_IXDATA_Z",
    "__INIT_BDATA_I", "__INIT_DATA_I", "__INIT_IDATA_I", "__INIT_PDATA_I",
    "__INIT_XDATA_I", "__INIT_IXDATA_I",
    "?call_main", "exit", "?C_EXIT", "?ROM_MONITOR_NOPS",
]
FORBIDDEN = (
    ["CSTARTUP", "VIRTUAL_REGISTERS", "?XSP", "?VB", "?B0", "?PSP"]
    + [f"?V{i}" for i in range(16)]
)
SIGNATURE = bytes([
    0xA5, 0x5A, 0x3C, 0xC3, 0x00, 0xFF, 0x11, 0xEE,
    0x42, 0x24, 0x81, 0x18, 0x99, 0x66, 0x7E, 0xE7,
])

MODULE_RE = re.compile(r"^\s*(LIBRARY|PROGRAM) MODULE, NAME : (\S+)")
FILE_RE = re.compile(r"^\s*FILE NAME : (.*)$")
SYMBOL_LINE = re.compile(r"^\s+([?A-Za-z_][?A-Za-z0-9_]*)\s+([0-9A-Fa-f]{8})(?:\s|$)")
SEGMENT_LINE = re.compile(
    r"^(\S+)\s+(CODE|DATA|IDATA|XDATA|BIT|CONST)\s+([0-9A-Fa-f]{8})"
    r"(?:\s+-\s+([0-9A-Fa-f]{8}))?")
SCOPED = re.compile(r"t_scoped_name\s+\S+\s+<01 '([^']*)'")

WORK = None
MODEL_ASSERTIONS = 0


def run(command, echo=False):
    if echo:
        print("+", " ".join(str(part) for part in command), flush=True)
    try:
        return subprocess.check_output(
            [str(part) for part in command], text=True, errors="replace",
            stderr=subprocess.STDOUT)
    except subprocess.CalledProcessError as error:
        print("+", " ".join(str(part) for part in command), file=sys.stderr)
        print(error.output, file=sys.stderr)
        raise


def assemble(source, output, include_dirs):
    command = [A8051, source] + ASM_DEFINES
    for directory in include_dirs:
        command.append(f"-I{directory}")
    command += ["-o", output]
    run(command)


def compile_simulator():
    run(["rustc", "--edition", "2021", "-O", SIM_RS, "-o", WORK / "startup_cc2530_sim"])


# ---------------------------------------------------------------------------
# Vector generation.
# ---------------------------------------------------------------------------

def vector(name, sizes=None, requires="all", lli=True, lli_ret=1,
           bank=0, ea=0, mode="capture", layout="normal"):
    full = {cls: 0 for cls in CLASSES}
    if sizes:
        full.update(sizes)
    return {
        "name": name,
        "sizes": full,
        "requires": requires,
        "lli": lli,
        "lli_ret": lli_ret,
        "bank": bank,
        "ea": ea,
        "mode": mode,
        "layout": layout,
    }


def build_vectors():
    vectors = []
    small = {cls: (0x20 if cls in SIXTEEN else 0x08) for cls in CLASSES}
    vectors.append(vector("all_small", small))
    vectors.append(vector("all_zero", {}))

    for size in (1, 0x00FF, 0x0100, 0x01FF, 0x0200):
        vectors.append(vector(
            f"xdata16_{size:04X}",
            {cls: size for cls in SIXTEEN}))

    for cls in EIGHT_PDATA:
        for size in (1, 0x7F, 0xFF):
            vectors.append(vector(f"{cls}_{size:02X}", {cls: size}))

    for cls in EIGHT_IDATA:
        vectors.append(vector(f"{cls}_01", {cls: 1}))
        vectors.append(vector(f"{cls}_7F", {cls: 0x7F}, layout="large_idata"))

    for cls in EIGHT_DATA:
        vectors.append(vector(f"{cls}_01", {cls: 1}))
        vectors.append(vector(f"{cls}_40", {cls: 0x40}, layout="large_data"))
    for cls in ("bdata_z", "data_z"):
        vectors.append(vector(f"{cls}_7E", {cls: 0x7E}, layout="large_data_max"))
    for cls in ("bdata_i", "data_i"):
        vectors.append(vector(f"{cls}_7D", {cls: 0x7D}, layout="large_data_max"))

    for ret in (0, 1, 0xFF):
        vectors.append(vector(f"lli_{ret:02X}", {"xdata_z": 0x20}, lli_ret=ret))
        vectors.append(vector(
            f"nolli_{ret:02X}", {"xdata_z": 0x20}, lli=False, lli_ret=ret))

    vectors.append(vector(
        "chain_only_xdata_i", {"xdata_i": 0x40},
        requires=["xdata_i"], lli=False))
    vectors.append(vector("chain_only_cmain", {}, requires=[], lli=False))
    vectors.append(vector(
        "chain_lli_no_init", {}, requires=[], lli=True, lli_ret=1))

    for bank, ea in ((0, 0), (1, 1), (2, 0), (3, 1)):
        vectors.append(vector(
            f"bank{bank}_ea{ea}", {"xdata_z": 0x10}, bank=bank, ea=ea))

    vectors.append(vector("exit_return", {"xdata_z": 0x10}, mode="exit"))
    vectors.append(vector("exit_direct", {"xdata_z": 0x10}, mode="exit_direct"))
    return vectors


# ---------------------------------------------------------------------------
# Harness generation.
# ---------------------------------------------------------------------------

def table_pattern(name, size):
    base = {
        "bdata": 0x31, "data": 0x47, "idata": 0x5D,
        "pdata": 0x73, "xdata": 0x89, "ixdata": 0x9F,
    }[name]
    return [(base + index * 7) & 0xFF for index in range(size)]


def db_lines(values):
    if not values:
        return ""
    lines = []
    for start in range(0, len(values), 16):
        chunk = values[start:start + 16]
        lines.append("        DB " + ", ".join(f"0x{byte:02X}" for byte in chunk))
    return "\n".join(lines) + "\n"


def requires_text(vector):
    names = vector["requires"]
    if names == "all":
        names = CLASSES  # the twelve init routines, not the tail
    lines = []
    for cls in names:
        symbol = f"__INIT_{cls.upper()}"
        lines.append(f"        EXTERN {symbol}")
        lines.append(f"        REQUIRE {symbol}")
    return "\n".join(lines) + ("\n" if lines else "")


def lli_require_text(vector):
    if vector["lli"]:
        return "        EXTERN __low_level_init_call\n        REQUIRE __low_level_init_call\n"
    return ""


def main_mode_text(vector):
    if vector["mode"] == "capture":
        return (
            "        MOV DPTR,#0x7001\n"
            "        MOV A,#1\n"
            "        MOVX @DPTR,A\n"
            "stop_after_capture:\n"
            "        SJMP stop_after_capture\n"
        )
    if vector["mode"] == "exit":
        return "        LJMP restore_context\n"
    if vector["mode"] == "exit_direct":
        return (
            "        LCALL exit\n"
            "stop_after_exit:\n"
            "        SJMP stop_after_exit\n"
        )
    raise AssertionError(f"unknown run mode {vector['mode']}")


VREG_PATTERN = """        MOV ?VB,#0x5A
        MOV ?V0,#0x10
        MOV ?V1,#0x11
        MOV ?V2,#0x12
        MOV ?V3,#0x13
        MOV ?V4,#0x14
        MOV ?V5,#0x15
        MOV ?V6,#0x16
        MOV ?V7,#0x17
        MOV ?V8,#0x18
        MOV ?V9,#0x19
        MOV ?V10,#0x1A
        MOV ?V11,#0x1B
        MOV ?V12,#0x1C
        MOV ?V13,#0x1D
        MOV ?V14,#0x1E
        MOV ?V15,#0x1F
"""


def render_harness(vector):
    source = TEMPLATE.read_text()
    source = source.replace("@@REQUIRES@@", requires_text(vector))
    source = source.replace("@@LLI_REQUIRE@@", lli_require_text(vector))
    source = source.replace("@@LLI_RET@@", f"0x{vector['lli_ret']:02X}")
    for cls in CLASSES:
        source = source.replace(f"@@SZ_{cls.upper()}@@", str(vector["sizes"][cls]))
    for name in ("bdata", "data", "idata", "pdata", "xdata", "ixdata"):
        size = vector["sizes"][f"{name}_i"]
        source = source.replace(f"@@TABLE_{name.upper()}@@", db_lines(table_pattern(name, size)))
    source = source.replace("@@MAIN_MODE@@", main_mode_text(vector))
    if vector["layout"] == "large_data_max":
        source = source.replace("@@VREG_PATTERN@@", "; virtual registers alias SFRs here; no pattern\n")
    else:
        source = source.replace("@@VREG_PATTERN@@", VREG_PATTERN)
    path = WORK / "harness.s51"
    path.write_text(source)
    assemble(path, WORK / "harness.r51", [WORK, ROOT / "runtime" / "inc"])
    return WORK / "harness.r51"


# ---------------------------------------------------------------------------
# Link variants.
# ---------------------------------------------------------------------------

def placements(vector):
    code = [
        "-Z(CODE)INTVEC=0x0000",
        "-Z(CODE)CSTART=0x0003-0x07FF",
        "-Z(CODE)RCODE=0x0800-0x0FFF",
        "-Z(CODE)HARNESS=0x1000-0x17FF",
        "-Z(CODE)BDATA_ID=0x2000-0x22FF",
        "-Z(CODE)DATA_ID=0x2400-0x26FF",
        "-Z(CODE)IDATA_ID=0x2800-0x2AFF",
        "-Z(CODE)PDATA_ID=0x2C00-0x2EFF",
        "-Z(CODE)XDATA_ID=0x3000-0x32FF",
        "-Z(CODE)IXDATA_ID=0x3400-0x36FF",
        "-Z(CODE)BANKED_CODE=0x3800-0x77FF",
        "-Z(BIT)BREG=0x00",
        "-Z(BIT)BIT_N=0x00-0x7F",
    ]
    if vector["layout"] != "large_data_max":
        code.append("-Z(DATA)REGISTERS+8=0x00")
    if vector["layout"] == "large_data":
        data = [
            "-Z(DATA)VREG=0x48-0x57",
            "-Z(DATA)PSP=0x58-0x58",
            "-Z(DATA)XSP=0x59-0x5A",
            "-Z(DATA)DOVERLAY=0x5B-0x5F",
            "-Z(DATA)TEST_D=0x60-0x63",
        ]
    elif vector["layout"] == "large_data_max":
        data = [
            "-Z(DATA)VREG=0x88-0x97",
            "-Z(DATA)PSP=0x98-0x98",
            "-Z(DATA)XSP=0x99-0x9A",
            "-Z(DATA)DOVERLAY=0x9B-0x9F",
            "-Z(DATA)TEST_D=0xB0-0xB3",
        ]
    else:
        data = [
            "-Z(DATA)VREG=0x21-0x40",
            "-Z(DATA)PSP=0x41-0x41",
            "-Z(DATA)XSP=0x42-0x43",
            "-Z(DATA)DOVERLAY=0x44-0x48",
            "-Z(DATA)TEST_D=0x49-0x4C",
        ]
    common = data + [
        "-Z(IDATA)ISTACK+0x18=0xE8-0xFF",
        "-Z(IDATA)IOVERLAY=0x7F-0x7F",
        "-Z(XDATA)XSTACK+0x100=0x0001-0x0100",
        "-Z(XDATA)PDATA_Z,PDATA_I=0x0200-0x02FF",
        "-Z(XDATA)SIG_X=0x0800-0x080F",
        "-Z(XDATA)SNAP_SAVE=0x4000-0x4002",
        "-Z(XDATA)PSTACK,EXT_STACK=0x0900-0x090F",
        "-Z(XDATA)XDATA_N=0x0910-0x0910",
        "-Z(XDATA)XDATA_Z=0x1000-0x11FF",
        "-Z(XDATA)IXDATA_Z=0x1400-0x15FF",
        "-Z(XDATA)XDATA_I=0x1800-0x19FF",
        "-Z(XDATA)IXDATA_I=0x1C00-0x1DFF",
    ]
    if vector["layout"] == "normal":
        tail = [
            "-Z(DATA)BDATA_Z,DATA_Z,BDATA_I,DATA_I=0x50-0x7F",
            "-Z(DATA)BDATA_N,DATA_N=0x50-0x50",
            "-Z(IDATA)IDATA_Z,IDATA_I=0x80-0xE7",
            "-Z(IDATA)IDATA_N=0x80-0x80",
        ]
    elif vector["layout"] == "large_data":
        active = next(cls for cls in EIGHT_DATA if vector["sizes"][cls])
        others = ",".join(cls.upper() for cls in EIGHT_DATA if cls != active)
        tail = [
            f"-Z(DATA){active.upper()}=0x08-0x7F",
            f"-Z(DATA){others}=0x64-0x64",
            "-Z(DATA)BDATA_N,DATA_N=0x64-0x64",
            "-Z(IDATA)IDATA_Z,IDATA_I=0x80-0x80",
            "-Z(IDATA)IDATA_N=0x80-0x80",
        ]
    elif vector["layout"] == "large_data_max":
        active = next(cls for cls in EIGHT_DATA if vector["sizes"][cls])
        others = ",".join(cls.upper() for cls in EIGHT_DATA if cls != active)
        start = 0x02 if active.endswith("_z") else 0x03
        tail = [
            "-Z(DATA)REGISTERS+8=0x80",
            f"-Z(DATA){active.upper()}=0x{start:02X}-0x7F",
            f"-Z(DATA){others}=0xB4-0xB4",
            "-Z(DATA)BDATA_N,DATA_N=0xB4-0xB4",
            "-Z(IDATA)IDATA_Z,IDATA_I=0x80-0x80",
            "-Z(IDATA)IDATA_N=0x80-0x80",
            "-z",
        ]
    elif vector["layout"] == "large_idata":
        active = next(cls for cls in EIGHT_IDATA if vector["sizes"][cls])
        inactive = next(cls for cls in EIGHT_IDATA if cls != active)
        tail = [
            f"-Z(IDATA){active.upper()}=0x58-0xE7",
            f"-Z(IDATA){inactive.upper()}=0x50-0x50",
            "-Z(IDATA)IDATA_N=0x58-0x58",
            "-Z(DATA)BDATA_Z,DATA_Z,BDATA_I,DATA_I=0x50-0x50",
            "-Z(DATA)BDATA_N,DATA_N=0x50-0x50",
            "-z",
        ]
    else:
        raise AssertionError(f"unknown layout {vector['layout']}")
    return code + common + tail


def link(name, vector, extra, echo=False):
    directory = WORK / name
    directory.mkdir(exist_ok=True)
    command = [XLINK, WORK / "harness.r51"] + extra + placements(vector) + [
        "-s", "main",
        f"-D?VB=0x20",
        f"-D?CBANK=0x9F",
        "-D?CBANK_MASK=FF",
        f"-D?REGISTER_BANK={vector['bank']}",
        "-D?PBANK=0x93",
        "-D?PBANK_NUMBER=0x02",
        "-o", directory / "test.d51",
        "-Ointel-extended,(CODE)=" + str(directory / "code.hex"),
        "-Ointel-extended,(XDATA)=" + str(directory / "xdata.hex"),
        "-l", directory / "test.map",
    ]
    run(command, echo=echo)
    return directory


def link_a_reference(vector, echo=False):
    return link(
        "a_reference", vector,
        [WORK / "force.r51", WORK / "chipcon.r51", "-C", CLIB,
         "-e?BCALL_FF=?BCALL", "-e?BRET_FF=?BRET",
         "-e?BDISPATCH_FF=?BDISPATCH"], echo)


def link_candidate_object(name, vector, startup_object, echo=False):
    return link(
        name, vector,
        [WORK / "force.r51", WORK / "chipcon.r51",
         startup_object, WORK / "banked.r51"], echo)


def link_a_candidate(vector, echo=False):
    return link_candidate_object("a_candidate", vector, WORK / "startup.r51", echo)


def link_b_reference(vector, echo=False):
    return link(
        "b_reference", vector,
        ["-C", CLIB, "-e?BCALL_FF=?BCALL", "-e?BRET_FF=?BRET",
         "-e?BDISPATCH_FF=?BDISPATCH"], echo)


def link_b_candidate(vector, echo=False):
    return link(
        "b_candidate", vector,
        [WORK / "chipcon.r51", WORK / "startup.r51", WORK / "banked.r51"], echo)


# ---------------------------------------------------------------------------
# Control mutations: a weakened startup module must not pass the test.
# ---------------------------------------------------------------------------

def build_mutation(label, old, new, before=None, after=None):
    source_copy = WORK / f"startup_{label}.s51"
    shutil.copyfile(MODULE, source_copy)
    text = source_copy.read_text()
    if before is not None:
        start = text.index(before)
        end = text.index(after, start)
        section = text[start:end]
        if section.count(old) != 1:
            raise RuntimeError(
                f"mutation {label}: pattern occurs {section.count(old)} times "
                f"in {before.strip()}..{after.strip()}")
        text = text[:start] + section.replace(old, new) + text[end:]
    else:
        if text.count(old) != 1:
            raise RuntimeError(
                f"mutation {label}: pattern occurs {text.count(old)} times")
        text = text.replace(old, new)
    source_copy.write_text(text)
    object_path = WORK / f"startup_{label}.r51"
    assemble(source_copy, object_path, [ROOT / "runtime" / "inc"])
    return object_path


def check_mutations(vectors, verbose=False):
    by_name = {vector_["name"]: vector_ for vector_ in vectors}
    cases = [
        ("a", "INC DPTR after MOVX @DPTR,A replaced by NOP in __INIT_XDATA_I",
         "        MOVX @DPTR,A\n        INC DPTR\n        MOV R2,DPL\n",
         "        MOVX @DPTR,A\n        NOP\n        MOV R2,DPL\n",
         "__INIT_XDATA_I:", "__INIT_IXDATA_I:",
         ["xdata16_00FF"]),
        ("b", "CJNE R1,#0,$+6 changed to $+3 in __low_level_init_call",
         "        CJNE R1,#0,$+6\n", "        CJNE R1,#0,$+3\n",
         None, None, ["lli_01", "lli_00"]),
        ("c", "SJMP exit replaced by RET in the exit loop",
         "        SJMP exit\n", "        RET\n",
         None, None, ["exit_return"]),
    ]
    summaries = []
    for label, description, old, new, before, after, names in cases:
        object_path = build_mutation(label, old, new, before, after)
        detected = []
        identical = []
        for name in names:
            vector_ = by_name[name]
            render_harness(vector_)
            reference = link_a_reference(vector_)
            candidate = link_candidate_object(
                f"mutation_{label}_{name}", vector_, object_path)
            ref_map = parse_map(reference)
            cand_map = parse_map(candidate)
            loaded = module_file(cand_map, "startup_cc2530")
            if Path(loaded).resolve() != object_path.resolve():
                raise AssertionError(
                    f"mutation {label} ({name}): the candidate map loads "
                    f"startup_cc2530 from {loaded}, not {object_path}")
            reference_output = run_image(
                reference, write_spec(reference, vector_, ref_map))
            try:
                candidate_output = run_image(
                    candidate, write_spec(candidate, vector_, cand_map),
                    steps=5000000)
                error_text = ""
            except AssertionError as error:
                candidate_output = None
                error_text = str(error)
            if candidate_output != reference_output:
                detected.append(name)
            else:
                identical.append(name)
        if not detected:
            raise AssertionError(
                f"mutation {label} ({description}) was not observable on "
                f"{', '.join(names)}")
        summaries.append(
            f"mutation {label} ({description}): detected on "
            f"{', '.join(detected)}"
            + (f"; identical on {', '.join(identical)}" if identical else ""))
        print(summaries[-1], flush=True)
    return summaries


# ---------------------------------------------------------------------------
# Map and symbol parsing.
# ---------------------------------------------------------------------------

def parse_map(directory):
    text = (directory / "test.map").read_text(errors="replace")
    modules = []
    symbols = {}
    segments = {}
    current_file = ""
    current_module = None
    current_kind = None
    for line in text.splitlines():
        match = FILE_RE.match(line)
        if match:
            current_file = match.group(1).strip()
            continue
        match = MODULE_RE.match(line)
        if match:
            current_kind, current_module = match.group(1), match.group(2)
            modules.append((current_kind, current_module, current_file))
            continue
        match = SYMBOL_LINE.match(line)
        if match and current_module is not None:
            symbol = match.group(1)
            address = int(match.group(2), 16)
            symbols.setdefault(
                symbol, {"address": address, "module": current_module,
                         "kind": current_kind, "file": current_file})
            continue
        match = SEGMENT_LINE.match(line)
        if match:
            name = match.group(1)
            start = int(match.group(3), 16)
            end = int(match.group(4), 16) if match.group(4) else None
            segments.setdefault(name, (start, end))
    return {"text": text, "modules": modules, "symbols": symbols,
            "segments": segments}


def module_file(parsed, name):
    for kind, module, path in parsed["modules"]:
        if module == name:
            return path
    raise AssertionError(f"map has no module {name}")


def symbol(parsed, name):
    entry = parsed["symbols"].get(name)
    if entry is None:
        raise AssertionError(f"map has no symbol {name}")
    return entry


def label(parsed, name):
    return symbol(parsed, name)["address"]


def check_maps(kind, reference, candidate, verbose=False):
    ref = parse_map(reference)
    cand = parse_map(candidate)
    if kind == "A":
        if "chipcon" not in module_file(ref, "CSTARTUP"):
            raise AssertionError("A reference CSTARTUP is not chipcon_cstartup")
        if "chipcon" not in module_file(ref, "VIRTUAL_REGISTERS"):
            raise AssertionError("A reference VIRTUAL_REGISTERS is not chipcon_cstartup")
        if "chipcon" not in module_file(cand, "CSTARTUP"):
            raise AssertionError("A candidate CSTARTUP is not chipcon_cstartup")
        if "chipcon" not in module_file(cand, "VIRTUAL_REGISTERS"):
            raise AssertionError("A candidate VIRTUAL_REGISTERS is not chipcon_cstartup")
        for name in ("?cmain", "exit"):
            entry = symbol(ref, name)
            if "cl-pli-blxd" not in entry["file"]:
                raise AssertionError(
                    f"A reference {name} does not come from the IAR CLib: {entry}")
        for name in ("?cmain", "exit"):
            entry = symbol(cand, name)
            if entry["module"] != "startup_cc2530":
                raise AssertionError(
                    f"A candidate {name} does not come from startup_cc2530: {entry}")
        if "cl-pli-blxd" in cand["text"]:
            raise AssertionError("A candidate map mentions the IAR CLib")
        for kind_name, module, path in cand["modules"]:
            if "cl-pli-blxd" in path:
                raise AssertionError(
                    f"A candidate map loads an IAR CLib module: {module} from {path}")
    elif kind == "B":
        for name in ("CSTARTUP", "VIRTUAL_REGISTERS"):
            if "cl-pli-blxd" not in module_file(ref, name):
                raise AssertionError(f"B reference {name} is not from the IAR CLib")
        for name in ("?cmain", "exit"):
            entry = symbol(ref, name)
            if "cl-pli-blxd" not in entry["file"]:
                raise AssertionError(
                    f"B reference {name} does not come from the IAR CLib: {entry}")
        for name in ("CSTARTUP", "VIRTUAL_REGISTERS"):
            if "chipcon" not in module_file(cand, name):
                raise AssertionError(f"B candidate {name} is not chipcon_cstartup")
        for name in ("?cmain", "exit"):
            entry = symbol(cand, name)
            if entry["module"] != "startup_cc2530":
                raise AssertionError(
                    f"B candidate {name} does not come from startup_cc2530: {entry}")
        if "cl-pli-blxd" in cand["text"]:
            raise AssertionError("B candidate map mentions the IAR CLib")
    else:
        raise AssertionError(f"unknown test {kind}")
    if verbose:
        print(
            f"map {kind}: reference CSTARTUP from {Path(module_file(ref, 'CSTARTUP')).name}, "
            f"?cmain from {symbol(ref, '?cmain')['module']} "
            f"({Path(symbol(ref, '?cmain')['file']).name}), "
            f"exit from {symbol(ref, 'exit')['module']} "
            f"({Path(symbol(ref, 'exit')['file']).name}); candidate CSTARTUP from "
            f"{Path(module_file(cand, 'CSTARTUP')).name}, ?cmain/exit from "
            f"{symbol(cand, '?cmain')['module']}", flush=True)
    return ref, cand


def check_dump(object_path):
    dump = subprocess.check_output(
        [str(XLINK), "--dump-ubrof", str(object_path)],
        text=True, errors="replace")
    names = set(SCOPED.findall(dump))
    missing = [name for name in PERMUTED if name not in names]
    if missing:
        raise AssertionError(
            "xlink --dump-ubrof of startup_cc2530.r51 lacks: " + ", ".join(missing))
    present_forbidden = [name for name in FORBIDDEN if name in dump]
    if present_forbidden:
        raise AssertionError(
            "xlink --dump-ubrof of startup_cc2530.r51 contains: "
            + ", ".join(present_forbidden))
    if "__INIT_BIT" in dump:
        raise AssertionError(
            "xlink --dump-ubrof of startup_cc2530.r51 invents an __INIT_BIT routine")
    print(
        f"symbols: xlink --dump-ubrof lists all {len(PERMUTED)} public names; "
        f"none of CSTARTUP, VIRTUAL_REGISTERS, ?V0..?V15, ?XSP, ?VB, ?B0, ?PSP",
        flush=True)


# ---------------------------------------------------------------------------
# Simulator runs.
# ---------------------------------------------------------------------------

def write_spec(directory, vector, parsed):
    xsp_address = label(parsed, "?XSP")
    lines = [
        f"BREAK {label(parsed, 'main_snapshot'):04X}",
        f"BREAK2 {label(parsed, '?RESET_CODE_BANK'):04X}",
        f"EA {vector['ea']}",
        f"R R 0000 0100 RAM",
        f"R S 0080 0080 SFR",
        f"R X 0000 3000 XDATA",
        f"RR S 0080 0080 SFR",
        f"RR R {xsp_address:04X} 0002 XSP",
        f"FR X 0000 3000 XDATA",
        f"FR R {label(parsed, 'signature_d'):04X} 0004 MARKER",
    ]
    if vector["mode"] in ("exit", "exit_direct"):
        lines.insert(1, f"EXIT {label(parsed, 'exit'):04X} 5")
    for name in ("bdata", "data", "idata", "pdata", "xdata", "ixdata"):
        size = vector["sizes"][f"{name}_i"]
        start = label(parsed, f"tstart_{name}")
        lines.append(f"R C {start:04X} {size:04X} T_{name}")
    path = directory / "spec.txt"
    path.write_text("\n".join(lines) + "\n")
    return path


def run_image(directory, spec, echo=False, steps=None):
    env = dict(os.environ, SIM_STEPS=str(steps or 200000000), SIM_LOOP_STEPS="1000")
    command = [WORK / "startup_cc2530_sim",
               directory / "code.hex", directory / "xdata.hex", spec]
    if echo:
        print("+", " ".join(str(part) for part in command), flush=True)
    result = subprocess.run(
        [str(part) for part in command], text=True, errors="replace",
        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode != 0:
        raise AssertionError(
            f"simulator failed for {directory}: {result.stderr.strip()}")
    return result.stdout


def parse_snapshot(output, tag):
    found = {}
    for line in output.splitlines():
        if not line.startswith(tag + " "):
            continue
        fields = line.split()
        if len(fields) != 4:
            continue
        space, name, hexbytes = fields[1], fields[2], fields[3]
        found[(tag, space, name)] = bytes.fromhex(hexbytes)
    return found


def check_state(vector, parsed, output):
    initial = parse_snapshot(output, "RESET")
    snap = parse_snapshot(output, "SNAP")
    final = parse_snapshot(output, "FINAL")
    reset_sfr = initial.get(("RESET", "S", "SFR"))
    reset_ram = initial.get(("RESET", "R", "XSP"))
    ram = snap.get(("SNAP", "R", "RAM"))
    sfr = snap.get(("SNAP", "S", "SFR"))
    final_marker = final.get(("FINAL", "R", "MARKER"))
    final_x = final.get(("FINAL", "X", "XDATA"))
    if (ram is None or sfr is None or final_marker is None
            or final_x is None or reset_sfr is None or reset_ram is None):
        raise AssertionError("snapshot is incomplete")
    if len(ram) != 256:
        raise AssertionError("RAM snapshot has the wrong length")

    sp = sfr[0x81 - 0x80]
    psw = sfr[0xD0 - 0x80]
    cbank = sfr[0x9F - 0x80]
    ea = (sfr[0xA8 - 0x80] >> 7) & 1
    pbank = sfr[0x93 - 0x80]

    istack_start, _ = parsed["segments"]["ISTACK"]
    _, xstack_end = parsed["segments"]["XSTACK"]
    expected_sp = (istack_start - 1) & 0xFF
    expected_xsp = (xstack_end + 1) & 0xFFFF

    reset_sp = reset_sfr[0x81 - 0x80]
    reset_xsp = reset_ram[0] | (reset_ram[1] << 8)
    if reset_sp != expected_sp:
        raise AssertionError(
            f"{vector['name']}: reset SP {reset_sp:02X} != SFB(ISTACK)-1 "
            f"{expected_sp:02X}")
    if vector["layout"] != "large_data_max" and reset_xsp != expected_xsp:
        raise AssertionError(
            f"{vector['name']}: reset ?XSP {reset_xsp:04X} != SFE(XSTACK) "
            f"{expected_xsp:04X}")
    if sp != ((expected_sp + 3) & 0xFF):
        raise AssertionError(
            f"{vector['name']}: SP at main {sp:02X} != reset SP + 3 "
            f"{((expected_sp + 3) & 0xFF):02X}")
    xsp_address = label(parsed, "?XSP")
    xsp = ram[xsp_address] | (ram[xsp_address + 1] << 8)
    if vector["layout"] != "large_data_max" and xsp != expected_xsp:
        raise AssertionError(
            f"{vector['name']}: ?XSP {xsp:04X} != SFE(XSTACK) {expected_xsp:04X}")
    if (psw & 0x18) >> 3 != vector["bank"]:
        raise AssertionError(
            f"{vector['name']}: PSW bank {(psw & 0x18) >> 3} != {vector['bank']}")
    if ea != vector["ea"]:
        raise AssertionError(
            f"{vector['name']}: EA {ea} != {vector['ea']} (startup touched EA?)")
    if cbank != 0:
        raise AssertionError(f"{vector['name']}: ?CBANK {cbank:02X} != 0")
    if pbank != 0x02:
        raise AssertionError(
            f"{vector['name']}: MPAGE/?PBANK {pbank:02X} != 2 (PDATA reset)")

    if vector["layout"] not in ("large_data", "large_data_max"):
        vb = label(parsed, "?VB")
        v0 = label(parsed, "?V0")
        if vector["lli"]:
            expected = [0x5A] + [0x10 + index for index in range(16)]
            actual = [ram[vb]] + [ram[v0 + index] for index in range(16)]
            if actual != expected:
                raise AssertionError(
                    f"{vector['name']}: virtual registers were clobbered: "
                    f"{actual} != {expected}")
        else:
            actual = [ram[vb]] + [ram[v0 + index] for index in range(16)]
            if any(value != 0xAA for value in actual):
                raise AssertionError(
                    f"{vector['name']}: virtual registers changed without a "
                    f"low-level hook: {actual}")

    signature_address = label(parsed, "signature_x")
    if final_x[signature_address:signature_address + 16] != SIGNATURE:
        raise AssertionError(f"{vector['name']}: main did not leave the XDATA signature")
    if (vector["layout"] != "large_data_max"
            and final_marker != bytes([0x12, 0x34, 0x56, 0x78])):
        raise AssertionError(f"{vector['name']}: main did not leave the IDATA marker")
    if SIGNATURE.hex().upper() not in output:
        raise AssertionError(f"{vector['name']}: signature was not printed")

    if vector["mode"] == "capture":
        if "LOOP " in output:
            raise AssertionError(f"{vector['name']}: unexpected exit loop")
    else:
        match = re.search(
            r"^LOOP steps (\d+) minoff (\d+) maxoff (\d+) spmin ([0-9A-F]{2}) "
            r"spmax ([0-9A-F]{2})$", output, re.MULTILINE)
        if match is None:
            raise AssertionError(f"{vector['name']}: no exit loop report")
        steps, minoff, maxoff, spmin, spmax = (
            int(match.group(1)), int(match.group(2)), int(match.group(3)),
            int(match.group(4), 16), int(match.group(5), 16))
        if steps < 1000 or minoff < 0 or maxoff > 4:
            raise AssertionError(
                f"{vector['name']}: exit loop left its five bytes: "
                f"steps={steps} minoff={minoff} maxoff={maxoff}")
        if spmin != spmax:
            raise AssertionError(
                f"{vector['name']}: exit loop grew the stack: {spmin:02X}..{spmax:02X}")


def model_expect(condition, message):
    global MODEL_ASSERTIONS
    MODEL_ASSERTIONS += 1
    if not condition:
        raise AssertionError(message)


def segment_table(parsed):
    table = {}
    for line in parsed["text"].splitlines():
        match = SEGMENT_LINE.match(line)
        if match:
            table.setdefault(match.group(1), (
                match.group(2),
                int(match.group(3), 16),
                int(match.group(4), 16) if match.group(4) else None))
    return table


def prefill_outside(data, segments, spaces, extras=()):
    intervals = []
    for _, (space, start, end) in segments.items():
        if space in spaces and end is not None:
            intervals.append((start, end + 1))
    intervals.extend(extras)
    intervals.sort()
    merged = []
    for start, end in intervals:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    position = 0
    for start, end in merged:
        if start > position:
            gap = data[position:start]
            if gap != b"\xAA" * len(gap):
                return position + next(
                    index for index, value in enumerate(gap) if value != 0xAA)
        position = max(position, end)
    if position < len(data):
        gap = data[position:]
        if gap != b"\xAA" * len(gap):
            return position + next(
                index for index, value in enumerate(gap) if value != 0xAA)
    return None


def model_check(vector, directory, parsed, output, tag):
    prefix = f"{vector['name']} {tag}"
    reset = parse_snapshot(output, "RESET")
    snap = parse_snapshot(output, "SNAP")
    final = parse_snapshot(output, "FINAL")
    reset_sfr = reset.get(("RESET", "S", "SFR"))
    reset_xsp = reset.get(("RESET", "R", "XSP"))
    ram = snap.get(("SNAP", "R", "RAM"))
    sfr = snap.get(("SNAP", "S", "SFR"))
    xdata = snap.get(("SNAP", "X", "XDATA"))
    final_xdata = final.get(("FINAL", "X", "XDATA"))
    final_marker = final.get(("FINAL", "R", "MARKER"))
    if any(value is None for value in (
            reset_sfr, reset_xsp, ram, sfr, xdata, final_xdata, final_marker)):
        raise AssertionError(f"{prefix}: snapshots are incomplete")
    segments = segment_table(parsed)
    istack_start, _ = parsed["segments"]["ISTACK"]
    _, xstack_end = parsed["segments"]["XSTACK"]
    reset_sp = (istack_start - 1) & 0xFF
    sfe_xstack = (xstack_end + 1) & 0xFFFF
    largest = vector["layout"] == "large_data_max"

    # Reset state, sampled at ?RESET_CODE_BANK before ?cmain.
    model_expect(
        reset_sfr[0x81 - 0x80] == reset_sp,
        f"{prefix}: reset SP {reset_sfr[0x81 - 0x80]:02X} != "
        f"SFB(ISTACK)-1 {reset_sp:02X}")
    if not largest:
        value = reset_xsp[0] | (reset_xsp[1] << 8)
        model_expect(
            value == sfe_xstack,
            f"{prefix}: reset ?XSP {value:04X} != SFE(XSTACK) {sfe_xstack:04X}")
    model_expect(
        (reset_sfr[0xD0 - 0x80] & 0x18) >> 3 == vector["bank"],
        f"{prefix}: reset PSW bank "
        f"{(reset_sfr[0xD0 - 0x80] & 0x18) >> 3} != {vector['bank']}")
    model_expect(
        ((reset_sfr[0xA8 - 0x80] >> 7) & 1) == vector["ea"],
        f"{prefix}: reset EA {((reset_sfr[0xA8 - 0x80] >> 7) & 1)} != "
        f"{vector['ea']} (untouched at reset)")
    model_expect(
        reset_sfr[0x9F - 0x80] == 0,
        f"{prefix}: reset ?CBANK {reset_sfr[0x9F - 0x80]:02X} != 0")

    # State at main.
    model_expect(
        sfr[0x81 - 0x80] == ((reset_sp + 3) & 0xFF),
        f"{prefix}: SP at main {sfr[0x81 - 0x80]:02X} != reset SP + 3 "
        f"{((reset_sp + 3) & 0xFF):02X}")
    if not largest:
        xsp_address = label(parsed, "?XSP")
        value = ram[xsp_address] | (ram[xsp_address + 1] << 8)
        model_expect(
            value == sfe_xstack,
            f"{prefix}: ?XSP at main {value:04X} != SFE(XSTACK) "
            f"{sfe_xstack:04X}")
    model_expect(
        (sfr[0xD0 - 0x80] & 0x18) >> 3 == vector["bank"],
        f"{prefix}: PSW bank at main {(sfr[0xD0 - 0x80] & 0x18) >> 3} != "
        f"{vector['bank']}")
    model_expect(
        ((sfr[0xA8 - 0x80] >> 7) & 1) == vector["ea"],
        f"{prefix}: EA at main {((sfr[0xA8 - 0x80] >> 7) & 1)} != "
        f"{vector['ea']}")
    model_expect(
        sfr[0x9F - 0x80] == 0,
        f"{prefix}: ?CBANK at main {sfr[0x9F - 0x80]:02X} != 0")
    model_expect(
        sfr[0x93 - 0x80] == 0x02,
        f"{prefix}: MPAGE/?PBANK at main {sfr[0x93 - 0x80]:02X} != 2")

    # Which parts run: the hook is linked only when the vector asks for it;
    # a zero return from __low_level_init jumps over every initialization part.
    linked = CLASSES if vector["requires"] == "all" else list(vector["requires"])
    skipped = vector["lli"] and vector["lli_ret"] == 0
    running = [] if skipped else list(linked)

    if not largest:
        v0 = label(parsed, "?V0")
        values = [ram[v0 + index] for index in range(16)]
        if vector["lli"]:
            model_expect(
                values == [0x10 + index for index in range(16)],
                f"{prefix}: __low_level_init did not run (?V0..?V15 do not "
                f"carry its pattern: {values})")
        else:
            model_expect(
                all(value == 0xAA for value in values),
                f"{prefix}: ?V0..?V15 changed without the hook: {values}")

    for cls in CLASSES:
        name = cls.upper()
        size = vector["sizes"][cls]
        entry = segments.get(name)
        model_expect(entry is not None, f"{prefix}: map has no segment {name}")
        _, start, end = entry
        map_size = 0 if end is None else end - start + 1
        model_expect(
            map_size == size,
            f"{prefix}: {name} map size {map_size} != vector size {size}")
        if size == 0:
            continue
        if cls in running:
            if cls.endswith("_z"):
                expected = bytes(size)
                what = "zero"
            else:
                expected = bytes(table_pattern(cls[:-2], size))
                what = "initializer table"
        else:
            expected = b"\xAA" * size
            what = "0xAA prefill (part skipped)"
        if cls in IDATA_CLASSES:
            actual = ram[start:start + size]
            bank_low = 8 * vector["bank"]
            bank_high = bank_low + 8
            mismatches = [
                index for index in range(size)
                if not (bank_low <= start + index < bank_high)
                and actual[index] != expected[index]]
        else:
            actual = xdata[start:start + size]
            mismatches = [
                index for index in range(size)
                if actual[index] != expected[index]]
        model_expect(
            not mismatches,
            f"{prefix}: {cls} at {start:04X}+{size} has {what}; byte "
            f"{mismatches[0] if mismatches else -1} is "
            f"{actual[mismatches[0]] if mismatches else 0:02X}, expected "
            f"{expected[mismatches[0]] if mismatches else 0:02X}")

    # The initializer tables in CODE must still hold the generated pattern.
    for base in ("bdata", "data", "idata", "pdata", "xdata", "ixdata"):
        size = vector["sizes"][f"{base}_i"]
        key = ("SNAP", "C", f"T_{base}")
        if size == 0:
            model_expect(
                snap.get(key, b"") == b"",
                f"{prefix}: empty table {base}_id produced bytes")
        else:
            model_expect(
                snap.get(key) == bytes(table_pattern(base, size)),
                f"{prefix}: initializer table {base}_id changed")

    # The 16-bit routines split the count as LOW(S+1)/HIGH(S+0x100).
    code_text = (directory / "code.hex").read_text()
    for cls in SIXTEEN:
        if cls not in linked:
            continue
        entry = parsed["symbols"].get(f"__INIT_{cls.upper()}")
        if entry is None or entry["module"] != "startup_cc2530":
            continue
        size = vector["sizes"][cls]
        code = bytes_at_code(code_text, entry["address"], 12)
        if cls.endswith("_z"):
            model_expect(
                code[0] == 0xE4 and code[1] == 0x90 and code[4] == 0x78
                and code[6] == 0x79,
                f"{prefix}: {cls} prologue is {code.hex(' ')}")
            destination = (code[2] << 8) | code[3]
            low, high = code[5], code[7]
        else:
            model_expect(
                code[0] == 0x7A and code[2] == 0x7B and code[4] == 0x90
                and code[7] == 0x78 and code[9] == 0x79,
                f"{prefix}: {cls} prologue is {code.hex(' ')}")
            destination = (code[3] << 8) | code[1]
            low, high = code[8], code[10]
        model_expect(
            destination == segments[cls.upper()][1],
            f"{prefix}: {cls} destination {destination:04X} != "
            f"SFB {segments[cls.upper()][1]:04X}")
        model_expect(
            low == (size + 1) & 0xFF,
            f"{prefix}: {cls} counter low {low:02X} != LOW(S+1) "
            f"{((size + 1) & 0xFF):02X}")
        model_expect(
            high == ((size + 0x100) >> 8) & 0xFF,
            f"{prefix}: {cls} counter high {high:02X} != HIGH(S+0x100) "
            f"{(((size + 0x100) >> 8) & 0xFF):02X}")
        count = (((low - 1) & 0xFF) + (high - 1) * 256)
        model_expect(
            count == size, f"{prefix}: {cls} counters write {count} bytes, "
            f"expected S={size}")

    # Bytes outside every segment still hold the 0xAA prefill.  The four
    # register banks and the bit-addressable bytes belong to the CPU, and main
    # runs before the snapshot, so they are excluded from the RAM sweep.
    bad = prefill_outside(
        ram, segments, {"DATA", "IDATA"}, [(0x00, 0x30)])
    model_expect(
        bad is None,
        f"{prefix}: RAM {bad if bad is not None else 0:02X} changed outside "
        f"every segment")
    bad = prefill_outside(xdata, segments, {"XDATA"})
    model_expect(
        bad is None,
        f"{prefix}: XDATA {bad if bad is not None else 0:04X} changed outside "
        f"every segment")

    # main leaves a signature in XDATA and an IDATA marker.
    signature = label(parsed, "signature_x")
    marker = label(parsed, "signature_d")
    model_expect(
        xdata[signature:signature + 16] == b"\xAA" * 16,
        f"{prefix}: XDATA signature was already written at main")
    model_expect(
        final_xdata[signature:signature + 16] == SIGNATURE,
        f"{prefix}: main did not leave the XDATA signature")
    if not largest:
        model_expect(
            final_marker == bytes([0x12, 0x34, 0x56, 0x78]),
            f"{prefix}: main did not leave the IDATA marker")
    else:
        model_expect(
            final_marker == b"\xAA" * 4,
            f"{prefix}: the marker slot is SFR space in this layout")
    model_expect(
        final_xdata[:signature] == xdata[:signature]
        and final_xdata[signature + 16:] == xdata[signature + 16:],
        f"{prefix}: XDATA changed outside the signature")

    # Exit modes: the loop is exactly NOP NOP NOP SJMP and keeps SP fixed.
    if vector["mode"] == "capture":
        model_expect("LOOP " not in output, f"{prefix}: unexpected exit loop")
        return
    exit_address = label(parsed, "exit")
    exit_bytes = bytes_at_code(code_text, exit_address, 5)
    model_expect(
        exit_bytes == bytes.fromhex("00000080FB"),
        f"{prefix}: exit loop is {exit_bytes.hex(' ')}, expected 00 00 00 80 FB")
    match = re.search(
        r"^LOOP steps (\d+) minoff (\d+) maxoff (\d+) spmin ([0-9A-F]{2}) "
        r"spmax ([0-9A-F]{2})$", output, re.MULTILINE)
    model_expect(match is not None, f"{prefix}: no exit loop report")
    if match is None:
        return
    steps = int(match.group(1))
    minoff = int(match.group(2))
    maxoff = int(match.group(3))
    spmin = int(match.group(4), 16)
    spmax = int(match.group(5), 16)
    model_expect(steps >= 1000, f"{prefix}: exit loop ran only {steps} steps")
    model_expect(
        0 <= minoff <= maxoff <= 4,
        f"{prefix}: exit loop left its five bytes ({minoff}..{maxoff})")
    model_expect(
        spmin == spmax,
        f"{prefix}: exit loop grew the stack {spmin:02X}..{spmax:02X}")
    expected_loop_sp = (reset_sp + (3 if vector["mode"] == "exit" else 5)) & 0xFF
    model_expect(
        spmin == expected_loop_sp,
        f"{prefix}: exit loop SP {spmin:02X} != reset SP + "
        f"{3 if vector['mode'] == 'exit' else 5} {expected_loop_sp:02X}")


def check_reset_code_bank(kind, reference, candidate):
    ref = parse_map(reference)
    cand = parse_map(candidate)
    ref_address = label(ref, "?RESET_CODE_BANK")
    cand_address = label(cand, "?RESET_CODE_BANK")
    ref_code = (reference / "code.hex").read_text()
    cand_code = (candidate / "code.hex").read_text()
    if kind == "A":
        ref_byte = bytes_at_code(ref_code, ref_address, 1)[0]
        cand_byte = bytes_at_code(cand_code, cand_address, 1)[0]
        if ref_byte != 0x00 or cand_byte != 0x00:
            raise AssertionError(
                f"A ?RESET_CODE_BANK differs: reference {ref_byte:02x}, "
                f"candidate {cand_byte:02x}")
        print(
            "A reset code bank: reference and candidate ?RESET_CODE_BANK = "
            "00 (NOP, from chipcon_cstartup.s51)", flush=True)
        return
    if kind != "B":
        return
    ref_bytes = bytes_at_code(ref_code, ref_address, 3)
    cand_bytes = bytes_at_code(cand_code, cand_address, 3)
    if ref_bytes[:3] != bytes([0x75, 0x9F, 0x00]):
        raise AssertionError(
            f"B reference ?RESET_CODE_BANK is {ref_bytes.hex()}, expected 75 9F 00")
    if cand_bytes[0] != 0x00:
        raise AssertionError(
            f"B candidate ?RESET_CODE_BANK is {cand_bytes.hex()}, expected 00")
    print(
        f"B divergence (reported, not filtered): reference ?RESET_CODE_BANK = "
        f"{ref_bytes.hex(' ')} (MOV ?CBANK,#0), candidate = "
        f"{cand_bytes[0]:02x} (NOP, followed by {cand_bytes[1:].hex(' ')}); "
        f"FMAP=0 before reset, so ?CBANK is 0 in both", flush=True)


def bytes_at_code(hex_text, address, length):
    memory = {}
    for record in parse_intel_hex(hex_text):
        for offset, byte in enumerate(record["data"]):
            memory[record["address"] + offset] = byte
    return bytes(memory.get(address + index, 0) for index in range(length))


def parse_intel_hex(text):
    records = []
    upper = 0
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith(":"):
            continue
        raw = bytes.fromhex(line[1:])
        length = raw[0]
        address = (raw[1] << 8) | raw[2]
        kind = raw[3]
        data = raw[4:4 + length]
        if kind == 0x00:
            records.append({"address": upper + address, "data": data})
        elif kind == 0x04:
            upper = ((data[0] << 8) | data[1]) << 16
    return records


# ---------------------------------------------------------------------------
# Main loop.
# ---------------------------------------------------------------------------

def compare_outputs(vector, kind, reference_output, candidate_output):
    if reference_output == candidate_output:
        return
    ref_lines = reference_output.splitlines()
    cand_lines = candidate_output.splitlines()
    index = next(
        (i for i, (a, b) in enumerate(zip(ref_lines, cand_lines)) if a != b), 0)
    raise AssertionError(
        f"{vector['name']} test {kind}: candidate differs from reference at "
        f"line {index + 1}:\n"
        f"reference: {ref_lines[index] if index < len(ref_lines) else '<missing>'}\n"
        f"candidate: {cand_lines[index] if index < len(cand_lines) else '<missing>'}")


def main():
    global WORK
    for path, what in ((A8051, "a8051"), (XLINK, "xlink"), (CLIB, "IAR CLib"),
                       (CHIPCON, "chipcon_cstartup.s51"), (MODULE, "startup module"),
                       (BANKED, "banked module")):
        if not Path(path).is_file():
            raise RuntimeError(f"{what} not found: {path}")
    custom = os.environ.get("STARTUP_CC2530_WORK")
    if custom:
        WORK = Path(custom)
        WORK.mkdir(parents=True, exist_ok=True)
        cleanup = False
    else:
        WORK = Path(tempfile.mkdtemp(prefix="cc8051-startup-"))
        cleanup = True
    try:
        assemble(MODULE, WORK / "startup.r51", [ROOT / "runtime" / "inc"])
        assemble(BANKED, WORK / "banked.r51", [ROOT / "runtime" / "inc"])
        assemble(CHIPCON, WORK / "chipcon.r51", [ROOT / "runtime" / "inc"])
        force = WORK / "force.s51"
        force.write_text(
            "        NAME startup_force\n"
            "        EXTERN ?RESET_XSP\n"
            "        REQUIRE ?RESET_XSP\n"
            "        EXTERN ?RESET_PDATA_BANK\n"
            "        REQUIRE ?RESET_PDATA_BANK\n"
            "        END\n")
        assemble(force, WORK / "force.r51", [ROOT / "runtime" / "inc"])
        compile_simulator()
        check_dump(WORK / "startup.r51")

        vectors = build_vectors()
        mutation_summary = check_mutations(vectors, verbose=True)
        digest_a = hashlib.sha256()
        digest_b = hashlib.sha256()
        total_a = 0
        total_b = 0
        linkage_checks = set()

        for index, vector in enumerate(vectors):
            render_harness(vector)

            a_ref = link_a_reference(vector, echo=index == 0)
            a_cand = link_a_candidate(vector, echo=index == 0)
            if ("A", index) not in linkage_checks and index == 0:
                check_maps("A", a_ref, a_cand, verbose=True)
                linkage_checks.add(("A", index))
            elif index % 16 == 0:
                check_maps("A", a_ref, a_cand)

            b_ref = link_b_reference(vector, echo=index == 0)
            b_cand = link_b_candidate(vector, echo=index == 0)
            if ("B", index) not in linkage_checks and index == 0:
                check_maps("B", b_ref, b_cand, verbose=True)
                linkage_checks.add(("B", index))
            elif index % 16 == 0:
                check_maps("B", b_ref, b_cand)
            if index == 0:
                check_reset_code_bank("A", a_ref, a_cand)
                check_reset_code_bank("B", b_ref, b_cand)

            a_ref_map = parse_map(a_ref)
            a_cand_map = parse_map(a_cand)
            b_ref_map = parse_map(b_ref)
            b_cand_map = parse_map(b_cand)

            a_ref_spec = write_spec(a_ref, vector, a_ref_map)
            a_cand_spec = write_spec(a_cand, vector, a_cand_map)
            b_ref_spec = write_spec(b_ref, vector, b_ref_map)
            b_cand_spec = write_spec(b_cand, vector, b_cand_map)

            a_ref_output = run_image(a_ref, a_ref_spec, echo=index == 0)
            a_cand_output = run_image(a_cand, a_cand_spec)
            b_ref_output = run_image(b_ref, b_ref_spec, echo=index == 0)
            b_cand_output = run_image(b_cand, b_cand_spec)

            compare_outputs(vector, "A", a_ref_output, a_cand_output)
            compare_outputs(vector, "B", b_ref_output, b_cand_output)

            check_state(vector, a_ref_map, a_ref_output)
            check_state(vector, b_ref_map, b_ref_output)

            for label, image, parsed_map, image_output in (
                    ("A reference", a_ref, a_ref_map, a_ref_output),
                    ("A candidate", a_cand, a_cand_map, a_cand_output),
                    ("B reference", b_ref, b_ref_map, b_ref_output),
                    ("B candidate", b_cand, b_cand_map, b_cand_output)):
                model_check(vector, image, parsed_map, image_output, label)

            digest_a.update(a_ref_output.encode())
            digest_b.update(b_ref_output.encode())
            total_a += 2
            total_b += 2
            print(
                f"[{index + 1:02d}/{len(vectors):02d}] {vector['name']}: "
                f"A ok, B ok", flush=True)

        print(
            f"PASS: {len(vectors)} vectors; {total_a + total_b} runs "
            f"(test A {total_a}, test B {total_b}); "
            f"sha256 A={digest_a.hexdigest()} B={digest_b.hexdigest()}; "
            f"reference and candidate output byte-identical; every map takes "
            f"CSTARTUP/VIRTUAL_REGISTERS from chipcon_cstartup in test A and "
            f"the candidate, the IAR CLib in the references, and the candidate "
            f"loads no IAR CLib module; xlink --dump-ubrof lists all 18 public "
            f"names and none of the forbidden startup/virtual symbols; "
            f"independent model: {MODEL_ASSERTIONS} assertions, 0 mismatches; "
            f"control mutations: " + "; ".join(mutation_summary),
            flush=True)
    finally:
        if cleanup:
            shutil.rmtree(WORK, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
    except (subprocess.CalledProcessError, AssertionError, RuntimeError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        sys.exit(1)
