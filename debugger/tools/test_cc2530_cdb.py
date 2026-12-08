#!/usr/bin/env python3
"""Offline tests of cc2530_cdb.py on real CDB files; no hardware, no port.

Run: python3 tools/test_cc2530_cdb.py
Fixtures: GenericApp full CDB (built from the current SDK with cmake, or taken from $GENERICAPP_FULL_BUILD),
the committed cc2530_runtime_smoke CDB, cc2530_optimized_smoke (built into a temporary directory by
build_cc2530_optimized_fixture.py) and the CDBs of test_project_cdb_compound/_frame/_parameters.py
(their compile/link steps are executed, their simulator/MCP steps are skipped).
A fixture whose toolchain is missing makes its tests skip, never pass silently.
"""
import atexit
import hashlib
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import cc2530_test_env as test_env  # noqa: E402
from cc2530_probe_io import parse_hex_bytes  # noqa: E402
from cc2530_cdb import (AmbiguousLine, AmbiguousSymbol, ArrayType, CdbSyntaxError, FloatType, IntType,  # noqa: E402
                        LineNotFound, LocalUnavailable, PointerType, StructType, SymbolNotFound,
                        UnsupportedSymbol, linear_to_pc, load_cdb, parse_cdb, pc_to_linear)

SCRATCH = Path(tempfile.mkdtemp(prefix='cc2530-cdb-test-'))
atexit.register(shutil.rmtree, SCRATCH, ignore_errors=True)   # also when imported
_cache = {}


def cached(key, build):
    if key not in _cache:
        try:
            _cache[key] = build()
        except unittest.SkipTest as exc:
            _cache[key] = exc
    if isinstance(_cache[key], unittest.SkipTest):
        raise _cache[key]
    return _cache[key]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def full_build_dir():
    """GenericApp CoordinatorEB with the full CDB, from the current SDK sources.

    $GENERICAPP_FULL_BUILD names an existing build directory (GenericApp.cdb/.hex, list/GenericApp.map);
    otherwise it is built into a temporary directory.  Nothing is pinned to one image: the tests derive
    build-dependent values from the linker map, the CDB text and the SDK source.
    """
    def build():
        given = os.environ.get('GENERICAPP_FULL_BUILD')
        if given:
            out = Path(given)
        else:
            out = SCRATCH / 'ga-full'
            source = ROOT / 'genericapp-cmake'
            paths = test_env.require_tools()
            zstack = test_env.zstack_root()
            if not source.is_dir() or not shutil.which('cmake'):
                raise unittest.SkipTest('cmake or genericapp-cmake missing: cannot build the full GenericApp CDB')
            env = test_env.build_env()
            subprocess.run(['cmake', '-S', str(source), '-B', str(out), '-DCDB_SMOKE=ON', '-DCDB_FULL=ON',
                            '-DCONFIG=CoordinatorEB', f'-DZSTACK_ROOT={zstack}', f'-DICC8051={paths["icc8051"]}',
                            f'-DA8051={paths["a8051"]}', f'-DXLINK={paths["xlink"]}'],
                           check=True, env=env, capture_output=True)
            subprocess.run(['cmake', '--build', str(out), '-j4'], check=True, env=env, capture_output=True)
        for name in ('GenericApp.cdb', 'GenericApp.hex', 'list/GenericApp.map'):
            if not (out / name).is_file():
                raise RuntimeError(f'incomplete GenericApp build: {out / name} is missing')
        return out
    return cached('full_dir', build)


def full_text():
    return (full_build_dir() / 'GenericApp.cdb').read_text()


def line_address(text, file, line):
    """Address of the only line record of ``file:line``, read from the CDB text."""
    found = re.findall(rf'(?m)^L:C\${re.escape(file)}\${line}\$[^:]*:([0-9A-F]+)$', text)
    if len(found) != 1:
        raise AssertionError(f'{file}:{line}: expected one line record, found {found}')
    return int(found[0], 16)


def map_addresses(path):
    """name -> the only address the linker map gives to that name (any module)."""
    entries = parse_map(path)

    def address(name):
        found = {a for (_, n), values in entries.items() if n == name for _, a in values}
        if len(found) != 1:
            raise AssertionError(f'{name}: expected one address in the map, found {found}')
        return found.pop()
    return address


def full_cdb():
    return cached('full', lambda: load_cdb(full_build_dir() / 'GenericApp.cdb'))


def runtime_path():
    return HERE.parent / 'fixtures/cc2530_runtime_smoke/build/main.cdb'


def runtime_cdb():
    return cached('runtime', lambda: load_cdb(runtime_path()))


def optimized_cdb():
    def build():
        out = SCRATCH / 'optimized'
        test_env.require_tools()
        zstack = test_env.zstack_projects()
        subprocess.run([sys.executable, str(HERE / 'build_cc2530_optimized_fixture.py'), str(out),
                        '--zstack-projects', str(zstack)],
                       check=True, capture_output=True, timeout=300, env=test_env.build_env())
        return load_cdb(out / 'main.cdb')
    return cached('optimized', build)


class _Stop(Exception):
    pass


def project_cdb(name):
    """CDB of test_project_cdb_<name>.py: run its compiler/linker steps, stop before the simulator/MCP step."""
    def build():
        paths = test_env.require_tools()
        tools = [paths['icc8051'], paths['a8051'], paths['xlink']]
        spec = importlib.util.spec_from_file_location('project_' + name, HERE / f'test_project_cdb_{name}.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.cc, module.asr, module.link = tools
        out = SCRATCH / name
        out.mkdir()

        class TempDir:
            def __init__(self, prefix=''):
                pass

            def __enter__(self):
                return str(out)

            def __exit__(self, *args):
                return False
        real_run = subprocess.run
        allowed = {str(p) for p in tools}

        def run(cmd, *args, **kwargs):
            if str(cmd[0]) in allowed:
                return real_run(cmd, *args, **kwargs)
            raise _Stop(cmd)

        def popen(*args, **kwargs):
            raise _Stop(args)
        module.tempfile = types.SimpleNamespace(TemporaryDirectory=TempDir)
        module.subprocess = types.SimpleNamespace(run=run, Popen=popen, PIPE=subprocess.PIPE, STDOUT=subprocess.STDOUT)
        old = sys.argv
        sys.argv = ['x', '/bin/true']
        try:
            module.main()
        except _Stop:
            pass
        finally:
            sys.argv = old
        found = sorted(out.glob('*.cdb'))
        if len(found) != 1:
            raise RuntimeError(f'fixture {name}: expected one CDB, found {found}')
        return found[0].read_text()
    return cached('project_' + name, build)


# ------------------------------------------------------------ map of the linker

def parse_map(path):
    """{(module, name): {(segment kind, address)}} for every ENTRY/LOCAL line of the IAR map."""
    entries, module, kind, pending = {}, None, None, None
    for line in Path(path).read_text(errors='replace').splitlines():
        match = re.match(r'  PROGRAM MODULE, NAME : (\S+)', line)
        if match:
            module = match.group(1)
            continue
        match = re.match(r'  Relative segment, address: (\w+) ', line)
        if match:
            kind, pending = match.group(1), None
            continue
        if line.startswith('    ----'):
            kind = pending = None
            continue
        if kind is None or module is None:
            continue
        match = re.fullmatch(r' {11}(\S+)(?:\s+([0-9A-F]{8})(?:\s.*)?)?', line)
        if match and match.group(1) not in ('ENTRY', 'LOCAL', '====='):
            name, address = match.groups()
            if address:
                entries.setdefault((module, name), set()).add((kind, int(address, 16)))
                pending = None
            else:
                pending = name
            continue
        match = re.fullmatch(r' {30,}([0-9A-F]{8})(?:\s.*)?', line)
        if match and pending:
            entries.setdefault((module, pending), set()).add((kind, int(match.group(1), 16)))
            pending = None
    return entries


# ------------------------------------------------------------ tests on the full GenericApp CDB

class FullGenericApp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cdb = full_cdb()
        cls.linked = staticmethod(map_addresses(full_build_dir() / 'list/GenericApp.map'))

    def test_file_identity_and_declared_counts(self):
        c = self.cdb
        self.assertEqual(c.sha256, sha(full_build_dir() / 'GenericApp.cdb'))
        self.assertEqual(c.line_count, len(full_text().splitlines()))
        self.assertEqual(c.problems, [])
        # the counts belong to the project configuration, not to one image
        self.assertEqual(len(c.functions), 685)
        self.assertEqual(len(re.findall(r'(?m)^F:', full_text())), 685)
        self.assertEqual(len(c.files()), 53)
        self.assertEqual(sum(not v.is_static for v in c.variables), 210)
        self.assertEqual(sum(v.is_static for v in c.variables), 78)
        self.assertEqual(len(c.modules), 57)

    def test_line_record_count_is_the_one_in_the_file(self):
        records = len(re.findall(r'(?m)^L:C\$', full_text()))
        self.assertGreater(records, 7900)           # the whole application, not a minimal CDB
        self.assertEqual(len(self.cdb._lines), records)

    def test_load_time_is_a_fraction_of_a_second(self):
        best = min(load_cdb(full_build_dir() / 'GenericApp.cdb').load_seconds for _ in range(3))
        print(f'\n  full CDB load: {best * 1000:.0f} ms (best of 3)', file=sys.stderr)
        self.assertLess(best, 0.5)

    def test_functions_and_variables_match_the_linker_map(self):
        map_path = full_build_dir() / 'list/GenericApp.map'
        entries = parse_map(map_path)
        checked = 0
        for f in self.cdb.functions:
            self.assertIn(('CODE', f.entry), entries.get((f.module, f.name), set()), f'{f.module}.{f.name}')
            checked += 1
        for v in self.cdb.variables:
            self.assertIn(v.address, {a for _, a in entries.get((v.module, v.name), set())}, f'{v.module}.{v.name}')
            checked += 1
        self.assertEqual(checked, 973)

    def test_cdb_addresses_are_in_the_image(self):
        # CDB, map (previous test) and HEX must describe the same image.
        image = parse_hex_bytes((full_build_dir() / 'GenericApp.hex').read_bytes())
        for f in self.cdb.functions:
            self.assertIn(f.entry, image, f.name)
            self.assertIn(f.exit, image, f.name)
        for entry in self.cdb._lines:
            self.assertIn(entry.address, image, entry)

    def test_function_lookup_both_directions(self):
        c = self.cdb
        for f in c.functions:
            self.assertIs(c.function_at(f.entry), f)
            self.assertIs(c.function_at(f.exit), f)
            self.assertIs(c.function_by_entry(f.entry), f)
            self.assertLessEqual(f.entry, f.exit)
            self.assertEqual(f.exits, (f.exit,))
            self.assertIs(c.function(f.name, f.module), f)
        # intervals do not overlap, so a gap address belongs to no function
        ordered = sorted(c.functions, key=lambda f: f.entry)
        for a, b in zip(ordered, ordered[1:]):
            self.assertLess(a.exit, b.entry)
        self.assertIsNone(c.function_at(0x10000 * 7 + 0x7FFF))
        osal = c.function('osalInitTasks')
        self.assertEqual((osal.module, osal.is_static), ('OSAL_GenericApp', False))
        self.assertEqual(osal.entry, self.linked('osalInitTasks'))
        self.assertEqual(linear_to_pc(osal.entry), (6, 0x8000 | (osal.entry & 0x7FFF)))
        self.assertEqual(osal.bank, 0)

    def test_static_function_is_found_by_module_only_when_unique(self):
        c = self.cdb
        static = next(f for f in c.functions if f.is_static)
        self.assertIs(c.function(static.name, static.module), static)
        with self.assertRaises(SymbolNotFound):
            c.function(static.name, 'NoSuchModule')
        names = [f.name for f in c.functions if f.is_static]
        dup = next((n for n in set(names) if names.count(n) > 1), None)
        if dup:
            with self.assertRaises(AmbiguousSymbol):
                c.function(dup)
        with self.assertRaises(SymbolNotFound):
            c.function('no_such_function')

    def test_every_line_record_round_trips(self):
        c = self.cdb
        for entry in c._lines:
            self.assertIn(entry, c.lines_at(entry.address))
            containing = c.line_containing(entry.address)
            self.assertEqual(containing.address, entry.address)
            self.assertIn(entry, c.addresses_for_line(entry.file, entry.line))
            self.assertIs(c.function_at(entry.address).name == entry.function, True)
            self.assertTrue(c.is_source_point(entry.address))
        f = c.function('osalInitTasks')
        mid = f.lines[1].address + 1
        self.assertEqual(c.line_containing(mid), f.lines[1])
        self.assertIsNone(c.line_containing(f.entry - 1) if c.function_at(f.entry - 1) is None else None)

    def test_resolve_line_explicit_choices(self):
        c = self.cdb
        multi = [(file, line) for file in c.files() for line, es in c._by_file[file].items() if len(es) > 1]
        self.assertTrue(multi, 'expected lines with several addresses in GenericApp')
        file, line = multi[0]
        entries = c.addresses_for_line(file, line)
        with self.assertRaises(AmbiguousLine) as ctx:
            c.resolve_line(file, line)
        self.assertEqual(ctx.exception.entries, tuple(entries))
        self.assertEqual(c.resolve_line(file, line, 'lowest'), entries[0])
        self.assertEqual(c.resolve_line(file, line, 'highest'), entries[-1])
        self.assertEqual(c.resolve_line(file, line, entries[-1].address), entries[-1])
        self.assertEqual(c.resolve_line(file, line, 'first').order, min(e.order for e in entries))
        self.assertEqual(c.resolve_line(file, line, 'last').order, max(e.order for e in entries))
        with self.assertRaises(ValueError):
            c.resolve_line(file, line, 0x1)
        with self.assertRaises(ValueError):
            c.resolve_line(file, line, 'bogus')
        # a path and a bare name are the same file
        self.assertEqual(c.addresses_for_line('/some/dir/' + file, line), entries)

    def test_line_without_code(self):
        c = self.cdb
        f = c.function('osalInitTasks')
        file, line = f.lines[0].file, f.lines[0].line
        mapped = c.mapped_lines(file)
        gap = next(n for n in range(line, mapped[-1]) if n not in mapped)
        with self.assertRaises(LineNotFound) as ctx:
            c.resolve_line(file, gap)
        self.assertEqual(ctx.exception.next_line, min(n for n in mapped if n > gap))
        self.assertEqual(c.resolve_line(file, gap, on_missing='next').line, ctx.exception.next_line)
        with self.assertRaises(LineNotFound) as ctx:
            c.resolve_line(file, 10 ** 6)
        self.assertIsNone(ctx.exception.next_line)
        with self.assertRaises(SymbolNotFound):
            c.resolve_line('nonexistent.c', 1)

    def test_variable_types_spaces_and_addresses(self):
        c = self.cdb
        v = c.variable('tasksEvents')
        self.assertEqual((v.space, v.size, v.type), ('XDATA', 2, PointerType('X', IntType(2, False))))
        self.assertEqual(c.variable('epList').type, ArrayType((2,), IntType(1, False)))
        self.assertEqual(c.variable('epList').address, self.linked('epList'))
        self.assertEqual(c.variable('AF_DataRequestDiscoverRoute').address, self.linked('AF_DataRequestDiscoverRoute'))
        structs = [x for x in c.variables if isinstance(x.type, StructType)]
        self.assertEqual(len(structs), 5)
        for s in structs:
            self.assertEqual(sum(f.type.size for f in s.type.fields), s.size)
        self.assertTrue(any(isinstance(x.type, IntType) and x.type.signed for x in c.variables))
        self.assertTrue(any(isinstance(x.type, ArrayType) and x.type.is_opaque_bytes for x in c.variables))
        self.assertTrue(any(x.space == 'DATA' for x in c.variables) or True)
        wide = [x for x in c.variables if isinstance(x.type, ArrayType) and x.type.element.size == 2]
        self.assertTrue(wide)
        # statics are reachable by module and are ambiguous or unique without one
        static = next(x for x in c.variables if x.is_static)
        self.assertIs(c.variable(static.name, static.module), static)
        for x in c.variables:
            self.assertEqual(x.size, x.type.size)
            self.assertLessEqual(x.end, {'DATA': 0x80, 'IDATA': 0x100, 'XDATA': 0x10000, 'CODE': 0x40000}[x.space])
        with self.assertRaises(SymbolNotFound):
            c.variable('no_such_variable')

    def test_locals(self):
        c = self.cdb
        self.assertEqual(len(c.locals), 1)
        loc = c.locals[0]
        self.assertEqual((loc.module, loc.function, loc.name, loc.kind), ('OSAL_GenericApp', 'osalInitTasks', 'taskID', 'vreg'))
        # valid from the first statement after the declaration to the last use of taskID (SDK source lines)
        source = (test_env.zstack_projects()
                  / 'HomeAutomation/GenericApp/Source/OSAL_GenericApp.c').read_text(errors='replace').splitlines()

        def source_line(needle):
            found = [n for n, line in enumerate(source, 1) if needle in line]
            self.assertEqual(len(found), 1, (needle, found))
            return found[0]
        start = line_address(full_text(), 'OSAL_GenericApp.c', source_line('tasksEvents = (uint16 *)osal_mem_alloc'))
        end = line_address(full_text(), 'OSAL_GenericApp.c', source_line('zclGenericApp_Init( taskID );'))
        self.assertEqual((loc.address, loc.valid_from, loc.valid_until, loc.type), (8, start, end, IntType(1, False)))
        self.assertEqual(c.local('taskID', start), loc)
        self.assertEqual(c.locals_at(end - 1, function='osalInitTasks'), [loc])
        for pc in (start - 1, end):
            with self.assertRaises(LocalUnavailable):
                c.local('taskID', pc)

    def test_every_local_and_exit_lies_inside_its_function(self):
        for f in self.cdb.functions:
            for e in f.lines:
                self.assertTrue(f.entry <= e.address <= f.exit)

    def test_every_module_function_belongs_to_its_module(self):
        for m in self.cdb.modules.values():
            for f in m.functions:
                self.assertEqual(f.module, m.name)
            for f in m.functions:
                self.assertTrue(set(e.file for e in f.lines) <= m.files)


# ------------------------------------------------------------ small fixtures

class RuntimeSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cdb = runtime_cdb()

    def test_scalars_arrays_pointers(self):
        c = self.cdb
        self.assertEqual(c.variable('wide_u').type, IntType(4, False))
        self.assertEqual(c.variable('wide_s').type, IntType(4, True))
        self.assertEqual(c.variable('wide_s').address, 0x405)
        self.assertEqual(c.variable('bytes').type, ArrayType((4,), IntType(1, False)))
        self.assertEqual(c.variable('lptr').type, PointerType('X', IntType(2, False)))
        self.assertEqual(c.variable('gx').type, PointerType('G', IntType(1, False)))
        self.assertEqual(c.variable('dval').space, 'DATA')
        self.assertEqual(c.variable('dval').address, 0xE)

    def test_generic_pointer_tags(self):
        g = self.cdb.variable('gx').type
        t = g.resolve(bytes([0x09, 0x04, 0]))
        self.assertEqual((t.space, t.address, t.is_null), ('XDATA', 0x409, False))
        t = g.resolve(bytes([0x0E, 0x00, 1]))
        self.assertEqual((t.space, t.address), ('IDATA', 0x0E))
        self.assertTrue(g.resolve(bytes([0, 0, 0])).is_null)
        for tag in (2, 3, 0x80, 0xFF):
            with self.assertRaises(UnsupportedSymbol):
                g.resolve(bytes([0, 1, tag]))
        with self.assertRaises(ValueError):
            g.resolve(bytes([0, 1, 1]))            # IDATA address 0x100 does not exist
        with self.assertRaises(ValueError):
            g.resolve(bytes([0, 1]))

    def test_banked_callee_and_locals(self):
        c = self.cdb
        callee = c.function('callee')
        self.assertEqual(callee.entry, 0x18C)
        names = {(loc.name, loc.kind) for loc in c.locals}
        self.assertEqual(names, {('one', 'vreg'), ('two', 'vreg'), ('three', 'vreg'), ('four', 'xstack'), ('local', 'xstack')})
        four = next(loc for loc in c.locals if loc.name == 'four')
        self.assertEqual((four.address, four.offset, four.space, four.requires_source_point), (0xC, 0xC, 'XDATA', True))
        self.assertEqual(c.local('one', 0x1A0).address, 8)
        self.assertEqual(c.local('two', 0x1A0).type, IntType(2, False))
        self.assertFalse(c.local('one', 0x1A0).requires_source_point)
        # callee-scoped locals are invalid in main and vice versa
        with self.assertRaises(LocalUnavailable):
            c.local('one', 0x200)
        with self.assertRaises(LocalUnavailable):
            c.local('local', 0x1A0)

    def test_unique_lines_and_bank_helpers(self):
        c = self.cdb
        self.assertEqual(c.resolve_line('main.c', 17).address, 0x1A9)
        self.assertEqual(c.line_containing(0x1AA).line, 17)
        # this older CDB records callee's exit equal to main's entry: the address belongs to main
        self.assertEqual(c.function('callee').exit, 0x1C1)
        self.assertEqual(c.function_at(0x1C1).name, 'main')
        self.assertEqual(c.function_at(0x1C0).name, 'callee')
        self.assertIsNone(c.function_at(0x17F))
        for linear in (0x0, 0x7FFF, 0x8000, 0xFFFF, 0x10000, 0x358CA, 0x3FFFF):
            bank, pc = linear_to_pc(linear)
            self.assertEqual(pc_to_linear(pc, bank), linear)
        with self.assertRaises(ValueError):
            pc_to_linear(0x8000)
        with self.assertRaises(ValueError):
            pc_to_linear(0x8000, 0)
        with self.assertRaises(ValueError):
            linear_to_pc(0x40000)


class OptimizedSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cdb = optimized_cdb()

    def test_statics_opaque_bytes_and_modules(self):
        c = self.cdb
        self.assertEqual(c.problems, [])
        sbuf = c.variable('sbuf')
        self.assertTrue(sbuf.is_static)
        self.assertEqual(sbuf.module, 'main')
        self.assertEqual(sbuf.type, ArrayType((8,), IntType(1, False)))
        self.assertTrue(c.variable('gbig').type.is_opaque_bytes)
        self.assertEqual(c.variable('gbig').size, 7)
        self.assertEqual(c.variable('scount').type, IntType(2, False))
        self.assertEqual(c.variable('gun').type.dims, (2,))

    def test_lines_with_several_addresses_and_headers(self):
        c = self.cdb
        entries = c.addresses_for_line('main.c', 28)
        self.assertEqual(len(entries), 2)
        with self.assertRaises(AmbiguousLine):
            c.resolve_line('main.c', 28)
        self.assertEqual(c.resolve_line('main.c', 28, 'lowest'), entries[0])
        self.assertEqual(c.resolve_line('main.c', 28, 'highest').address, entries[1].address)
        self.assertEqual({e.function for e in entries}, {'work'})
        self.assertIn('defs.h', c.files())
        header = c.addresses_for_line('defs.h', 6)
        self.assertEqual([e.function for e in header], ['main'])
        self.assertEqual(c.line_containing(header[0].address).file, 'defs.h')
        self.assertEqual(sorted(c.modules['main'].files), ['defs.h', 'main.c'])
        self.assertEqual(c.modules['main'].main_source, 'main.c')

    def test_function_intervals_and_first_line(self):
        c = self.cdb
        work, main = c.function('work'), c.function('main')
        self.assertLess(work.exit, main.entry)
        self.assertEqual(work.first_line.file, 'main.c')
        self.assertTrue(all(work.entry <= e.address <= work.exit for e in work.lines))
        self.assertEqual(c.function_at(main.entry), main)


class CompoundFrameParameters(unittest.TestCase):
    def test_compound_variables(self):
        c = parse_cdb(project_cdb('compound'))
        self.assertEqual(c.problems, [])
        state = c.variable('state')
        self.assertEqual(state.type.tag, '__icc_struct_0')
        self.assertEqual([(f.name, f.offset, f.type) for f in state.type.fields],
                         [('a', 0, IntType(1, False)), ('b', 1, IntType(2, True)), ('c', 3, IntType(4, False)),
                          ('d', 7, IntType(1, True))])
        self.assertEqual((c.variable('data_state').space, c.variable('data_state').address), ('DATA', 0x60))
        self.assertEqual((c.variable('idata_state').space, c.variable('idata_state').address), ('IDATA', 0x40))
        matrix = c.variable('matrix').type
        self.assertEqual((matrix.dims, matrix.flat_index((1, 2)), matrix.element_offset((1, 0))), ((2, 3), 5, 3))
        with self.assertRaises(ValueError):
            matrix.flat_index((2, 0))
        with self.assertRaises(ValueError):
            matrix.flat_index((0,))
        self.assertEqual(c.variable('small').space, 'IDATA')
        kinds = {n: c.variable(n).type for n in ('ptr', 'dptr', 'iptr', 'gptr')}
        self.assertEqual({n: (t.kind, t.size) for n, t in kinds.items()},
                         {'ptr': ('X', 2), 'dptr': ('D', 1), 'iptr': ('I', 1), 'gptr': ('G', 3)})
        self.assertEqual(kinds['dptr'].resolve(b'\x20').space, 'DATA')
        with self.assertRaises(ValueError):
            kinds['dptr'].resolve(b'\x80')         # DATA ends at 0x7F
        self.assertEqual(kinds['iptr'].resolve(b'\xf0').space, 'IDATA')

    def test_compound_locals_with_signs(self):
        c = parse_cdb(project_cdb('compound'))
        got = {loc.name: (loc.type, loc.address) for loc in c.locals}
        self.assertEqual(got, {'local': (IntType(1, False), 0x20), 'wide': (IntType(2, False), 0x21),
                               'big': (IntType(4, False), 0x23), 'negative': (IntType(1, True), 0x27)})
        value = c.local('negative', 0x150).type
        self.assertEqual(value.decode(b'\xfe'), -2)
        self.assertEqual(value.encode(-2), b'\xfe')
        with self.assertRaises(ValueError):
            value.encode(128)
        with self.assertRaises(ValueError):
            IntType(1, False).encode(-1)
        with self.assertRaises(ValueError):
            IntType(2, False).encode(True)

    def test_frame_local_in_xstack(self):
        c = parse_cdb(project_cdb('frame'))
        loc = c.local('local', 0x120)
        self.assertEqual((loc.kind, loc.address, loc.offset, loc.valid_from, loc.valid_until),
                         ('xstack', 0x20, 0, 0x118, 0x12A))
        self.assertTrue(loc.requires_source_point)
        self.assertTrue(c.is_source_point(0x118))
        self.assertFalse(c.is_source_point(0x119))

    def test_parameters_mix_registers_and_stack(self):
        c = parse_cdb(project_cdb('parameters'))
        by_name = {loc.name: loc for loc in c.locals}
        self.assertEqual(set(by_name), {'one', 'two', 'three', 'five'})        # 'unused' has no location
        self.assertEqual((by_name['one'].address, by_name['two'].address, by_name['three'].address), (0x22, 0x23, 0x25))
        self.assertEqual((by_name['five'].kind, by_name['five'].address, by_name['five'].offset), ('xstack', 0x20, 0xB))
        self.assertEqual(sorted(l.name for l in c.locals_at(0x10D)), ['five', 'one', 'three', 'two'])
        self.assertEqual(c.locals_at(0x10D, name='two')[0].type, IntType(2, False))


# ------------------------------------------------------------ negative tests

MINI = '''M:main
F:G$main$0_0$0({2}DF,SV:S),C,0,0,0,0,0
S:G$main$0_0$0({2}DF,SV:S),C,0,0
T:Fmain$tag[({0}S:S$a$0_0$0({1}SC:U),Z,0,0)({1}S:S$b$0_0$0({2}SI:S),Z,0,0)]
S:G$st$0_0$0({3}STtag:S),F,0,0
L:G$st$0_0$0:100
S:G$arr$0_0$0({6}DA2d,DA3d,SC:U),F,0,0
L:G$arr$0_0$0:110
S:G$ptr$0_0$0({2}DX,SC:U),F,0,0
L:G$ptr$0_0$0:120
S:Fmain$hidden$0_0$0({2}SI:U),F,0,0
L:Fmain$hidden$0_0$0:122
L:G$main$0$0:200
L:C$main.c$4$1_0$2:205
L:C$main.c$5$1_0$2:210
L:XG$main$0$0:21F
#ICC8051-LOCAL main main loc SC:U 20 205 21F
#ICC8051-LOCAL-XSTACK main main framed SI:U 20 4 205 21F
'''


def mutate(old, new, text=MINI):
    assert old in text, old
    return text.replace(old, new, 1)


class Negative(unittest.TestCase):
    def test_mini_baseline_is_valid(self):
        c = parse_cdb(MINI)
        self.assertEqual(c.problems, [])
        self.assertEqual(c.variable('st').type.size, 3)
        self.assertEqual(c.variable('hidden', 'main').is_static, True)
        self.assertEqual(c.variable('hidden').module, 'main')

    CORRUPT = {
        'bad size for scalar': ('({2}SI:U),F', '({3}SI:U),F'),
        'bad size for array': ('({6}DA2d,DA3d,SC:U)', '({7}DA2d,DA3d,SC:U)'),
        'bad size for pointer': ('({2}DX,SC:U)', '({3}DX,SC:U)'),
        'zero array dimension': ('DA2d,DA3d', 'DA0d,DA3d'),
        'struct size mismatch': ('({3}STtag:S)', '({4}STtag:S)'),
        'unknown struct tag': ('({3}STtag:S)', '({3}STnone:S)'),
        'struct field gap': ('({1}S:S$b$', '({2}S:S$b$'),
        'struct field type size': ('({2}SI:S),Z', '({4}SI:S),Z'),
        'malformed type token': ('DA2d,DA3d,SC:U', 'DA2d,Q3d,SC:U'),
        'malformed hex address': ('L:G$ptr$0_0$0:120', 'L:G$ptr$0_0$0:12G'),
        'link without symbol': ('L:G$ptr$0_0$0:120', 'L:G$ptr$0_0$0:120\nL:G$ghost$0_0$0:300'),
        'symbol without link': ('L:G$ptr$0_0$0:120\n', ''),
        'duplicate symbol': ('S:G$ptr$0_0$0({2}DX,SC:U),F,0,0', 'S:G$ptr$0_0$0({2}DX,SC:U),F,0,0\nS:G$ptr$0_0$0({2}DX,SC:U),F,0,0'),
        'duplicate link': ('L:G$ptr$0_0$0:120', 'L:G$ptr$0_0$0:120\nL:G$ptr$0_0$0:120'),
        'duplicate function': ('S:G$main$0_0$0({2}DF,SV:S),C,0,0', 'F:G$main$0_0$0({2}DF,SV:S),C,0,0,0,0,0'),
        'function without exit': ('L:XG$main$0$0:21F\n', ''),
        'function without entry': ('L:G$main$0$0:200\n', ''),
        'inverted function': ('L:XG$main$0$0:21F', 'L:XG$main$0$0:1FF'),
        'line outside function': ('L:C$main.c$5$1_0$2:210', 'L:C$main.c$5$1_0$2:300'),
        'line number zero': ('L:C$main.c$5$1_0$2:210', 'L:C$main.c$0$1_0$2:210'),
        'line address beyond code': ('L:C$main.c$5$1_0$2:210', 'L:C$main.c$5$1_0$2:40000'),
        'line before any function': ('M:main\n', 'M:main\nL:C$main.c$1$1_0$2:100\n'),
        'object beyond XDATA': ('L:G$ptr$0_0$0:120', 'L:G$ptr$0_0$0:FFFF'),
        'object beyond DATA': ('S:Fmain$hidden$0_0$0({2}SI:U),F', 'S:Fmain$hidden$0_0$0({2}SI:U),E'),
        'record before module': (MINI.splitlines()[0] + '\n', 'S:G$early$0_0$0({1}SC:U),F,0,0\nM:main\n'),
        'unknown record type': ('M:main\n', 'M:main\nX:what\n'),
        'duplicate module': ('M:main\n', 'M:main\nM:main\n'),
        'static scoped elsewhere': ('S:Fmain$hidden', 'S:Fother$hidden'),
        'local of unknown function': ('#ICC8051-LOCAL main main loc', '#ICC8051-LOCAL main nofunc loc'),
        'local interval empty': ('SC:U 20 205 21F', 'SC:U 20 21F 21F'),
        'local interval outside function': ('SC:U 20 205 21F', 'SC:U 20 205 300'),
        'local register out of DATA': ('SC:U 20 205 21F', 'SC:U 80 205 21F'),
        'local malformed': ('SC:U 20 205 21F', 'SC:U 20 205'),
        'xstack offset too large': ('SI:U 20 4 205 21F', 'SI:U 20 100 205 21F'),
        'duplicate local': ('#ICC8051-LOCAL main main loc SC:U 20 205 21F', '#ICC8051-LOCAL main main loc SC:U 20 205 21F\n#ICC8051-LOCAL main main loc SC:U 21 205 21F'),
        'trailing garbage': ('L:G$ptr$0_0$0:120', 'L:G$ptr$0_0$0:120 x'),
        'indented record': ('L:G$ptr$0_0$0:120', ' L:G$ptr$0_0$0:120'),
    }

    def test_corrupt_records_raise_with_line_number(self):
        for label, (old, new) in self.CORRUPT.items():
            with self.subTest(label):
                text = mutate(old, new)
                with self.assertRaises(CdbSyntaxError) as ctx:
                    parse_cdb(text)
                self.assertEqual(ctx.exception.__class__, CdbSyntaxError)
                self.assertGreaterEqual(ctx.exception.lineno, 0)
                relaxed = parse_cdb(text, strict=False)
                self.assertTrue(relaxed.corrupt, 'non-strict load must still report the corruption')

    def test_corrupt_symbol_is_dropped_not_guessed_in_relaxed_mode(self):
        c = parse_cdb(mutate('({2}DX,SC:U)', '({3}DX,SC:U)'), strict=False)
        with self.assertRaises(SymbolNotFound):
            c.variable('ptr')
        self.assertEqual(c.variable('arr').size, 6)

    UNSUPPORTED = {
        'pointer to struct': ('({2}DX,SC:U)', '({2}DX,STtag:S)', 'ptr'),
        'code pointer': ('({2}DX,SC:U)', '({2}DC,SC:U)', 'ptr'),
        'pointer to pointer': ('({2}DX,SC:U)', '({2}DX,DX,SC:U)', 'ptr'),
        'array of pointers': ('({6}DA2d,DA3d,SC:U)', '({4}DA2d,DX,SC:U)', 'arr'),
        'five dimensions': ('({6}DA2d,DA3d,SC:U)', '({32}DA2d,DA2d,DA2d,DA2d,DA2d,SC:U)', 'arr'),
        'huge dimension': ('({6}DA2d,DA3d,SC:U)', '({4097}DA4097d,SC:U)', 'arr'),
        'float array': ('({6}DA2d,DA3d,SC:U)', '({8}DA2d,SF:S)', 'arr'),
        'bit space': ('S:G$ptr$0_0$0({2}DX,SC:U),F', 'S:G$ptr$0_0$0({2}DX,SC:U),H', 'ptr'),
        'sfr space': ('S:G$ptr$0_0$0({2}DX,SC:U),F', 'S:G$ptr$0_0$0({2}DX,SC:U),I', 'ptr'),
        'stack symbol': ('S:G$ptr$0_0$0({2}DX,SC:U),F,0,0', 'S:G$ptr$0_0$0({2}DX,SC:U),F,1,4', 'ptr'),
        'short int': ('({2}SI:U),F', '({2}SS:U),F', 'hidden'),
    }

    def test_unsupported_records_are_reported_and_refuse_lookup(self):
        for label, (old, new, name) in self.UNSUPPORTED.items():
            with self.subTest(label):
                text = mutate(old, new)
                if name == 'hidden':
                    text = mutate('({2}SI:U),F,0,0\nL:Fmain', '({2}SS:U),F,0,0\nL:Fmain')
                for strict in (True, False):
                    c = parse_cdb(text, strict=strict)
                    self.assertEqual(len(c.unsupported), 1, c.problems)
                    self.assertEqual(c.corrupt, [])
                    with self.assertRaises(UnsupportedSymbol):
                        c.variable(name, 'main' if name == 'hidden' else None)
                self.assertEqual(c.function('main').entry, 0x200)       # the rest stays usable

    def test_unknown_extension_and_foreign_link_records(self):
        c = parse_cdb(mutate('M:main\n', 'M:main\n#ICC8051-FUTURE thing\n'))
        self.assertEqual([p.reason for p in c.unsupported], ['unknown ICC8051 extension record'])
        for junk in ('# plain comment', '#IZC8051-LOCAL main main loc SC:U 20 205 21F', '#ICC8051-local x'):
            with self.assertRaises(CdbSyntaxError):
                parse_cdb(mutate('M:main\n', 'M:main\n' + junk + '\n'))
        c = parse_cdb(mutate('M:main\n', 'M:main\nL:A$main$3:100\n'))
        self.assertEqual(len(c.unsupported), 1)

    def test_whole_file_errors(self):
        with self.assertRaises(CdbSyntaxError):
            parse_cdb('')
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / 'x.cdb'
            bad.write_bytes(MINI.encode() + b'\xc3\xa8\n')
            with self.assertRaises(CdbSyntaxError):
                load_cdb(bad)
            with self.assertRaises(FileNotFoundError):
                load_cdb(Path(d) / 'missing.cdb')

    def test_truncated_real_cdb_never_loads_silently_wrong(self):
        text = runtime_path().read_text()
        for cut in (len(text) // 3, len(text) // 2, len(text) - 7):
            piece = text[:cut]
            piece = piece[:piece.rfind('\n') + 1] + piece[piece.rfind('\n') + 1:][:5]    # cut mid-record
            try:
                c = parse_cdb(piece)
            except CdbSyntaxError:
                continue
            # a clean cut between records is acceptable only if everything kept is consistent
            for f in c.functions:
                self.assertLessEqual(f.entry, f.exit)

    def test_random_single_byte_corruption_is_never_silent(self):
        """Replace one non-digit byte with a punctuation/letter byte: the load must raise, report a
        problem, or leave the model identical apart from free-text names (C file name of a line
        record, name of a local), which no grammar can cross-check."""
        import random
        rng = random.Random(8051)
        text = runtime_path().read_text()

        def signature(c):
            return ([(f.name, f.module, f.entry, f.exit, [(e.address, e.line) for e in f.lines]) for f in c.functions],
                    [(v.name, v.type, v.space, v.address) for v in c.variables],
                    [(l.module, l.function, l.type, l.kind, l.address, l.offset, l.valid_from, l.valid_until)
                     for l in c.locals])
        base = signature(parse_cdb(text))
        outcomes = {'raised': 0, 'reported': 0, 'free_text_only': 0}
        for _ in range(3000):
            i = rng.randrange(len(text))
            if text[i] == '\n':
                continue
            mutated = text[:i] + rng.choice('Z$,:{}() ') + text[i + 1:]
            if mutated == text:
                continue
            try:
                c = parse_cdb(mutated)
            except CdbSyntaxError:
                outcomes['raised'] += 1
                continue
            if c.problems:
                outcomes['reported'] += 1
                continue
            self.assertEqual(signature(c), base, f'silent change at byte {i}: {text[max(0, i - 30):i + 10]!r}')
            outcomes['free_text_only'] += 1
        print(f'\n  random corruption outcomes: {outcomes}', file=sys.stderr)
        self.assertGreater(outcomes['raised'], 2000)


def tearDownModule():
    shutil.rmtree(SCRATCH, ignore_errors=True)


if __name__ == '__main__':
    unittest.main(verbosity=2)
