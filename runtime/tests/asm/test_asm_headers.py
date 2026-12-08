#!/usr/bin/env python3
"""Differential check of the assembler headers of runtime/inc.

The three assembler modules of the GenericApp build are assembled for the
three configurations with ``runtime/inc`` as the toolchain include directory,
and the objects are compared with the ones obtained from the reference IAR
include tree:

  * ``runtime/inc/iar_common.h``  -- the name the assembler sources include;
  * ``runtime/inc/ach_check_symbols.h`` and ``runtime/inc/ach_cfi.h`` -- the
    two headers it pulls in.

What is compared is the UBROF record dump of every object, normalised only
for the assembler wall-clock timestamp and for the module CRC that covers it
(``test_clib_headers.object_signature``).  Everything else -- segments, code,
symbols, call frame information, the diagnostic texts the assembler embeds --
is compared verbatim.  A diagnostic that the baseline does not have, or an
error on either side, is a failure.

When the objects built with the reference toolchain are available
(``~/baseline-iar/<config>/objects``) they are compared as well:
that is the end-to-end check, because those objects were produced from the
real IAR headers.

The check is skipped, loudly, when the assembler, Z-Stack or the IAR include
tree is missing; ``--strict`` turns a skip into a failure.

Environment (all optional, defaults shown):

  ICC8051_A8051  /tmp/cc8051-baseline-tools/a8051/release/a8051
  ZSTACK_ROOT    ~/Z-Stack 3.0.2
  IAR_INC        <repo>/8051/inc
  BANKED_SUPPORT <IAR_INC>/../src/lib/iar_banked_code_support.s51
  RUNTIME_INC    <repo>/runtime/inc
  BASELINE_DIR   ~/baseline-iar
  WORKDIR        a temporary directory

Usage:
    python3 runtime/tests/asm/test_asm_headers.py [--strict]
"""

import argparse
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
CLIB_TEST_DIR = os.path.join(REPO, "runtime", "tests", "clib")

sys.path.insert(0, CLIB_TEST_DIR)
try:
    import test_clib_headers as T
except ImportError:  # pragma: no cover - the clib test is part of the repo
    sys.stderr.write("cannot import %s\n"
                     % os.path.join(CLIB_TEST_DIR, "test_clib_headers.py"))
    raise SystemExit(2)

A8051 = T.A8051
ZSTACK_ROOT = T.ZSTACK_ROOT
IAR_INC = T.IAR_INC
RUNTIME_INC = os.environ.get("RUNTIME_INC") or os.path.join(
    REPO, "runtime", "inc")
BANKED_SUPPORT = os.environ.get("BANKED_SUPPORT") or os.path.normpath(
    os.path.join(IAR_INC, "..", "src", "lib", "iar_banked_code_support.s51"))
BASELINE_DIR = os.environ.get("BASELINE_DIR") or os.path.expanduser("~/baseline-iar")

CONFIGS = ("CoordinatorEB", "RouterEB", "EndDeviceEB")

# The options genericapp-cmake/CMakeLists.txt passes to a8051.  They do not
# depend on the configuration, which is why the three configurations assemble
# the same three modules with the same options.
ASM_DEFINES = [
    "-D__CORE__=1",
    "-D__CODE_MODEL__=2",
    "-D__DATA_MODEL__=2",
    "-D__CALLING_CONVENTION__=4",
    "-D__NUMBER_OF_DPTRS__=1",
]

# Option sets that runtime/inc refuses on purpose.  The value is a fragment of
# the diagnostic the header is expected to produce.
REJECTED = [
    (["-D__NUMBER_OF_DPTRS__=2"], "only one data pointer"),
    (["-D__CORE__=2"], "only the plain 8051 core"),
    (["-D__CODE_MODEL__=3"], "three byte return address"),
    (["-D__EXTENDED_STACK__"], "__EXTENDED_STACK__ is not described"),
    (["-D__EXTENDED_DPTR__"], "__EXTENDED_DPTR__ is not described"),
]

failures = []
skipped = []


def fail(msg):
    failures.append(msg)
    print("  FAIL: " + msg)


def ok(msg):
    print("  ok:   " + msg)


def info(msg):
    print("  info: " + msg)


def skip(msg, strict):
    skipped.append(msg)
    print("  SKIPPED: " + msg)
    if strict:
        failures.append("skipped: " + msg)


# --------------------------------------------------------------------------
# helpers

def asm_sources():
    """The ASM_SOURCES list of genericapp-cmake/CMakeLists.txt."""
    prj = os.path.join(ZSTACK_ROOT, "Projects", "zstack")
    c = os.path.join(ZSTACK_ROOT, "Components")
    return [
        ("OSAL_Math", os.path.join(c, "osal", "mcu", "cc2530",
                                   "OSAL_Math.s51")),
        ("chipcon_cstartup", os.path.join(prj, "ZMain", "TI2530DB",
                                          "chipcon_cstartup.s51")),
        ("iar_banked_code_support", BANKED_SUPPORT),
    ]


def assemble(src, inc_root, obj, extra_defines=None):
    """Assemble one module.  Returns (diagnostics, object signature)."""
    for path in (obj,):
        if os.path.exists(path):
            os.remove(path)
    cmd = [A8051, src, "-S"]
    cmd += ASM_DEFINES if extra_defines is None else extra_defines
    for inc in T.zstack_includes(inc_root):
        cmd.append("-I" + inc)
    cmd += ["-o", obj]
    p = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    out = (p.stdout or "") + (p.stderr or "")
    diags = [ln.strip() for ln in out.splitlines() if ln.strip()]
    return p.returncode, diags, T.object_signature(obj)


def baseline_object(cfg, name):
    path = os.path.join(BASELINE_DIR, cfg, "objects", name + ".r51")
    return T.object_signature(path) if os.path.isfile(path) else None


def first_difference(a, b):
    for index, (x, y) in enumerate(zip(a.splitlines(), b.splitlines())):
        if x != y:
            return index + 1, x, y
    return None, "", ""


# --------------------------------------------------------------------------

def check_guards(work):
    """The headers must refuse what they do not describe."""
    print("guards")
    src = dict(asm_sources())["chipcon_cstartup"]
    obj = os.path.join(work, "guard.r51")
    for defines, needle in REJECTED:
        rc, diags, _ = assemble(src, RUNTIME_INC, obj, defines)
        text = "\n".join(diags)
        if rc == 0:
            fail("options %s were accepted, expected a refusal" % defines)
        elif needle not in text:
            fail("options %s: no diagnostic mentioning %r" % (defines, needle))
        else:
            ok("options %s refused (%s)" % (defines, needle))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--strict", action="store_true",
                        help="treat a skipped check as a failure")
    args = parser.parse_args()

    print("a8051     : %s" % A8051)
    print("zstack    : %s" % ZSTACK_ROOT)
    print("iar inc   : %s" % IAR_INC)
    print("ours      : %s" % RUNTIME_INC)
    print("banked    : %s" % BANKED_SUPPORT)
    print("baseline  : %s" % BASELINE_DIR)
    print()

    print("environment")
    if not os.path.exists(A8051):
        skip("a8051 not found at %s (set ICC8051_A8051)" % A8051, args.strict)
    if not os.path.isdir(ZSTACK_ROOT):
        skip("no Z-Stack tree at %s (set ZSTACK_ROOT)" % ZSTACK_ROOT,
             args.strict)
    if not os.path.isdir(IAR_INC):
        skip("no IAR include tree at %s (set IAR_INC)" % IAR_INC, args.strict)
    if not os.path.isfile(os.path.join(RUNTIME_INC, "iar_common.h")):
        skip("no iar_common.h in %s (set RUNTIME_INC)" % RUNTIME_INC,
             args.strict)
    if not os.path.isfile(os.path.join(IAR_INC, "iar_cfi.h")):
        skip("no iar_cfi.h in %s: nothing to compare against" % IAR_INC,
             args.strict)
    if skipped:
        return 2 if args.strict else 0

    srcs = asm_sources()
    missing = [p for _, p in srcs if not os.path.isfile(p)]
    if missing:
        for path in missing:
            if path == BANKED_SUPPORT:
                skip("no banked call support source at %s (set "
                     "BANKED_SUPPORT)" % BANKED_SUPPORT, args.strict)
            else:
                fail("missing Z-Stack source: %s" % path)
        if failures:
            return 1
        if skipped:
            return 2 if args.strict else 0
    ok("%d assembler modules found" % len(srcs))

    for header in ("ach_check_symbols.h", "ach_cfi.h"):
        ours = os.path.join(RUNTIME_INC, header)
        if not os.path.isfile(ours):
            fail("our include root has no %s" % header)
            return 1
    info("our headers: %s" % ", ".join(
        "%s (%d bytes)" % (h, os.path.getsize(os.path.join(RUNTIME_INC, h)))
        for h in ("iar_common.h", "ach_check_symbols.h", "ach_cfi.h")))

    work = os.environ.get("WORKDIR") or tempfile.mkdtemp(prefix="asm-test-")
    os.makedirs(work, exist_ok=True)
    print("workdir   : %s" % work)
    print()

    units = 0
    same_as_iar = 0
    same_as_baseline = 0
    baseline_seen = 0
    new_diags = []
    errors = []
    diffs = []

    for cfg in CONFIGS:
        for name, src in srcs:
            units += 1
            key = (cfg, name)
            obj_ours = os.path.join(work, "%s-%s-ours.r51" % (cfg, name))
            obj_iar = os.path.join(work, "%s-%s-iar.r51" % (cfg, name))
            rc_ours, d_ours, s_ours = assemble(src, RUNTIME_INC, obj_ours)
            rc_iar, d_iar, s_iar = assemble(src, IAR_INC, obj_iar)
            for side, rc, diags in (("ours", rc_ours, d_ours),
                                    ("iar", rc_iar, d_iar)):
                if rc != 0:
                    errors.append((key, side, "exit code %d" % rc))
                for line in diags:
                    if "Error" in line:
                        errors.append((key, side, line))
            extra = [ln for ln in d_ours if ln not in set(d_iar)]
            if extra:
                new_diags.append((key, extra))
            if s_ours is None or s_iar is None:
                fail("%s/%s: no object on one of the two sides" % key)
                continue
            if s_ours == s_iar:
                same_as_iar += 1
            else:
                # The only volatile part of an object is the assembler
                # timestamp, already normalised; a second run tells a real
                # difference from an artefact of the run.
                _, _, s_ours2 = assemble(src, RUNTIME_INC, obj_ours)
                _, _, s_iar2 = assemble(src, IAR_INC, obj_iar)
                if s_ours2 == s_iar2:
                    same_as_iar += 1
                    info("%s/%s: objects differed on the first run and "
                         "matched on the second" % key)
                else:
                    line, x, y = first_difference(s_ours, s_iar)
                    diffs.append((key, line, x, y))
                    stem = os.path.join(work, "objdiff-%s-%s" % key)
                    for suffix, text in ((".ours", s_ours), (".iar", s_iar)):
                        with open(stem + suffix, "w") as fh:
                            fh.write(text)
                    info("%s/%s: dumps written to %s.ours / %s.iar"
                         % (key + (stem, stem)))

            s_base = baseline_object(cfg, name)
            if s_base is None:
                continue
            baseline_seen += 1
            if s_ours == s_base:
                same_as_baseline += 1
            else:
                line, x, y = first_difference(s_ours, s_base)
                fail("%s/%s: object differs from the baseline build at "
                     "record line %s\n        ours: %s\n        base: %s"
                     % (key + (line, x, y)))

    print()
    print("units assembled            : %d (%d modules x %d configurations)"
          % (units, len(srcs), len(CONFIGS)))
    print("objects equal to the IAR   : %d / %d" % (same_as_iar, units))
    print("objects equal to baseline  : %d / %d (baseline objects found: %d)"
          % (same_as_baseline, units, baseline_seen))
    print("object differences         : %d" % len(diffs))
    print()

    for key, side, line in errors[:20]:
        fail("%s/%s: error on the %s side: %s" % (key + (side, line)))
    for key, extra in new_diags[:20]:
        fail("%s/%s: diagnostic the IAR side does not have: %s"
             % (key + (extra[:3],)))
    for key, line, x, y in diffs[:20]:
        fail("%s/%s: object differs from the IAR side at record line %s\n"
             "        ours: %s\n        iar : %s" % (key + (line, x, y)))

    check_guards(work)

    if same_as_iar == units and not errors and not new_diags:
        ok("every unit matches the IAR headers: %d objects" % same_as_iar)

    for note in skipped:
        print("NOTE: " + note)
    if failures:
        print("\n%d FAILURE(S):" % len(failures))
        for item in failures[:60]:
            print("  - " + item)
        return 1
    print("\nAll checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
