import json
import sqlite3
import unittest
from unittest.mock import patch

from local_analysis.question_checks import bank_issue, ensure_bank_question, project_question
from local_analysis.store import LocalStore


class QuestionChecksTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
            CREATE TABLE drafts(task_id TEXT, id TEXT, data TEXT);
            CREATE TABLE questions(task_id TEXT, id TEXT, data TEXT);
            CREATE TABLE question_checks(task_id TEXT, id TEXT, position_id TEXT, check_code TEXT,
                PRIMARY KEY(task_id,id), UNIQUE(task_id,position_id,check_code));
        ''')
        self.addCleanup(self.db.close)

    def save(self, draft):
        self.db.execute('DELETE FROM drafts WHERE id=?', (draft['position_id'],))
        self.db.execute('INSERT INTO drafts VALUES (?,?,?)', ('task', draft['position_id'], json.dumps(draft)))

    def questions(self):
        return [project_question(self.db, 'task', json.loads(r[0])) for r in self.db.execute('SELECT data FROM questions')]

    def test_independent_live_checks_and_history(self):
        a = {'position_id': 'a', 'card': {'bank': {'bik': None, 'account': None}}}
        b = {'position_id': 'b', 'card': {'bank': {'bik': None, 'account': None}}}
        for draft in (a, b):
            self.save(draft)
            ensure_bank_question(self.db, LocalStore, 'task', draft)
            ensure_bank_question(self.db, LocalStore, 'task', draft)
        questions = self.questions()
        self.assertEqual(len(questions), 2)
        self.assertEqual([q['blocking_issue']['code'] for q in questions], ['missing_bank', 'missing_bank'])
        a['card']['bank'] = {'bik': '123456789', 'account': '1' * 20}
        self.save(a)
        with patch('platform_pg_position_validation.validate_bank', side_effect=ValueError):
            self.assertEqual(self.questions()[0]['blocking_issue']['code'], 'bank_unverified')
        with patch('platform_pg_position_validation.validate_bank', return_value=None):
            self.assertFalse(self.questions()[0]['blocking'])
            self.assertTrue(self.questions()[1]['blocking'])
        question = json.loads(self.db.execute('SELECT data FROM questions LIMIT 1').fetchone()[0])
        question['state'] = 'answered'
        self.db.execute('UPDATE questions SET data=? WHERE id=?', (json.dumps(question), question['id']))
        self.assertFalse(self.questions()[0]['blocking'])
        self.assertEqual(bank_issue(b['card'])['code'], 'missing_bank')
        ensure_bank_question(self.db, LocalStore, 'task', a)
        self.assertEqual(len(self.questions()), 2)

    def test_legacy_and_unscoped_flags_do_not_invent_links(self):
        for ids in ([], ['a']):
            q = {'id': str(ids), 'position_ids': ids, 'state': 'open', 'blocking': True}
            projected = project_question(self.db, 'task', q)
            self.assertFalse(projected['blocking'])
            self.assertIsNone(projected['blocking_issue'])

    def test_stale_or_mismatched_binding_does_not_block_another_position(self):
        draft = {'position_id': 'a', 'card': {'bank': {'bik': None, 'account': None}}}
        self.save(draft)
        ensure_bank_question(self.db, LocalStore, 'task', draft)
        question = json.loads(self.db.execute('SELECT data FROM questions').fetchone()[0])
        self.assertFalse(project_question(self.db, 'task', {**question, 'position_ids': ['b']})['blocking'])
        self.db.execute("DELETE FROM drafts WHERE id='a'")
        self.assertIsNone(project_question(self.db, 'task', question)['blocking_issue'])
