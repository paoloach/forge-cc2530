#!/usr/bin/env python3
"""Check the provenance of a GenericApp XLINK map.

Only the real "FILE NAME" records are inspected.  The linker banner, the
echoed command line and comments are deliberately ignored.  Every loaded file
must be one of:

  * an object in exactly the build obj directory (not merely a string prefix),
  * the exact free-runtime library,
  * a TI library below exactly ZSTACK_ROOT.

Everything else, in particular IAR sources or libraries, is rejected.  A
missing or empty map, a missing memory summary, missing expected libraries or
a missing application object also fail closed.
"""

import argparse
import os
import re
import sys
from collections import Counter

FILE_NAME_RE = re.compile(r"^\s*FILE NAME\s*:\s*(.*?)\s*$")
BYTES_RE = re.compile(
    r"^\s*([0-9][0-9 ]*)\s+bytes\s+of\s+(CODE|DATA|XDATA|IDATA|CONST)\s+memory",
    re.IGNORECASE,
)
BITS_RE = re.compile(r"^\s*([0-9][0-9 ]*)\s+bits\s+of\s+BIT\s+memory", re.IGNORECASE)
ERRORS_RE = re.compile(r"^\s*Errors\s*:\s*(.*?)\s*$", re.IGNORECASE)
WARNINGS_RE = re.compile(r"^\s*Warnings\s*:\s*(.*?)\s*$", re.IGNORECASE)


def real(path):
    return os.path.realpath(os.path.abspath(path))


def is_below(path, root):
    try:
        return os.path.commonpath([path, root]) == root and path != root
    except ValueError:
        return False


def iar_marker(path):
    """Return a description when a path names a known IAR artefact."""
    name = os.path.basename(path).lower()
    if name.startswith("cl-pli-blxd-"):
        return "IAR CLib %s" % name
    if name in ("iar_banked_code_support.r51", "iar_banked_code_support.s51"):
        return "IAR banked support %s" % name
    if name.startswith("iar_") and name.endswith((".r51", ".s51", ".c")):
        return "IAR source/library %s" % name
    return None


def classify(path, obj_dir, runtime_lib, zstack_root):
    marker = iar_marker(path)
    if marker:
        return None, marker
    suffix = os.path.splitext(path)[1].lower()
    if path == runtime_lib:
        return "free-runtime", None
    if os.path.dirname(path) == obj_dir and suffix == ".r51":
        return "app-object", None
    if is_below(path, zstack_root) and suffix == ".lib":
        return "ti-sdk", None
    if suffix not in (".r51", ".lib"):
        return None, "not an object/library (%s)" % path
    return None, "path is not an approved build object, free runtime or TI library: %s" % path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--map", required=True)
    ap.add_argument("--obj-dir", required=True)
    ap.add_argument("--runtime-lib", required=True)
    ap.add_argument("--zstack-root", required=True)
    ap.add_argument("--require-runtime", action="store_true")
    ap.add_argument("--require-lib", action="append", default=[])
    ap.add_argument("--expect-app-objects", type=int)
    ap.add_argument("--require-clean-link", action="store_true")
    args = ap.parse_args()

    map_path = real(args.map)
    if not os.path.exists(map_path):
        print("FAIL: map does not exist: %s" % args.map, file=sys.stderr)
        return 1
    if os.path.getsize(map_path) == 0:
        print("FAIL: map is empty: %s" % args.map, file=sys.stderr)
        return 1

    obj_dir = real(args.obj_dir)
    runtime_lib = real(args.runtime_lib)
    zstack_root = real(args.zstack_root)
    if not os.path.isdir(obj_dir):
        print("FAIL: obj directory does not exist: %s" % args.obj_dir, file=sys.stderr)
        return 1
    if not os.path.isfile(runtime_lib):
        print("FAIL: runtime library does not exist: %s" % args.runtime_lib, file=sys.stderr)
        return 1
    if not os.path.isdir(zstack_root):
        print("FAIL: ZSTACK_ROOT is not a directory: %s" % args.zstack_root, file=sys.stderr)
        return 1

    records = []
    totals = {}
    errors = None
    warnings = None
    with open(map_path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            m = FILE_NAME_RE.match(line)
            if m:
                records.append(m.group(1).strip())
                continue
            m = BYTES_RE.match(line)
            if m:
                totals[m.group(2).upper()] = int(m.group(1).replace(" ", ""))
                continue
            m = BITS_RE.match(line)
            if m:
                totals["BIT"] = int(m.group(1).replace(" ", ""))
                continue
            m = ERRORS_RE.match(line)
            if m:
                errors = m.group(1)
                continue
            m = WARNINGS_RE.match(line)
            if m:
                warnings = m.group(1)

    if not records:
        print("FAIL: map has no FILE NAME records: %s" % args.map, file=sys.stderr)
        return 1
    if args.require_clean_link:
        if errors is None or errors.lower() != "none":
            print("FAIL: map does not report 'Errors: none' (got %r)" % errors, file=sys.stderr)
            return 1
        if warnings is None or warnings.lower() != "none":
            print("FAIL: map does not report 'Warnings: none' (got %r)" % warnings, file=sys.stderr)
            return 1
        missing = [k for k in ("CODE", "DATA", "XDATA", "IDATA", "BIT", "CONST") if k not in totals]
        if missing:
            print("FAIL: map has no memory total for: %s" % ", ".join(missing), file=sys.stderr)
            return 1

    bad = []
    counts = Counter()
    by_basename = {}
    seen = set()
    for raw in records:
        path = real(raw)
        if not os.path.exists(path):
            bad.append("loaded file does not exist: %s" % raw)
            continue
        category, reason = classify(path, obj_dir, runtime_lib, zstack_root)
        if category is None:
            bad.append(reason)
            continue
        if category == "free-runtime" and iar_marker(path):
            bad.append("IAR marker on runtime library: %s" % path)
            continue
        counts[category] += 1
        by_basename.setdefault(os.path.basename(path), set()).add(category)
        seen.add(path)

    if bad:
        for item in bad:
            print("FAIL: %s" % item, file=sys.stderr)
        return 1

    if args.require_runtime:
        if runtime_lib not in seen:
            print("FAIL: the exact free runtime library was not loaded: %s" % runtime_lib,
                  file=sys.stderr)
            return 1
    for name in args.require_lib:
        if "ti-sdk" not in by_basename.get(name, set()):
            print("FAIL: expected TI library not loaded from ZSTACK_ROOT: %s" % name,
                  file=sys.stderr)
            return 1
    if args.expect_app_objects is not None and counts["app-object"] != args.expect_app_objects:
        print("FAIL: expected %d application objects in %s, found %d"
              % (args.expect_app_objects, obj_dir, counts["app-object"]), file=sys.stderr)
        return 1
    if counts["app-object"] == 0:
        print("FAIL: map loads no application object from %s" % obj_dir, file=sys.stderr)
        return 1

    print("map provenance: %d records (%d app objects, %d TI libs, %d free runtime)"
          % (len(records), counts["app-object"], counts["ti-sdk"], counts["free-runtime"]))
    print("obj-dir      : %s" % obj_dir)
    print("runtime-lib  : %s" % runtime_lib)
    print("zstack-root  : %s" % zstack_root)
    if totals:
        print("memory       : %s"
              % " ".join("%s=%d" % (k, totals[k]) for k in
                         ("CODE", "XDATA", "IDATA", "DATA", "BIT", "CONST") if k in totals))
    return 0


if __name__ == "__main__":
    sys.exit(main())
