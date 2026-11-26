"""Synthetic offline backups only; no WAHA or user archives."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from waha_webhook import Intake
from waha_projection import rebuild
from waha_ledger import Ledger
from waha_backup import backup, restore
import waha_backup
from unittest.mock import patch


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.root = Path(self.temp.name)
        self.archive = self.root / 'original'; self.journal = self.root / 'original.sqlite3'
        intake = Intake(self.archive, 'synthetic', ['1@g.us'], b'key')
        self.namespace = intake.binding['namespace']
        for i in range(3):
            data = {'event':'message.any','session':'synthetic','payload':{'id':str(i),'from':'1@g.us','fromMe':False,'timestamp':1795593600,'body':'example'}}
            raw = json.dumps(data).encode(); sig = hmac.new(b'key', raw, hashlib.sha512).hexdigest()
            self.assertEqual(intake.receive(raw, sig, 'sha512'), 204)
            rebuild(self.archive)
        intake.close()
        ledger = Ledger(self.journal, self.archive, self.namespace, 'synthetic')
        key = ('1@g.us', '1'); token = ledger.claim(key, 'f1', 'synthetic')
        ledger.finish(key, token, 'f1', 'needs_review', 'example')
        ledger.close()
    def tearDown(self): self.temp.cleanup()

    def test_archive_only_backup_restores_without_ledger(self):
        self.journal.unlink()
        bundle = backup(self.archive, None, self.root / 'archive_bundle')
        manifest = json.loads((bundle / 'manifest.json').read_bytes())
        self.assertEqual((manifest['version'], manifest['mode']), (2, 'archive_only'))
        self.assertFalse((bundle / 'analysis.sqlite3').exists())
        restored = restore(bundle, self.root / 'archive_restored')
        self.assertFalse((restored / 'analysis.sqlite3').exists())
        self.assertEqual(json.loads((restored / 'archive' / '_waha_archive.json').read_bytes())['namespace'], self.namespace)
        self.assertEqual(json.loads((restored / 'restore-report.json').read_bytes()), manifest['completeness'])
        self.assertEqual(rebuild(restored / 'archive')['messages'], 3)
        intake = Intake(restored / 'archive', 'synthetic', ['1@g.us'], b'key')
        intake.close()

    def test_archive_only_rejects_corruption_and_unexpected_ledger(self):
        bundle = backup(self.archive, None, self.root / 'archive_bundle')
        raw = next((bundle / 'archive' / '_события').glob('*.raw'))
        raw.write_bytes(b'corrupt')
        with self.assertRaises(ValueError): restore(bundle, self.root / 'corrupt_restore')
        self.assertFalse((self.root / 'corrupt_restore').exists())
        bundle2 = backup(self.archive, None, self.root / 'archive_bundle2')
        (bundle2 / 'analysis.sqlite3').write_bytes(b'unexpected')
        with self.assertRaisesRegex(ValueError, 'unexpected ledger'):
            restore(bundle2, self.root / 'unexpected_restore')
        self.assertFalse((self.root / 'unexpected_restore').exists())

    def test_restore_preserves_links_journal_and_cleanup(self):
        bundle = backup(self.archive, self.journal, self.root / 'bundle')
        result = restore(bundle, self.root / 'restored')
        restored = result / 'archive'
        self.assertEqual(json.loads((restored / '_waha_archive.json').read_bytes())['namespace'], self.namespace)
        ledger = Ledger(result / 'analysis.sqlite3', restored, self.namespace, 'synthetic')
        self.assertEqual(ledger.status(('1@g.us','1'), 'f1')['status'], 'needs_review')
        ledger.close()
        manifest = json.loads((restored / '_представления' / 'проекции.json').read_bytes())
        for rel, item in manifest['anchors'].items():
            self.assertTrue(os.path.samefile(restored / rel, restored / '_представления' / '.staging' / item['name']))
        intake = Intake(restored, 'synthetic', ['1@g.us'], b'key')
        raw = json.dumps({'event':'message.any','session':'synthetic','payload':{'id':'new','from':'1@g.us','fromMe':False,'timestamp':1795593600}}).encode()
        self.assertEqual(intake.receive(raw, hmac.new(b'key', raw, hashlib.sha512).hexdigest(), 'sha512'), 204)
        rebuild(restored); intake.close()
        manifest = json.loads((restored / '_представления' / 'проекции.json').read_bytes())
        self.assertEqual(len(list((restored / '_представления' / '.staging').glob('*.blob'))), len(manifest['owned']))
        old = Ledger(self.journal, self.archive, self.namespace, 'synthetic')
        self.assertEqual(old.status(('1@g.us','1'), 'f1')['status'], 'needs_review'); old.close()

    def test_corrupt_bundle_and_existing_dest_refused(self):
        bundle = backup(self.archive, self.journal, self.root / 'bundle')
        raw = next((bundle / 'archive' / '_события').glob('*.raw'))
        raw.write_bytes(b'tampered')
        with self.assertRaises(ValueError): restore(bundle, self.root / 'bad')
        self.assertFalse((self.root / 'bad').exists())
        with self.assertRaises(ValueError): backup(self.archive, self.journal, bundle)

    def test_incomplete_message_reported_before_and_after_restore(self):
        intake = Intake(self.archive, 'synthetic', ['1@g.us'], b'key')
        raw = json.dumps({'event':'message.any','session':'synthetic','payload':{'from':'1@g.us','fromMe':False,'timestamp':1795593600}}).encode()
        self.assertEqual(intake.receive(raw, hmac.new(b'key', raw, hashlib.sha512).hexdigest(), 'sha512'), 204)
        intake.close()
        bundle = backup(self.archive, self.journal, self.root / 'incomplete_bundle')
        report = json.loads((bundle / 'manifest.json').read_bytes())['completeness']
        self.assertEqual(report['warnings']['messages_incomplete'], 1)
        restored = restore(bundle, self.root / 'incomplete_restore')
        self.assertEqual(json.loads((restored / 'restore-report.json').read_bytes())['warnings']['messages_incomplete'], 1)

    def test_foreign_projection_inode_blocks_backup(self):
        view = next(self.archive.glob('*/чат-*/сообщение-*/сообщение.md'))
        contents = view.read_bytes(); view.unlink(); view.write_bytes(contents)
        with self.assertRaisesRegex(ValueError, 'projection failed integrity'):
            backup(self.archive, self.journal, self.root / 'bad_projection')
        self.assertFalse((self.root / 'bad_projection').exists())
        self.assertEqual(view.read_bytes(), contents)

    def test_restore_checks_anchor_even_if_bundle_manifest_is_recomputed(self):
        bundle = backup(self.archive, self.journal, self.root / 'bundle')
        source = bundle / 'archive'
        view = next(source.glob('*/чат-*/сообщение-*/сообщение.md'))
        contents = view.read_bytes(); view.unlink(); view.write_bytes(contents)
        manifest_file = bundle / 'manifest.json'
        manifest = json.loads(manifest_file.read_bytes())
        actual = waha_backup._inspect(source)
        for rel, item in actual.items():
            manifest['files'][rel].update(item)
        manifest_file.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, 'projection failed integrity'):
            restore(bundle, self.root / 'bad_anchor')
        self.assertFalse((self.root / 'bad_anchor').exists())

    def test_restore_checks_event_hash_even_if_bundle_manifest_recomputed(self):
        bundle = backup(self.archive, self.journal, self.root / 'bundle')
        raw = next((bundle / 'archive' / '_события').glob('*.raw'))
        raw.write_bytes(b'{"tampered":true}')
        manifest_file = bundle / 'manifest.json'
        manifest = json.loads(manifest_file.read_bytes())
        rel = raw.relative_to(bundle / 'archive').as_posix()
        manifest['files'][rel]['sha256'] = hashlib.sha256(raw.read_bytes()).hexdigest()
        manifest['files'][rel]['size'] = raw.stat().st_size
        manifest_file.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, 'event failed integrity'):
            restore(bundle, self.root / 'bad_inner_event')
        self.assertFalse((self.root / 'bad_inner_event').exists())

    def test_preexisting_event_corruption_blocks_backup(self):
        raw = next((self.archive / '_события').glob('*.raw'))
        raw.write_bytes(b'{"tampered":true}')
        with self.assertRaisesRegex(ValueError, 'event failed integrity'):
            backup(self.archive, self.journal, self.root / 'bad_event')
        self.assertFalse((self.root / 'bad_event').exists())

    def test_saved_media_corruption_blocks_backup(self):
        intake = Intake(self.archive, 'synthetic', ['1@g.us'], b'key')
        data = {'event':'message.any','session':'synthetic','payload':{'id':'media','from':'1@g.us','fromMe':False,'timestamp':1795593600,'hasMedia':True}}
        raw = json.dumps(data).encode()
        intake.receive(raw, hmac.new(b'key', raw, hashlib.sha512).hexdigest(), 'sha512'); intake.close()
        event = next(p for p in (self.archive / '_события').glob('*.json') if json.loads(p.read_bytes())['raw_bytes_sha256'] == hashlib.sha256(raw).hexdigest())
        key = json.loads(event.read_bytes())['event_key']
        folder = self.archive / '_состояние' / 'файлы' / key; folder.mkdir(parents=True)
        (folder / 'content').write_bytes(b'tampered')
        (folder / 'status.json').write_text(json.dumps({'state':'saved','size':8,'sha256':hashlib.sha256(b'expected').hexdigest()}))
        with self.assertRaisesRegex(ValueError, 'media state failed integrity'):
            backup(self.archive, self.journal, self.root / 'bad_media')
        self.assertFalse((self.root / 'bad_media').exists())

    def test_incomplete_media_and_orphan_are_reported_on_restore(self):
        intake = Intake(self.archive, 'synthetic', ['1@g.us'], b'key')
        data = {'event':'message.any','session':'synthetic','payload':{'id':'media','from':'1@g.us','fromMe':False,'timestamp':1795593600,'hasMedia':True}}
        raw = json.dumps(data).encode()
        intake.receive(raw, hmac.new(b'key', raw, hashlib.sha512).hexdigest(), 'sha512'); intake.close()
        (self.archive / '_события' / 'orphan.raw').write_bytes(b'partial')
        bundle = backup(self.archive, self.journal, self.root / 'bundle')
        report = json.loads((bundle / 'manifest.json').read_bytes())['completeness']
        self.assertEqual(report['history_completeness'], 'unknown')
        self.assertEqual(report['warnings']['media_pending'], 1)
        self.assertEqual(report['warnings']['uncommitted_deliveries'], 1)
        restored = restore(bundle, self.root / 'restored')
        self.assertEqual(json.loads((restored / 'restore-report.json').read_bytes()), report)

    def test_invalid_ledger_blocks_backup(self):
        self.journal.write_bytes(b'not a database')
        with self.assertRaises(Exception): backup(self.archive, self.journal, self.root / 'bad_journal')
        self.assertFalse((self.root / 'bad_journal').exists())

    def test_broken_hardlinks_refused_even_with_same_bytes(self):
        bundle = backup(self.archive, self.journal, self.root / 'bundle')
        archive = bundle / 'archive'
        manifest = json.loads((archive / '_представления' / 'проекции.json').read_bytes())
        rel = next(iter(manifest['anchors']))
        target = archive / rel
        data = target.read_bytes(); target.unlink(); target.write_bytes(data)
        with self.assertRaises(ValueError): restore(bundle, self.root / 'bad_links')
        self.assertFalse((self.root / 'bad_links').exists())

    def test_foreign_allocation_provenance_rejected(self):
        stage = self.archive / '_представления' / '.staging'
        catalog = stage / 'allocations.json'
        records = json.loads(catalog.read_bytes())
        record = next(iter(records.values())); record['ino'] += 1
        catalog.write_text(json.dumps(records))
        with self.assertRaises(ValueError): backup(self.archive, self.journal, self.root / 'untrusted')
        self.assertFalse((self.root / 'untrusted').exists())

    def test_publication_does_not_replace_competing_destination(self):
        publish = waha_backup._publish_directory
        destination = self.root / 'competing'
        def compete(source, dest):
            dest.mkdir()
            (dest / 'keep').write_text('keep')
            return publish(source, dest)
        with patch('waha_backup._publish_directory', side_effect=compete):
            with self.assertRaises(OSError): backup(self.archive, self.journal, destination)
        self.assertEqual((destination / 'keep').read_text(), 'keep')

    def test_active_writer_and_symlink_refused(self):
        intake = Intake(self.archive, 'synthetic', ['1@g.us'], b'key')
        try:
            with self.assertRaises(ValueError): backup(self.archive, self.journal, self.root / 'blocked')
        finally: intake.close()
        (self.archive / 'unsafe').symlink_to(self.journal)
        with self.assertRaises(ValueError): backup(self.archive, self.journal, self.root / 'unsafe_bundle')
        self.assertFalse((self.root / 'unsafe_bundle').exists())

if __name__ == '__main__': unittest.main()
