#!/usr/bin/env python3
"""Offline unit tests for the persistent CC2530 firmware session store."""
import hashlib
import json
import multiprocessing
import os
import sys
import tempfile
import unittest
import uuid
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from cc2530_session_store import (MAX_ARTIFACT_SIZE, SessionNotFoundError, SessionStore,  # noqa: E402
                                  SessionValidationError)

HEX_A = ':0100000000FF\n:00000001FF\n'
HEX_B = ':0100000001FE\n:00000001FF\n'
CDB_A = ('M:main\nF:G$main$0_0$0({2}DF,SV:S),C,0,0,0,0,0\nS:G$main$0_0$0({2}DF,SV:S),C,0,0\n'
         'S:G$value$0_0$0({1}SC:U),F,0,0\nL:G$value$0_0$0:100\nL:G$main$0$0:100\n'
         'L:C$main.c$3$1_0$2:105\nL:C$main.c$4$1_0$2:10C\nL:C$main.c$5$1_0$2:113\n'
         'L:XG$main$0$0:115\n')
CDB_B = CDB_A.replace('value', 'other')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def create_in_process(root, ihx, cdb):
    return SessionStore(root).create(ihx_content=ihx, cdb_content=cdb)['id']


class SessionStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='cc2530-session-store-test-')
        self.root = Path(self.temp.name) / 'store'
        self.store = SessionStore(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def create(self, **kwargs):
        inputs = {'ihx_content': HEX_A, 'cdb_content': CDB_A}
        inputs.update(kwargs)
        return self.store.create(**inputs)

    def snapshot(self, metadata):
        directory = self.root / metadata['id']
        return {path.name: path.read_bytes() for path in directory.iterdir()}

    def assert_metadata(self, metadata, ihx=HEX_A, cdb=CDB_A, backend='simulator'):
        self.assertEqual(uuid.UUID(metadata['id']).version, 4)
        self.assertEqual(metadata['id'], str(uuid.UUID(metadata['id'])))
        self.assertEqual(metadata['backend'], backend)
        self.assertTrue(metadata['created_at'].endswith('Z'))
        self.assertTrue(metadata['updated_at'].endswith('Z'))
        for key, content, filename in (('ihx', ihx, 'firmware.ihx'), ('cdb', cdb, 'debug.cdb')):
            raw = content.encode('ascii')
            artifact = metadata[key]
            self.assertEqual(artifact['sha256'], sha(raw))
            self.assertEqual(artifact['size'], len(raw))
            self.assertEqual(Path(artifact['path']), self.root / metadata['id'] / filename)
            self.assertEqual(Path(artifact['path']).read_bytes(), raw)
        json.dumps(metadata)
        self.assertNotIn(HEX_A, json.dumps(metadata))
        self.assertNotIn(CDB_A, json.dumps(metadata))

    def test_create_from_content_get_list_and_paths(self):
        metadata = self.create()
        self.assert_metadata(metadata)
        self.assertEqual(self.store.get(metadata['id']), metadata)
        self.assertEqual(self.store.list(), [metadata])
        self.assertEqual(metadata['updated_at'], metadata['created_at'])
        self.assertEqual(self.store.paths(metadata['id']), {
            'ihx': metadata['ihx']['path'],
            'cdb': metadata['cdb']['path'],
        })
        self.assertEqual({p.name for p in (self.root / metadata['id']).iterdir()},
                         {'firmware.ihx', 'debug.cdb', 'manifest.json'})

    def test_create_from_paths_copies_and_supports_hardware(self):
        ihx = Path(self.temp.name) / 'input.hex'
        cdb = Path(self.temp.name) / 'input.cdb'
        ihx.write_text(HEX_A, encoding='ascii')
        cdb.write_text(CDB_A, encoding='ascii')
        metadata = self.create(backend='hardware', ihx_path=ihx, ihx_content=None,
                               cdb_path=cdb, cdb_content=None)
        self.assert_metadata(metadata, backend='hardware')
        ihx.write_text(HEX_B, encoding='ascii')
        cdb.unlink()
        self.assertEqual(Path(metadata['ihx']['path']).read_text(encoding='ascii'), HEX_A)
        self.assertEqual(Path(metadata['cdb']['path']).read_text(encoding='ascii'), CDB_A)

    def test_persistence_across_instances(self):
        metadata = self.create()
        restarted = SessionStore(self.root)
        self.assertEqual(restarted.get(metadata['id']), metadata)
        self.assertEqual(restarted.list(), [metadata])
        updated = restarted.update(metadata['id'], cdb_content=CDB_B)
        self.assertEqual(SessionStore(self.root).get(metadata['id']), updated)

    def test_update_single_ihx_preserves_cdb_and_created_timestamp(self):
        previous = self.create()
        updated = self.store.update(previous['id'], ihx_content=HEX_B)
        self.assert_metadata(updated, ihx=HEX_B, cdb=CDB_A)
        self.assertEqual(updated['cdb'], previous['cdb'])
        self.assertEqual(updated['created_at'], previous['created_at'])
        self.assertEqual(updated['id'], previous['id'])

    def test_update_single_cdb_preserves_ihx(self):
        previous = self.create()
        updated = self.store.update(previous['id'], cdb_content=CDB_B)
        self.assert_metadata(updated, ihx=HEX_A, cdb=CDB_B)
        self.assertEqual(updated['ihx'], previous['ihx'])

    def test_update_complete_pair_with_mixed_path_and_content(self):
        previous = self.create()
        ihx = Path(self.temp.name) / 'new.ihx'
        ihx.write_text(HEX_B, encoding='ascii')
        updated = self.store.update(previous['id'], ihx_path=ihx, cdb_content=CDB_B)
        self.assert_metadata(updated, ihx=HEX_B, cdb=CDB_B)
        self.assertEqual(self.store.get(previous['id']), updated)

    def test_update_requires_an_input(self):
        metadata = self.create()
        with self.assertRaises(SessionValidationError):
            self.store.update(metadata['id'])

    def test_backend_is_validated(self):
        with self.assertRaises(SessionValidationError):
            self.create(backend='other')
        self.assertEqual(self.store.list(), [])

    def test_create_requires_both_artifacts_and_exactly_one_input_each(self):
        cases = [
            {'cdb_content': CDB_A},
            {'ihx_content': HEX_A},
            {'ihx_content': HEX_A, 'cdb_content': CDB_A, 'ihx_path': 'other.ihx'},
            {'ihx_content': HEX_A, 'cdb_content': CDB_A, 'cdb_path': 'other.cdb'},
        ]
        for inputs in cases:
            with self.subTest(inputs=inputs), self.assertRaises(SessionValidationError):
                self.store.create(**inputs)
        self.assertEqual(self.store.list(), [])

    def test_update_rejects_conflicting_inputs_without_changes(self):
        metadata = self.create()
        before = self.snapshot(metadata)
        for inputs in ({'ihx_path': 'new.ihx', 'ihx_content': HEX_B},
                       {'cdb_path': 'new.cdb', 'cdb_content': CDB_B}):
            with self.subTest(inputs=inputs), self.assertRaises(SessionValidationError):
                self.store.update(metadata['id'], **inputs)
            self.assertEqual(self.snapshot(metadata), before)

    def test_content_must_be_ascii_strings(self):
        for inputs in ({'ihx_content': HEX_A + 'é', 'cdb_content': CDB_A},
                       {'ihx_content': HEX_A, 'cdb_content': CDB_A + 'é'},
                       {'ihx_content': HEX_A.encode('ascii'), 'cdb_content': CDB_A},
                       {'ihx_content': HEX_A, 'cdb_content': CDB_A.encode('ascii')}):
            with self.subTest(inputs=inputs), self.assertRaises(SessionValidationError):
                self.store.create(**inputs)
        self.assertEqual(self.store.list(), [])

    def test_path_content_must_be_ascii(self):
        for name, kwargs in (
                ('bad.ihx', {'cdb_content': CDB_A}),
                ('bad.cdb', {'ihx_content': HEX_A})):
            path = Path(self.temp.name) / name
            path.write_bytes(b'\xff')
            inputs = dict(kwargs)
            inputs['ihx_path' if name.endswith('ihx') else 'cdb_path'] = path
            with self.subTest(name=name), self.assertRaises(SessionValidationError):
                self.store.create(**inputs)
        self.assertEqual(self.store.list(), [])

    def test_invalid_hex_and_cdb_are_rejected_and_create_cleans_up(self):
        for inputs in ({'ihx_content': 'not hex', 'cdb_content': CDB_A},
                       {'ihx_content': HEX_A, 'cdb_content': 'not cdb'}):
            with self.subTest(inputs=inputs), self.assertRaises(SessionValidationError):
                self.store.create(**inputs)
            self.assertEqual(self.store.list(), [])
            self.assertFalse(any(path.name.startswith(('.create-', '.update-', '.backup-'))
                                 for path in self.root.iterdir()))

    def test_failed_create_commit_cleans_the_staging_directory(self):
        with mock.patch('cc2530_session_store.os.replace', side_effect=OSError('simulated create failure')):
            with self.assertRaisesRegex(OSError, 'simulated create failure'):
                self.create()
        self.assertEqual(self.store.list(), [])
        self.assertFalse(any(path.name.startswith(('.create-', '.update-', '.backup-'))
                             for path in self.root.iterdir()))

    def test_missing_source_path_is_an_os_error(self):
        with self.assertRaises(OSError):
            self.store.create(ihx_path=Path(self.temp.name) / 'missing.ihx', cdb_content=CDB_A)
        self.assertEqual(self.store.list(), [])

    def test_each_artifact_has_a_16_mib_limit(self):
        for key, other in (('ihx_content', {'cdb_content': CDB_A}),
                           ('cdb_content', {'ihx_content': HEX_A})):
            inputs = dict(other)
            inputs[key] = 'x' * (MAX_ARTIFACT_SIZE + 1)
            with self.subTest(key=key), self.assertRaises(SessionValidationError):
                self.store.create(**inputs)
        oversized = Path(self.temp.name) / 'oversized.ihx'
        with oversized.open('wb') as output:
            output.truncate(MAX_ARTIFACT_SIZE + 1)
        with self.assertRaises(SessionValidationError):
            self.store.create(ihx_path=oversized, cdb_content=CDB_A)

    def test_failed_validation_leaves_hashes_manifest_and_files_unchanged(self):
        metadata = self.create()
        before = self.snapshot(metadata)
        cases = [
            {'ihx_content': 'bad hex'},
            {'cdb_content': 'bad cdb'},
            {'ihx_content': HEX_B + 'é'},
            {'cdb_content': CDB_B + 'é'},
        ]
        for inputs in cases:
            with self.subTest(inputs=inputs), self.assertRaises(SessionValidationError):
                self.store.update(metadata['id'], **inputs)
            self.assertEqual(self.snapshot(metadata), before)
            self.assertEqual(self.store.get(metadata['id']), metadata)

    def test_failed_directory_commit_rolls_back_every_file(self):
        metadata = self.create()
        before = self.snapshot(metadata)
        real_replace = os.replace
        calls = 0

        def fail_second_replace(source, destination):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError('simulated commit failure')
            return real_replace(source, destination)

        with mock.patch('cc2530_session_store.os.replace', side_effect=fail_second_replace):
            with self.assertRaisesRegex(OSError, 'simulated commit failure'):
                self.store.update(metadata['id'], ihx_content=HEX_B, cdb_content=CDB_B)
        self.assertEqual(self.snapshot(metadata), before)
        self.assertEqual(self.store.get(metadata['id']), metadata)
        self.assertFalse(any(path.name.startswith(('.update-', '.backup-')) for path in self.root.iterdir()))

    def test_invalid_or_noncanonical_uuid_is_rejected(self):
        valid = str(uuid.uuid4())
        invalid = [None, 42, '', 'not-a-uuid', '../outside', str(uuid.uuid1()), valid.upper(),
                   valid + '/../' + valid]
        for session_id in invalid:
            for method in (self.store.get, self.store.delete, self.store.paths):
                with self.subTest(session_id=session_id, method=method.__name__), self.assertRaises(ValueError):
                    method(session_id)
            with self.subTest(session_id=session_id, method='update'), self.assertRaises(ValueError):
                self.store.update(session_id, ihx_content=HEX_B)

    def test_missing_uuid4_raises_key_error(self):
        missing = str(uuid.uuid4())
        for method in (self.store.get, self.store.delete, self.store.paths):
            with self.subTest(method=method.__name__), self.assertRaises(SessionNotFoundError):
                method(missing)
            with self.subTest(method=method.__name__), self.assertRaises(KeyError):
                method(missing)
        with self.assertRaises(SessionNotFoundError):
            self.store.update(missing, ihx_content=HEX_B)

    def test_delete_is_isolated(self):
        first = self.create()
        second = self.create(ihx_content=HEX_B, cdb_content=CDB_B)
        first_directory = self.root / first['id']
        self.store.delete(first['id'])
        self.assertFalse(first_directory.exists())
        self.assertEqual(self.store.list(), [second])
        self.assertEqual(self.snapshot(second)['firmware.ihx'], HEX_B.encode('ascii'))
        with self.assertRaises(SessionNotFoundError):
            self.store.delete(first['id'])

    def test_delete_rejects_a_session_symlink(self):
        outside = Path(self.temp.name) / 'outside'
        outside.mkdir()
        marker = outside / 'keep'
        marker.write_text('keep', encoding='ascii')
        session_id = str(uuid.uuid4())
        (self.root / session_id).symlink_to(outside, target_is_directory=True)
        with self.assertRaises(SessionValidationError):
            self.store.delete(session_id)
        self.assertEqual(marker.read_text(encoding='ascii'), 'keep')

    def test_concurrent_processes_create_complete_sessions(self):
        workers = 4
        count = 12
        context = multiprocessing.get_context('fork')
        with ProcessPoolExecutor(max_workers=workers, mp_context=context) as pool:
            futures = [pool.submit(create_in_process, str(self.root), HEX_A, CDB_A) for _ in range(count)]
            ids = [future.result(timeout=20) for future in futures]
        self.assertEqual(len(set(ids)), count)
        sessions = self.store.list()
        self.assertEqual({item['id'] for item in sessions}, set(ids))
        for metadata in sessions:
            self.assert_metadata(metadata)

    def test_list_ignores_non_session_and_stale_work_directories(self):
        metadata = self.create()
        (self.root / 'unrelated').mkdir()
        (self.root / '.update-stale').mkdir()
        (self.root / 'not-a-uuid').write_text('ignore', encoding='ascii')
        self.assertEqual(self.store.list(), [metadata])


if __name__ == '__main__':
    unittest.main(verbosity=2)
