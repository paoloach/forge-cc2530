#!/usr/bin/env python3
"""True differential test for the four C string routines of the free runtime.

The two linked images share only the harness.  They differ in *which
definitions* of memset, strcpy, strcat and strlen are linked:

  reference  = harness + IAR CLib cl-pli-blxd-1e16x01.r51
               (the four entry points are the IAR CLib library modules
                ?memset, ?strcpy, ?strcat, ?strlen; no free string object)
  candidate  = harness + production-compiled runtime/src/string.c
               + runtime/lib/clib-pli-blxd.r51 (free support modules only)

The map of each image is checked entry point by entry point, not merely for
the presence of a library: see check_map_ownership().

For every vector the test checks, independently against a Python model:

  * the destination and source windows (600 prefill bytes before/around and
    after the call), return value in R2:R3, and explicit guard bytes;
  * ABI-required post-call equality for the C xdata_reentrant convention:
    R6, R7, ?V0..?V15, ?VB, SP, ?XSP, EA, PSW.RS1/RS0 and the 8 IDATA guard
    bytes below SP.  These fields are derived from ?BANKED_ENTER_XDATA /
    ?BANKED_LEAVE_XDATA (runtime/src/banked_cc2530.s51) and from the call
    sites emitted by icc8051, not from the reference implementation.

Raw post-call records of the two images are compared field by field and any
differences are reported per function.  They are *not* made a pass criterion:
A, PSW flags, R0-R5, B and DPTR are caller-clobbered and two lawful C
implementations may differ there.

The header runtime/inc/clib/string.h declares plain pointers; with
--data_model=large those are 2-byte __xdata pointers.  The test therefore
exercises XDATA buffers only.  CODE destinations are not a supported pointer
class for these prototypes, and overlapping strcpy/strcat buffers are
undefined per C89 and excluded from the defined pass domain.

Exit status: 0 when the defined differential passes, non-zero otherwise.
The separate PSW.RS1/RS0 != 0 probe prints a known out-of-contract divergence
(compiler-generated bank-0 scratch) with a minimal reproducer but does not
change the module or the exit status of the defined C ABI test.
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
ICC8051 = Path(os.environ.get("ICC8051", "/tmp/cc8051-baseline-tools/icc8051/release/icc8051"))
A8051 = Path(os.environ.get("ICC8051_A8051", "/tmp/cc8051-baseline-tools/a8051/release/a8051"))
XLINK = Path(os.environ.get("EXEC_XLINK", ROOT / "xlink" / "app" / "target" / "release" / "xlink"))
CLIB = Path(os.environ.get("EXEC_CLIB") or Path(__file__).resolve().parents[3] / "8051/lib/clib/cl-pli-blxd-1e16x01.r51")
RUNTIME_LIB = ROOT / "runtime" / "lib" / "clib-pli-blxd.r51"
STRING_SRC = ROOT / "runtime" / "src" / "string.c"
TEMPLATE = TESTS / "string_test.s51"
SIM_SRC = TESTS / "string_sim.rs"

PRODUCTION_FLAGS = [
    "--code_model", "banked", "--data_model", "large",
    "--calling_convention", "xdata_reentrant", "--core=plain",
    "--dptr=16,1", "--place_constants=data_rom", "--nr_virtual_regs", "16",
    "-Ohz", "-e",
]

# The harness prints two 600-byte windows, 34 bytes of machine state and the
# 8-byte IDATA stack guard.  The windows are large enough for a 256 + 256
# strcat plus its terminator and guards.
WINDOW = 600
STATE = 34
STACK_WINDOW = 8
RECORD = 2 * WINDOW + STATE + STACK_WINDOW
LINE_CHARS = RECORD * 2
CHUNK = 70
CHUNK_LIMIT = 195_000
RANDOM_VECTORS = int(os.environ.get("STRING_TEST_RANDOM", "2000"))
MASK = (1 << 64) - 1
SEED = 0x5A17C0DE12345678

LENGTHS = [0, 1, 2, 3, 15, 16, 17, 127, 128, 254, 255, 256, 257, 511]
DLENS = [0, 1, 2, 3, 15, 16, 127, 128, 254, 255, 256]
EDGES = [0x0000, 0x0008, 0xFF00, 0xFFE8, 0xFFF8, 0xFFFF]
DST_BASES = [0x2000, 0x2400, 0x2800, 0x2C00, 0x3000, 0x3400, 0x3800]
SRC_BASES = [0x4000, 0x4400, 0x4800, 0x4C00, 0x5000,
             0x5400, 0x5800, 0x5C00, 0x6000, 0x6400, 0x6800, 0x6C00]
SP_VALUES = [0xB8, 0xC0, 0xC8, 0xD0, 0xD8, 0xE0]
XSP_VALUES = [0x0800, 0x0C00, 0x1000, 0x6F00, 0x6F20, 0x6F40,
              0x6F60, 0x6F80, 0x6FA0, 0x6FC0, 0x6FE0, 0x6FF0]
# First eight entries have PSW.RS1:RS0 = 00; the second eight select bank 1.
PSW_TABLE = [0xE4, 0x64, 0xE0, 0x60, 0x84, 0x04, 0x80, 0x00,
             0xEC, 0x6C, 0xE8, 0x68, 0xF4, 0x74, 0xFC, 0x7C]

VF_FUNC, VF_CLO, VF_CHI, VF_VAL, VF_DLEN, VF_SEED = 0, 1, 2, 3, 4, 5
VF_DSTL, VF_DSTH, VF_SRCL, VF_SRCH = 6, 7, 8, 9
VF_PSWI, VF_EA = 10, 11
VF_R0, VF_B, VF_SP, VF_XSPL, VF_XSPH, VF_VB, VF_V = 12, 20, 21, 22, 23, 24, 25
VF_DLENH = 41

VECTOR_SIZE = 42
FUNC_NAMES = ["memset", "strcpy", "strcat", "strlen"]
SUPPORT_MODULES = [
    "long_compare", "long_addsub", "long_logic", "xload_xstore",
    "short_div_shift", "long_mul_div", "move_long8", "switch_dispatch",
    "banked_cc2530", "xdata_stack", "startup_cc2530",
]
ADDRESS_LABELS = ["vectors", "scratch", "ret_memset", "ret_strcpy",
                  "ret_strcat", "ret_strlen", "?V0", "?VB", "?XSP",
                  "?RESET_CODE_BANK"]

SYMBOL_LINE = re.compile(r"^\s+([?A-Za-z_][?A-Za-z0-9_]*)\s+([0-9A-Fa-f]{8})(?:\s|$)")
MODULE_LINE = re.compile(r"^\s+(PROGRAM|LIBRARY) MODULE, NAME : (\S+)\s*$")
FILE_LINE = re.compile(r"^\s+FILE NAME : (.+?)\s*$")
SCOName = re.compile(r"t_scoped_name\s+\S+\s+<01 '([^']*)'")
SDef = re.compile(r"t_symbol_def2\s+\S+\s+([0-9A-F]+)\s+([0-9A-F]+)\s+([0-9A-F]+)\s+([0-9A-F]+)\s")


def run(command, **kwargs):
    print("+", " ".join(str(part) for part in command), flush=True)
    subprocess.run([str(part) for part in command], check=True, **kwargs)


class Rng:
    def __init__(self, seed):
        self.state = seed & MASK

    def word(self):
        self.state = (self.state + 0x9E3779B97F4A7C15) & MASK
        z = self.state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK
        return (z ^ (z >> 31)) & MASK

    def byte(self):
        return self.word() & 0xFF

    def below(self, n):
        return self.word() % n

    def pick(self, seq):
        return seq[self.below(len(seq))]


def vector(func, count, value=0, dlen=0, seed=0, dst=0x2000, src=0x4000,
           pswi=0, ea=1, rng=None, sp=None, xsp=None, vb=None,
           regs=None, vregs=None):
    data = [0] * VECTOR_SIZE
    data[VF_FUNC] = func
    data[VF_CLO] = count & 0xFF
    data[VF_CHI] = (count >> 8) & 0xFF
    data[VF_VAL] = value & 0xFF
    data[VF_DLEN] = dlen & 0xFF
    data[VF_DLENH] = (dlen >> 8) & 0xFF
    data[VF_SEED] = seed & 0xFF
    data[VF_DSTL] = dst & 0xFF
    data[VF_DSTH] = (dst >> 8) & 0xFF
    data[VF_SRCL] = src & 0xFF
    data[VF_SRCH] = (src >> 8) & 0xFF
    data[VF_PSWI] = pswi & 0x0F
    data[VF_EA] = 1 if ea else 0
    if regs is None:
        if rng is None:
            regs = [0x10 + i for i in range(8)]
        else:
            regs = [rng.byte() for _ in range(8)]
    for i in range(8):
        data[VF_R0 + i] = regs[i] & 0xFF
    data[VF_B] = (rng.byte() if rng is not None else 0x5A)
    data[VF_SP] = sp if sp is not None else (SP_VALUES[0] if rng is None else rng.pick(SP_VALUES))
    xsp = xsp if xsp is not None else (XSP_VALUES[0] if rng is None else rng.pick(XSP_VALUES))
    data[VF_XSPL] = xsp & 0xFF
    data[VF_XSPH] = (xsp >> 8) & 0xFF
    data[VF_VB] = vb if vb is not None else (0x11 if rng is None else rng.byte())
    if vregs is None:
        vregs = [0x30 + i for i in range(16)] if rng is None else [rng.byte() for _ in range(16)]
    for i in range(16):
        data[VF_V + i] = vregs[i] & 0xFF
    return data


def data_count(data):
    return data[VF_CLO] | (data[VF_CHI] << 8)


def data_dlen(data):
    return data[VF_DLEN] | (data[VF_DLENH] << 8)


def data_dst(data):
    return data[VF_DSTL] | (data[VF_DSTH] << 8)


def data_src(data):
    return data[VF_SRCL] | (data[VF_SRCH] << 8)


def data_xsp(data):
    return data[VF_XSPL] | (data[VF_XSPH] << 8)


def window(base):
    return [(base - 8 + i) & 0xFFFF for i in range(WINDOW)]


def frame(xsp):
    return [(xsp - 1 - i) & 0xFFFF for i in range(32)]


def pair_safe(dst, src, xsp):
    dst_set = set(window(dst))
    src_set = set(window(src))
    if dst_set & src_set:
        return False
    forbidden = {0x7000, 0x7001, 0x7002} | set(range(0x7200, 0x7200 + 42)) | set(frame(xsp))
    return not (dst_set & forbidden) and not (src_set & forbidden)


def prefill_byte(index, seed):
    return (index & 0xFF) ^ (seed & 0xFF)


def source_char(seed, index):
    return 0x80 | ((seed + index * 0x1D) & 0x7F)


def destination_char(seed, index):
    return 0x80 | ((seed + 0x5A + index * 0x1B) & 0x7F)


def initial_memory(data):
    func, seed = data[VF_FUNC], data[VF_SEED]
    count = data_count(data)
    dlen = data_dlen(data)
    dst, src = data_dst(data), data_src(data)
    memory = {}

    def put(address, value):
        memory[address & 0xFFFF] = value & 0xFF

    for i in range(WINDOW):
        put(dst - 8 + i, prefill_byte(i, seed))
    for i in range(WINDOW):
        put(src - 8 + i, prefill_byte(i, seed))

    if func == 2:
        for i in range(dlen):
            put(dst + i, destination_char(seed, i))
        put(dst + dlen, 0)
    if func != 0:
        for i in range(count):
            put(src + i, source_char(seed, i))
        put(src + count, 0)
    return memory


def scan_end(memory, start, limit=70000):
    index = 0
    while index <= limit:
        if memory.get((start + index) & 0xFFFF, 0) == 0:
            return index, True
        index += 1
    return index, False


def simulate(data, limit=70000):
    """Return (dst_window, src_window, result, terminates, last_index)."""
    func, seed = data[VF_FUNC], data[VF_SEED]
    count = data_count(data)
    value = data[VF_VAL]
    dst, src = data_dst(data), data_src(data)
    memory = initial_memory(data)

    def get(address):
        return memory.get(address & 0xFFFF, 0)

    def put(address, byte):
        memory[address & 0xFFFF] = byte & 0xFF

    terminates = True
    last_index = 0
    if func == 0:
        for i in range(count):
            put(dst + i, value)
        last_index = max(0, count - 1)
        result = dst
    elif func == 1:
        index = 0
        while True:
            if index > limit:
                terminates = False
                break
            byte = get(src + index)
            put(dst + index, byte)
            last_index = index
            index += 1
            if byte == 0:
                break
        result = dst
    elif func == 2:
        end, found = scan_end(memory, dst, limit)
        last_index = end
        if found:
            index = 0
            while True:
                if index > limit:
                    terminates = False
                    break
                byte = get(src + index)
                put(dst + end + index, byte)
                last_index = end + index
                index += 1
                if byte == 0:
                    break
        else:
            terminates = False
        result = dst
    else:
        result = count

    dst_window = bytes(get(dst - 8 + i) for i in range(WINDOW))
    src_window = bytes(get(src - 8 + i) for i in range(WINDOW))
    return dst_window, src_window, result, terminates, last_index


def usable(data, limit=70000):
    if not pair_safe(data_dst(data), data_src(data), data_xsp(data)):
        return False
    _, _, _, terminates, last_index = simulate(data, limit)
    if not terminates:
        return False
    return last_index <= WINDOW - 9


def make_directed():
    vectors = []
    sequence = 0

    def add(func, count, dlen=0, dst=0x2000, src=0x4000, value=0,
            pswi=None, ea=None, sp=None, xsp=None):
        nonlocal sequence
        if pswi is None:
            pswi = sequence % 8
        if ea is None:
            ea = (sequence // 8) % 2
        if sp is None:
            sp = SP_VALUES[sequence % len(SP_VALUES)]
        if xsp is None:
            xsp = XSP_VALUES[sequence % len(XSP_VALUES)]
        data = vector(func, count, value, dlen, (0x11 * (sequence + 1) + 0x37) & 0xFF,
                      dst, src, pswi=pswi, ea=ea,
                      regs=[(0x31 * (i + 1) + sequence) & 0xFF for i in range(8)],
                      sp=sp, xsp=xsp, vb=(0x5B + sequence) & 0xFF,
                      vregs=[(0x17 * (i + 1) + sequence) & 0xFF for i in range(16)])
        if not pair_safe(dst, src, xsp):
            return False
        if not usable(data):
            for candidate in range(256):
                data[VF_SEED] = candidate
                if usable(data):
                    break
            else:
                return False
        vectors.append(data)
        sequence += 1
        return True

    # memset: count boundaries, all byte values at the interesting counts.
    for index, length in enumerate(LENGTHS):
        dst = DST_BASES[index % len(DST_BASES)]
        src = SRC_BASES[index % len(SRC_BASES)]
        for value in (0x00, 0xFF, 0xAA, 0x5A):
            add(0, length, 0, dst, src, value)

    # strlen and strcpy: source length boundaries.
    for func in (1, 3):
        for index, length in enumerate(LENGTHS):
            dst = DST_BASES[index % len(DST_BASES)]
            src = SRC_BASES[(index + 3) % len(SRC_BASES)]
            add(func, length, 0, dst, src)

    # strcat: destination and source length boundaries; total <= 512 so the
    # terminator and the 8-byte guard fit in the printed 600-byte window.
    for dlen in DLENS:
        for slen in LENGTHS:
            if dlen + slen > 512:
                continue
            dst = DST_BASES[(dlen + slen) % len(DST_BASES)]
            src = SRC_BASES[(dlen * 3 + slen) % len(SRC_BASES)]
            add(2, slen, dlen, dst, src)

    # Address edges, including wrap-around of a 600-byte window.
    edge_pairs = [
        (0x2000, 0xFF00), (0xFF00, 0x2000),
        (0x0008, 0x4000), (0x4000, 0x0008),
        (0x6C00, 0x0008), (0x0008, 0x6C00),
        (0x2000, 0x0008), (0x0008, 0x2000),
        (0xFF00, 0x4000), (0x4000, 0xFF00),
    ]
    for func in range(4):
        for index, (dst, src) in enumerate(edge_pairs):
            length = (16 if func != 2 else 1)
            add(func, length, 0 if func != 2 else 1, dst, src, 0xA5)

    # EA and every PSW flag combination whose RS bits are 00 (the C ABI's
    # bank-0 call context).  pswi 8..15 are the out-of-contract bank probe.
    for func in range(4):
        for pswi in range(8):
            for ea in (0, 1):
                dst = 0x2800 + func * 0x80
                src = 0x4800 + func * 0x80
                add(func, 3, 1 if func == 2 else 0, dst, src, 0xC7,
                    pswi=pswi, ea=ea)

    # SP and XSP sweep.  pair_safe() rejects windows that would collide with
    # the xdata frame or with the fixed scratch/output area.
    for func in range(4):
        for sp in SP_VALUES:
            for xsp in XSP_VALUES:
                dst = 0x2C00 + func * 0x40
                src = 0x5800 + func * 0x40
                add(func, 5, 1 if func == 2 else 0, dst, src, 0x33,
                    sp=sp, xsp=xsp)

    return vectors


def make_random(count=RANDOM_VECTORS):
    rng = Rng(SEED)
    vectors = []
    attempts = 0
    while len(vectors) < count and attempts < count * 40:
        attempts += 1
        func = rng.below(4)
        length = rng.pick(LENGTHS)
        if func == 2:
            maximum = min(256, 512 - length)
            dlen = rng.below(maximum + 1)
        else:
            dlen = 0
        if rng.below(6) == 0:
            dst = rng.pick(EDGES)
        else:
            dst = rng.pick(DST_BASES)
        if rng.below(6) == 0:
            src = rng.pick(EDGES)
        else:
            src = rng.pick(SRC_BASES)
        data = vector(func, length, rng.byte(), dlen, rng.byte(), dst, src,
                      pswi=rng.below(8), ea=rng.below(2), rng=rng)
        if not pair_safe(dst, src, data_xsp(data)):
            # Fall back to a known-disjoint pair, keeping the random SP/XSP
            # and register state, so the vector remains useful.
            dst, src = 0x2000 + rng.below(8) * 0x200, 0x4000 + rng.below(12) * 0x400
            data[VF_DSTL], data[VF_DSTH] = dst & 0xFF, dst >> 8
            data[VF_SRCL], data[VF_SRCH] = src & 0xFF, src >> 8
            if not pair_safe(dst, src, data_xsp(data)):
                continue
        if not usable(data):
            continue
        vectors.append(data)
    return vectors


def chunks(items, size):
    return [items[index:index + size] for index in range(0, len(items), size)]


def include_text(items):
    return "".join("        DB " + ", ".join(f"0x{byte:02X}" for byte in item) + "\n"
                   for item in items)


def harness_source(items):
    text = TEMPLATE.read_text()
    text = text.replace("@@COUNT_LO@@", str(len(items) & 0xFF))
    text = text.replace("@@COUNT_HI@@", str((len(items) >> 8) & 0xFF))
    return text


def assemble(source, output, include_dirs):
    command = [A8051, source, "-S", "-D__CORE__=1", "-D__CODE_MODEL__=2",
               "-D__DATA_MODEL__=2", "-D__CALLING_CONVENTION__=4",
               "-D__NUMBER_OF_DPTRS__=1"]
    for directory in include_dirs:
        command.append(f"-I{directory}")
    command += ["-o", output]
    run(command)


def compile_string(source, output):
    command = [ICC8051, source, "--silent",
               "-I", ROOT / "runtime" / "inc",
               "-I", ROOT / "runtime" / "inc" / "clib"] + PRODUCTION_FLAGS + ["-o", output]
    env = dict(os.environ, ICC8051_A8051=str(A8051))
    run(command, env=env)


def placements():
    return [
        "-Z(CODE)RCODE=0x0000-0x27FF",
        "-Z(CODE)CSTART=0x2800-0x2FFF",
        "-Z(CODE)NEAR_CODE=0x3000-0x37FF",
        "-Z(CODE)BANK_RELAYS=0x3800-0x3FFF",
        "-Z(CODE)BANKED_CODE=0x4000-0x77FF",
        "-Z(DATA)VREG=0x20",
        "-Z(IDATA)TEST_I=0x34",
        "-Z(IDATA)IOVERLAY=0x50-0x6F",
        "-Z(DATA)DOVERLAY=0x50-0x6F",
        "-Z(IDATA)ISTACK=0xA0-0xBF",
        "-Z(XDATA)TEST_X=0x7200",
    ]


def link(directory, harness, string_object, library, reference):
    directory.mkdir(parents=True, exist_ok=True)
    command = [XLINK, harness]
    if string_object is not None:
        command.append(string_object)
    command += ["-C", library, "-s", "test_entry", "-D?CBANK=0x9F"]
    if reference:
        command += ["-e?BCALL_FF=?BCALL", "-e?BRET_FF=?BRET",
                    "-e?BDISPATCH_FF=?BDISPATCH"]
    command += placements() + [
        "-o", directory / "test.d51",
        "-Ointel-extended,(CODE)=" + str(directory / "code.hex"),
        "-Ointel-extended,(XDATA)=" + str(directory / "xdata.hex"),
        "-l", directory / "test.map",
    ]
    run(command)
    return directory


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
                memory[(base + address + index) & 0xFFFF] = byte
        elif kind == 1:
            break
        elif kind == 2:
            base = (int.from_bytes(data, "big") << 4) & 0xFFFF
        elif kind == 4:
            base = (int.from_bytes(data, "big") << 16) & 0xFFFF
    return memory


def map_symbols(path):
    symbols = {}
    for line in Path(path).read_text(errors="replace").splitlines():
        match = SYMBOL_LINE.match(line)
        if match:
            symbols.setdefault(match.group(1), int(match.group(2), 16))
    return symbols


def map_text(path):
    return Path(path).read_text(errors="replace")


def map_modules(text):
    names = []
    files = []
    for line in text.splitlines():
        module = MODULE_LINE.match(line)
        if module:
            names.append((module.group(1), module.group(2)))
        file_match = FILE_LINE.match(line)
        if file_match:
            files.append(file_match.group(1))
    return names, files


def map_definitions(path):
    """Map each defined entry name to (kind, module, file, address)."""
    definitions = {}
    current_file = None
    current_kind = None
    current_module = None
    for line in Path(path).read_text(errors="replace").splitlines():
        file_match = FILE_LINE.match(line)
        if file_match:
            current_file = file_match.group(1)
            continue
        module = MODULE_LINE.match(line)
        if module:
            current_kind, current_module = module.group(1), module.group(2)
            continue
        symbol = SYMBOL_LINE.match(line)
        if symbol and current_module:
            definitions.setdefault(symbol.group(1), []).append(
                (current_kind, current_module, current_file, int(symbol.group(2), 16)))
    return definitions


def ubrof_references(path):
    dump = subprocess.check_output([XLINK, "--dump-ubrof", path], text=True)
    names = []
    for line in dump.splitlines():
        match = SCOName.search(line)
        if match:
            names.append(match.group(1))
    references = []
    for line in dump.splitlines():
        match = SDef.search(line)
        if not match:
            continue
        kind = int(match.group(1), 16)
        if kind != 5:
            continue
        name_index = int(match.group(4), 16)
        if name_index >= len(names):
            raise AssertionError(f"dump name index {name_index} out of range")
        references.append(names[name_index])
    return references


def parse_record(line):
    raw = bytes.fromhex(line)
    if len(raw) != RECORD:
        raise AssertionError(f"record is {len(raw)} bytes, expected {RECORD}")
    dst_window = raw[0:WINDOW]
    src_window = raw[WINDOW:2 * WINDOW]
    state = raw[2 * WINDOW:2 * WINDOW + STATE]
    idata = raw[2 * WINDOW + STATE:]
    fields = {
        "a": state[0], "psw": state[1],
        "r0": state[2], "r1": state[3], "r2": state[4], "r3": state[5],
        "r4": state[6], "r5": state[7], "r6": state[8], "r7": state[9],
        "b": state[10], "dpl": state[11], "dph": state[12], "sp": state[13],
        "xspl": state[14], "xsph": state[15], "vb": state[16],
        "v": list(state[17:33]), "ea": state[33],
    }
    return dst_window, src_window, fields, idata


def state_items(fields):
    for name in ("a", "psw", "r0", "r1", "r2", "r3", "r4", "r5",
                 "r6", "r7", "b", "dpl", "dph", "sp", "xspl", "xsph",
                 "vb", "ea"):
        yield name, fields[name]
    for index, value in enumerate(fields["v"]):
        yield f"v{index}", value


FIELD_LABELS = {
    "a": "A", "psw": "PSW", "r0": "R0", "r1": "R1", "r2": "R2", "r3": "R3",
    "r4": "R4", "r5": "R5", "r6": "R6", "r7": "R7", "b": "B", "dpl": "DPL",
    "dph": "DPH", "sp": "SP", "xspl": "XSPL", "xsph": "XSPH", "vb": "VB",
    "ea": "EA",
}
FIELD_LABELS.update({f"v{i}": f"?V{i}" for i in range(16)})


def expected_idata_guard(data):
    seed = data[VF_SEED]
    sp = data[VF_SP]
    return bytes((seed + (address - 0xB0) * 0x1B) & 0xFF
                 for address in range(sp - STACK_WINDOW, sp))


def check_defined(data, line, want, tag):
    dst_window, src_window, fields, idata = parse_record(line)
    want_dst, want_src, want_result, terminates, last_index = want
    if not terminates:
        raise AssertionError(f"{tag}: call does not terminate in the model")
    if last_index > WINDOW - 9:
        raise AssertionError(f"{tag}: result leaves the printed window")
    if dst_window != want_dst:
        for index, (got, expected) in enumerate(zip(dst_window, want_dst)):
            if got != expected:
                raise AssertionError(
                    f"{tag}: {FUNC_NAMES[data[VF_FUNC]]} destination window byte "
                    f"{index} is {got:02X}, expected {expected:02X} (vector {data})")
    if src_window != want_src:
        for index, (got, expected) in enumerate(zip(src_window, want_src)):
            if got != expected:
                raise AssertionError(
                    f"{tag}: {FUNC_NAMES[data[VF_FUNC]]} source window byte "
                    f"{index} is {got:02X}, expected {expected:02X} (vector {data})")
    got_result = fields["r2"] | (fields["r3"] << 8)
    if got_result != want_result:
        raise AssertionError(
            f"{tag}: {FUNC_NAMES[data[VF_FUNC]]} return value is {got_result:04X}, "
            f"expected {want_result:04X} (vector {data})")
    if len(idata) != STACK_WINDOW:
        raise AssertionError(f"{tag}: IDATA window is {len(idata)} bytes")
    return dst_window, src_window, fields, idata


def check_abi(data, fields, idata, tag):
    func = data[VF_FUNC]
    regs = list(data[VF_R0:VF_R0 + 8])
    vregs = list(data[VF_V:VF_V + 16])
    if func == 0:
        # The harness stages memset's size_t count through ?V0/?V1 before the
        # call (?PUSH_XSTACK_I_TWO), so those are the callee's entry values.
        vregs[0] = data[VF_CLO]
        vregs[1] = data[VF_CHI]
    sp = data[VF_SP]
    xsp = data_xsp(data)
    expected_xsp = xsp - (2 if func == 0 else 0)
    expected_bank = PSW_TABLE[data[VF_PSWI] & 0x0F] & 0x18
    checks = [
        ("R6", fields["r6"], regs[6]),
        ("R7", fields["r7"], regs[7]),
        ("?VB", fields["vb"], data[VF_VB]),
        ("SP", fields["sp"], sp),
        ("?XSP", fields["xspl"] | (fields["xsph"] << 8), expected_xsp),
        ("EA", fields["ea"], data[VF_EA]),
        ("PSW.RS", fields["psw"] & 0x18, expected_bank),
    ]
    for name, got, expected in checks:
        if got != expected:
            raise AssertionError(
                f"{tag}: ABI field {name} is {got:02X}, expected {expected:02X} "
                f"({FUNC_NAMES[func]}, vector {data})")
    for index, expected in enumerate(vregs):
        if fields["v"][index] != expected:
            raise AssertionError(
                f"{tag}: ABI field ?V{index} is {fields['v'][index]:02X}, "
                f"expected {expected:02X} ({FUNC_NAMES[func]}, vector {data})")
    expected_idata = expected_idata_guard(data)
    if idata != expected_idata:
        raise AssertionError(
            f"{tag}: IDATA guard below SP is {idata.hex()}, expected "
            f"{expected_idata.hex()} ({FUNC_NAMES[func]}, vector {data})")


def check_guards(data, dst_window, src_window):
    """Explicit check of the bytes outside the function's defined writes."""
    func = data[VF_FUNC]
    count = data_count(data)
    dlen = data_dlen(data)
    seed = data[VF_SEED]
    dst_prefill = bytes(prefill_byte(i, seed) for i in range(WINDOW))
    src_prefill = dst_prefill
    if func == 0:
        dst_end = 8 + count
        src_end = WINDOW
    elif func == 1:
        dst_end = 8 + count + 1
        src_end = 8 + count + 1
    elif func == 2:
        dst_end = 8 + dlen + count + 1
        src_end = 8 + count + 1
    else:
        dst_end = 0
        src_end = 8 + count + 1
    if dst_window[:8] != dst_prefill[:8]:
        raise AssertionError(f"{FUNC_NAMES[func]}: destination leading guard changed")
    if dst_window[dst_end:] != dst_prefill[dst_end:]:
        raise AssertionError(f"{FUNC_NAMES[func]}: destination trailing guard changed")
    if src_window[:8] != src_prefill[:8]:
        raise AssertionError(f"{FUNC_NAMES[func]}: source leading guard changed")
    if src_window[src_end:] != src_prefill[src_end:]:
        raise AssertionError(f"{FUNC_NAMES[func]}: source trailing guard changed")


def check_map_ownership(candidate_map, reference_map, candidate_object):
    candidate_text = map_text(candidate_map)
    reference_text = map_text(reference_map)
    candidate_defs = map_definitions(candidate_map)
    reference_defs = map_definitions(reference_map)

    if "cl-pli-blxd-1e16x01" in candidate_text:
        raise AssertionError("candidate map mentions cl-pli-blxd-1e16x01")
    if "cl-pli-blxd-1e16x01" not in reference_text:
        raise AssertionError("reference map does not mention cl-pli-blxd-1e16x01")
    if str(RUNTIME_LIB) in reference_text or "clib-pli-blxd.r51" in reference_text:
        raise AssertionError("reference map loads our runtime library")
    if "cl-pli-blxd-1e16x01" in candidate_text:
        raise AssertionError("candidate map loads the IAR CLib")
    if "clib-pli-blxd.r51" not in candidate_text:
        raise AssertionError("candidate map does not load our runtime library")
    # The reference must not contain the free string object at all.
    if str(candidate_object) in reference_text:
        raise AssertionError("reference map names the free string object")
    if re.search(r"^\s*PROGRAM MODULE, NAME : string\s*$", reference_text, re.M):
        raise AssertionError("reference map loads a free string program module")

    expected_reference_modules = {
        "memset": "?memset", "strcpy": "?strcpy",
        "strcat": "?strcat", "strlen": "?strlen",
    }
    for symbol, module_name in expected_reference_modules.items():
        entries = reference_defs.get(symbol, [])
        if len(entries) != 1:
            raise AssertionError(f"reference map defines {symbol} {len(entries)} times")
        kind, module, file, address = entries[0]
        if kind != "LIBRARY" or module != module_name:
            raise AssertionError(
                f"reference {symbol} comes from {kind} {module}, expected "
                f"LIBRARY {module_name}")
        if "cl-pli-blxd-1e16x01" not in file:
            raise AssertionError(f"reference {symbol} file is {file}, not the IAR CLib")
        entries = candidate_defs.get(symbol, [])
        if len(entries) != 1:
            raise AssertionError(f"candidate map defines {symbol} {len(entries)} times")
        kind, module, file, address = entries[0]
        if kind != "PROGRAM" or module != "string":
            raise AssertionError(
                f"candidate {symbol} comes from {kind} {module}, expected "
                f"PROGRAM string")
        if str(candidate_object) not in file and Path(file).name != Path(candidate_object).name:
            raise AssertionError(
                f"candidate {symbol} file is {file}, not the production string object")

    # The support routines differ by design: reference uses the IAR CLib
    # modules, candidate uses our runtime library.  Check the file that owns
    # each loaded module, not only the module kind/name.
    reference_modules, _ = map_modules(reference_text)
    candidate_modules, _ = map_modules(candidate_text)
    def module_file(text, wanted):
        current = None
        for line in text.splitlines():
            file_match = FILE_LINE.match(line)
            if file_match:
                current = file_match.group(1)
                continue
            module = MODULE_LINE.match(line)
            if module and module.group(2) == wanted:
                return current
        return None
    if module_file(reference_text, "?BANKED_ENTER_XDATA") is None:
        raise AssertionError("reference map lacks the IAR ?BANKED_ENTER_XDATA module")
    if "cl-pli-blxd-1e16x01" not in module_file(reference_text, "?BANKED_ENTER_XDATA"):
        raise AssertionError("reference ?BANKED_ENTER_XDATA is not from the IAR CLib")
    banked_file = module_file(candidate_text, "banked_cc2530")
    if banked_file is None:
        raise AssertionError("candidate map lacks the free banked_cc2530 module")
    if "clib-pli-blxd.r51" not in banked_file:
        raise AssertionError("candidate banked_cc2530 is not from our runtime library")
    for kind, name in reference_modules:
        if kind == "PROGRAM" and name in SUPPORT_MODULES:
            raise AssertionError(f"reference map loads our runtime module {name}")
    for symbol in ("memset", "strcpy", "strcat", "strlen"):
        entries = candidate_defs.get(symbol, [])
        if len(entries) != 1 or entries[0][1] != "string":
            raise AssertionError(
                f"candidate {symbol} is not owned by the production string program module")

    for symbol in ("memset", "strcpy", "strcat", "strlen"):
        if symbol not in candidate_text:
            raise AssertionError(f"candidate map lacks {symbol}")

    references = ubrof_references(candidate_object)
    expected = ["?V0", "?V1", "?V2", "?V3", "?V4",
                "?BANKED_ENTER_XDATA", "?BANKED_LEAVE_XDATA",
                "?BDISPATCH", "?XSTACK_DISP0_8"]
    if references != expected:
        raise AssertionError(f"string object references {references}, expected {expected}")
    return references


def check_addresses(candidate_map, reference_map, first_vector, code):
    candidate_symbols = map_symbols(candidate_map)
    reference_symbols = map_symbols(reference_map)
    missing = [name for name in ADDRESS_LABELS if name not in candidate_symbols]
    if missing:
        raise AssertionError("candidate map lacks harness labels: " + ", ".join(missing))
    missing = [name for name in ADDRESS_LABELS if name not in reference_symbols]
    if missing:
        raise AssertionError("reference map lacks harness labels: " + ", ".join(missing))
    for name in ADDRESS_LABELS:
        if candidate_symbols[name] != reference_symbols[name]:
            raise AssertionError(
                f"harness label {name} differs: candidate "
                f"{candidate_symbols[name]:04X}, reference {reference_symbols[name]:04X}")
    vectors_address = candidate_symbols["vectors"]
    try:
        raw = bytes(code[vectors_address + index] for index in range(VECTOR_SIZE))
    except KeyError as error:
        raise AssertionError(f"first vector is not in the CODE image: {error}")
    if list(raw) != first_vector:
        raise AssertionError("CODE bytes at the map address of vectors are not the first vector")
    scratch = candidate_symbols["scratch"]
    if scratch != 0x7200:
        raise AssertionError(f"scratch is at {scratch:04X}, expected 0x7200")
    if candidate_symbols["?XSP"] != candidate_symbols["?VB"] + 1:
        raise AssertionError("?XSP and ?VB are not adjacent in VREG")
    returns = [candidate_symbols[name] for name in
               ("ret_memset", "ret_strcpy", "ret_strcat", "ret_strlen")]
    if len(set(returns)) != len(returns):
        raise AssertionError("return labels are not distinct")
    for address in returns:
        if not (0 <= address < 0x8000):
            raise AssertionError(f"return label outside the harness near code: {address:04X}")
    return candidate_symbols


def run_sim(executable, directory):
    env = dict(os.environ, SIM_STEPS="100000000")
    output = subprocess.check_output(
        [str(executable), str(directory / "code.hex"), str(directory / "xdata.hex")],
        env=env, text=True)
    if len(output) >= 200_000:
        raise AssertionError(f"{directory.name}: simulator output {len(output)} bytes "
                             "exceeds the 200000 byte cap")
    return output


def run_capture(executable, directory, steps):
    env = dict(os.environ, SIM_STEPS=str(steps))
    process = subprocess.run(
        [str(executable), str(directory / "code.hex"), str(directory / "xdata.hex")],
        env=env, text=True, capture_output=True)
    return process.returncode, process.stdout, process.stderr


def mutation_test(work, string_object, executable):
    directory = work / "mutation"
    directory.mkdir()
    mutated_source = directory / "string_mut.c"
    text = STRING_SRC.read_text()
    needle = "    *out++ = (unsigned char)value;"
    if needle not in text:
        raise AssertionError("mutation point not found in string.c")
    mutated_source.write_text(text.replace(needle,
                                           "    *out++ = (unsigned char)(value ^ 0x5A);"))
    mutated_object = directory / "string_mut.r51"
    compile_string(mutated_source, mutated_object)

    items = []
    for value in (0x00, 0xAA, 0xFF):
        items.append(vector(0, 7, value, 0, 0x40 + len(items), 0x2000, 0x4000))
    items.append(vector(1, 5, 0, 0, 0x51, 0x2100, 0x4100))
    items.append(vector(2, 5, 0, 2, 0x52, 0x2200, 0x4200))
    items.append(vector(3, 7, 0, 0, 0x53, 0x2300, 0x4300))

    (directory / "string_vectors.inc").write_text(include_text(items))
    harness = directory / "harness.s51"
    harness.write_text(harness_source(items))
    harness_object = directory / "harness.r51"
    assemble(harness, harness_object, [directory, ROOT / "runtime" / "inc"])

    reference = link(directory / "reference", harness_object, None, CLIB, True)
    candidate = link(directory / "candidate", harness_object, string_object, RUNTIME_LIB, False)
    mutated = link(directory / "mutated", harness_object, mutated_object, RUNTIME_LIB, False)

    reference_output = run_sim(executable, reference)
    candidate_output = run_sim(executable, candidate)
    mutated_output = run_sim(executable, mutated)

    reference_records = reference_output.rstrip("\n").split("\n")
    candidate_records = candidate_output.rstrip("\n").split("\n")
    mutated_records = mutated_output.rstrip("\n").split("\n")

    # The unmutated candidate must still pass the Python oracle.
    for index, (data, line) in enumerate(zip(items, candidate_records)):
        check_defined(data, line, simulate(data), f"mutation control vector {index}")

    # The result/guard oracle must catch the mutant's wrong bytes.
    caught = 0
    for index, (data, line) in enumerate(zip(items, mutated_records)):
        try:
            check_defined(data, line, simulate(data), f"mutant vector {index}")
        except AssertionError:
            caught += 1
    if caught == 0:
        raise AssertionError("mutation produced no wrong result detectable by the oracle")

    differences = sum(1 for left, right in zip(reference_records, mutated_records)
                      if left != right)
    if differences == 0:
        raise AssertionError("mutation produced no differing record against the reference")

    mutated_defs = map_definitions(mutated / "test.map")
    entries = mutated_defs.get("memset", [])
    if len(entries) != 1:
        raise AssertionError("mutated map does not define memset once")
    kind, module, file, address = entries[0]
    if kind != "PROGRAM" or module != "string_mut":
        raise AssertionError(
            f"mutated memset comes from {kind} {module}, expected PROGRAM string_mut")
    if str(mutated_object) not in file and Path(file).name != Path(mutated_object).name:
        raise AssertionError(f"mutated map file {file} is not the mutant object")
    print(f"mutation: memset writes value ^ 0x5A; oracle caught {caught}/{len(items)} "
          f"vectors; {differences}/{len(items)} raw records differ from the reference; "
          f"map ownership memset -> PROGRAM string_mut ({Path(file).name})")
    return "memset *out++ = (unsigned char)value -> (unsigned char)(value ^ 0x5A)"


def minimal_vector_text(data):
    return (f"func={FUNC_NAMES[data[VF_FUNC]]} count={data_count(data)} "
            f"dlen={data_dlen(data)} value=0x{data[VF_VAL]:02X} "
            f"dst=0x{data_dst(data):04X} src=0x{data_src(data):04X} "
            f"psw=0x{PSW_TABLE[data[VF_PSWI] & 0x0F]:02X} (RS=1) "
            f"sp=0x{data[VF_SP]:02X} xsp=0x{data_xsp(data):04X}")


def bank_probe(work, string_object, executable):
    """Out-of-contract PSW.RS1/RS0 probe with a minimal reproducer.

    The C ABI call sites produced by icc8051 run with PSW.RS1:RS0 = 00 and the
    compiler renames virtual registers to bank-0 direct addresses.  The IAR
    CLib routines are handwritten and bank independent.  This probe records
    the resulting divergence but is not part of the defined C ABI pass domain.
    """
    verdicts = []
    failures = []
    for func in range(4):
        directory = work / f"bankprobe{func}"
        directory.mkdir()
        data = vector(func, 3, 0xAA, 1 if func == 2 else 0, 0x48 + func,
                      0x2400, 0x4400, pswi=8, ea=1,
                      regs=[0x10 + i for i in range(8)],
                      sp=0xC8, xsp=0x1000, vb=0x11,
                      vregs=[0x30 + i for i in range(16)])
        if not pair_safe(data_dst(data), data_src(data), data_xsp(data)):
            raise AssertionError("bank probe vector collides with harness memory")
        (directory / "string_vectors.inc").write_text(include_text([data]))
        harness = directory / "harness.s51"
        harness.write_text(harness_source([data]))
        harness_object = directory / "harness.r51"
        assemble(harness, harness_object, [directory, ROOT / "runtime" / "inc"])

        reference = link(directory / "clib", harness_object, None, CLIB, True)
        reference_output = run_sim(executable, reference)
        reference_record = reference_output.rstrip("\n").split("\n")
        if len(reference_record) != 1:
            raise AssertionError("IAR CLib bank probe produced the wrong record count")
        want = simulate(data)
        _, _, ref_fields, ref_idata = check_defined(
            data, reference_record[0], want, f"bank probe reference {FUNC_NAMES[func]}")
        check_abi(data, ref_fields, ref_idata, f"bank probe reference {FUNC_NAMES[func]}")

        candidate = link(directory / "candidate", harness_object, string_object,
                         RUNTIME_LIB, False)
        code, out, err = run_capture(executable, candidate, 5_000_000)
        if code != 0:
            if "did not stop" in err:
                verdicts.append(f"{FUNC_NAMES[func]}: does not terminate")
                failures.append((data, f"{FUNC_NAMES[func]} does not terminate"))
            else:
                raise AssertionError(f"bank probe {FUNC_NAMES[func]} failed: {err.strip()}")
            continue
        candidate_records = out.rstrip("\n").split("\n")
        if len(candidate_records) != 1:
            raise AssertionError("candidate bank probe produced the wrong record count")
        try:
            cand_dst, cand_src, cand_fields, cand_idata = check_defined(
                data, candidate_records[0], want, f"bank probe candidate {FUNC_NAMES[func]}")
        except AssertionError as error:
            verdicts.append(f"{FUNC_NAMES[func]}: defined result differs")
            failures.append((data, str(error)))
            continue
        check_abi(data, cand_fields, cand_idata, f"bank probe candidate {FUNC_NAMES[func]}")
        ref_items = dict(state_items(ref_fields))
        cand_items = dict(state_items(cand_fields))
        diffs = [FIELD_LABELS[name] for name, value in ref_items.items()
                 if cand_items[name] != value]
        if diffs:
            verdicts.append(f"{FUNC_NAMES[func]}: defined result matches, raw "
                            f"{'/'.join(diffs)} differ")
        else:
            verdicts.append(f"{FUNC_NAMES[func]}: matches the IAR CLib")
    print("BANK PROBE (PSW.RS1:RS0 = 01, non-empty operations): " + "; ".join(verdicts))
    if not failures:
        print("BANK PROBE: no defined-result divergence found")
        return None
    for data, detail in failures:
        print("BANK PROBE reproducer: " + minimal_vector_text(data))
        print("  " + detail.splitlines()[0])
    print("BANK PROBE ROOT CAUSE: the compiled routines store pointer/count locals "
          "in DATA 0x00..0x07 (bank 0) and update them with MOV Rn,A, while "
          "icc8051 call sites run with PSW.RS=00; IAR CLib is bank independent. "
          "This is outside the defined C ABI call context; no module change made.")
    return "; ".join(verdicts)


def main():
    if not CLIB.is_file():
        raise RuntimeError(f"IAR CLib not found: {CLIB}")
    if not RUNTIME_LIB.is_file():
        raise RuntimeError(f"runtime library not found: {RUNTIME_LIB}")
    work_env = os.environ.get("STRING_TEST_WORK")
    if work_env:
        work = Path(work_env)
        if work.exists():
            shutil.rmtree(work)
        work.mkdir(parents=True)
        keep = True
    else:
        work = Path(tempfile.mkdtemp(prefix="string-test-", dir="/tmp"))
        keep = False
    print(f"work directory: {work}", flush=True)

    try:
        string_object = work / "string.r51"
        compile_string(STRING_SRC, string_object)
        executable = work / "string_sim"
        run(["rustc", "--edition", "2021", "-O", SIM_SRC, "-o", executable])

        directed = make_directed()
        random = make_random()
        vectors = directed + random
        print(f"vectors: {len(directed)} directed + {len(random)} random = {len(vectors)}")

        reference_hasher = hashlib.sha256()
        candidate_hasher = hashlib.sha256()
        defined_hasher = hashlib.sha256()
        raw_diff = {name: {} for name in FUNC_NAMES}
        raw_equal = {name: 0 for name in FUNC_NAMES}
        counts = {name: 0 for name in FUNC_NAMES}
        compared_records = 0
        first = True
        symbols = None
        references = None
        for number, chunk in enumerate(chunks(vectors, CHUNK)):
            directory = work / f"chunk{number:03d}"
            directory.mkdir()
            (directory / "string_vectors.inc").write_text(include_text(chunk))
            harness = directory / "harness.s51"
            harness.write_text(harness_source(chunk))
            harness_object = directory / "harness.r51"
            assemble(harness, harness_object, [directory, ROOT / "runtime" / "inc"])

            reference = link(directory / "reference", harness_object, None, CLIB, True)
            candidate = link(directory / "candidate", harness_object, string_object,
                             RUNTIME_LIB, False)
            reference_output = run_sim(executable, reference)
            candidate_output = run_sim(executable, candidate)
            reference_records = reference_output.rstrip("\n").split("\n")
            candidate_records = candidate_output.rstrip("\n").split("\n")
            if len(reference_records) != len(chunk):
                raise AssertionError(
                    f"chunk {number}: {len(reference_records)} reference records for "
                    f"{len(chunk)} vectors")
            if len(candidate_records) != len(chunk):
                raise AssertionError(
                    f"chunk {number}: {len(candidate_records)} candidate records for "
                    f"{len(chunk)} vectors")

            for index, (data, reference_line, candidate_line) in enumerate(
                    zip(chunk, reference_records, candidate_records)):
                want = simulate(data)
                ref_dst, ref_src, ref_fields, ref_idata = check_defined(
                    data, reference_line, want, f"chunk {number} vector {index} reference")
                cand_dst, cand_src, cand_fields, cand_idata = check_defined(
                    data, candidate_line, want, f"chunk {number} vector {index} candidate")
                check_abi(data, ref_fields, ref_idata,
                          f"chunk {number} vector {index} reference")
                check_abi(data, cand_fields, cand_idata,
                          f"chunk {number} vector {index} candidate")
                check_guards(data, ref_dst, ref_src)
                check_guards(data, cand_dst, cand_src)
                want_result = want[2]
                defined_hasher.update(ref_dst)
                defined_hasher.update(ref_src)
                defined_hasher.update(want_result.to_bytes(2, "little"))

                name = FUNC_NAMES[data[VF_FUNC]]
                counts[name] += 1
                ref_items = dict(state_items(ref_fields))
                cand_items = dict(state_items(cand_fields))
                if ref_items == cand_items:
                    raw_equal[name] += 1
                for field, ref_value in ref_items.items():
                    if cand_items[field] != ref_value:
                        entry = raw_diff[name].setdefault(field, [0, None])
                        entry[0] += 1
                        if entry[1] is None:
                            entry[1] = (ref_value, cand_items[field], index)

            reference_hasher.update(reference_output.encode())
            candidate_hasher.update(candidate_output.encode())
            compared_records += len(chunk)
            print(f"chunk {number}: {len(chunk)} records OK", flush=True)

            if first:
                code = read_hex(candidate / "code.hex")
                references = check_map_ownership(candidate / "test.map",
                                                 reference / "test.map", string_object)
                symbols = check_addresses(candidate / "test.map", reference / "test.map",
                                          chunk[0], code)
                first = False

        print("string object references: " + ", ".join(references))
        print("VREG layout from map: ?V0=%04X ?VB=%04X ?XSP=%04X ?RESET_CODE_BANK=%04X"
              % (symbols["?V0"], symbols["?VB"], symbols["?XSP"],
                 symbols["?RESET_CODE_BANK"]))

        print("defined-result oracle: every reference and candidate record matches "
              "the Python model (destination window, source window, R2:R3 result, "
              "guard bytes)")
        print("ABI-required equality asserted for both images: R6, R7, "
              "?V0..?V15, ?VB, SP, ?XSP, EA, PSW.RS1:RS0, 8-byte IDATA guard")
        print("raw post-call record differences between candidate and reference "
              "(informational; caller-clobbered fields):")
        for name in FUNC_NAMES:
            equal = raw_equal[name]
            total = counts[name]
            if equal == total:
                print(f"  {name}: {total}/{total} complete states identical")
                continue
            fields = []
            for field in ("a", "psw", "r0", "r1", "r2", "r3", "r4", "r5",
                          "r6", "r7", "b", "dpl", "dph", "sp", "xspl", "xsph",
                          "vb", "ea") + tuple(f"v{i}" for i in range(16)):
                if field in raw_diff[name]:
                    count, sample = raw_diff[name][field]
                    ref_value, cand_value, index = sample
                    fields.append(f"{FIELD_LABELS[field]}={count}/{total} "
                                  f"(e.g. {ref_value:02X}!={cand_value:02X} at {index})")
            print(f"  {name}: {equal}/{total} complete states identical; "
                  + ", ".join(fields))
        mutation = mutation_test(work, string_object, executable)
        bank_defect = bank_probe(work, string_object, executable)

        print(f"PASS: {len(directed)} directed + {len(random)} random vectors; "
              f"{compared_records} records; {compared_records} defined-result "
              f"comparisons per image; defined-result sha256 "
              f"{defined_hasher.hexdigest()}; reference raw sha256 "
              f"{reference_hasher.hexdigest()}; candidate raw sha256 "
              f"{candidate_hasher.hexdigest()}")
        print(f"mutation applied: {mutation}")
        if bank_defect:
            print(f"out-of-contract bank probe: {bank_defect}")
        if keep:
            print(f"work directory kept: {work}")
        return 0
    finally:
        if not keep:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
