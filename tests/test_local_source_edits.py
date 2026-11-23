"""Synthetic edit markers and position-scoped saved readback."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from local_analysis.archive import Archive, edited_at, source_edits
from local_analysis.readback import validate_v3
from local_analysis.submission_service import SubmissionService


class SourceEditsTest(unittest.TestCase):
    def test_archive_order_and_ambiguity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); events = root / '_события'; events.mkdir()
            archive = Archive(root, uuid4())
            def event(uid, kind, message=1, chat=1, edit=None, text='text'):
                msg = {'message_id': message, 'date': 100, 'chat': {'id': chat}, 'text': text}
                if edit is not None: msg['edit_date'] = edit
                (events / f'{uid}.json').write_text(json.dumps({'update': {'update_id': uid, kind: msg}}))
            event(1, 'message'); original = archive.ident('version', 1)
            event(2, 'edited_message', edit=200, text='edited')
            event(3, 'message', text='late original')
            event(4, 'edited_message', chat=2, edit=300, text='other chat')
            index = archive.index(); edits = source_edits(index, [original])
            self.assertEqual(len(edits), 1)
            self.assertEqual(edits[0]['current_source_version_id'], archive.ident('version', 2))
            self.assertEqual(edits[0]['current_text'], 'edited')
            self.assertTrue(validate_v3('local', 'SourceEdit', edits[0]))
            self.assertEqual(source_edits(index, [archive.ident('version', 2)]), [])
            event(7, 'edited_message', edit=10**30, text='unrepresentable date')
            index = archive.index()
            self.assertIsNone(edited_at(index[archive.ident('version', 7)]))
            self.assertIsNone(source_edits(index, [original])[0]['current_source_version_id'])
            (events / '7.json').unlink()
            event(5, 'edited_message', edit=200, text='ambiguous')
            index = archive.index(); edits = source_edits(index, [original])
            self.assertIsNone(edits[0]['current_source_version_id'])
            self.assertIsNone(edits[0]['current_text'])
            self.assertTrue(all(not v['current'] for v in index.values() if v['chat_id'] == index[original]['chat_id']))
            event(6, 'edited_message', edit=True, text='bad date')
            index = archive.index()
            self.assertIsNone(edited_at(index[archive.ident('version', 6)]))
            self.assertEqual(len(source_edits(index, [archive.ident('version', 2)])), 1)

    def test_saved_position_is_scoped_and_archive_outage_keeps_readback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); events = root / '_события'; events.mkdir()
            def event(uid, msg, kind, text, edit=None):
                data = {'message_id': msg, 'date': 100, 'chat': {'id': 1}, 'text': text}
                if edit: data['edit_date'] = edit
                (events / f'{uid}.json').write_text(json.dumps({'update': {'update_id': uid, kind: data}}))
            event(1, 1, 'message', 'one'); event(2, 2, 'message', 'two')
            archive = Archive(root, uuid4()); a, b = (archive.ident('version', i) for i in (1, 2))
            event(3, 1, 'edited_message', 'new one', 200)
            db = sqlite3.connect(':memory:'); db.row_factory = sqlite3.Row
            db.execute('CREATE TABLE submissions(id TEXT, snapshot_id TEXT, state TEXT, result TEXT)')
            db.execute('CREATE TABLE submission_steps(id TEXT, position_id TEXT, name TEXT, state TEXT, submission_id TEXT)')
            db.execute('CREATE TABLE approved_snapshots(id TEXT, data TEXT)')
            positions = [{'position_id': 'p1', 'sources': [{'local_source_version_id': a}]}, {'position_id': 'p2', 'sources': [{'local_source_version_id': b}]}]
            db.execute('INSERT INTO approved_snapshots VALUES (?,?)', ('snapshot', json.dumps({'snapshot': {'positions': positions}})))
            result = [{'position_id': p, 'state': 'saved', 'steps': [], 'readback': {'preserved': True}} for p in ('p1', 'p2')]
            db.execute('INSERT INTO submissions VALUES (?,?,?,?)', ('submission', 'snapshot', 'completed', json.dumps(result)))
            service = object.__new__(SubmissionService)
            store = type('Store', (), {'archive': archive})()
            items = service.show(db, store, 'submission')['submission']['positions']
            self.assertEqual(len(items[0]['source_edits']), 1)
            self.assertEqual(items[1]['source_edits'], [])
            events.rename(root / 'offline')
            items = service.show(db, store, 'submission')['submission']['positions']
            self.assertEqual(items[0]['readback'], {'preserved': True})
            self.assertNotIn('source_edits', items[0])
            db.close()

if __name__ == '__main__': unittest.main()
