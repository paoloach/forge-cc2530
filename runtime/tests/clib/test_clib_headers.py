#!/usr/bin/env python3
"""Checks for runtime/inc/clib.

Two kinds of check:

  selftest   Compile-time and call-site assertions in selftest.c, plus one
             translation unit per header to prove each header is usable on its
             own, plus a MEMORY_ATTRIBUTE override check.

  differential
             Compile every GenericApp source twice -- once against the IAR
             clib headers, once against runtime/inc/clib -- with identical
             options, and compare the generated assembler listings, the .r51
             objects and the diagnostics. Object comparison normalises the
             assembler wall-clock timestamp in file_ref, the module CRC that
             covers it, and the temporary .s51 name embedded in assembler
             diagnostics (re-basing subsequent offsets); every other UBROF
             record is compared. Identical listings
             and objects mean the headers are equivalent as far as code
             generation is concerned, which is what T1 of the plan asks for.

             This needs an IAR include tree (for ioCC2530.h and the other
             headers that are out of scope here) and is skipped, loudly, when
             one is not available.

Environment (all optional, defaults shown):

  ICC8051     /tmp/cc8051-baseline-tools/icc8051/release/icc8051
  ICC8051_A8051 /tmp/cc8051-baseline-tools/a8051/release/a8051
  ZSTACK_ROOT ~/Z-Stack 3.0.2
  IAR_INC     <repo>/8051/inc
  WORKDIR     a temporary directory

The compiler delegates object emission to a8051, so ICC8051_A8051 must point
to that assembler. The differential check compares both the assembler listings
and the resulting .r51 records; no diagnostic is filtered.

Usage:
    python3 test_clib_headers.py [selftest] [differential]
    (no argument runs both)
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
RUNTIME_CLIB = os.path.normpath(os.path.join(HERE, "..", "..", "inc", "clib"))

ICC8051 = os.environ.get("ICC8051", "/tmp/cc8051-baseline-tools/icc8051/release/icc8051")
A8051 = os.environ.get("ICC8051_A8051", "/tmp/cc8051-baseline-tools/a8051/release/a8051")
ZSTACK_ROOT = os.environ.get("ZSTACK_ROOT") or os.path.expanduser("~/Z-Stack 3.0.2")
IAR_INC = os.environ.get("IAR_INC") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "8051", "inc")

HEADERS = ["limits.h", "stddef.h", "string.h", "stdlib.h", "math.h", "sysmac.h"]

# The options GenericApp is built with (genericapp-cmake/CMakeLists.txt).
BASE_OPTS = [
    "--code_model", "banked",
    "--data_model", "large",
    "--calling_convention", "xdata_reentrant",
    "--core=plain",
    "--dptr=16,1",
    "--place_constants=data_rom",
    "--nr_virtual_regs", "16",
    "-e",
]

# CDB_SMOKE=ON changes the debug flags per module; both variants are checked.
DEBUG_NORMAL = ["-Ohz", "--debug"]
DEBUG_SMOKE_DEFAULT = ["-Ohz"]              # every module except the three below
DEBUG_SMOKE_OSAL_GENERICAPP = ["-On", "--debug"]
DEBUG_SMOKE_ZCL = ["-Ohz", "--debug-globals-only"]

failures = []
notes = []


def fail(msg):
    failures.append(msg)
    print("  FAIL: " + msg)


def ok(msg):
    print("  ok:   " + msg)


# --------------------------------------------------------------------------
# helpers

TMP_S51_RE = re.compile(r"/tmp/icc8051_\d+_[^'\"\s]*\.s51")
OFFSET_RE = re.compile(r"^([0-9A-Fa-f]{6}) (.*)$")
TMP_PLACEHOLDER = "<tmp>"


def object_signature(path):
    """Normalise volatile assembler metadata in a UBROF dump.

    a8051 stores the wall-clock time in the first file_ref record. The module
    checksum covers that record, so two otherwise identical objects assembled
    in different seconds are not byte-identical. Its diagnostic texts also name
    the temporary .s51, which carries the compiler pid; replace that name and
    re-base following dump offsets by the change in its length. Every other
    UBROF record is retained in the signature.
    """
    p = subprocess.run([A8051, "--dump-ubrof", path], capture_output=True,
                       text=True, errors="replace")
    if p.returncode != 0:
        return None
    lines = []
    shift = 0
    for line in p.stdout.splitlines():
        line = re.sub(r"^(\w+ file_ref\s+.*'[^']*') (?:\w{2} ){5}\w{2}$",
                      r"\1 <timestamp>", line)
        line = re.sub(r"^(\w+ end\s+)\w{2} \w{2}$", r"\1 <crc>", line)
        match = OFFSET_RE.match(line)
        if match:
            line = "%06X %s" % (int(match.group(1), 16) - shift, match.group(2))
        delta = 0
        for found in TMP_S51_RE.finditer(line):
            delta += len(found.group(0)) - len(TMP_PLACEHOLDER)
        if delta:
            line = TMP_S51_RE.sub(TMP_PLACEHOLDER, line)
            shift += delta
        lines.append(line)
    return "\n".join(lines)


def run_icc(src, includes, out_listing, debug_flags=DEBUG_NORMAL, extra=None,
            out_object=None):
    """Compile one file. Returns (diagnostics, listing, object signature)."""
    cmd = [ICC8051, src, "--silent"]
    for inc in includes:
        cmd += ["-I", inc]
    cmd += BASE_OPTS + list(debug_flags)
    if extra:
        cmd += extra
    cmd += ["-lA", out_listing]
    if out_object:
        cmd += ["-o", out_object]
    env = dict(os.environ, ICC8051_A8051=A8051)
    p = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                       env=env)
    out = (p.stdout or "") + (p.stderr or "")
    diags = [ln.strip() for ln in out.splitlines() if ln.strip()]
    listing = None
    if os.path.exists(out_listing):
        with open(out_listing, encoding="latin-1") as fh:
            listing = fh.read()
    obj = None
    if out_object and os.path.exists(out_object):
        obj = object_signature(out_object)
    return diags, listing, obj


def normalise(listing):
    """Drop the volatile part of the listing banner (date, paths, command line).

    Everything from the banner onwards -- segment directives, symbol records,
    generated instructions, the segment size summary -- is compared verbatim.
    """
    if listing is None:
        return None
    out = []
    for line in listing.splitlines():
        if re.match(r"^//\s+icc8051 C compiler.*\d{2}/\w{3}/\d{4}", line):
            out.append("// <banner>")
            continue
        # The banner's option/path/command-line block: "//    " and "//        ".
        if line.startswith("//    ") or line.startswith("//        "):
            continue
        out.append(line)
    return "\n".join(out)


# --------------------------------------------------------------------------
# source list, mirroring genericapp-cmake/CMakeLists.txt

def genericapp_sources():
    root = ZSTACK_ROOT
    prj = os.path.join(root, "Projects", "zstack")
    app = os.path.join(prj, "HomeAutomation", "GenericApp")
    c = os.path.join(root, "Components")
    srcs = []

    def add(d, *names):
        for n in names:
            srcs.append(os.path.join(d, n))

    add(os.path.join(app, "Source"), "OSAL_GenericApp.c", "zcl_genericapp.c",
        "zcl_genericapp_data.c")
    add(os.path.join(c, "stack", "bdb"), "bdb.c", "bdb_FindingAndBinding.c",
        "bdb_Reporting.c", "bdb_tlCommissioning.c", "bdb_touchlink.c",
        "bdb_touchlink_initiator.c", "bdb_touchlink_target.c")
    add(os.path.join(c, "stack", "GP"), "gp_common.c", "gp_proxyTbl.c")
    add(os.path.join(c, "hal", "common"), "hal_assert.c", "hal_drivers.c")
    add(os.path.join(c, "hal", "target", "CC2530EB"), "hal_adc.c", "hal_dma.c",
        "hal_flash.c", "hal_key.c", "hal_lcd.c", "hal_led.c", "hal_sleep.c",
        "hal_startup.c", "hal_timer.c", "hal_uart.c")
    add(os.path.join(c, "mac", "high_level"), "mac_cfg.c", "mac_pib.c")
    add(os.path.join(c, "mac", "low_level", "srf04"), "mac_autopend.c",
        "mac_backoff_timer.c", "mac_low_level.c", "mac_radio.c", "mac_rx.c",
        "mac_rx_onoff.c", "mac_sleep.c", "mac_tx.c")
    add(os.path.join(c, "mac", "low_level", "srf04", "single_chip"),
        "mac_csp_tx.c", "mac_mcu.c", "mac_mem.c", "mac_radio_defs.c",
        "mac_rffrontend.c")
    add(os.path.join(c, "mt"), "DebugTrace.c", "MT.c", "MT_AF.c", "MT_APP.c",
        "MT_APP_CONFIG.c", "MT_DEBUG.c", "MT_GP.c", "MT_NWK.c", "MT_SAPI.c",
        "MT_SYS.c", "MT_TASK.c", "MT_UART.c", "MT_UTIL.c", "MT_VERSION.c",
        "MT_ZDO.c")
    add(os.path.join(c, "stack", "nwk"), "BindingTable.c", "nwk_globals.c",
        "stub_aps.c")
    add(os.path.join(c, "stack", "sys"), "ZDiags.c", "ZGlobals.c")
    add(os.path.join(c, "osal", "common"), "OSAL.c", "OSAL_Clock.c",
        "OSAL_Memory.c", "OSAL_PwrMgr.c", "OSAL_Timers.c")
    add(os.path.join(c, "osal", "mcu", "cc2530"), "OSAL_Nv.c")
    add(os.path.join(c, "stack", "af"), "AF.c")
    add(os.path.join(c, "stack", "zcl"), "zcl.c", "zcl_diagnostic.c",
        "zcl_general.c", "zcl_green_power.c")
    add(os.path.join(prj, "HomeAutomation", "Source"), "zcl_ha.c")
    add(os.path.join(c, "services", "saddr"), "saddr.c")
    add(os.path.join(c, "stack", "zdo"), "ZDApp.c", "ZDConfig.c", "ZDNwkMgr.c",
        "ZDObject.c", "ZDProfile.c", "ZDSecMgr.c")
    add(os.path.join(c, "zmac", "f8w"), "zmac.c", "zmac_cb.c")
    add(os.path.join(prj, "ZMain", "TI2530DB"), "OnBoard.c", "ZMain.c")
    return srcs


def zstack_includes(inc_root):
    root = ZSTACK_ROOT
    prj = os.path.join(root, "Projects", "zstack")
    app = os.path.join(prj, "HomeAutomation", "GenericApp")
    c = os.path.join(root, "Components")
    return [
        os.path.join(app, "CC2530DB"), os.path.join(app, "Source"),
        os.path.join(prj, "HomeAutomation", "Source"),
        os.path.join(prj, "ZMain", "TI2530DB"),
        os.path.join(c, "hal", "include"),
        os.path.join(c, "hal", "target", "CC2530EB"),
        os.path.join(c, "mac", "include"),
        os.path.join(c, "mac", "high_level"),
        os.path.join(c, "mac", "low_level", "srf04"),
        os.path.join(c, "mac", "low_level", "srf04", "single_chip"),
        os.path.join(c, "mt"), os.path.join(c, "osal", "include"),
        os.path.join(c, "services", "saddr"),
        os.path.join(c, "services", "sdata"),
        os.path.join(c, "stack", "af"), os.path.join(c, "stack", "bdb"),
        os.path.join(c, "stack", "GP"), os.path.join(c, "stack", "nwk"),
        os.path.join(c, "stack", "sapi"), os.path.join(c, "stack", "sec"),
        os.path.join(c, "stack", "sys"), os.path.join(c, "stack", "zcl"),
        os.path.join(c, "stack", "zdo"),
        os.path.join(c, "zmac"), os.path.join(c, "zmac", "f8w"),
        inc_root, os.path.join(inc_root, "clib"),
    ]


def role_config(cfg):
    if cfg == "CoordinatorEB":
        return "f8wCoord.cfg", []
    if cfg == "RouterEB":
        return "f8wRouter.cfg", []
    if cfg == "EndDeviceEB":
        return "f8wEndev.cfg", ["xPOWER_SAVING", "NWK_AUTO_POLL"]
    raise SystemExit("unknown config " + cfg)


DEFINES = [
    "SECURE=1", "TC_LINKKEY_JOIN", "NV_INIT", "NV_RESTORE",
    "xZTOOL_P1", "xMT_TASK", "xMT_APP_FUNC", "xMT_SYS_FUNC", "xMT_ZDO_FUNC",
    "xMT_ZDO_MGMT", "xMT_APP_CNF_FUNC", "LEGACY_LCD_DEBUG",
    "LCD_SUPPORTED=DEBUG", "MULTICAST_ENABLED=FALSE",
    "ZCL_READ", "ZCL_WRITE", "ZCL_BASIC", "ZCL_IDENTIFY", "ZCL_SCENES",
    "ZCL_GROUPS",
]


def write_opts(path, inc_root, cfg):
    """Reproduce the -D / -I option file the CMake project generates."""
    role_cfg, extra_defines = role_config(cfg)
    cfg_dir = os.path.join(ZSTACK_ROOT, "Projects", "zstack", "Tools", "CC2530DB")
    lines = []
    for name in (role_cfg, "f8wConfig.cfg", "f8wZCL.cfg"):
        with open(os.path.join(cfg_dir, name), encoding="latin-1") as fh:
            for raw in fh:
                line = re.sub(r"[ \t]*//.*$", "", raw).strip()
                if line.startswith("-D"):
                    lines.append(line)
    for d in DEFINES + extra_defines:
        lines.append("-D" + d)
    for inc in zstack_includes(inc_root):
        lines.append('-I"%s"' % inc)
    with open(path, "w") as fh:
        fh.write("\n".join(lines) + "\n")


def smoke_debug_flags(name):
    if name == "OSAL_GenericApp":
        return DEBUG_SMOKE_OSAL_GENERICAPP
    if name in ("zcl_genericapp", "zcl_genericapp_data"):
        return DEBUG_SMOKE_ZCL
    return DEBUG_SMOKE_DEFAULT


# --------------------------------------------------------------------------
# test: selftest

def test_selftest(work):
    print("selftest")
    incs = [RUNTIME_CLIB]

    # 1. selftest.c
    listing = os.path.join(work, "selftest.s51")
    diags, text, obj = run_icc(os.path.join(HERE, "selftest.c"), incs, listing,
                               out_object=os.path.join(work, "selftest.r51"))
    if diags:
        fail("selftest.c produced diagnostics: %s" % diags[:6])
    elif text is None:
        fail("selftest.c produced no listing")
    elif obj is None:
        fail("selftest.c produced no object")
    else:
        ok("selftest.c compiles to an object with no diagnostics")

    # 2. each header on its own
    for hdr in HEADERS:
        src = os.path.join(work, "solo_%s.c" % hdr.replace(".", "_"))
        with open(src, "w") as fh:
            fh.write('#include <%s>\n' % hdr)
            fh.write("int solo_%s_marker;\n" % hdr.replace(".", "_"))
        diags, text, obj = run_icc(src, incs, src + ".s51",
                                   out_object=src + ".r51")
        if diags:
            fail("%s is not self-sufficient: %s" % (hdr, diags[:4]))
        elif text is None:
            fail("%s produced no listing" % hdr)
        else:
            ok("%s compiles standalone" % hdr)

    # 3. every header together, twice, to exercise the include guards
    src = os.path.join(work, "all_twice.c")
    with open(src, "w") as fh:
        for _ in range(2):
            for hdr in HEADERS:
                fh.write('#include <%s>\n' % hdr)
        fh.write("int all_twice_marker;\n")
    diags, text, obj = run_icc(src, incs, src + ".s51",
                               out_object=src + ".r51")
    if diags:
        fail("including all headers twice produced diagnostics: %s" % diags[:4])
    else:
        ok("all headers can be included twice in one unit")

    # 4. MEMORY_ATTRIBUTE override
    src = os.path.join(work, "mem_attr.c")
    with open(src, "w") as fh:
        fh.write("#define MEMORY_ATTRIBUTE __xdata\n")
        fh.write('#include <string.h>\n')
        fh.write("void *mem_attr_probe(char *d, const char *s);\n")
        fh.write("void *mem_attr_probe(char *d, const char *s)\n")
        fh.write("{ return memcpy(d, s, 4); }\n")
    diags, text, obj = run_icc(src, incs, src + ".s51",
                               out_object=src + ".r51")
    if diags:
        fail("MEMORY_ATTRIBUTE override produced diagnostics: %s" % diags[:4])
    else:
        ok("MEMORY_ATTRIBUTE override is accepted")


# --------------------------------------------------------------------------
# test: differential

def build_overlay(work):
    """An include root that is the IAR tree except for clib, which is ours."""
    ovl = os.path.join(work, "overlay")
    if os.path.isdir(ovl):
        shutil.rmtree(ovl)
    os.makedirs(ovl)
    for entry in os.listdir(IAR_INC):
        if entry == "clib":
            continue
        os.symlink(os.path.join(IAR_INC, entry), os.path.join(ovl, entry))
    os.symlink(RUNTIME_CLIB, os.path.join(ovl, "clib"))
    return ovl


def test_differential(work):
    print("differential (IAR clib vs runtime clib)")
    if not os.path.isdir(IAR_INC):
        notes.append("IAR_INC (%s) not found: differential test SKIPPED." % IAR_INC)
        print("  SKIPPED: no IAR include tree at %s" % IAR_INC)
        return
    if not os.path.isdir(ZSTACK_ROOT):
        notes.append("ZSTACK_ROOT (%s) not found: differential test SKIPPED." % ZSTACK_ROOT)
        print("  SKIPPED: no Z-Stack tree at %s" % ZSTACK_ROOT)
        return

    ovl = build_overlay(work)
    srcs = genericapp_sources()
    missing = [s for s in srcs if not os.path.exists(s)]
    if missing:
        fail("missing Z-Stack sources: %s" % missing[:5])
        return

    total_files = 0
    identical = 0
    identical_objects = 0
    differing = {}

    for cfg in ("CoordinatorEB", "RouterEB", "EndDeviceEB"):
        opts_iar = os.path.join(work, "iar-%s.opts" % cfg)
        opts_new = os.path.join(work, "new-%s.opts" % cfg)
        write_opts(opts_iar, IAR_INC, cfg)
        write_opts(opts_new, ovl, cfg)

        for mode in ("normal", "cdb_smoke"):
            for src in srcs:
                name = os.path.splitext(os.path.basename(src))[0]
                flags = (DEBUG_NORMAL if mode == "normal"
                         else smoke_debug_flags(name))
                li = os.path.join(work, "iar-%s-%s-%s.s51" % (cfg, mode, name))
                ln = os.path.join(work, "new-%s-%s-%s.s51" % (cfg, mode, name))
                obj_path = os.path.join(work, "compare.r51")
                for generated in (obj_path, obj_path + ".s51"):
                    if os.path.exists(generated):
                        os.remove(generated)
                d_iar, t_iar, o_iar = run_icc(
                    src, [], li, flags, ["-f", opts_iar], obj_path)
                for generated in (obj_path, obj_path + ".s51"):
                    if os.path.exists(generated):
                        os.remove(generated)
                d_new, t_new, o_new = run_icc(
                    src, [], ln, flags, ["-f", opts_new], obj_path)
                total_files += 1

                if d_iar:
                    fail("%s/%s/%s: IAR baseline has diagnostics: %s"
                         % (cfg, mode, name, d_iar[:3]))
                if d_new:
                    fail("%s/%s/%s: runtime clib has diagnostics: %s"
                         % (cfg, mode, name, d_new[:3]))
                if t_iar is None or t_new is None:
                    fail("%s/%s/%s: no listing produced" % (cfg, mode, name))
                    continue
                if o_iar is None or o_new is None:
                    fail("%s/%s/%s: no object produced" % (cfg, mode, name))
                    continue
                if normalise(t_iar) == normalise(t_new):
                    identical += 1
                    if o_iar == o_new:
                        identical_objects += 1
                    else:
                        fail("%s/%s/%s: identical listing but different object"
                             % (cfg, mode, name))
                else:
                    differing.setdefault((cfg, mode, name), (t_iar, t_new))

    print("  compared %d listings, %d identical, %d differing"
          % (total_files, identical, len(differing)))
    print("  compared %d objects, %d identical after volatile metadata "
          "normalisation" % (total_files, identical_objects))

    # The only accepted difference: OSAL_Memory no longer carries the four
    # unused malloc/calloc/realloc/free wrappers that the IAR <stdlib.h>
    # emitted because the compiler ignores `#pragma inline`.
    for (cfg, mode, name), (t_iar, t_new) in sorted(differing.items()):
        if name != "OSAL_Memory":
            fail("%s/%s/%s: listing differs from the IAR baseline" % (cfg, mode, name))
            continue
        removed = set(re.findall(r"^\s*PUBLIC\s+(\S+)\s*$", t_iar, re.M)) - \
                  set(re.findall(r"^\s*PUBLIC\s+(\S+)\s*$", t_new, re.M))
        added = set(re.findall(r"^\s*PUBLIC\s+(\S+)\s*$", t_new, re.M)) - \
                set(re.findall(r"^\s*PUBLIC\s+(\S+)\s*$", t_iar, re.M))
        expected = {"malloc", "calloc", "realloc", "free",
                    "`??malloc::?relay`", "`??calloc::?relay`",
                    "`??realloc::?relay`", "`??free::?relay`"}
        if added:
            fail("%s/%s/OSAL_Memory: new public symbols appeared: %s"
                 % (cfg, mode, sorted(added)))
        elif removed != expected:
            fail("%s/%s/OSAL_Memory: unexpected symbol change: removed=%s"
                 % (cfg, mode, sorted(removed)))
        else:
            ok("%s/%s/OSAL_Memory: differs only by the four unused heap "
               "wrappers (expected)" % (cfg, mode))


# --------------------------------------------------------------------------

def main():
    which = sys.argv[1:] or ["selftest", "differential"]
    if not os.path.exists(ICC8051):
        print("icc8051 not found at %s (set ICC8051)" % ICC8051)
        return 2
    if not os.path.exists(A8051):
        print("a8051 not found at %s (set ICC8051_A8051)" % A8051)
        return 2
    work = os.environ.get("WORKDIR") or tempfile.mkdtemp(prefix="clib-test-")
    os.makedirs(work, exist_ok=True)
    print("icc8051 : %s" % ICC8051)
    print("clib    : %s" % RUNTIME_CLIB)
    print("workdir : %s" % work)
    print()

    if "selftest" in which:
        test_selftest(work)
        print()
    if "differential" in which:
        test_differential(work)
        print()

    for n in notes:
        print("NOTE: " + n)
    if failures:
        print("\n%d FAILURE(S):" % len(failures))
        for f in failures:
            print("  - " + f)
        return 1
    print("\nAll checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
