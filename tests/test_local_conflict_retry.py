import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from local_analysis.store import LocalStore
from local_analysis.submission import AgentTarget, UnknownReply
from local_analysis.submission_service import SubmissionService, empty_position


class ConflictRetryTest(TestCase):
    def test_retry_only_reads_conflict_and_checks_revision(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = LocalStore(root / 'state.sqlite', SimpleNamespace(root=root, namespace=str(uuid4())))
            target = AgentTarget('https://synthetic.invalid', str(uuid4()), 'a' * 48)
            service = SubmissionService(store, target)
            item = empty_position('position')
            item.update(state='position_conflict', position_conflict={'state':'unavailable', 'current':None, 'reason':'unavailable'})
            template = {'position_id':'position', 'installation_namespace':str(uuid4())}
            with store.transaction() as db:
                db.execute('INSERT INTO approved_snapshots VALUES (?,?,?)', ('snapshot','task',json.dumps({'snapshot':{}})))
                db.execute('INSERT INTO submissions VALUES (?,?,?,?,?,?)', ('submission','snapshot','failed',
                    json.dumps([{'template':template}]),json.dumps([item]),'key'))
                db.execute('INSERT INTO drafts VALUES (?,?,?)', ('task','position',json.dumps({'status':'unknown'})))
            calls = []
            responses = [UnknownReply(), {'position':{'summary':{'position_id':'position','revision':'old'}},'revision':'new'},
                         {'position':{'summary':{'position_id':'position','revision':'new'}},'revision':'new'}]
            def show(confirmation):
                calls.append(confirmation)
                response = responses.pop(0)
                if isinstance(response, Exception): raise response
                return response
            service.writer._show = show
            service.writer.write = lambda *args, **kwargs: self.fail('write must not be called')
            with patch('local_analysis.readback.validate_v3', return_value=True):
                for expected in ('unavailable', 'unavailable', 'observed'):
                    service.work('submission', reconcile=True)
                    with store.connect() as db:
                        row = db.execute('SELECT state,result FROM submissions').fetchone()
                        result = json.loads(row['result'])[0]
                        self.assertEqual(row['state'], 'failed')
                        self.assertEqual(result['state'], 'position_conflict')
                        self.assertEqual(result['position_conflict']['state'], expected)
                        self.assertIsNone(result['readback'])
                        self.assertEqual(result['markdown_state'], 'not_updated')
                        self.assertEqual(json.loads(db.execute('SELECT data FROM drafts').fetchone()[0])['status'], 'unknown')
                service.work('submission', reconcile=True)
            self.assertEqual(len(calls), 3)
