#!/usr/bin/env python3
"""Build one GenericApp configuration in a fresh isolated CMake build tree.

This is driven by CTest.  It configures with the tool and SDK paths of the
parent build, disables testing in the child (so CTest is never re-entered),
builds, then delegates map verification to check_map_provenance.py.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys


def run(cmd, log_path, env):
    with open(log_path, "w", encoding="utf-8", errors="replace") as log:
        proc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, env=env)
    if proc.returncode != 0:
        with open(log_path, "r", encoding="utf-8", errors="replace") as log:
            sys.stdout.write(log.read())
        print("FAIL: command exited %d: %s" % (proc.returncode, " ".join(cmd)), file=sys.stderr)
        return False
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cmake", default="cmake")
    ap.add_argument("--source-dir", required=True)
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--config", required=True,
                    choices=["CoordinatorEB", "RouterEB", "EndDeviceEB"])
    ap.add_argument("--zstack-root", required=True)
    ap.add_argument("--icc8051", required=True)
    ap.add_argument("--a8051", required=True)
    ap.add_argument("--xlink", required=True)
    ap.add_argument("--runtime-lib", required=True)
    ap.add_argument("--cdb-smoke", action="store_true")
    ap.add_argument("--expect-app-objects", type=int, required=True)
    ap.add_argument("--require-lib", action="append", default=[])
    ap.add_argument("--jobs", type=int, default=0)
    args = ap.parse_args()

    source_dir = os.path.abspath(args.source_dir)
    work_dir = os.path.abspath(args.work_dir)
    build_dir = os.path.join(work_dir, "build")
    checker = os.path.join(source_dir, "tests", "check_map_provenance.py")

    if os.path.isdir(work_dir):
        shutil.rmtree(work_dir)
    os.makedirs(work_dir)

    configure = [
        args.cmake, "-S", source_dir, "-B", build_dir,
        "-DRUNTIME=free",
        "-DCONFIG=%s" % args.config,
        "-DZSTACK_ROOT=%s" % args.zstack_root,
        "-DICC8051=%s" % args.icc8051,
        "-DA8051=%s" % args.a8051,
        "-DXLINK=%s" % args.xlink,
        "-DBUILD_TESTING=OFF",
        "-DCDB_SMOKE=%s" % ("ON" if args.cdb_smoke else "OFF"),
    ]
    env = os.environ.copy()
    env["ICC8051_A8051"] = args.a8051

    if not run(configure, os.path.join(work_dir, "configure.log"), env):
        return 1

    jobs = args.jobs if args.jobs > 0 else max(1, min(8, os.cpu_count() or 1))
    build = [args.cmake, "--build", build_dir, "-j", str(jobs)]
    if not run(build, os.path.join(work_dir, "build.log"), env):
        return 1

    build_log = os.path.join(work_dir, "build.log")
    with open(build_log, "r", encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    if not re.search(r"^Errors:\s+none\s*$", text, re.MULTILINE):
        print("FAIL: linker did not report 'Errors: none'", file=sys.stderr)
        return 1
    if not re.search(r"^Warnings:\s+none\s*$", text, re.MULTILINE):
        print("FAIL: linker did not report 'Warnings: none'", file=sys.stderr)
        return 1

    obj_dir = os.path.join(build_dir, "obj")
    map_path = os.path.join(build_dir, "list", "GenericApp.map")
    check = [
        sys.executable, checker,
        "--map", map_path,
        "--obj-dir", obj_dir,
        "--runtime-lib", args.runtime_lib,
        "--zstack-root", args.zstack_root,
        "--require-runtime",
        "--require-clean-link",
        "--expect-app-objects", str(args.expect_app_objects),
    ]
    for name in args.require_lib:
        check.extend(["--require-lib", name])
    return subprocess.run(check).returncode


if __name__ == "__main__":
    sys.exit(main())
