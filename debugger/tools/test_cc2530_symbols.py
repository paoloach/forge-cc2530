#!/usr/bin/env python3
"""Tests for cc2530_symbols.py (phase D).  No hardware, no fixed port.

    python3 tools/test_cc2530_symbols.py [-v] [TestClass[.test]]

Fixtures are built with the project toolchain into a temporary directory, with the same sources
as the existing regressions (test_project_cdb_compound.py, _frame.py, _parameters.py,
build_cc2530_runtime_fixture.py, build_cc2530_optimized_fixture.py) and run in s51 through
S51Target on a free port.  The expected values are those of test_mcp_compound_fixture.py,
test_mcp_frame_fixture.py, test_mcp_parameter_fixture.py and test_mcp_cc2530_hardware.py
(--wide/--generic/--frame/--params).  The full GenericApp CDB is checked offline with a fake target.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import cc2530_test_env as test_env  # noqa: E402
import build_cc2530_runtime_fixture  # noqa: E402,F401  (checks that the builder imports)
from cc2530_cdb import (AmbiguousSymbol, SymbolNotFound, UnsupportedSymbol, load_cdb, parse_cdb)  # noqa: E402
from cc2530_engine import Engine  # noqa: E402
from cc2530_symbols import (NullPointer, OutOfRange, ScopeError, SymbolError, Symbols, TargetError,  # noqa: E402
                            UnsupportedAccess, format_value)
from cc2530_target import BackendError, S51Target, Target  # noqa: E402

SCRATCH = Path(tempfile.mkdtemp(prefix='cc2530-symbols-test-'))
_cache = {}

CC, ASR, LINK = (test_env.tools()[name] for name in ('icc8051', 'a8051', 'xlink'))


def cached(key, build):
    if key not in _cache:
        try:
            _cache[key] = build()
        except unittest.SkipTest as exc:
            _cache[key] = exc
    if isinstance(_cache[key], unittest.SkipTest):
        raise _cache[key]
    return _cache[key]


def need_toolchain():
    test_env.require_tools()
    if not (shutil.which('s51') or os.access('/usr/sbin/s51', os.X_OK)):
        raise unittest.SkipTest('s51 not found')


def run_tool(cmd, env, timeout=60):
    p = subprocess.run([str(x) for x in cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout, env=env)
    if p.returncode:
        raise RuntimeError(p.stdout.decode(errors='replace'))
    return p.stdout.decode(errors='replace')


# ------------------------------------------------------------------------ fixture sources
# (copied verbatim from the existing project regressions so that the values are the same)

COMPOUND_C = '''struct Sample { unsigned char a; signed int b; unsigned long c; signed char d; }; struct WithArray { unsigned char a[2]; }; struct WithPointer { unsigned char *p; }; struct Inner { unsigned char x; }; struct Nested { struct Inner inner; unsigned char y; }; union Union { unsigned char a; unsigned int b; }; __no_init volatile struct Sample state; __no_init __data struct Sample data_state; __no_init __idata struct Sample idata_state; __no_init struct WithArray with_array; __no_init struct WithPointer with_pointer; __no_init struct Nested nested; __no_init union Union union_value; __no_init volatile unsigned char bytes[4];
__no_init unsigned char __xdata *ptr; __no_init volatile unsigned char matrix[2][3]; __no_init unsigned char __data *dptr; __no_init unsigned char __idata *iptr; __no_init unsigned char __generic *gptr; __no_init unsigned char __generic *gdata; __no_init unsigned char __generic *gcode; __no_init unsigned char __generic *gunknown; __no_init unsigned char __idata small[2];
void main(void) {
 unsigned char local = 17; unsigned int wide = 0x1234; unsigned long big = 0x12345678UL; signed char negative = -3; { volatile unsigned char inner = 7; bytes[0] = inner; }
 bytes[0] = local;
 if (wide) bytes[1] = 34;
 if (big) bytes[2] = 51; matrix[1][2] = 77;
 if (negative < 0) bytes[3] = 68; dptr = (unsigned char __data *)0x20; iptr = (unsigned char __idata *)0x20; small[0] = 0x55; small[1] = 0x66;
 state.a = 0x11; state.b = -0x1234; state.c = 0x89abcdefUL; state.d = -5; data_state.a = 0x22; data_state.b = 0x1234; data_state.c = 0x12345678UL; data_state.d = 7; idata_state.a = 0x33; idata_state.b = -2; idata_state.c = 4; idata_state.d = -8; ptr = (unsigned char __xdata *)bytes; gptr = (unsigned char __generic *)ptr; gdata = (unsigned char __generic *)dptr; gcode = (unsigned char __generic *)main; gunknown = (unsigned char __generic *)dptr; ((unsigned char __xdata *)&gunknown)[2] = 0xff;
 for (;;) {}
}
'''
BOOT_NEAR = ' NAME boot\n EXTERN main\n RSEG BOOT:CODE:ROOT(0)\n LJMP main\n END\n'
XSTORE = ('?XSTORE_R2345:\n MOV A,R2\n MOVX @DPTR,A\n INC DPTR\n MOV A,R3\n MOVX @DPTR,A\n INC DPTR\n MOV A,R4\n'
          ' MOVX @DPTR,A\n INC DPTR\n MOV A,R5\n MOVX @DPTR,A\n RET\n')
COMMON_CC = ['--debug', '--core=plain', '--dptr=16,1', '--data_model=small', '--code_model=near',
             '--nr_virtual_regs', '16', '--no_inline', '--no_cross_call', '-On']

FRAME_C = '''__no_init unsigned int __xdata *ptr;
void main(void) {
 unsigned int local = 0x4567;
 ptr = &local;
 __asm("NOP");
 for (;;) {}
}
'''
FRAME_BOOT = ''' NAME boot
 EXTERN main
 EXTERN ?XSP
 RSEG BOOT:CODE:ROOT(0)
 MOV ?XSP,#0x80
 MOV ?XSP+1,#0x01
 LJMP main
 END
'''
FRAME_STUB = ''' NAME stub
 PUBLIC ?FUNC_ENTER_XDATA
 PUBLIC ?ALLOC_XSTACK8
 PUBLIC ?XSTACK_DISP0_8
 PUBLIC ?XSP
 PUBLIC ?V0
 RSEG STUB:CODE:ROOT(0)
?FUNC_ENTER_XDATA:
 RET
?ALLOC_XSTACK8:
 ADD A,?XSP
 MOV ?XSP,A
 MOV A,?XSP+1
 ADDC A,#0xff
 MOV ?XSP+1,A
 RET
?XSTACK_DISP0_8:
 ADD A,?XSP
 MOV DPL,A
 CLR A
 ADDC A,?XSP+1
 MOV DPH,A
 RET
 RSEG VDATA:DATA:ROOT(0)
?XSP:
 DS 2
?V0:
 DS 1
 END
'''

PARAMS_C = '''__no_init volatile unsigned char result;
void target(unsigned char one, unsigned int two, unsigned char three, unsigned char unused, unsigned int five) {
 result = one;
 result = two;
 result = three;
 result = five;
 for (;;) {}
}
'''
PARAMS_BOOT = ''' NAME boot
 EXTERN target
 EXTERN ?XSP
 RSEG BOOT:CODE:ROOT(0)
 MOV ?XSP,#0x80
 MOV ?XSP+1,#0x01
 MOV DPTR,#0x0180
 MOV A,#0x78
 MOVX @DPTR,A
 INC DPTR
 MOV A,#0x56
 MOVX @DPTR,A
 MOV R1,#0x2a
 MOV R2,#0x34
 MOV R3,#0x12
 MOV R4,#0x56
 LJMP target
 END
'''


def params_stub():
    vregs = ''.join(f' PUBLIC ?V{i}\n' for i in range(16))
    vdata = ''.join(f'?V{i}:\n DS 1\n' for i in range(16))
    return (''' NAME stub
 PUBLIC ?FUNC_ENTER_XDATA
 PUBLIC ?XSTACK_DISP0_8
 PUBLIC ?XSP
''' + vregs + ''' RSEG STUB:CODE:ROOT(0)
?FUNC_ENTER_XDATA:
 ADD A,?XSP
 MOV ?XSP,A
 MOV A,?XSP+1
 ADDC A,#0xff
 MOV ?XSP+1,A
 RET
?XSTACK_DISP0_8:
 ADD A,?XSP
 MOV DPL,A
 CLR A
 ADDC A,?XSP+1
 MOV DPH,A
 RET
 RSEG VDATA:DATA:ROOT(0)
?XSP:
 DS 2
''' + vdata + ' END\n')


def build_small(name, source, source_name, boot, stub, zones, exe_name):
    def build():
        need_toolchain()
        d = SCRATCH / name
        d.mkdir()
        (d / source_name).write_text(source)
        (d / 'boot.s51').write_text(boot)
        (d / 'stub.s51').write_text(stub)
        env = dict(os.environ, ICC8051_A8051=str(ASR))
        run_tool([CC, d / source_name, '-o', d, *COMMON_CC], env)
        for n in ('boot', 'stub'):
            run_tool([ASR, d / f'{n}.s51', '-o', d / f'{n}.r51', '-S'], env)
        stem = Path(source_name).stem
        run_tool([LINK, d / 'boot.r51', d / f'{stem}.r51', d / 'stub.r51', *zones, '-Fintel-extended',
                  '-o', d / f'{exe_name}.ihx', '--cdb', d / f'{exe_name}.cdb'], env)
        return d
    return cached(name, build)


def compound_fixture():
    vregs = ''.join(f' PUBLIC ?V{i}\n' for i in range(16))
    vdata = ''.join(f'?V{i}:\n DS 1\n' for i in range(16))
    stub = (' NAME stub\n PUBLIC ?FUNC_ENTER_XDATA\n PUBLIC ?XSTORE_R2345\n' + vregs +
            ' RSEG STUB:CODE:ROOT(0)\n?FUNC_ENTER_XDATA:\n RET\n' + XSTORE + ' RSEG VDATA:DATA:ROOT(0)\n' + vdata + ' END\n')
    zones = ['-Z(CODE)BOOT=0-2', '-Z(CODE)NEAR_CODE=100-2ff', '-Z(CODE)STUB=300-3ff', '-Z(XDATA)XDATA_N=100-1ff',
             '-Z(DATA)VDATA=20-3f', '-Z(IDATA)IDATA_N=40-5f', '-Z(DATA)DATA_N=60-7f']
    return build_small('compound', COMPOUND_C, 'main.c', BOOT_NEAR, stub, zones, 'main')


def frame_fixture():
    zones = ['-Z(CODE)BOOT=0-ff', '-Z(CODE)NEAR_CODE=100-2ff', '-Z(CODE)STUB=300-3ff', '-Z(XDATA)XDATA_N=100-1ff',
             '-Z(DATA)VDATA=20-7f']
    return build_small('frame', FRAME_C, 'main.c', FRAME_BOOT, FRAME_STUB, zones, 'main')


def params_fixture():
    zones = ['-Z(CODE)BOOT=0-ff', '-Z(CODE)NEAR_CODE=100-2ff', '-Z(CODE)STUB=300-3ff', '-Z(XDATA)XDATA_N=100-1ff',
             '-Z(DATA)VDATA=20-7f']
    return build_small('params', PARAMS_C, 'unit.c', PARAMS_BOOT, params_stub(), zones, 'unit')


def script_fixture(key, script, *args):
    def build():
        need_toolchain()
        zstack = test_env.zstack_projects()
        out = SCRATCH / key
        subprocess.run([sys.executable, str(HERE / script), str(out), *args, '--zstack-projects', str(zstack)],
                       check=True, capture_output=True, timeout=300, env=test_env.build_env())
        return out
    return cached(key, build)


def runtime_fixture():
    return script_fixture('runtime', 'build_cc2530_runtime_fixture.py')


def optimized_fixture():
    return script_fixture('optimized', 'build_cc2530_optimized_fixture.py')


def engine_fixture():
    def build():
        need_toolchain()
        out = SCRATCH / 'engine'
        subprocess.run([sys.executable, str(HERE / 'build_cc2530_engine_fixture.py'), str(out),
                        '--zstack-projects', str(test_env.zstack_projects())],
                       check=True, capture_output=True, timeout=300, env=test_env.build_env())
        return out
    return cached('engine', build)


def wait_gone(pid, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            os.killpg(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


class Session(unittest.TestCase):
    """Opens S51Target + Engine + Symbols on a fixture directory and checks for orphan s51 processes."""

    def open(self, directory, program='main', **kw):
        directory = Path(directory)
        target = S51Target(directory / f'{program}.ihx', timeout=20).open()
        pid = target._proc.pid

        def cleanup():
            target.close()
            self.assertTrue(wait_gone(pid), 'orphan s51 process group')
        self.addCleanup(cleanup)
        self.cdb = load_cdb(directory / f'{program}.cdb')
        self.engine = Engine(self.cdb, target)
        self.sym = Symbols(self.cdb, self.engine, **kw)
        self.target = target
        return self.sym

    def stop_at_line(self, file, line, run=False):
        self.engine.break_line(file, line)
        ev = self.engine.run() if run else self.engine.cont()
        self.assertEqual(ev.reason, 'breakpoint', ev)
        return ev

    def mem(self, space, address, length):
        return list(self.target.read(space, address, length))

    def addr(self, name):
        return self.cdb.variable(name).address


# ------------------------------------------------------------------------ compound fixture
class Compound(Session):
    def setUp(self):
        self.d = compound_fixture()
        self.open(self.d)
        self.engine.break_function('main')
        ev = self.engine.run()
        self.assertEqual((ev.reason, ev.position.function), ('breakpoint', 'main'))

    def test_full_sequence_of_the_mcp_regression(self):
        s, cdb = self.sym, self.cdb
        # at the body of main nothing is initialised yet
        with self.assertRaises(ScopeError):
            s.read_local('local')
        self.stop_at_line('main.c', 9)
        r = s.read_local('local')
        self.assertEqual(r.value, 17)
        self.assertEqual(r.space, 'idata')
        self.assertEqual(r.raw, bytes([17]))
        self.assertEqual(s.read_local('wide').value, 0x1234)
        self.assertEqual(s.read_local('big').value, 0x12345678)
        self.assertEqual(s.read_local('negative').value, -3)
        w = s.write_local('local', 19)
        self.assertTrue(w.verified and w.changed)
        self.assertEqual((w.previous_value, w.value), (17, 19))
        self.assertEqual(s.read_local('local').value, 19)
        self.assertEqual(self.mem('idata', r.address, 1), [19])
        s.write_local('local', 17)
        with self.assertRaises(ScopeError):
            s.read_local('inner')            # block-scoped local: no CDB record
        with self.assertRaises(ScopeError):
            s.write_local('inner', 1)
        self.stop_at_line('main.c', 10)
        with self.assertRaises(ScopeError):
            s.read_local('local')            # after the last source point of its range

        self.assertEqual(s.read_array('bytes', count=4).value, [17, 34, 51, 68])
        self.assertEqual(s.read_pointer('ptr', index=1, count=2).value, [34, 51])
        data_byte = self.mem('idata', 0x20, 1)[0]
        self.assertEqual(s.read_pointer('dptr').value, [data_byte])
        self.assertEqual(s.read_pointer('iptr').value, [data_byte])

        gx_raw = self.mem('xdata', self.addr('gptr'), 3)
        gx = s.read_pointer('gptr', count=2)
        self.assertEqual(gx_raw[2], 0)
        self.assertEqual(gx.value, [17, 34])
        self.assertEqual(gx.details['pointer_space'], 'xdata')
        self.assertEqual(gx.details['pointer'], int.from_bytes(bytes(gx_raw[:2]), 'little'))
        self.assertEqual(gx.to_dict()['memory']['space'], 'xdata')
        gd_raw = self.mem('xdata', self.addr('gdata'), 3)
        gd = s.read_pointer('gdata')
        self.assertEqual(gd_raw, [0x20, 0, 1])
        self.assertEqual(gd.value, [data_byte])
        self.assertEqual(gd.details['pointer_space'], 'idata')
        self.assertEqual((gd.to_dict()['memory']['space'], gd.address, list(gd.raw)), ('idata', 0x20, [data_byte]))
        gc_raw = self.mem('xdata', self.addr('gcode'), 3)
        gu_raw = self.mem('xdata', self.addr('gunknown'), 3)
        self.assertEqual(gc_raw, [0, 1, 0x80])
        self.assertEqual(gu_raw, [0x20, 0, 0xff])
        for name, raw in (('gcode', gc_raw), ('gunknown', gu_raw)):
            with self.assertRaises(UnsupportedAccess):
                s.read_pointer(name)
            with self.assertRaises(UnsupportedAccess):
                s.write_pointer(name, 0, 1)
            self.assertEqual(self.mem('xdata', self.addr(name), 3), raw)
            # reading the pointer variable itself is fine and reports the tag, never a guess
            v = s.read_variable(name)
            self.assertEqual(v.details['tag'], raw[2])
            self.assertIsNone(v.details['tag_space'])

        # arrays
        self.assertEqual(s.read_variable('small').text.split('=')[1].split('(')[0].replace(' ', ''), '{0x55,0x66}')
        self.assertEqual(s.read_variable('small').value, [0x55, 0x66])
        s.write_array('small', [1], 0x77)
        self.assertEqual(s.read_variable('small').value, [0x55, 0x77])
        s.write_array('small', [1], 0x66)
        with self.assertRaises(OutOfRange):
            s.read_pointer('dptr', index=96)
        with self.assertRaises(OutOfRange):
            s.read_pointer('iptr', index=224)
        m = s.read_array('matrix', indices=[1, 2])
        self.assertEqual((m.details['dimensions'], m.value, m.type), ([2, 3], 77, 'unsigned char'))
        self.assertTrue(s.write_array('matrix', [1, 2], 88).verified)
        self.assertEqual(s.read_array('matrix', indices=[1, 2]).value, 88)
        self.assertEqual(s.read_array('matrix', start=0, count=6).value[5], 88)
        s.write_array('matrix', [1, 2], 77)
        self.assertTrue(s.write_pointer('ptr', 1, 90).verified)
        self.assertEqual(s.read_array('bytes', start=1).value, [90])
        s.write_pointer('ptr', 1, 34)
        w = s.write_pointer('gptr', 2, 90)
        self.assertTrue(w.verified)
        self.assertEqual((w.previous_value, w.space), (51, 'xdata'))
        self.assertEqual(s.read_array('bytes', start=2).value, [90])
        s.write_pointer('gptr', 2, 51)
        self.assertEqual(s.read_array('bytes', start=2).value, [51])
        replacement = 0xA5 if data_byte != 0xA5 else 0x5A
        w = s.write_pointer('gdata', 0, replacement)
        self.assertTrue(w.verified)
        self.assertEqual((w.previous_value, w.space), (data_byte, 'idata'))
        self.assertEqual(self.mem('idata', 0x20, 1), [replacement])
        self.assertEqual(s.read_pointer('gdata').value, [replacement])
        s.write_pointer('gdata', 0, data_byte)
        self.assertEqual(self.mem('idata', 0x20, 1), [data_byte])

        # refusals leave RAM unchanged
        with self.assertRaises(OutOfRange):
            s.write_pointer('gptr', 2, 256)
        with self.assertRaises(OutOfRange):
            s.read_pointer('gptr', index=8192)
        with self.assertRaises(OutOfRange):
            s.read_pointer('gdata', index=224)
        self.assertEqual(s.read_array('bytes', count=4).value, [17, 34, 51, 68])
        with self.assertRaises(OutOfRange):
            s.write_array('matrix', [1, 2], 256)
        with self.assertRaises(OutOfRange):
            s.read_array('matrix', indices=[2, 0])
        with self.assertRaises(OutOfRange):
            s.read_array('bytes', start=3, count=2)
        with self.assertRaises(OutOfRange):
            s.read_pointer('ptr', index=8192)
        self.assertEqual(s.read_array('matrix', indices=[1, 2]).value, 77)

    def test_indices_and_slice_rules(self):
        s = self.sym
        self.stop_at_line('main.c', 10)
        for bad in ([1], [0, 0, 0], [0, 3], [-1, 0], [True, 0]):
            with self.assertRaises(OutOfRange, msg=bad):
                s.read_array('matrix', indices=bad)
        with self.assertRaises(OutOfRange):
            s.read_array('matrix', indices=[0, 0], start=1)
        with self.assertRaises(OutOfRange):
            s.read_array('matrix', indices=[0, 0], count=2)
        with self.assertRaises(OutOfRange):
            s.read_array('bytes', start=-1)
        with self.assertRaises(OutOfRange):
            s.read_array('bytes', count=0)
        with self.assertRaises(OutOfRange):
            s.write_array('matrix', [0], 1)
        with self.assertRaises(UnsupportedAccess):
            s.read_array('ptr')              # a pointer is not an array
        with self.assertRaises(UnsupportedAccess):
            s.read_pointer('bytes')
        flat = s.read_array('matrix', start=0, count=6)
        self.assertEqual(flat.value[5], 77)
        self.assertEqual(s.read_array('matrix', start=5).value, [77])
        self.assertEqual(flat.address, self.addr('matrix'))

    def test_scalars_and_wrong_types(self):
        s = self.sym
        self.stop_at_line('main.c', 10)
        with self.assertRaises(UnsupportedAccess):
            s.write_variable('bytes', 1)          # array
        with self.assertRaises(UnsupportedAccess):
            s.write_variable('ptr', 1)            # pointer
        with self.assertRaises(SymbolNotFound):
            s.read_variable('nosuch')
        with self.assertRaises(SymbolError):
            s.read_variable('a b')
        with self.assertRaises(SymbolError):
            s.read_variable('x', module='a-b')
        with self.assertRaises(OutOfRange):
            s.write_array('bytes', [0], 1 << 70)
        with self.assertRaises(SymbolError):
            s.write_array('bytes', [0], True)
        with self.assertRaises(SymbolError):
            s.write_array('bytes', [0], 1.5)

    def test_struct_fields_and_write(self):
        s = self.sym
        self.stop_at_line('main.c', 10)
        st = s.read_struct('state')
        self.assertEqual(st.value, {'a': 0x11, 'b': -0x1234, 'c': 0x89ABCDEF, 'd': -5})
        self.assertEqual(s.read_struct('data_state').value, {'a': 0x22, 'b': 0x1234, 'c': 0x12345678, 'd': 7})
        self.assertEqual(s.read_struct('idata_state').value, {'a': 0x33, 'b': -2, 'c': 4, 'd': -8})
        self.assertEqual(st.space, 'xdata')
        self.assertEqual(s.read_struct('data_state').space, 'data')
        w = s.write_struct_field('state', 'b', -2)
        self.assertEqual((w.previous_value, w.value, w.verified), (-0x1234, -2, True))
        self.assertEqual(s.read_struct('state').value['b'], -2)
        s.write_struct_field('state', 'b', -0x1234)
        with self.assertRaises(OutOfRange):
            s.write_struct_field('state', 'd', 128)
        with self.assertRaises(SymbolNotFound):
            s.write_struct_field('state', 'zz', 1)
        # records the CDB model does not represent are refused, never guessed
        for name in ('with_array', 'with_pointer', 'nested', 'union_value'):
            try:
                v = s.read_variable(name)
            except (UnsupportedSymbol, UnsupportedAccess, SymbolNotFound):
                continue
            # opaque byte arrays (unsigned char[n]) are the generator's way to describe them
            self.assertEqual(v.type.split('[')[0], 'unsigned char', name)

    def test_variable_writes_signed_unsigned(self):
        s = self.sym
        self.stop_at_line('main.c', 10)
        before = s.read_struct('state').raw
        for name, value in (('a', 0x12), ('b', 0x7FFF), ('c', 0xFFFFFFFF), ('d', -128)):
            w = s.write_struct_field('state', name, value)
            self.assertEqual(s.read_struct('state').value[name], value)
            self.assertTrue(w.changed)
        for name, value in (('a', 256), ('b', 0x8000), ('c', 1 << 32), ('d', -129), ('a', -1)):
            with self.assertRaises(OutOfRange):
                s.write_struct_field('state', name, value)
        # restore
        for f, v in {'a': 0x11, 'b': -0x1234, 'c': 0x89ABCDEF, 'd': -5}.items():
            s.write_struct_field('state', f, v)
        self.assertEqual(s.read_struct('state').raw, before)
        # unchanged write is not issued
        w = s.write_struct_field('state', 'a', 0x11)
        self.assertEqual((w.changed, w.verified), (False, True))

    def test_raw_memory_and_registers(self):
        s = self.sym
        self.stop_at_line('main.c', 10)
        r = s.read_memory('xdata', self.addr('bytes'), 4)
        self.assertEqual((r.value, r.space), ([17, 34, 51, 68], 'xdata'))
        self.assertEqual(s.read_memory('idata', 0x20, 1).raw, bytes(self.mem('idata', 0x20, 1)))
        self.assertEqual(s.read_memory('data', 0x20, 1).memory_space, 'idata')
        for args in (('xdata', 0x2000, 1), ('xdata', 0x1FFF, 2), ('idata', 0xFF, 2), ('data', 0x7F, 2),
                     ('idata', 0, 65), ('idata', 0, 0), ('idata', -1, 1), ('sfr', 0x80, 1), ('code', 0, 1)):
            with self.assertRaises(SymbolError, msg=args):
                s.read_memory(*args)
        regs = s.read_registers()
        self.assertIn('SP', regs['registers'])
        self.assertEqual(regs['position'].function, 'main')
        self.assertEqual(regs['registers']['PC'], regs['position'].address)

    def test_stable_text_and_dict(self):
        s = self.sym
        self.stop_at_line('main.c', 10)
        a = s.read_array('matrix', start=0, count=6)
        self.assertEqual(a.text, s.read_array('matrix', start=0, count=6).text)
        d = a.to_dict()
        self.assertEqual(sorted(d), sorted(a.to_dict()))
        self.assertEqual(d['values'], a.value)
        self.assertEqual(d['position']['function'], 'main')
        self.assertEqual(d['position']['line'], 10)
        self.assertEqual(format_value(self.cdb.variable('matrix').type, [0, 0, 0, 0, 0, 77]),
                         '{{0x00, 0x00, 0x00}, {0x00, 0x00, 0x4d}}')
        self.assertEqual(s.read_variable('bytes').text.split('  ')[0], 'bytes = {0x11, 0x22, 0x33, 0x44}')

    def test_limits_of_the_instance(self):
        s = Symbols(self.cdb, self.engine, xdata_ram=0x100)
        self.stop_at_line('main.c', 10)
        with self.assertRaises(OutOfRange):
            s.read_variable('bytes')              # XDATA 0x100.. is above the configured SRAM size
        with self.assertRaises(ValueError):
            Symbols(self.cdb, self.engine, max_bytes=0)
        small = Symbols(self.cdb, self.engine, max_bytes=2)
        with self.assertRaises(OutOfRange):
            small.read_array('bytes', count=3)
        self.assertEqual(small.read_array('bytes', count=2).value, [17, 34])

    def test_running_cpu_refused(self):
        self.stop_at_line('main.c', 10)
        self.engine.remove_all()
        import threading
        t = threading.Thread(target=lambda: self.engine.cont(timeout=3), daemon=True)
        t.start()
        time.sleep(0.5)
        try:
            with self.assertRaises(TargetError):
                self.sym.read_variable('bytes')
            with self.assertRaises(TargetError):
                self.sym.read_local('local')
        finally:
            self.engine.interrupt()
            t.join(10)
        self.assertEqual(self.sym.read_array('bytes', count=4).value, [17, 34, 51, 68])


class Frame(Session):
    def test_frame_local_and_pointer(self):
        d = frame_fixture()
        s = self.open(d)
        self.engine.break_function('main')
        self.assertEqual(self.engine.run().position.function, 'main')
        with self.assertRaises(ScopeError):
            s.read_local('local')
        self.engine.step()
        local = s.read_local('local')
        self.assertEqual((local.value, local.space), (0x4567, 'xdata'))
        self.assertEqual(list(local.raw), [0x67, 0x45])
        self.assertEqual(local.details['location'], 'xstack')
        self.assertEqual(local.address, local.details['xsp'] + local.details['frame_offset'])
        w = s.write_local('local', 0x5678)
        self.assertTrue(w.verified and w.changed)
        self.assertEqual(s.read_local('local').value, 0x5678)
        s.write_local('local', 0x4567)
        self.engine.step()
        p = s.read_pointer('ptr')
        self.assertEqual(p.details['pointer'], local.address)
        self.assertEqual(p.value, [0x4567])
        w = s.write_pointer('ptr', 0, 0x4568)
        self.assertEqual((w.previous_value, w.value), (0x4567, 0x4568))
        self.assertEqual(s.read_local('local').value, 0x4568)

    def test_frame_local_needs_a_source_point(self):
        d = frame_fixture()
        s = self.open(d)
        self.engine.break_function('main')
        self.engine.run()
        self.engine.step()
        self.assertTrue(s.read_local('local').position.source_point)
        # one instruction further the PC may be mid-line; at a non source point it must be refused
        found = False
        for _ in range(12):
            self.engine.step_instruction()
            pos = self.engine.position()
            loc = self.cdb.locals_at(pos.address, 'local')
            if loc and not pos.source_point:
                with self.assertRaises(ScopeError) as cm:
                    s.read_local('local')
                self.assertIn('source point', str(cm.exception))
                found = True
                break
        self.assertTrue(found, 'no mid-line PC inside the local range was found')


class Parameters(Session):
    def test_parameters(self):
        d = params_fixture()
        s = self.open(d, program='unit')
        with self.assertRaises(ScopeError):
            s.read_local('one')               # before the program has run
        self.engine.break_function('target')
        self.assertEqual(self.engine.run().position.function, 'target')
        self.assertEqual(s.read_local('one').value, 0x2A)
        self.assertEqual(s.read_local('two').value, 0x1234)
        self.assertEqual(s.read_local('three').value, 0x56)
        five = s.read_local('five')
        self.assertEqual((five.value, five.space), (0x5678, 'xdata'))
        with self.assertRaises(ScopeError):
            s.read_local('unused')
        with self.assertRaises(ScopeError):
            s.write_local('unused', 1)
        # write and restore each parameter
        for name, alt in (('one', 0x2B), ('two', 0x4321), ('three', 0x65), ('five', 0x1111)):
            before = s.read_local(name)
            s.write_local(name, alt)
            self.assertEqual(s.read_local(name).value, alt)
            self.assertEqual(self.mem(before.memory_space, before.address, len(before.raw)),
                             list(alt.to_bytes(len(before.raw), 'little')))
            s.write_local(name, before.value)
            self.assertEqual(s.read_local(name).raw, before.raw)


# ------------------------------------------------------------------------ runtime fixture
class Runtime(Session):
    """fixtures/cc2530_runtime_smoke: banked, large, xdata_reentrant; the same values as test_mcp_cc2530_hardware."""

    def setUp(self):
        self.d = runtime_fixture()
        self.open(self.d)
        self.engine.break_line('main.c', 34)
        ev = self.engine.run()
        self.assertEqual(ev.position.line, 34, ev)

    def test_wide_and_signed(self):
        s = self.sym
        self.assertEqual(s.read_variable('wide_u').value, 0x89ABCDEF)
        self.assertEqual(s.read_variable('wide_s').value, -123456789)
        self.assertEqual(s.read_variable('wide_u').text.split('  ')[0], 'wide_u = 2309737967')
        for name, original, alt, bad in (('wide_u', 0x89ABCDEF, 0x12345678, 1 << 32),
                                         ('wide_s', -123456789, -987654321, 1 << 31)):
            w = s.write_variable(name, alt)
            self.assertEqual((w.value, w.previous_value, w.verified), (alt, original, True))
            self.assertEqual(self.mem('xdata', self.addr(name), 4), list(alt.to_bytes(4, 'little', signed=alt < 0)))
            s.write_variable(name, original)
            with self.assertRaises(OutOfRange):
                s.write_variable(name, bad)
        with self.assertRaises(OutOfRange):
            s.write_variable('wide_s', -(1 << 31) - 1)
        self.assertEqual(self.mem('xdata', self.addr('wide_u'), 8),
                         list((0x89ABCDEF).to_bytes(4, 'little')) + list((-123456789).to_bytes(4, 'little', signed=True)))

    def test_generic_pointers(self):
        s = self.sym
        a = self.addr
        self.assertEqual(self.mem('xdata', a('gx'), 3), list(a('bytes').to_bytes(2, 'little')) + [0])
        self.assertEqual(self.mem('xdata', a('gd'), 3), list(a('dval').to_bytes(2, 'little')) + [1])
        self.assertEqual(self.mem('xdata', a('gc'), 3)[2], 0x80)
        self.assertEqual(self.mem('xdata', a('gu'), 3)[2], 0xFF)
        gx = s.read_pointer('gx', count=4)
        self.assertEqual((gx.value, gx.details['pointer_space']), ([0x11, 0x22, 0x33, 0x44], 'xdata'))
        self.assertEqual(gx.value, self.mem('xdata', a('bytes'), 4))
        s.write_pointer('gx', 2, 0x90)
        self.assertEqual(s.read_pointer('gx', index=2).value, [0x90])
        self.assertEqual(s.read_variable('bytes').value[2], 0x90)
        s.write_pointer('gx', 2, 0x33)
        gd = s.read_pointer('gd')
        self.assertEqual((gd.details['pointer_space'], gd.value, gd.details['pointer']), ('idata', [0x5A], a('dval')))
        s.write_pointer('gd', 0, 0xA5)
        self.assertEqual(self.mem('idata', a('dval'), 1), [0xA5])
        s.write_pointer('gd', 0, 0x5A)
        for name, tag in (('gc', 0x80), ('gu', 0xFF)):
            before = self.mem('xdata', a(name), 3)
            self.assertEqual(before[2], tag)
            with self.assertRaises(UnsupportedAccess):
                s.read_pointer(name)
            with self.assertRaises(UnsupportedAccess):
                s.write_pointer(name, 0, 1)
            self.assertEqual(self.mem('xdata', a(name), 3), before)
        self.assertEqual(self.mem('xdata', a('bytes'), 4), [0x11, 0x22, 0x33, 0x44])

    def test_frame_local_and_pointer(self):
        s = self.sym
        xsp = int.from_bytes(bytes(self.mem('idata', 0x0C, 2)), 'little')
        self.assertTrue(0x401 - 0x40 <= xsp < 0x401, hex(xsp))
        local = s.read_local('local')
        self.assertEqual((local.value, local.space), (0x4567, 'xdata'))
        self.assertEqual(local.address, xsp + 0)
        self.assertEqual(self.mem('xdata', local.address, 2), [0x67, 0x45])
        self.assertEqual(int.from_bytes(bytes(self.mem('xdata', self.addr('lptr'), 2)), 'little'), local.address)
        self.assertEqual(s.read_pointer('lptr').value, [0x4567])
        s.write_local('local', 0x5678)
        self.assertEqual(self.mem('xdata', local.address, 2), [0x78, 0x56])
        self.assertEqual(s.read_pointer('lptr').value, [0x5678])
        s.write_local('local', 0x4567)
        self.assertEqual(int.from_bytes(bytes(self.mem('idata', 0x0C, 2)), 'little'), xsp)

    def test_parameters_in_callee(self):
        s = self.sym
        self.engine.remove_all()
        self.engine.break_line('main.c', 18)
        ev = self.engine.cont()
        self.assertEqual(ev.position.line, 18)
        xsp = int.from_bytes(bytes(self.mem('idata', 0x0C, 2)), 'little')
        values = {'one': 0x2A, 'two': 0x1234, 'three': 0x56, 'four': 0x789A}
        alternates = {'one': 0x2B, 'two': 0x4321, 'three': 0x65, 'four': 0x1111}
        for name, value in values.items():
            r = s.read_local(name)
            self.assertEqual(r.value, value, name)
            size = len(r.raw)
            self.assertEqual(r.raw, value.to_bytes(size, 'little'))
            if name == 'four':
                self.assertEqual(r.space, 'xdata')
                self.assertGreaterEqual(r.address, xsp)
            else:
                self.assertEqual(r.space, 'idata')
            self.assertEqual(self.mem(r.memory_space, r.address, size), list(value.to_bytes(size, 'little')))
        with self.assertRaises(ScopeError):
            s.read_local('local')             # main's local is out of scope in callee
        for name in values:
            where = s.read_local(name)
            s.write_local(name, alternates[name])
            self.assertEqual(s.read_local(name).value, alternates[name])
            s.write_local(name, values[name])
            self.assertEqual(s.read_local(name).raw, where.raw)


# ------------------------------------------------------------------------ engine fixture, statics
class Globals(Session):
    def test_engine_fixture_globals(self):
        d = engine_fixture()
        s = self.open(d)
        self.engine.break_function('spin')
        ev = self.engine.run()
        self.assertEqual(ev.position.function, 'spin')
        self.assertEqual(s.read_variable('gfact').value, 24)       # fact(4)
        self.assertEqual(s.read_variable('gstage').value, 2)
        self.assertEqual(s.read_variable('gstage').text.split('  ')[0], 'gstage = 0x02')
        gval = s.read_variable('gval').value
        w = s.write_variable('gval', (gval + 1) & 0xFF)
        self.assertTrue(w.changed and w.verified)
        self.assertEqual(s.read_variable('gval').value, (gval + 1) & 0xFF)
        s.write_variable('gval', gval)
        self.assertFalse(s.write_variable('gval', gval).changed)
        with self.assertRaises(OutOfRange):
            s.write_variable('gfact', 1 << 16)
        with self.assertRaises(OutOfRange):
            s.write_variable('gfact', -1)
        with self.assertRaises(SymbolNotFound):
            s.read_variable('gfact', module='nomodule')
        # a function-pointer global is not an integer pointer: refused (or described), never dereferenced
        with self.assertRaises((UnsupportedSymbol, UnsupportedAccess)):
            s.read_pointer('fp')

    def test_optimized_statics_and_modules(self):
        d = optimized_fixture()
        s = self.open(d)
        cdb = self.cdb
        self.engine.break_function('main')
        self.engine.run()
        # run to the final loop
        line = max(e.line for e in cdb.function('main').lines if e.file == 'main.c')
        self.engine.break_line('main.c', line, choose='lowest')
        ev = self.engine.cont()
        self.assertEqual(ev.position.line, line)
        scount = s.read_variable('scount')
        self.assertEqual(scount.value, 4)                          # 3, then scount++ in main
        self.assertTrue(scount.details['static'])
        self.assertEqual(s.read_variable('scount', module='main').value, 4)
        sbuf = s.read_variable('sbuf')
        self.assertEqual(sbuf.type, 'unsigned char[8]')
        self.assertEqual(len(sbuf.value), 8)
        self.assertEqual(s.read_array('sbuf', indices=[1]).value, sbuf.value[1])
        self.assertEqual(s.read_variable('garr').value[1], s.read_variable('gval').value)
        w = s.write_variable('scount', 9)
        self.assertEqual((w.previous_value, w.value), (4, 9))
        s.write_variable('scount', 4)
        # opaque records (struct with an array, union): unsigned char[n] bytes, never typed C values
        gbig = s.read_variable('gbig')
        self.assertEqual(gbig.type, 'unsigned char[7]')
        with self.assertRaises(UnsupportedAccess):
            s.write_variable('gbig', 1)
        with self.assertRaises(UnsupportedAccess):
            s.read_pointer('garr')                                 # an array is not a pointer
        # locals are not recorded for optimised functions
        with self.assertRaises(ScopeError):
            s.read_local('s')


# ------------------------------------------------------------------------ offline, fake target
class FakeTarget(Target):
    """Halted target backed by byte arrays (banked, 18 bit linear code)."""
    BANKED = True

    def __init__(self):
        super().__init__(5)
        self._opened = True
        self.mem = {'idata': bytearray(256), 'xdata': bytearray(0x10000)}
        self.pcv = 0
        self.writes = []

    def pc(self):
        return self.pcv

    def breakpoints(self):
        return {}

    def status(self):
        from cc2530_target import TargetStatus
        return TargetStatus('halted', self.pcv)

    def read(self, space, address, count=1):
        if space in self.mem:
            return bytes(self.mem[space][address:address + count])
        if space == 'sfr':
            return bytes(count)
        raise BackendError(space)

    def write(self, space, address, data):
        self.writes.append((space, address, bytes(data)))
        self.mem[space][address:address + len(data)] = data


def fake(cdb, pc=0):
    target = FakeTarget()
    target.pcv = pc
    return Symbols(cdb, Engine(cdb, target)), target


class WriteFailures(unittest.TestCase):
    CDB = ('M:m\n'
           'S:G$v$0_0$0({2}SI:U),F,0,0\nL:G$v$0_0$0:0100\n'
           'S:G$sfrlike$0_0$0({1}SC:U),F,0,0\nL:G$sfrlike$0_0$0:6000\n'
           'S:G$flash$0_0$0({1}SC:U),F,0,0\nL:G$flash$0_0$0:2000\n'
           'S:G$cv$0_0$0({1}SC:U),C,0,0\nL:G$cv$0_0$0:0010\n'
           'S:G$p$0_0$0({2}DX,SC:U),F,0,0\nL:G$p$0_0$0:0110\n'
           'S:G$f$0_0$0({4}SF:S),F,0,0\nL:G$f$0_0$0:0120\n')

    def make(self):
        cdb = parse_cdb(self.CDB, strict=False)
        return cdb, *fake(cdb)

    def test_readback_mismatch_is_reported(self):
        cdb, s, t = self.make()
        original = t.write
        t.write = lambda space, address, data: original(space, address, bytes(len(data)) if data else data)
        t.mem['xdata'][0x100:0x102] = b'\x01\x00'
        with self.assertRaises(RuntimeError) as cm:
            s.write_variable('v', 0x1234)
        self.assertIn('mismatch', str(cm.exception))

    def test_refusals_do_not_touch_the_target(self):
        cdb, s, t = self.make()
        for name in ('sfrlike', 'flash'):
            with self.assertRaises(OutOfRange):
                s.write_variable(name, 1)
            with self.assertRaises(OutOfRange):
                s.read_variable(name)
        with self.assertRaises(UnsupportedAccess):
            s.read_variable('cv')                # CODE
        with self.assertRaises(UnsupportedAccess):
            s.write_variable('f', 1)
        with self.assertRaises((UnsupportedAccess, UnsupportedSymbol)):
            s.read_variable('f')                 # float layout not proven
        with self.assertRaises(OutOfRange):
            s.write_variable('v', 1 << 16)
        self.assertEqual(t.writes, [])

    def test_null_and_range_of_pointers(self):
        cdb, s, t = self.make()
        with self.assertRaises(NullPointer):
            s.read_pointer('p')
        t.mem['xdata'][0x110:0x112] = (0x1FFF).to_bytes(2, 'little')
        self.assertEqual(s.read_pointer('p').value, [0])
        with self.assertRaises(OutOfRange):
            s.read_pointer('p', count=2)
        with self.assertRaises(OutOfRange):
            s.write_pointer('p', 1, 1)
        t.mem['xdata'][0x110:0x112] = (0x2000).to_bytes(2, 'little')
        with self.assertRaises(OutOfRange):
            s.read_pointer('p')                  # points to peripheral/flash XDATA
        self.assertEqual(t.writes, [])

    def test_static_ambiguity_and_module(self):
        text = ('M:a\nS:Fa$n$0_0$0({1}SC:U),F,0,0\nL:Fa$n$0_0$0:0100\n'
                'M:b\nS:Fb$n$0_0$0({1}SC:U),F,0,0\nL:Fb$n$0_0$0:0101\n')
        cdb = parse_cdb(text)
        s, t = fake(cdb)
        t.mem['xdata'][0x100:0x102] = b'\x05\x06'
        with self.assertRaises(AmbiguousSymbol):
            s.read_variable('n')
        self.assertEqual(s.read_variable('n', module='a').value, 5)
        self.assertEqual(s.read_variable('n', module='b').value, 6)
        self.assertEqual(s.write_variable('n', 9, module='b').previous_value, 6)
        with self.assertRaises(SymbolNotFound):
            s.read_variable('n', module='c')


class FullGenericApp(unittest.TestCase):
    """The complete GenericApp CDB: load, resolve every symbol, read it from a fake target."""

    @classmethod
    def setUpClass(cls):
        import test_cc2530_cdb as t
        cls.cdb = t.full_cdb()
        cls.linked = staticmethod(t.map_addresses(t.full_build_dir() / 'list/GenericApp.map'))   # independent of the CDB

    def test_every_variable_resolves_or_is_refused_explicitly(self):
        cdb = self.cdb
        s, t = fake(cdb, pc=cdb.function('osalInitTasks').entry)
        counts = {'ok': 0, 'out_of_range': 0, 'unsupported': 0, 'code': 0}
        for v in cdb.variables:
            try:
                r = s.read_variable(v.name, module=v.module)
            except OutOfRange:
                counts['out_of_range'] += 1
                self.assertTrue(v.size > s.max_bytes or v.address + v.size > s._limit(v.space), v)
            except UnsupportedAccess:
                counts['unsupported'] += 1
            else:
                counts['ok'] += 1
                self.assertEqual(len(r.raw), v.size)
                self.assertEqual(r.address, v.address)
                self.assertTrue(r.text)
        self.assertEqual(sum(counts.values()), len(cdb.variables), counts)
        self.assertGreater(counts['ok'], 200, counts)
        print('GenericApp variables:', counts)

    def test_known_symbols(self):
        cdb = self.cdb
        s, t = fake(cdb)
        self.assertEqual(s.read_variable('zclGenericApp_TaskID').address, self.linked('zclGenericApp_TaskID'))
        self.assertEqual(s.read_variable('zclGenericApp_IdentifyTime').address, self.linked('zclGenericApp_IdentifyTime'))
        self.assertEqual(s.read_variable('zclGenericApp_DeviceEnable').address, self.linked('zclGenericApp_DeviceEnable'))
        arr = s.read_array('zclGenericApp_LocationDescription', count=17)
        self.assertEqual((arr.address, arr.type, len(arr.value)),
                         (self.linked('zclGenericApp_LocationDescription'), 'unsigned char', 17))
        tasks = s.read_variable('tasksEvents')
        self.assertEqual(tasks.type, 'unsigned int __xdata *')
        with self.assertRaises(NullPointer):
            s.read_pointer('tasksEvents')           # not allocated in the fake RAM
        t.mem['xdata'][tasks.address:tasks.address + 2] = (0x0500).to_bytes(2, 'little')
        t.mem['xdata'][0x500:0x504] = bytes([1, 2, 3, 4])
        self.assertEqual(s.read_pointer('tasksEvents', count=2).value, [0x0201, 0x0403])
        w = s.write_pointer('tasksEvents', 1, 0xA55A)
        self.assertEqual(t.mem['xdata'][0x502:0x504], bytes([0x5A, 0xA5]))
        self.assertTrue(w.verified)
        # the XDATA write limits of the probe target are the same RAM
        self.assertEqual(s.write_variable('zclGenericApp_IdentifyTime', 0xA55A).value, 0xA55A)

    def test_every_local_resolves_at_its_own_range(self):
        cdb = self.cdb
        n = refused = 0
        for loc in cdb.locals:
            pc = loc.valid_from
            s, t = fake(cdb, pc=pc)
            if loc.kind == 'xstack':
                t.mem['idata'][loc.address:loc.address + 2] = (0x0300).to_bytes(2, 'little')
            try:
                r = s.read_local(loc.name)
            except ScopeError:
                refused += 1
                # only legitimate reasons: another local of the same name overlaps, or mid-line frame local
                self.assertTrue(loc.requires_source_point or len(cdb.locals_at(pc, loc.name)) != 1, loc)
                continue
            except AmbiguousSymbol:
                refused += 1
                continue
            n += 1
            self.assertEqual(r.details['function'], loc.function)
            self.assertEqual(len(r.raw), loc.type.size)
            self.assertEqual(r.space, 'xdata' if loc.kind == 'xstack' else 'idata')
        self.assertEqual((n, refused), (1, 0))      # the full GenericApp CDB has a single local (taskID)
        print(f'GenericApp locals: {n} read, {refused} refused')

    def test_scope_outside_ranges(self):
        cdb = self.cdb
        loc = cdb.locals[0]
        s, t = fake(cdb, pc=loc.valid_until)
        for candidate in cdb.locals_at(loc.valid_until, loc.name):
            break
        else:
            with self.assertRaises(ScopeError):
                s.read_local(loc.name)
        s, t = fake(cdb, pc=loc.valid_from - 1)
        if not cdb.locals_at(loc.valid_from - 1, loc.name):
            with self.assertRaises(ScopeError):
                s.read_local(loc.name)


if __name__ == '__main__':
    try:
        unittest.main()
    finally:
        shutil.rmtree(SCRATCH, ignore_errors=True)
