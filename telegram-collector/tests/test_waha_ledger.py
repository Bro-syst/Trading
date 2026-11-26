"""Isolated synthetic journal checks."""
import sqlite3
import sys
import tempfile
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from waha_ledger import Ledger
from waha_webhook import Intake


class JournalTests(unittest.TestCase):
    def test_binding_claim_conflict_finish_and_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'archive'; archive.mkdir()
            db = Path(tmp) / 'analysis.sqlite3'
            intake = Intake(archive, 'session', ['123@g.us'], b'secret')
            namespace = intake.binding['namespace']; intake.close()
            one = Ledger(db, archive, namespace, 'session')
            two = Ledger(db, archive, namespace, 'session')
            a, b = ('123@g.us', '001'), ('123@g.us', '2')
            try:
                token = one.claim(a, 'first', 'alice', members=[a, b])
                self.assertEqual(two.claim_status([b]), 'active')
                with self.assertRaises(ValueError): two.claim(b, 'first', 'bob')
                with self.assertRaises(ValueError): one.finish(a, token, 'changed', 'analyzed', 'ok')
                with self.assertRaises(ValueError): one.finish(a, token, 'first', 'analyzed', 'ok', ['missing'])
                one.finish(a, token, 'first', 'needs_review', 'missing')
                self.assertEqual(two.claim_status([a,b]), 'none')
                self.assertEqual(two.status(b, 'second')['status'], 'changed')
                self.assertEqual(two.history(a)[-1]['action'], 'needs_review')
                with self.assertRaises(ValueError): Ledger(db, archive, 'other', 'session')
            finally:
                one.close(); two.close()

    def test_does_not_adopt_existing_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'archive'; archive.mkdir()
            db = Path(tmp) / 'other.sqlite3'
            con = sqlite3.connect(db); con.execute('CREATE TABLE claims (chat_id INTEGER)'); con.close()
            with self.assertRaises(ValueError): Ledger(db, archive, 'abc', 'session')
            with self.assertRaises(ValueError): Ledger(archive / 'analysis.sqlite3', archive, 'abc', 'session')

if __name__ == '__main__': unittest.main()
