#!/usr/bin/env python3
"""Unit policy test for check_map_provenance.py.

The first case is a valid control.  The remaining cases exercise the negative
regression paths: an IAR library, a near-miss obj directory, a near-miss SDK
directory, absent expected provenance, missing/empty maps and missing link
summary.
"""

import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHECKER = os.path.join(HERE, "check_map_provenance.py")

SUMMARY = """
 100 bytes of CODE  memory
  10 bytes of DATA  memory (+ 60 absolute )
 200 bytes of XDATA memory
  16 bytes of IDATA memory
   8 bits  of BIT   memory
  32 bytes of CONST memory

Errors: none
Warnings: none
"""


def touch(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("")


def map_text(files, summary=True):
    body = "".join("  FILE NAME : %s\n" % f for f in files)
    return body + (SUMMARY if summary else "")


def run_checker(root, map_path, expect=2, require_lib=("Security.lib",),
                require_runtime=True, clean_link=True):
    obj_dir = os.path.join(root, "build", "obj")
    runtime_lib = os.path.join(root, "runtime", "lib", "clib-pli-blxd.r51")
    zstack_root = os.path.join(root, "sdk")
    cmd = [
        sys.executable, CHECKER,
        "--map", map_path,
        "--obj-dir", obj_dir,
        "--runtime-lib", runtime_lib,
        "--zstack-root", zstack_root,
    ]
    if require_runtime:
        cmd.append("--require-runtime")
    if clean_link:
        cmd.append("--require-clean-link")
    if expect is not None:
        cmd.extend(["--expect-app-objects", str(expect)])
    for name in require_lib:
        cmd.extend(["--require-lib", name])
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    return proc.returncode, proc.stdout + proc.stderr


def main():
    failures = []

    with tempfile.TemporaryDirectory() as root:
        obj_dir = os.path.join(root, "build", "obj")
        runtime_lib = os.path.join(root, "runtime", "lib", "clib-pli-blxd.r51")
        sdk_lib = os.path.join(root, "sdk", "Projects", "Libraries", "Security.lib")
        app1 = os.path.join(obj_dir, "OSAL_GenericApp.r51")
        app2 = os.path.join(obj_dir, "ZMain.r51")
        for path in (runtime_lib, sdk_lib, app1, app2):
            touch(path)
        good = [app1, app2, sdk_lib, runtime_lib]

        map_path = os.path.join(root, "good.map")
        with open(map_path, "w", encoding="utf-8") as fh:
            fh.write(map_text(good))
        rc, out = run_checker(root, map_path)
        if rc != 0:
            failures.append("valid control rejected:\n" + out)

        iar_lib = os.path.join(root, "iar", "lib", "cl-pli-blxd-1e16x01.r51")
        touch(iar_lib)
        map_path = os.path.join(root, "iar.map")
        with open(map_path, "w", encoding="utf-8") as fh:
            fh.write(map_text(good + [iar_lib]))
        rc, out = run_checker(root, map_path)
        if rc == 0 or "IAR CLib" not in out:
            failures.append("IAR library was not rejected with an IAR diagnostic:\n" + out)

        evil_obj = os.path.join(root, "build", "obj-evil", "ZMain.r51")
        touch(evil_obj)
        map_path = os.path.join(root, "obj-prefix.map")
        with open(map_path, "w", encoding="utf-8") as fh:
            fh.write(map_text(good + [evil_obj]))
        rc, out = run_checker(root, map_path)
        if rc == 0 or "not an approved" not in out:
            failures.append("obj-directory prefix allowance was not rejected:\n" + out)

        evil_sdk = os.path.join(root, "sdk-evil", "Projects", "Libraries", "Security.lib")
        touch(evil_sdk)
        map_path = os.path.join(root, "sdk-prefix.map")
        with open(map_path, "w", encoding="utf-8") as fh:
            fh.write(map_text(good + [evil_sdk]))
        rc, out = run_checker(root, map_path)
        if rc == 0 or "not an approved" not in out:
            failures.append("ZSTACK_ROOT prefix allowance was not rejected:\n" + out)

        map_path = os.path.join(root, "no-runtime.map")
        with open(map_path, "w", encoding="utf-8") as fh:
            fh.write(map_text([app1, app2, sdk_lib]))
        rc, out = run_checker(root, map_path)
        if rc == 0 or "exact free runtime library" not in out:
            failures.append("absent runtime library was not rejected:\n" + out)

        map_path = os.path.join(root, "no-lib.map")
        with open(map_path, "w", encoding="utf-8") as fh:
            fh.write(map_text(good))
        rc, out = run_checker(root, map_path, require_lib=("Router-Pro.lib",))
        if rc == 0 or "expected TI library" not in out:
            failures.append("absent expected TI library was not rejected:\n" + out)

        map_path = os.path.join(root, "no-summary.map")
        with open(map_path, "w", encoding="utf-8") as fh:
            fh.write(map_text(good, summary=False))
        rc, out = run_checker(root, map_path)
        if rc == 0 or "Errors: none" not in out:
            failures.append("missing link summary was not rejected:\n" + out)

        missing_map = os.path.join(root, "missing.map")
        rc, out = run_checker(root, missing_map)
        if rc == 0 or "does not exist" not in out:
            failures.append("missing map was not rejected:\n" + out)

        empty_map = os.path.join(root, "empty.map")
        touch(empty_map)
        rc, out = run_checker(root, empty_map)
        if rc == 0 or "empty" not in out:
            failures.append("empty map was not rejected:\n" + out)

        no_records = os.path.join(root, "no-records.map")
        with open(no_records, "w", encoding="utf-8") as fh:
            fh.write(SUMMARY)
        rc, out = run_checker(root, no_records)
        if rc == 0 or "no FILE NAME" not in out:
            failures.append("map without FILE NAME records was not rejected:\n" + out)

    if failures:
        for failure in failures:
            print("FAIL: " + failure, file=sys.stderr)
        return 1
    print("map provenance policy: 10 cases passed (1 valid control, 9 rejections)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
