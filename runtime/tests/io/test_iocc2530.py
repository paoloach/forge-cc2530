#!/usr/bin/env python3
"""Differential check of runtime/inc/ioCC2530.h.

Every C module of the GenericApp build is compiled for the three
configurations and the two debug-flag sets with ``runtime/inc`` as the only
toolchain include directory, and the result is compared with the baseline
obtained from the reference IAR include tree:

  * the assembler listings, normalised as in
    ``runtime/tests/clib/test_clib_headers.py`` (banner date, option block and
    command line dropped; ASEGN blocks, PUBWEAK list, SYMBOL records,
    instructions and the segment size summary compared verbatim);
  * the UBROF record dump of the objects, normalised only for the assembler
    wall-clock timestamp, the module CRC that covers it, and the name of the
    temporary .s51 the assembler embeds in its diagnostic texts;
  * the diagnostics: an error, or a diagnostic the baseline does not have, is
    a failure.

By default the baseline include tree is the IAR one *with our clib*, so that
ioCC2530.h is the only difference between the two sides (``--base iar`` uses
the complete IAR tree instead, clib included).

The two include roots are given paths of exactly the same length: icc8051
echoes the command line in the listing banner and a8051 stores the temporary
file name in the object, so unequal paths shift the records of otherwise
identical objects.

Environment (all optional, defaults shown):

  ICC8051       /tmp/cc8051-baseline-tools/icc8051/release/icc8051
  ICC8051_A8051 /tmp/cc8051-baseline-tools/a8051/release/a8051
  ZSTACK_ROOT   ~/Z-Stack 3.0.2
  IAR_INC       <repo>/8051/inc
  RUNTIME_INC   <repo>/runtime/inc
  WORKDIR       a temporary directory

The check is skipped, loudly, when the compiler, Z-Stack or the IAR include
tree is missing; ``--strict`` turns a skip into a failure (for CI jobs that
are expected to have the whole environment).

Usage:
    python3 runtime/tests/io/test_iocc2530.py [--jobs N] [--base clib|iar]
                                              [--strict]
"""

import argparse
import os
import re
import shutil
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
CLIB_TEST_DIR = os.path.join(REPO, "runtime", "tests", "clib")

sys.path.insert(0, CLIB_TEST_DIR)
try:
    import test_clib_headers as T
except ImportError:  # pragma: no cover - the clib test is part of the repo
    sys.stderr.write("cannot import %s\n" % os.path.join(CLIB_TEST_DIR,
                                                         "test_clib_headers.py"))
    raise SystemExit(2)

RUNTIME_INC = os.environ.get("RUNTIME_INC") or os.path.join(
    REPO, "runtime", "inc")

CONFIGS = ("CoordinatorEB", "RouterEB", "EndDeviceEB")
MODES = ("normal", "cdb_smoke")

TMP_S51_RE = re.compile(r"/tmp/icc8051_\d+_[^'\"\s]*\.s51")
OFFSET_RE = re.compile(r"^([0-9A-Fa-f]{6}) (.*)$")
TMP_PLACEHOLDER = "<tmp>"
ERROR_RE = re.compile(r"\bError\b")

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

def signature(sig):
    """Normalise the assembler's temporary file name in a UBROF dump.

    a8051 stores its diagnostic texts in the object and those texts name the
    temporary .s51 it assembled, which carries the pid of the compiler run.
    The name is replaced by a placeholder and, because its *length* moves every
    following record, the offsets that ``--dump-ubrof`` prints are re-based by
    the same amount.  Everything else -- record types, sizes, symbols, code,
    line numbers -- is kept.  The assembler timestamp and the module CRC that
    covers it are already normalised by
    ``test_clib_headers.object_signature``.

    Without the re-basing the comparison is not reproducible: two compiles of
    the same source whose pids have a different number of digits produce
    different offsets for every record that follows the first diagnostic text.
    """
    if sig is None:
        return None
    out = []
    shift = 0
    for line in sig.splitlines():
        match = OFFSET_RE.match(line)
        if match:
            line = "%06X %s" % (int(match.group(1), 16) - shift, match.group(2))
        delta = 0
        for found in TMP_S51_RE.finditer(line):
            delta += len(found.group(0)) - len(TMP_PLACEHOLDER)
        if delta:
            line = TMP_S51_RE.sub(TMP_PLACEHOLDER, line)
            shift += delta
        out.append(line)
    return "\n".join(out)


def compile_side(src, opts, flags, listing, obj):
    for path in (listing, obj, obj + ".s51"):
        if os.path.exists(path):
            os.remove(path)
    diags, text, sig = T.run_icc(src, [], listing, flags, ["-f", opts],
                                 out_object=obj)
    return diags, text, signature(sig)


def pair(job):
    src, opts_a, opts_b, flags, listing, obj = job
    ours = compile_side(src, opts_a, flags, listing, obj)
    base = compile_side(src, opts_b, flags, listing, obj)
    return ours, base


def flags_for(mode, name):
    return T.DEBUG_NORMAL if mode == "normal" else T.smoke_debug_flags(name)


def prepare_dirs(work, baseline):
    """Two include roots of identical path length.

    ``a`` is runtime/inc (our ioCC2530.h and our clib).  ``b`` is the IAR tree
    with our clib substituted, so that the register header is the only
    difference; with ``baseline == "iar"`` it is the complete IAR tree.
    """
    a = os.path.join(work, "inc-a")
    b = os.path.join(work, "inc-b")
    for path in (a, b):
        if os.path.islink(path):
            os.remove(path)
        elif os.path.isdir(path):
            shutil.rmtree(path)
    os.symlink(RUNTIME_INC, a)
    if baseline == "iar":
        os.symlink(T.IAR_INC, b)
    else:
        os.makedirs(b)
        for entry in sorted(os.listdir(T.IAR_INC)):
            if entry == "clib":
                continue
            os.symlink(os.path.join(T.IAR_INC, entry), os.path.join(b, entry))
        os.symlink(os.path.join(RUNTIME_INC, "clib"), os.path.join(b, "clib"))
    if len(a) != len(b):
        raise SystemExit("include roots differ in length: %r %r" % (a, b))
    return a, b


# --------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 1),
                        help="parallel compilations (default: %(default)s)")
    parser.add_argument("--base", choices=("clib", "iar"), default="clib",
                        help="baseline include tree: the IAR tree with our "
                             "clib (default) or the complete IAR tree")
    parser.add_argument("--strict", action="store_true",
                        help="treat a skipped check as a failure")
    parser.add_argument("--limit", type=int, default=0,
                        help="compile only the first N modules (smoke run; "
                             "the full run is the default)")
    args = parser.parse_args()

    print("icc8051 : %s" % T.ICC8051)
    print("a8051   : %s" % T.A8051)
    print("zstack  : %s" % T.ZSTACK_ROOT)
    print("iar inc : %s" % T.IAR_INC)
    print("ours    : %s" % RUNTIME_INC)
    print("baseline: %s" % ("complete IAR tree" if args.base == "iar"
                           else "IAR tree with our clib"))
    print()

    print("environment")
    if not os.path.exists(T.ICC8051):
        skip("icc8051 not found at %s (set ICC8051)" % T.ICC8051, args.strict)
    if not os.path.exists(T.A8051):
        skip("a8051 not found at %s (set ICC8051_A8051)" % T.A8051, args.strict)
    if not os.path.isdir(T.ZSTACK_ROOT):
        skip("no Z-Stack tree at %s (set ZSTACK_ROOT)" % T.ZSTACK_ROOT,
             args.strict)
    if not os.path.isdir(T.IAR_INC):
        skip("no IAR include tree at %s (set IAR_INC)" % T.IAR_INC,
             args.strict)
    if not os.path.isfile(os.path.join(RUNTIME_INC, "ioCC2530.h")):
        skip("no ioCC2530.h in %s (set RUNTIME_INC)" % RUNTIME_INC,
             args.strict)
    if skipped:
        return 2 if args.strict else 0

    srcs = T.genericapp_sources()
    missing = [s for s in srcs if not os.path.exists(s)]
    if missing:
        fail("missing Z-Stack sources: %s" % missing[:5])
        return 1
    ok("%d GenericApp modules found" % len(srcs))
    if args.limit:
        srcs = srcs[:args.limit]
        info("smoke run: only the first %d modules" % len(srcs))

    work = os.environ.get("WORKDIR") or tempfile.mkdtemp(prefix="io-test-")
    os.makedirs(work, exist_ok=True)
    print("workdir : %s" % work)
    print()

    inc_a, inc_b = prepare_dirs(work, args.base)
    if not os.path.isfile(os.path.join(inc_a, "ioCC2530.h")):
        fail("our include root has no ioCC2530.h")
        return 1
    if not os.path.isfile(os.path.join(inc_b, "ioCC2530.h")):
        fail("the baseline include root has no ioCC2530.h")
        return 1
    ok("two include roots of the same length (%d characters)" % len(inc_a))
    with open(os.path.join(inc_a, "ioCC2530.h"), "rb") as fh:
        ours_bytes = fh.read()
    with open(os.path.join(inc_b, "ioCC2530.h"), "rb") as fh:
        base_bytes = fh.read()
    if ours_bytes == base_bytes:
        fail("the two include roots hold the same ioCC2530.h: nothing to compare")
        return 1
    info("ioCC2530.h: ours %d bytes, baseline %d bytes"
         % (len(ours_bytes), len(base_bytes)))

    opts_a, opts_b = {}, {}
    for cfg in CONFIGS:
        opts_a[cfg] = os.path.join(work, "sideA-%s.opts" % cfg)
        opts_b[cfg] = os.path.join(work, "sideB-%s.opts" % cfg)
        T.write_opts(opts_a[cfg], inc_a, cfg)
        T.write_opts(opts_b[cfg], inc_b, cfg)
    ok("option files written for %d configurations" % len(CONFIGS))
    print()

    jobs, keys = [], []
    for cfg in CONFIGS:
        for mode in MODES:
            for src in srcs:
                name = os.path.splitext(os.path.basename(src))[0]
                keys.append((cfg, mode, name))
                jobs.append((
                    src, opts_a[cfg], opts_b[cfg], flags_for(mode, name),
                    os.path.join(work, "d-%s-%s-%s.s51" % (cfg, mode, name)),
                    os.path.join(work, "d-%s-%s-%s.r51" % (cfg, mode, name))))
    job_of = dict(zip(keys, jobs))

    print("compiling %d units twice (%d modules x %d configurations x %d flag "
          "sets) ..." % (len(jobs), len(srcs), len(CONFIGS), len(MODES)))
    started = time.time()
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        results = dict(zip(keys, pool.map(pair, jobs)))
    elapsed = time.time() - started

    units = len(keys)
    listing_same = obj_same = 0
    diff_listing, diff_obj, new_diags, errors, base_only = [], [], [], [], []
    incomplete = []
    diag_lines = 0

    for key in keys:
        (d_ours, t_ours, s_ours), (d_base, t_base, s_base) = results[key]
        diag_lines += len(d_ours) + len(d_base)
        for line in d_ours:
            if ERROR_RE.search(line):
                errors.append((key, "ours", line))
        for line in d_base:
            if ERROR_RE.search(line):
                errors.append((key, "baseline", line))
        extra = [ln for ln in d_ours if ln not in set(d_base)]
        if extra:
            new_diags.append((key, extra))
        gone = [ln for ln in d_base if ln not in set(d_ours)]
        if gone:
            base_only.append((key, gone))
        if None in (t_ours, t_base, s_ours, s_base):
            fail("%s/%s/%s: no listing or no object" % key)
            incomplete.append(key)
            continue
        if T.normalise(t_ours) == T.normalise(t_base):
            listing_same += 1
        else:
            diff_listing.append(key)
        if s_ours == s_base:
            obj_same += 1
        else:
            diff_obj.append(key)

    # A unit whose objects differ is compiled once more.  The only volatile
    # part of an object is the assembler's temporary file name (its pid, and
    # therefore its length); a difference that disappears on the second run is
    # that artefact and not a difference in the generated code.  A difference
    # that survives is reported with the first differing records.
    transient = []
    for key in list(diff_obj):
        (d_ours, t_ours, s_ours), (d_base, t_base, s_base) = pair(job_of[key])
        if None not in (s_ours, s_base) and s_ours == s_base:
            diff_obj.remove(key)
            transient.append(key)
            obj_same += 1
            continue
        stem = os.path.join(work, "objdiff-%s-%s-%s" % key)
        for suffix, text in ((".ours", s_ours), (".base", s_base)):
            if text is not None:
                with open(stem + suffix, "w") as fh:
                    fh.write(text)
        if s_ours is not None and s_base is not None:
            shown = 0
            for index, (a, b) in enumerate(zip(s_ours.splitlines(),
                                               s_base.splitlines())):
                if a != b:
                    info("%s/%s/%s: first differing record at line %d\n"
                         "        ours: %s\n"
                         "        base: %s" % (key + (index + 1, a, b)))
                    shown += 1
                    if shown == 3:
                        break
        info("%s/%s/%s: dumps written to %s.ours / %s.base" % (key + (stem, stem)))

    print()
    print("units compiled          : %d (%d compiler runs, %.0f s)"
          % (units, units * 2, elapsed))
    print("diagnostic lines        : %d" % diag_lines)
    print("listings identical      : %d / %d" % (listing_same, units))
    print("objects identical       : %d / %d" % (obj_same, units))
    print("listing differences     : %d" % len(diff_listing))
    print("object differences      : %d" % len(diff_obj))
    print("units without output    : %d" % len(incomplete))
    if transient:
        print("transient differences   : %d (matched on the second run)"
              % len(transient))
    print()

    for key, side, line in errors[:20]:
        fail("%s/%s/%s: error on the %s side: %s" % (key + (side, line)))
    for key, extra in new_diags[:20]:
        fail("%s/%s/%s: diagnostic the baseline does not have: %s"
             % (key + (extra[:3],)))
    for key in diff_listing[:40]:
        fail("%s/%s/%s: assembler listing differs from the baseline" % key)
    for key in diff_obj[:40]:
        fail("%s/%s/%s: UBROF object differs from the baseline" % key)
    for key, gone in base_only[:20]:
        info("%s/%s/%s: diagnostic only on the baseline side: %s"
             % (key + (gone[:3],)))
    for key in transient:
        info("%s/%s/%s: objects differed on the first run and matched on the "
             "second (assembler temporary file name)" % key)

    if listing_same == units and obj_same == units and not errors \
            and not new_diags:
        ok("every unit matches the baseline: %d listings and %d objects"
           % (listing_same, obj_same))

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
