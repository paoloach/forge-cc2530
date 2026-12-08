#!/usr/bin/env python3
"""Persistent, interprocess-safe storage for CC2530 firmware/debug sessions."""
import fcntl
import hashlib
import json
import os
import shutil
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from cc2530_cdb import CdbError, parse_cdb
from cc2530_probe_io import BackendError, parse_hex_bytes

__all__ = ['SessionStore', 'SessionStoreError', 'SessionValidationError', 'SessionNotFoundError']

MAX_ARTIFACT_SIZE = 16 << 20
BACKENDS = {'simulator', 'hardware'}


class SessionStoreError(Exception):
    """Base class for session store errors."""


class SessionValidationError(SessionStoreError, ValueError):
    """An identifier, input, or firmware artifact is invalid."""


class SessionNotFoundError(SessionStoreError, KeyError):
    """The requested session does not exist."""


class SessionStore:
    def __init__(self, store):
        self.root = Path(store).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock_path = self.root / '.lock'

    @contextmanager
    def _locked(self, exclusive):
        with self._lock_path.open('a+b') as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
            try:
                yield
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

    @staticmethod
    def _session_id(value):
        if not isinstance(value, str):
            raise SessionValidationError('session id must be a canonical UUID4 string')
        try:
            parsed = uuid.UUID(value)
        except (ValueError, AttributeError) as exc:
            raise SessionValidationError(f'invalid session id: {value!r}') from exc
        if parsed.version != 4 or str(parsed) != value:
            raise SessionValidationError(f'invalid session id: {value!r}')
        return value

    def _session_dir(self, session_id):
        session_id = self._session_id(session_id)
        path = self.root / session_id
        if path.is_symlink():
            raise SessionValidationError(f'session path is not a real directory: {session_id}')
        if not path.is_dir():
            raise SessionNotFoundError(session_id)
        return path

    @staticmethod
    def _read_path(path, label):
        try:
            with Path(path).open('rb') as source:
                data = source.read(MAX_ARTIFACT_SIZE + 1)
        except TypeError as exc:
            raise SessionValidationError(f'{label} path is invalid') from exc
        if len(data) > MAX_ARTIFACT_SIZE:
            raise SessionValidationError(f'{label} exceeds the 16 MiB limit')
        return data

    @classmethod
    def _input_bytes(cls, label, path, content, required):
        if path is not None and content is not None:
            raise SessionValidationError(f'{label}: specify exactly one of path and content')
        if path is None and content is None:
            if required:
                raise SessionValidationError(f'{label}: path or content is required')
            return None
        if path is not None:
            return cls._read_path(path, label)
        if not isinstance(content, str):
            raise SessionValidationError(f'{label} content must be an ASCII string')
        try:
            data = content.encode('ascii')
        except UnicodeEncodeError as exc:
            raise SessionValidationError(f'{label} content must be ASCII') from exc
        if len(data) > MAX_ARTIFACT_SIZE:
            raise SessionValidationError(f'{label} exceeds the 16 MiB limit')
        return data

    @staticmethod
    def _validate_pair(ihx, cdb):
        try:
            ihx.decode('ascii')
        except UnicodeDecodeError as exc:
            raise SessionValidationError('ihx content must be ASCII') from exc
        try:
            cdb_text = cdb.decode('ascii')
        except UnicodeDecodeError as exc:
            raise SessionValidationError('cdb content must be ASCII') from exc
        try:
            parse_hex_bytes(ihx)
        except BackendError as exc:
            raise SessionValidationError(f'invalid Intel HEX: {exc}') from exc
        try:
            parse_cdb(cdb_text, strict=True)
        except CdbError as exc:
            raise SessionValidationError(f'invalid CDB: {exc}') from exc

    @staticmethod
    def _timestamp():
        return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')

    @staticmethod
    def _artifact(path, data):
        return {
            'sha256': hashlib.sha256(data).hexdigest(),
            'size': len(data),
            'path': str(path),
        }

    @staticmethod
    def _write_directory(path, metadata, ihx, cdb):
        path.mkdir(mode=0o700)
        (path / 'firmware.ihx').write_bytes(ihx)
        (path / 'debug.cdb').write_bytes(cdb)
        manifest = json.dumps(metadata, ensure_ascii=True, indent=2, sort_keys=True) + '\n'
        (path / 'manifest.json').write_text(manifest, encoding='ascii')

    @staticmethod
    def _read_manifest(path):
        try:
            with (path / 'manifest.json').open(encoding='ascii') as source:
                return json.load(source)
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise SessionStoreError(f'cannot read session manifest: {path}') from exc

    def create(self, backend='simulator', ihx_path=None, cdb_path=None, ihx_content=None, cdb_content=None):
        if backend not in BACKENDS:
            raise SessionValidationError(f'backend must be one of {sorted(BACKENDS)}')
        ihx = self._input_bytes('ihx', ihx_path, ihx_content, True)
        cdb = self._input_bytes('cdb', cdb_path, cdb_content, True)
        self._validate_pair(ihx, cdb)
        with self._locked(True):
            session_id = str(uuid.uuid4())
            while (self.root / session_id).exists():
                session_id = str(uuid.uuid4())
            directory = self.root / session_id
            staging = self.root / f'.create-{session_id}-{uuid.uuid4()}'
            timestamp = self._timestamp()
            metadata = {
                'id': session_id,
                'backend': backend,
                'created_at': timestamp,
                'updated_at': timestamp,
                'ihx': self._artifact(directory / 'firmware.ihx', ihx),
                'cdb': self._artifact(directory / 'debug.cdb', cdb),
            }
            committed = False
            try:
                self._write_directory(staging, metadata, ihx, cdb)
                os.replace(staging, directory)
                committed = True
                return metadata
            finally:
                if not committed:
                    if staging.exists():
                        shutil.rmtree(staging)
                    if directory.exists():
                        shutil.rmtree(directory)

    def get(self, session_id):
        with self._locked(False):
            return self._read_manifest(self._session_dir(session_id))

    def list(self):
        with self._locked(False):
            sessions = []
            for path in self.root.iterdir():
                try:
                    self._session_id(path.name)
                except SessionValidationError:
                    continue
                if path.is_dir() and not path.is_symlink():
                    sessions.append(self._read_manifest(path))
            return sorted(sessions, key=lambda item: (item['created_at'], item['id']))

    def update(self, session_id, ihx_path=None, cdb_path=None, ihx_content=None, cdb_content=None):
        session_id = self._session_id(session_id)
        if all(value is None for value in (ihx_path, cdb_path, ihx_content, cdb_content)):
            raise SessionValidationError('update requires at least one artifact input')
        new_ihx = self._input_bytes('ihx', ihx_path, ihx_content, False)
        new_cdb = self._input_bytes('cdb', cdb_path, cdb_content, False)
        with self._locked(True):
            directory = self._session_dir(session_id)
            previous = self._read_manifest(directory)
            ihx = new_ihx if new_ihx is not None else self._read_path(directory / 'firmware.ihx', 'ihx')
            cdb = new_cdb if new_cdb is not None else self._read_path(directory / 'debug.cdb', 'cdb')
            self._validate_pair(ihx, cdb)
            metadata = {
                'id': session_id,
                'backend': previous['backend'],
                'created_at': previous['created_at'],
                'updated_at': self._timestamp(),
                'ihx': self._artifact(directory / 'firmware.ihx', ihx),
                'cdb': self._artifact(directory / 'debug.cdb', cdb),
            }
            staging = self.root / f'.update-{session_id}-{uuid.uuid4()}'
            backup = self.root / f'.backup-{session_id}-{uuid.uuid4()}'
            moved_old = False
            committed = False
            try:
                self._write_directory(staging, metadata, ihx, cdb)
                os.replace(directory, backup)
                moved_old = True
                os.replace(staging, directory)
                committed = True
            finally:
                if not committed:
                    if moved_old and not directory.exists() and backup.exists():
                        os.replace(backup, directory)
                    if staging.exists():
                        shutil.rmtree(staging)
                if backup.exists():
                    shutil.rmtree(backup)
            return metadata

    def delete(self, session_id):
        with self._locked(True):
            shutil.rmtree(self._session_dir(session_id))

    def paths(self, session_id):
        metadata = self.get(session_id)
        return {'ihx': metadata['ihx']['path'], 'cdb': metadata['cdb']['path']}
