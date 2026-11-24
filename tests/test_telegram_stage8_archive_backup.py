"""Disposable collector archive snapshots; no real archive or network."""
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

import platform_pg_telegram_archive_backup as backup


class ArchiveSnapshot(unittest.TestCase):
    def test_complete_snapshot_identity_tamper_and_omission(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            a, b = root / 'a', root / 'b'
            a.mkdir(); b.mkdir()
            (a / 'events').mkdir()
            (a / 'events' / 'one.json').write_bytes(b'{"fake":1}')
            (b / 'file').write_bytes(b'fake attachment')
            first, second = str(uuid4()), str(uuid4())
            items = [{'archive_namespace': first, 'root': str(a), 'label': 'old', 'role': 'historical', 'access': 'available'},
                     {'archive_namespace': second, 'root': str(b), 'label': 'new', 'role': 'active', 'access': 'available'}]
            staged = root / 'backup'
            manifest = backup.snapshot(items, staged)
            self.assertTrue(manifest['complete'])
            self.assertTrue(backup.verify(staged, manifest))
            self.assertEqual((staged / first / 'events' / 'one.json').read_bytes(), b'{"fake":1}')
            (staged / first / 'events' / 'one.json').write_bytes(b'changed')
            with self.assertRaises(backup.ArchiveBackupError): backup.verify(staged, manifest)
            items[0]['access'] = 'unavailable'
            incomplete_root = root / 'incomplete'
            incomplete = backup.snapshot(items, incomplete_root)
            self.assertFalse(backup.verify(incomplete_root, incomplete))
            self.assertEqual(next(i for i in incomplete['items'] if i['archive_namespace'] == first)['state'], 'omitted')

    def test_symlink_and_live_writer_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / 'archive'; source.mkdir()
            (source / 'link').symlink_to(root)
            item = {'archive_namespace': str(uuid4()), 'root': str(source), 'label': 'fake', 'role': 'active', 'access': 'available'}
            with self.assertRaises(backup.ArchiveBackupError): backup.snapshot([item], root / 'copy')
            (source / 'link').unlink()
            module = backup.collector_backup._module()
            with module._lock(str(source / '.collector-writer.lock')):
                with self.assertRaises(ValueError): backup.snapshot([item], root / 'blocked')

    def test_manifest_validation_and_empty_restore_targets(self):
        import copy
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / 'source'; source.mkdir()
            (source / 'file').write_bytes(b'fake')
            namespace = str(uuid4())
            item = {'archive_namespace': namespace, 'root': str(source), 'label': 'fake', 'role': 'active', 'access': 'available'}
            staged = root / 'backup'
            manifest = backup.snapshot([item], staged)
            invalid = [None, {}, {'complete': True, 'items': [None]},
                       {'complete': False, 'items': manifest['items']},
                       {'complete': True, 'items': manifest['items'] * 2}]
            for value in invalid:
                with self.subTest(value=value), self.assertRaises(backup.ArchiveBackupError): backup.verify(staged, value)
            bad = copy.deepcopy(manifest)
            bad['items'][0]['state'] = 'omitted'
            with self.assertRaises(backup.ArchiveBackupError): backup.verify(staged, bad)
            (staged / 'unexpected').mkdir()
            with self.assertRaises(backup.ArchiveBackupError): backup.verify(staged, manifest)
            (staged / 'unexpected').rmdir()
            target = root / 'target'; target.mkdir()
            with self.assertRaises(backup.ArchiveBackupError): backup.restore_into_empty(staged, manifest, {})
            (target / 'existing').write_text('no overwrite')
            with self.assertRaises(backup.ArchiveBackupError): backup.restore_into_empty(staged, manifest, {namespace: str(target)})
            (target / 'existing').unlink()
            backup.restore_into_empty(staged, manifest, {namespace: str(target)})
            self.assertEqual((target / 'file').read_bytes(), b'fake')
            (staged / namespace / 'file').unlink()
            with self.assertRaises(backup.ArchiveBackupError): backup.verify(staged, manifest)

    def test_unsafe_restore_symlinks_and_manifest_entries(self):
        import copy
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / 'source'; source.mkdir()
            namespace = str(uuid4())
            item = {'archive_namespace': namespace, 'root': str(source), 'label': 'fake', 'role': 'active', 'access': 'available'}
            staged = root / 'backup'
            manifest = backup.snapshot([item], staged)
            bad = copy.deepcopy(manifest)
            bad['items'][0]['archive_namespace'] = '../bad'
            with self.assertRaises(backup.ArchiveBackupError): backup.verify(staged, bad)
            (staged / namespace / 'link').symlink_to(source, target_is_directory=True)
            with self.assertRaises(backup.ArchiveBackupError): backup.verify(staged, manifest)
            (staged / namespace / 'link').unlink()
            target = root / 'link'; target.symlink_to(source, target_is_directory=True)
            with self.assertRaises(backup.ArchiveBackupError): backup.restore_into_empty(staged, manifest, {namespace: str(target)})
