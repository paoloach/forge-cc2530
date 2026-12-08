#!/usr/bin/env python3
"""MCP smoke test on an already programmed CC2530 (GenericApp or the runtime fixture); resets target."""
import argparse
import asyncio
from datetime import timedelta
import json
import re
from pathlib import Path
import sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def cdb_addresses(program):
    """Map global names to final addresses from the CDB beside the program."""
    text = Path(str(program) + '.cdb').read_text()
    return {m.group(1): int(m.group(2), 16)
            for m in re.finditer(r'(?m)^L:G\$(\w+)\$0_0\$0:([0-9A-Fa-f]+)$', text)}


def cdb_line(program, file, line):
    """Address of the only line record of ``file:line`` in the CDB beside the program."""
    found = re.findall(rf'(?m)^L:C\${re.escape(file)}\${line}\$[^:]*:([0-9A-Fa-f]+)$',
                       Path(str(program) + '.cdb').read_text())
    assert len(found) == 1, (file, line, found)
    return int(found[0], 16)


def cdb_local(program, function, name):
    """(register/IDATA address, first and end PC) of a register local, from its CDB record."""
    found = re.findall(rf'(?m)^#ICC8051-LOCAL \w+ {function} {name} \S+ (\d+) ([0-9A-Fa-f]+) ([0-9A-Fa-f]+)$',
                       Path(str(program) + '.cdb').read_text())
    assert len(found) == 1, (function, name, found)
    return int(found[0][0]), int(found[0][1], 16), int(found[0][2], 16)


async def fixture_checks(args, client, call):
    """Fixture cc2530_runtime_smoke: write with the CPU halted, reread by name and from RAM, restore."""
    addr = cdb_addresses(args.program)
    le = lambda value, size, signed=False: list(value.to_bytes(size, 'little', signed=signed))

    async def mem(space, address, length):
        return (await call('read_memory', {'space': space, 'address': address, 'length': length}))['bytes']

    async def fails(name, kwargs):
        result = await client.call_tool(name, kwargs)
        assert result.isError, (name, kwargs, result)

    async def restoring(change, restore, check):
        """Run change, check it, and always restore then check the original again."""
        try:
            await change()
            await check(True)
        finally:
            await restore()
        await check(False)

    stop_main = await call('set_breakpoint', {'location': 'main.c:34'})
    stop = await call('run')
    assert stop['source']['line'] == 34, stop
    regs = await call('registers')
    print('stop main:', regs['registers'], flush=True)
    # ?XSP is initialised by the real runtime (?RESET_XSP: sfe(XSTACK)=0x0401 per map) and main moved it down
    xsp = int.from_bytes(bytes(await mem('idata', 0x0c, 2)), 'little')
    assert 0x401 - 0x40 <= xsp < 0x401, hex(xsp)
    print(f'?XSP = 0x{xsp:04x}', flush=True)

    if args.wide:
        for name, size, signed, original, alternate in (
                ('wide_u', 4, False, 0x89abcdef, 0x12345678),
                ('wide_s', 4, True, -123456789, -987654321)):
            assert int((await call('read_variable', {'name': name}))['value'], 0) == original
            assert await mem('xdata', addr[name], size) == le(original, size, signed)

            async def check(changed, name=name, size=size, signed=signed, original=original, alternate=alternate):
                expected = alternate if changed else original
                assert int((await call('read_variable', {'name': name}))['value'], 0) == expected
                assert await mem('xdata', addr[name], size) == le(expected, size, signed)
            await restoring(lambda name=name, alternate=alternate: call('write_variable', {'name': name, 'value': alternate}),
                            lambda name=name, original=original: call('write_variable', {'name': name, 'value': original}),
                            check)
        await fails('write_variable', {'name': 'wide_u', 'value': 1 << 32})
        await fails('write_variable', {'name': 'wide_s', 'value': 1 << 31})
        assert await mem('xdata', addr['wide_u'], 8) == le(0x89abcdef, 4) + le(-123456789, 4, True)

    if args.generic:
        assert await mem('xdata', addr['gx'], 3) == le(addr['bytes'], 2) + [0]
        assert await mem('xdata', addr['gd'], 3) == le(addr['dval'], 2) + [1]
        assert (await mem('xdata', addr['gc'], 3))[2] == 0x80
        assert (await mem('xdata', addr['gu'], 3))[2] == 0xff
        gx = await call('read_pointer', {'name': 'gx', 'count': 4})
        assert gx['values'] == [0x11, 0x22, 0x33, 0x44] and gx['pointer_space'] == 'xdata'
        assert gx['values'] == await mem('xdata', addr['bytes'], 4)

        async def check_gx(changed):
            expected = 0x90 if changed else 0x33
            assert (await call('read_pointer', {'name': 'gx', 'index': 2}))['values'] == [expected]
            assert (await mem('xdata', addr['bytes'], 4))[2] == expected
            assert (await call('read_variable', {'name': 'bytes'}))['value'].replace(' ', '').lower().split(',')[2] in (f'0x{expected:02x}', str(expected))
        await restoring(lambda: call('write_pointer', {'name': 'gx', 'index': 2, 'value': 0x90}),
                        lambda: call('write_pointer', {'name': 'gx', 'index': 2, 'value': 0x33}), check_gx)
        gd = await call('read_pointer', {'name': 'gd'})
        assert gd['pointer_space'] == 'idata' and gd['values'] == [0x5a] and gd['pointer'] == addr['dval']
        assert await mem('idata', addr['dval'], 1) == [0x5a]

        async def check_gd(changed):
            expected = 0xa5 if changed else 0x5a
            assert (await call('read_pointer', {'name': 'gd'}))['values'] == [expected]
            assert await mem('idata', addr['dval'], 1) == [expected]
        await restoring(lambda: call('write_pointer', {'name': 'gd', 'index': 0, 'value': 0xa5}),
                        lambda: call('write_pointer', {'name': 'gd', 'index': 0, 'value': 0x5a}), check_gd)
        for name, tag in (('gc', 0x80), ('gu', 0xff)):
            before = await mem('xdata', addr[name], 3)
            assert before[2] == tag
            await fails('read_pointer', {'name': name})
            await fails('write_pointer', {'name': name, 'index': 0, 'value': 1})
            assert await mem('xdata', addr[name], 3) == before
        assert await mem('xdata', addr['bytes'], 4) == [0x11, 0x22, 0x33, 0x44]
        assert await mem('idata', addr['dval'], 1) == [0x5a]

    if args.frame:
        local = await call('read_local', {'name': 'local'})
        frame_address = local['memory']['address']
        assert local['value'] == 0x4567 and local['memory']['space'] == 'xdata'
        assert frame_address == xsp + 0, (frame_address, xsp)  # CDB offset 0 for this frame
        assert await mem('xdata', frame_address, 2) == [0x67, 0x45]
        assert int.from_bytes(bytes(await mem('xdata', addr['lptr'], 2)), 'little') == frame_address
        assert (await call('read_pointer', {'name': 'lptr'}))['values'] == [0x4567]

        async def check_local(changed):
            expected = 0x5678 if changed else 0x4567
            assert (await call('read_local', {'name': 'local'}))['value'] == expected
            assert await mem('xdata', frame_address, 2) == le(expected, 2)
            assert (await call('read_pointer', {'name': 'lptr'}))['values'] == [expected]
        await restoring(lambda: call('write_local', {'name': 'local', 'value': 0x5678}),
                        lambda: call('write_local', {'name': 'local', 'value': 0x4567}), check_local)
        assert int.from_bytes(bytes(await mem('idata', 0x0c, 2)), 'little') == xsp

    if args.params:
        await call('remove_breakpoint', {'number': stop_main['breakpoint']})
        stop_callee = await call('set_breakpoint', {'location': 'main.c:18'})
        stop = await call('continue_execution')
        assert stop['source']['line'] == 18, stop
        xsp = int.from_bytes(bytes(await mem('idata', 0x0c, 2)), 'little')
        values = {'one': 0x2a, 'two': 0x1234, 'three': 0x56, 'four': 0x789a}
        alternates = {'one': 0x2b, 'two': 0x4321, 'three': 0x65, 'four': 0x1111}
        for name, value in values.items():
            result = await call('read_local', {'name': name})
            assert result['value'] == value, (name, result)
            size = len(result['memory']['bytes'])
            assert result['memory']['bytes'] == le(value, size)
            if name == 'four':
                assert result['memory']['space'] == 'xdata' and result['memory']['address'] >= xsp
                assert await mem('xdata', result['memory']['address'], 2) == le(value, 2)
            else:
                assert result['memory']['space'] == 'idata'
                assert await mem('idata', result['memory']['address'], size) == le(value, size)
        await fails('read_local', {'name': 'local'})  # main's local is out of scope in callee

        for name in values:
            where = (await call('read_local', {'name': name}))['memory']
            size = len(where['bytes'])

            async def check(changed, name=name, where=where, size=size):
                expected = alternates[name] if changed else values[name]
                assert (await call('read_local', {'name': name}))['value'] == expected
                assert await mem(where['space'], where['address'], size) == le(expected, size)
            await restoring(lambda name=name: call('write_local', {'name': name, 'value': alternates[name]}),
                            lambda name=name: call('write_local', {'name': name, 'value': values[name]}), check)
        await call('remove_breakpoint', {'number': stop_callee['breakpoint']})
    else:
        await call('remove_breakpoint', {'number': stop_main['breakpoint']})


async def test(args):
    server = Path(__file__).with_name('mcp_cc2530.py')
    backend = ['--backend', 'simulator'] if args.simulate else ['--backend', 'hardware', '--library', str(args.library)]
    params = StdioServerParameters(command=sys.executable, args=[str(server), *backend,
        '--program', str(args.program), '--startup-timeout', '600'])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=650)) as client:
            await client.initialize()
            async def call(name, kwargs=None):
                result = await client.call_tool(name, kwargs or {})
                if result.isError:
                    raise RuntimeError(f'{name}: {result.content}')
                data = result.structuredContent or json.loads(result.content[0].text)
                print(name, data, flush=True)
                return data
            await call('open_session')
            if args.fixture:
                await fixture_checks(args, client, call)
                closed = await call('close_session')
                if not args.simulate:
                    assert closed['adapter_exit'] == 0 and closed['target_reset_confirmed'], closed
                print('MCP runtime fixture (' + ('s51' if args.simulate else 'hardware') + ') checks OK:',
                      ' '.join(o for o in ('wide', 'generic', 'frame', 'params') if getattr(args, o)))
                return
            addr = cdb_addresses(args.program)
            first = cdb_line(args.program, 'OSAL_GenericApp.c', 142)       # first statement of osalInitTasks
            second = cdb_line(args.program, 'OSAL_GenericApp.c', 144)
            assert first >= 0x8000 and second > first, (first, second)     # banked code
            breakpoint = await call('set_breakpoint', {'location': 'osalInitTasks'})
            assert breakpoint['addresses'] == [first], breakpoint
            stop = await call('run')
            assert stop['address'] == first and stop['bank'] == first >> 15 and stop['source']['line'] == 142, stop
            if args.compound:
                unavailable = await client.call_tool('read_local', {'name': 'taskID'})
                assert unavailable.isError
            regs = await call('registers')
            assert regs['registers']['ip'] == first, regs
            bank = re.search(r'RegisterBank\s+(\d+)', regs['output'])
            register_line = re.search(r'R0-7:\s*((?:0x[0-9a-fA-F]+\s+){7}0x[0-9a-fA-F]+)', regs['output'])
            assert bank and register_line
            bank_number = int(bank.group(1))
            expected = [int(value, 16) for value in register_line.group(1).split()]
            memory = await call('read_memory', {'space': 'idata', 'address': bank_number * 8, 'length': 8})
            assert memory['bytes'] == expected
            if args.globals:
                for name, length in [('zclGenericApp_TaskID', 1), ('giGenAppScreenMode', 1), ('gPermitDuration', 1),
                                     ('zclGenericApp_PhysicalEnvironment', 1), ('zclGenericApp_IdentifyTime', 2),
                                     ('zclGenericApp_DeviceEnable', 1)]:
                    address = addr[name]
                    symbolic = await call('read_variable', {'name': name})
                    assert symbolic['address'] == address, (name, symbolic, address)
                    raw = await call('read_memory', {'space': 'xdata', 'address': address, 'length': length})
                    assert int(symbolic['value'], 0) == int.from_bytes(bytes(raw['bytes']), 'little'), (name, symbolic, raw)
                original = int((await call('read_variable', {'name': 'zclGenericApp_DeviceEnable'}))['value'], 0)
                alternate = 0 if original else 1
                try:
                    await call('write_variable', {'name': 'zclGenericApp_DeviceEnable', 'value': alternate})
                    assert (await call('read_memory', {'space': 'xdata', 'address': addr['zclGenericApp_DeviceEnable'], 'length': 1}))['bytes'] == [alternate]
                finally:
                    await call('write_variable', {'name': 'zclGenericApp_DeviceEnable', 'value': original})
                assert (await call('read_memory', {'space': 'xdata', 'address': addr['zclGenericApp_DeviceEnable'], 'length': 1}))['bytes'] == [original]
                if args.writes:
                    identify_original = int((await call('read_variable', {'name': 'zclGenericApp_IdentifyTime'}))['value'], 0)
                    identify_alternate = 0xa55a if identify_original != 0xa55a else 0x5aa5
                    try:
                        await call('write_variable', {'name': 'zclGenericApp_IdentifyTime', 'value': identify_alternate})
                        assert int((await call('read_variable', {'name': 'zclGenericApp_IdentifyTime'}))['value'], 0) == identify_alternate
                        identify_raw = await call('read_memory', {'space': 'xdata', 'address': addr['zclGenericApp_IdentifyTime'], 'length': 2})
                        assert identify_raw['bytes'] == list(identify_alternate.to_bytes(2, 'little'))
                    finally:
                        await call('write_variable', {'name': 'zclGenericApp_IdentifyTime', 'value': identify_original})
                        identify_raw = await call('read_memory', {'space': 'xdata', 'address': addr['zclGenericApp_IdentifyTime'], 'length': 2})
                        assert identify_raw['bytes'] == list(identify_original.to_bytes(2, 'little'))
            step = await call('step')
            assert step['address'] == second and step['source']['line'] == 144, step
            if args.compound:
                register, start, end = cdb_local(args.program, 'osalInitTasks', 'taskID')
                assert start == second and end > start, (start, end)
                local = await call('read_local', {'name': 'taskID'})
                assert local['address'] == register, local
                local_raw = await call('read_memory', {'space': 'idata', 'address': register, 'length': 1})
                assert local['value'] == local_raw['bytes'][0] == 0
                if args.writes:
                    local_original = local['value']
                    local_alternate = 0xa5 if local_original != 0xa5 else 0x5a
                    try:
                        await call('write_local', {'name': 'taskID', 'value': local_alternate})
                        assert (await call('read_local', {'name': 'taskID'}))['value'] == local_alternate
                        local_raw = await call('read_memory', {'space': 'idata', 'address': register, 'length': 1})
                        assert local_raw['bytes'] == [local_alternate]
                    finally:
                        await call('write_local', {'name': 'taskID', 'value': local_original})
                        local_raw = await call('read_memory', {'space': 'idata', 'address': register, 'length': 1})
                        assert local_raw['bytes'] == [local_original]
                array = await call('read_array', {'name': 'zclGenericApp_LocationDescription', 'count': 17})
                assert array['address'] == addr['zclGenericApp_LocationDescription'], array
                raw = await call('read_memory', {'space': 'xdata', 'address': addr['zclGenericApp_LocationDescription'], 'length': 17})
                assert array['values'] == raw['bytes']
                if args.writes:
                    array_original = array['values'][0]
                    array_alternate = 0xa5 if array_original != 0xa5 else 0x5a
                    try:
                        await call('write_array', {'name': 'zclGenericApp_LocationDescription', 'indices': [0], 'value': array_alternate})
                        assert (await call('read_array', {'name': 'zclGenericApp_LocationDescription', 'indices': [0]}))['values'] == [array_alternate]
                        raw = await call('read_memory', {'space': 'xdata', 'address': addr['zclGenericApp_LocationDescription'], 'length': 1})
                        assert raw['bytes'] == [array_alternate]
                    finally:
                        await call('write_array', {'name': 'zclGenericApp_LocationDescription', 'indices': [0], 'value': array_original})
                        raw = await call('read_memory', {'space': 'xdata', 'address': addr['zclGenericApp_LocationDescription'], 'length': 1})
                        assert raw['bytes'] == [array_original]
                await call('remove_breakpoint', {'number': breakpoint['breakpoint']})
                breakpoint = await call('set_breakpoint', {'location': 'OSAL_GenericApp.c:145'})
                stop = await call('continue_execution')
                assert stop['source']['line'] == 145
                pointer = await call('read_pointer', {'name': 'tasksEvents', 'count': 1})
                raw_pointer = await call('read_memory', {'space': 'xdata', 'address': pointer['pointer'], 'length': 2})
                assert pointer['values'][0] == int.from_bytes(bytes(raw_pointer['bytes']), 'little')
                if args.writes:
                    pointer_original = pointer['values'][0]
                    pointer_alternate = 0xa55a if pointer_original != 0xa55a else 0x5aa5
                    try:
                        await call('write_pointer', {'name': 'tasksEvents', 'index': 0, 'value': pointer_alternate})
                        assert (await call('read_pointer', {'name': 'tasksEvents', 'count': 1}))['values'] == [pointer_alternate]
                        raw_pointer = await call('read_memory', {'space': 'xdata', 'address': pointer['pointer'], 'length': 2})
                        assert raw_pointer['bytes'] == list(pointer_alternate.to_bytes(2, 'little'))
                    finally:
                        await call('write_pointer', {'name': 'tasksEvents', 'index': 0, 'value': pointer_original})
                        raw_pointer = await call('read_memory', {'space': 'xdata', 'address': pointer['pointer'], 'length': 2})
                        assert raw_pointer['bytes'] == list(pointer_original.to_bytes(2, 'little'))
            await call('remove_breakpoint', {'number': breakpoint['breakpoint']})
            closed = await call('close_session')
            assert closed['target_reset_confirmed']
    print('MCP hardware GenericApp smoke: OK')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--program', required=True, type=Path)
    p.add_argument('--directory', default=None, help='ignored (the server no longer reads sources)')
    p.add_argument('--library', type=Path, default=Path('/tmp/libcc2530_probe.so'))
    p.add_argument('--globals', action='store_true', help='check six GenericApp globals against XDATA')
    p.add_argument('--compound', action='store_true', help='check a real array and dereference tasksEvents')
    p.add_argument('--wide', action='store_true', help='fixture: write/restore 32-bit unsigned and signed globals')
    p.add_argument('--generic', action='store_true', help='fixture: generic XDATA/IDATA pointers; CODE/unknown tags refused')
    p.add_argument('--frame', action='store_true', help='fixture: local in the XDATA frame (?XSP)')
    p.add_argument('--params', action='store_true', help='fixture: parameters in registers and on the XDATA stack')
    p.add_argument('--simulate', action='store_true', help='run the same checks against s51 (no probe)')
    p.add_argument('--writes', action='store_true', help='write, verify and restore RAM values; requires --globals and --compound')
    args = p.parse_args()
    args.fixture = args.wide or args.generic or args.frame or args.params
    if args.fixture and (args.globals or args.compound or args.writes):
        p.error('fixture options cannot be combined with the GenericApp options')
    if args.writes and not (args.globals and args.compound):
        p.error('--writes requires --globals and --compound')
    asyncio.run(test(args))
