import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from local_analysis.store import LocalStore
from local_analysis.submission import AgentTarget
from local_analysis.submission_service import SubmissionService, empty_position


class MarkdownStatusTest(unittest.TestCase):
    def test_complete_only_idempotency_and_immutable_confirmation(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp); instance=str(uuid4())
            store=LocalStore(root/'state.sqlite',SimpleNamespace(root=root,namespace=str(uuid4())))
            service=SubmissionService(store,AgentTarget('https://synthetic.invalid',instance,'a'*48))
            snapshot={'id':'snapshot','hash':'hash','target':{'instance_ref':instance},'positions':[{'position_id':'A'},{'position_id':'B'}]}
            a=empty_position('A'); b=empty_position('B')
            for item in (a,b):
                item.update(state='saved',readback={'summary':{'position_id':item['position_id']}},reconciliation={'snapshot_id':'snapshot','snapshot_hash':'hash','target_instance_ref':instance,'comparison':{'status':'match'}})
            with store.transaction() as db:
                db.execute('INSERT INTO approved_snapshots VALUES (?,?,?)',('snapshot','task',json.dumps({'snapshot':snapshot})))
                db.execute('INSERT INTO submissions VALUES (?,?,?,?,?,?)',('submission','snapshot','partial','[]',json.dumps([a,b]),'approval'))
            body={'action':'confirm_updated','source_ref':'Synthetic journal entry','reason':'Manually updated'}
            def mutate(key, body=body):
                return store.mutate(key,'POST','/local/v1/submissions/submission/markdown-status',body,
                    lambda db:(200,service.markdown_status(db,store,'submission',body)))
            with patch('local_analysis.submission_service.snapshot_hash',return_value='hash'), patch('local_analysis.submission_service.validate_v3',return_value=True):
                self.assertEqual(mutate('partial')[0],409)
                with store.transaction() as db: db.execute("UPDATE submissions SET state='completed' WHERE id='submission'")
                self.assertEqual(mutate('confirm'),(200,{'schema_version':3}))
                self.assertEqual(mutate('confirm'),(200,{'schema_version':3}))
                self.assertEqual(mutate('other',{**body,'reason':'Changed'})[0],409)
                self.assertEqual(mutate('same',body)[0],200)
            with store.connect() as db:
                result=json.loads(db.execute('SELECT result FROM submissions').fetchone()[0])
                record=db.execute('SELECT * FROM markdown_confirmations').fetchall()
                self.assertEqual([p['markdown_state'] for p in result],['updated','updated'])
                self.assertEqual(len(record),1)
                self.assertEqual((record[0]['source_ref'],record[0]['reason'],record[0]['actor_ref']),(body['source_ref'],body['reason'],'local-operator'))
                self.assertTrue(record[0]['confirmed_at'])
