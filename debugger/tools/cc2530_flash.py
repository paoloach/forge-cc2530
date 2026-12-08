#!/usr/bin/env python3
"""Explicit CC2530 flash maintenance operations, separate from the debugger."""
import contextlib
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from cc2530_probe_io import BackendError, parse_hex_bytes

FLASH_SIZE = 0x40000
MAX_INLINE_READ = 0x10000
PROBE_LOCK = '/tmp/cc2530-mcp-probe.lock'


def _range(address, length):
    if any(isinstance(value, bool) or not isinstance(value, int) for value in (address, length)):
        raise ValueError('flash address and length must be integers')
    if length < 1 or address < 0 or address + length > FLASH_SIZE:
        raise ValueError(f'flash range must be inside 0x00000..0x{FLASH_SIZE - 1:05x}')


def _confirmation(confirm):
    if confirm is not True:
        raise RuntimeError('destructive flash operation refused: call again with confirm=true')


def _atomic_output(path, data):
    destination = Path(path).expanduser().resolve()
    if not destination.parent.is_dir():
        raise ValueError(f'output directory does not exist: {destination.parent}')
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=f'.{destination.name}.',
                                         delete=False) as output:
            temporary = Path(output.name)
            output.write(data)
        os.replace(temporary, destination)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
    return destination


class FlashOperations:
    def __init__(self, config, ihx_path):
        self.config = config
        self.ihx_path = Path(ihx_path)
        self.library = Path(config.library)
        self.cc_tool = getattr(config, 'cc_tool', 'cc-tool')
        self.timeout = config.startup_timeout
        self.lock_path = getattr(config, 'probe_lock', None) or PROBE_LOCK
        self.worker_cmd = getattr(config, 'flash_worker_cmd', None)

    @contextlib.contextmanager
    def _exclusive_probe(self):
        lockfile = open(self.lock_path, 'a+')
        try:
            try:
                fcntl.flock(lockfile.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise RuntimeError('the probe is already owned by another MCP session') from exc
            yield
        finally:
            with contextlib.suppress(OSError):
                fcntl.flock(lockfile.fileno(), fcntl.LOCK_UN)
            lockfile.close()

    def _run(self, command):
        try:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       text=True, start_new_session=True)
        except FileNotFoundError as exc:
            raise RuntimeError(f'flash tool not found: {command[0]}') from exc
        try:
            stdout, stderr = process.communicate(timeout=self.timeout)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            raise RuntimeError(f'flash operation exceeded the timeout of {self.timeout}s; process killed')
        output = (stdout + stderr)[-8000:]
        if process.returncode:
            raise RuntimeError(f'flash operation failed with exit code {process.returncode}: {output}')
        return stdout, stderr

    def _cc_tool(self, arguments):
        stdout, stderr = self._run([self.cc_tool, '-n', 'CC2530', *arguments])
        return (stdout + stderr)[-8000:]

    def read(self, address, length, output_path=None):
        _range(address, length)
        if output_path is None and length > MAX_INLINE_READ:
            raise ValueError(f'inline reads are limited to {MAX_INLINE_READ} bytes; use output_path for a larger dump')
        with self._exclusive_probe(), tempfile.TemporaryDirectory(prefix='cc2530-flash-read-') as temporary:
            dump = Path(temporary) / 'flash.bin'
            output = self._cc_tool(['-r', str(dump)])
            content = dump.read_bytes()
            if len(content) != FLASH_SIZE:
                raise RuntimeError(f'cc-tool returned {len(content)} bytes instead of {FLASH_SIZE}')
            selected = content[address:address + length]
        result = {
            'address': address,
            'length': length,
            'sha256': hashlib.sha256(selected).hexdigest(),
            'flash_sha256': hashlib.sha256(content).hexdigest(),
            'output': output,
        }
        if output_path is not None:
            destination = _atomic_output(output_path, selected)
            result['output_path'] = str(destination)
        else:
            result['data_hex'] = selected.hex()
        return result

    def program(self, confirm=False, preserve_mac=True):
        _confirmation(confirm)
        try:
            content = self.ihx_path.read_bytes()
            image = parse_hex_bytes(content)
        except (OSError, BackendError) as exc:
            raise ValueError(f'invalid session IHX: {exc}') from exc
        arguments = ['-e', '-v', 'read']
        if preserve_mac:
            arguments.insert(0, '--preserve-mac-address')
        with self._exclusive_probe(), tempfile.TemporaryDirectory(prefix='cc2530-flash-program-') as temporary:
            image_path = Path(temporary) / 'firmware.hex'
            shutil.copyfile(self.ihx_path, image_path)
            output = self._cc_tool([*arguments, '-w', str(image_path)])
        return {
            'programmed': True,
            'erased': True,
            'verified': True,
            'verification': 'cc-tool readback',
            'preserve_mac': preserve_mac,
            'image_bytes': len(image),
            'image_sha256': hashlib.sha256(content).hexdigest(),
            'warning': 'the entire flash, including application NVM, was erased and reprogrammed',
            'output': output,
        }

    def write(self, address, data_hex, confirm=False, expected_sha256=None):
        _confirmation(confirm)
        if not isinstance(data_hex, str):
            raise ValueError('data_hex must be a hexadecimal string')
        try:
            data = bytes.fromhex(data_hex)
        except ValueError as exc:
            raise ValueError(f'invalid hexadecimal flash data: {exc}') from exc
        _range(address, len(data))
        if address + len(data) > FLASH_SIZE - 24:
            raise ValueError('writing the secondary MAC/lock trailer is not supported by write_flash')
        if expected_sha256 is not None and not re.fullmatch(r'[0-9a-f]{64}', expected_sha256):
            raise ValueError('expected_sha256 must be 64 lowercase hexadecimal characters')
        request = {
            'library': str(self.library),
            'address': address,
            'data': data.hex(),
            'expected_sha256': expected_sha256,
        }
        return self._worker(request)

    def _worker(self, request):
        with self._exclusive_probe(), tempfile.TemporaryDirectory(prefix='cc2530-flash-worker-') as temporary:
            request_path = Path(temporary) / 'request.json'
            request_path.write_text(json.dumps(request), encoding='ascii')
            command = self.worker_cmd or [sys.executable, str(Path(__file__).resolve().with_name('cc2530_flash_worker.py'))]
            stdout, stderr = self._run([*command, str(request_path)])
        combined_output = (stdout + stderr)[-8000:]
        try:
            result = json.loads(stdout.strip().splitlines()[-1])
        except (IndexError, json.JSONDecodeError) as exc:
            raise RuntimeError(f'flash worker returned no valid result: {combined_output}') from exc
        result['output'] = combined_output
        return result

    def update(self, confirm=False, dry_run=False):
        if not dry_run:
            _confirmation(confirm)
        try:
            content = self.ihx_path.read_bytes()
            image = parse_hex_bytes(content)
        except (OSError, BackendError) as exc:
            raise ValueError(f'invalid session IHX: {exc}') from exc
        if any(address >= FLASH_SIZE - 24 for address in image):
            raise ValueError('the session IHX contains the protected secondary MAC/lock trailer')
        request = {
            'operation': 'update',
            'library': str(self.library),
            'ihx_path': str(self.ihx_path),
            'image_sha256': hashlib.sha256(content).hexdigest(),
            'dry_run': dry_run,
        }
        return self._worker(request)

    def erase(self, confirm=False):
        _confirmation(confirm)
        with self._exclusive_probe(), tempfile.TemporaryDirectory(prefix='cc2530-flash-erase-') as temporary:
            dump = Path(temporary) / 'flash.bin'
            erase_output = self._cc_tool(['-e'])
            read_output = self._cc_tool(['-r', str(dump)])
            content = dump.read_bytes()
            if len(content) != FLASH_SIZE:
                raise RuntimeError(f'cc-tool returned {len(content)} bytes instead of {FLASH_SIZE}')
            if any(byte != 0xff for byte in content):
                raise RuntimeError('flash erase verification failed: at least one byte is not 0xff')
        return {
            'erased': True,
            'verified': True,
            'flash_sha256': hashlib.sha256(content).hexdigest(),
            'output': (erase_output + read_output)[-8000:],
            'warning': 'the entire flash, including application NVM and secondary MAC, was erased',
        }
