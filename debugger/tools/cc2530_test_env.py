"""Resolve the SDK and tool paths of the offline debugger tests.

The names and defaults follow ``runtime/build.sh`` and ``genericapp-cmake``:

    ZSTACK_ROOT    Z-Stack 3.0.2 root (the directory that contains Components/ and Projects/)
    ICC8051        C compiler
    ICC8051_A8051  assembler
    XLINK          linker
    TOOLS_DIR      directory holding icc8051, a8051 and xlink (alternative to the three names)

The defaults are the build outputs inside this repository.  The published copy does not track
those binaries, so setting the variables is normally required; when they are absent the tests
skip with the missing path in the reason instead of guessing a machine-specific location.
"""
import os
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULTS = {
    'icc8051': ROOT / 'icc8051-2/app/target/release/icc8051',
    'a8051': ROOT / 'a8051/app/target/release/a8051',
    'xlink': ROOT / 'xlink/app/target/release/xlink',
}
ENV_NAMES = {'icc8051': 'ICC8051', 'a8051': 'ICC8051_A8051', 'xlink': 'XLINK'}
LABELS = {'icc8051': 'ICC8051', 'a8051': 'ICC8051_A8051', 'xlink': 'XLINK'}


def _path(value):
    return Path(value).expanduser()


def tools():
    """Map ``icc8051``/``a8051``/``xlink`` to the configured or default executable paths."""
    tools_dir = os.environ.get('TOOLS_DIR')
    paths = {}
    for name, default in DEFAULTS.items():
        value = os.environ.get(ENV_NAMES[name])
        if value:
            paths[name] = _path(value)
        elif tools_dir:
            paths[name] = _path(tools_dir) / name
        else:
            paths[name] = default
    return paths


def require_tools():
    """Return :func:`tools`, or skip when one of the executables is genuinely unavailable."""
    paths = tools()
    missing = [f'{LABELS[name]}={path}' for name, path in paths.items() if not path.is_file()]
    if missing:
        raise unittest.SkipTest('toolchain missing: ' + '; '.join(missing)
                                + ' (set ICC8051, ICC8051_A8051 and XLINK, or TOOLS_DIR)')
    return paths


def zstack_root():
    """The real Z-Stack SDK root from ``ZSTACK_ROOT``; never a guessed machine path."""
    value = os.environ.get('ZSTACK_ROOT')
    if not value:
        raise unittest.SkipTest('ZSTACK_ROOT is not set (needed by the Z-Stack fixtures)')
    root = _path(value)
    if not root.is_dir():
        raise unittest.SkipTest(f'ZSTACK_ROOT is not a directory: {root}')
    return root


def zstack_projects():
    """``<ZSTACK_ROOT>/Projects/zstack``, where the Z-Stack fixtures are built."""
    projects = zstack_root() / 'Projects' / 'zstack'
    if not projects.is_dir():
        raise unittest.SkipTest(f'ZSTACK_ROOT has no Projects/zstack: {zstack_root()}')
    return projects


def build_env():
    """Environment for a child build: the three tools, including the assembler the compiler runs."""
    paths = require_tools()
    return dict(os.environ, ICC8051=str(paths['icc8051']), ICC8051_A8051=str(paths['a8051']),
                XLINK=str(paths['xlink']))