import hashlib
import json
import tempfile
import unittest
import uuid
from pathlib import Path

from local_analysis.archive import ArchiveUnavailable
from local_analysis.whatsapp_source import WhatsAppSource, _canonical


class WhatsAppSourceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / '_события').mkdir()
        (self.root / '_waha_archive.json').write_text(json.dumps({'source':'whatsapp','namespace':str(uuid.UUID(int=1)),'session':'fixture-session','timezone':'Europe/Podgorica'}))
        self.source = WhatsAppSource(self.root, uuid.UUID(int=1), 'fixture-session')
        self.event = {'event': 'message.any', 'session': 'fixture-session', 'engine': 'WEBJS', 'payload': {
            'id': 'false_123@g.us_A1_999@lid', 'from': '123@g.us', 'participant': '999@lid',
            'fromMe': False, 'timestamp': 1795687200, 'body': 'Тест', 'hasMedia': False}}

    def tearDown(self): self.tmp.cleanup()

    def delivery(self, name, event):
        raw = json.dumps(event, ensure_ascii=False).encode()
        meta = {'received_at': '2026-11-26T10:00:01+00:00', 'event': event['event'], 'session': event['session'],
            'chat_id': '123@g.us', 'event_key': hashlib.sha256(_canonical.canonical(raw, webhook=True)).hexdigest(),
            'source_hash_profile': 'waha-event-v1', 'raw_bytes_sha256': hashlib.sha256(raw).hexdigest(), 'raw_file': name + '.raw'}
        directory = self.root / '_события'
        (directory / (name + '.raw')).write_bytes(raw)
        (directory / (name + '.json')).write_text(json.dumps(meta))

    def test_duplicate_deliveries_and_verified_original(self):
        self.delivery('a', self.event); self.delivery('b', self.event)
        [v] = self.source.versions()
        self.assertEqual((v['source'], v['source_message_id'], v['author_id'], v['direction']),
                         ('whatsapp', self.event['payload']['id'], '999@lid', 'incoming'))
        self.assertTrue(v['current'])
        original = self.source.read_original(v['version_id'], v['source_hash'], v['source_hash_profile'])
        self.assertEqual(original['raw_event'], self.event)
        self.assertEqual(len(list((self.root / '_события').glob('*.raw'))), 2)

    def test_unresolved_edit_blocks_current_and_does_not_create_fake_version(self):
        self.delivery('a', self.event)
        self.delivery('b', {'event': 'message.edited', 'session': 'fixture-session', 'payload': {'from': '123@g.us'}})
        [v] = self.source.versions()
        self.assertFalse(v['current']); self.assertTrue(v['order_ambiguous'])
        self.assertEqual(self.source.problems()[0]['code'], 'unresolved_event')
        with self.assertRaises(ValueError): self.source.read_original(v['version_id'], v['source_hash'], 'waha-event-v1')

    def test_exact_action_target_is_recorded_and_other_message_remains_current(self):
        self.delivery('a', self.event)
        second=dict(self.event,payload=dict(self.event['payload'],id='false_123@g.us_A2_999@lid'))
        self.delivery('b',second)
        original_id=self.event['payload']['id']
        edit={'event':'message.edited','session':'fixture-session','payload':{'from':'123@g.us',
              'editedMessageId':original_id,'before':{'id':original_id,'from':'123@g.us'},'body':'Исправлено'}}
        self.delivery('c',edit)
        versions=self.source.versions()
        self.assertEqual(sum(v['kind']=='edit' for v in versions),1)
        self.assertTrue(next(v for v in versions if v['source_message_id']==second['payload']['id'])['current'])
        self.assertTrue(all(not v['current'] for v in versions if v['source_message_id']==original_id))
        self.assertFalse(self.source.problems())

    def test_context_detects_missing_reply_and_changes(self):
        self.delivery('a', self.event)
        version = self.source.versions()[0]
        context = self.source.context(version['version_id'])
        self.assertEqual(context['members'], [['123@g.us', self.event['payload']['id']]])
        self.assertFalse(context['problems'])
        event = dict(self.event, payload=dict(self.event['payload'], id='false_123@g.us_A2_999@lid', replyTo={'id': self.event['payload']['id']}))
        self.delivery('b', event)
        updated = self.source.context(version['version_id'])
        self.assertNotEqual(context['fingerprint'], updated['fingerprint'])
        self.assertEqual(len(updated['members']), 2)

    def test_saved_file_verified_and_changed_file_is_corrupt(self):
        event = dict(self.event, payload=dict(self.event['payload'], hasMedia=True, media={'filename': 'invoice.pdf', 'mimetype': 'application/pdf', 'filesize': 4}))
        self.delivery('a', event)
        [before] = self.source.versions()
        self.assertEqual(before['attachments'][0]['state'], 'pending')
        content = b'%PDF'
        directory = self.root / '_состояние' / 'файлы' / before['source_hash']
        directory.mkdir(parents=True)
        (directory / 'content').write_bytes(content)
        digest = hashlib.sha256(content).hexdigest()
        (directory / 'status.json').write_text(json.dumps({'state': 'saved', 'sha256': digest, 'size': 4}))
        [saved] = self.source.versions()
        attachment = saved['attachments'][0]
        self.assertEqual(attachment['state'], 'saved')
        self.assertEqual(self.source.open_file(attachment['file_version_id'], digest).read(), content)
        (directory / 'content').write_bytes(b'wrong')
        self.assertEqual(self.source.versions()[0]['attachments'][0]['state'], 'corrupt')
        with self.assertRaises(ValueError): self.source.open_file(attachment['file_version_id'], digest)

    def test_registration_uses_verified_original_and_refuses_unknown_date(self):
        from local_analysis.whatsapp_wire import registration_payload
        from local_analysis.submission import DefiniteRejection
        self.delivery('a', self.event)
        v=self.source.versions()[0]
        payload=registration_payload(self.source,v['version_id'],v['source_hash'],{'chat_id':1,'revision':'r1'})
        self.assertEqual(payload['event']['raw_event'],self.event)
        self.assertEqual(payload['event']['raw_sha256'],v['source_hash'])
        (self.root / '_события' / 'a.raw').unlink(); (self.root / '_события' / 'a.json').unlink()
        self.delivery('b',dict(self.event,payload=dict(self.event['payload'],timestamp=None)))
        v=self.source.versions()[0]
        with self.assertRaises(DefiniteRejection): registration_payload(self.source,v['version_id'],v['source_hash'],{'chat_id':1,'revision':'r1'})

    def test_changed_binding_invalidates_open_source(self):
        self.delivery('a', self.event)
        marker=self.root/'_waha_archive.json'
        marker.write_text(json.dumps({'source':'whatsapp','namespace':str(uuid.UUID(int=2)),
                                      'session':'fixture-session','timezone':'Europe/Podgorica'}))
        with self.assertRaises(ArchiveUnavailable): self.source.versions()

    def test_corrupt_delivery_preserves_neighbours_and_blocks_currentness(self):
        self.delivery('a', self.event)
        other=dict(self.event,payload=dict(self.event['payload'],id='false_123@g.us_A2_999@lid'))
        self.delivery('b', other)
        saved_raw=(self.root / '_события' / 'b.raw').read_bytes()
        (self.root / '_события' / 'b.raw').write_bytes(b'{}')
        [version]=self.source.versions()
        self.assertEqual(version['source_message_id'],self.event['payload']['id'])
        self.assertFalse(version['current'])
        self.assertIn('archive_event_unreadable',version['problems'])
        self.assertEqual(self.source.problems()[0]['code'],'archive_event_unreadable')
        with self.assertRaises(ValueError): self.source.context(version['version_id'])
        with self.assertRaises(ValueError): self.source.read_original(version['version_id'],version['source_hash'],'waha-event-v1')
        self.assertEqual((self.root / '_события' / 'b.raw').read_bytes(),b'{}')
        (self.root / '_события' / 'b.raw').write_bytes(saved_raw)  # Synthetic repair.
        self.assertEqual(len(self.source.versions()),2)
        self.assertTrue(all(v['current'] for v in self.source.versions()))
        self.assertFalse(self.source.problems())

    def test_missing_timestamp_is_visible_and_not_current(self):
        self.delivery('a',dict(self.event,payload=dict(self.event['payload'],timestamp=None)))
        [version]=self.source.versions()
        self.assertIsNone(version['sent_at']); self.assertFalse(version['current'])
        self.assertIn('sent_at_unknown',version['problems'])
        with self.assertRaises(ValueError): self.source.context(version['version_id'])

    def test_distinct_sessions_have_distinct_ids(self):
        self.delivery('a', self.event)
        v = self.source.versions()[0]
        other = dict(self.event, session='other')
        (self.root / '_события' / 'a.json').unlink(); (self.root / '_события' / 'a.raw').unlink()
        self.delivery('b', other)
        (self.root / '_waha_archive.json').write_text(json.dumps({'source':'whatsapp','namespace':str(uuid.UUID(int=1)),'session':'other','timezone':'Europe/Podgorica'}))
        v2 = WhatsAppSource(self.root, uuid.UUID(int=1), 'other').versions()[0]
        self.assertNotEqual(v['message_id'], v2['message_id'])

if __name__ == '__main__': unittest.main()
