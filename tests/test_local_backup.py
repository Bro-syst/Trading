import json
from pathlib import Path
from contextlib import closing
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from uuid import uuid4

from local_analysis import backup
from local_analysis.store import Fault, LocalStore
from local_analysis.submission import AgentTarget, StepJournal
from local_analysis.submission_service import SubmissionService


class LocalBackupTest(unittest.TestCase):
    def test_restore_copies_sources_and_unknown_operations(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            archive = root / 'archive'
            archive.mkdir()
            (archive / 'message.txt').write_bytes(b'synthetic')
            namespace = str(uuid4())
            store = LocalStore(root / 'state.sqlite', SimpleNamespace(root=archive, namespace=namespace))
            ledger = root / 'ledger.sqlite'
            with closing(sqlite3.connect(ledger)) as db, db:
                db.execute('CREATE TABLE metadata (key TEXT PRIMARY KEY,value TEXT NOT NULL)')
                db.execute('INSERT INTO metadata VALUES (?,?)', ('archive_path', str(archive)))
            service = SubmissionService(store, AgentTarget('https://synthetic.invalid', str(uuid4()), 'a' * 48))
            with store.transaction() as db:
                db.execute('INSERT INTO drafts VALUES (?,?,?)', ('task', 'position', json.dumps({'status': 'saved'})))
                db.execute('INSERT INTO approved_snapshots VALUES (?,?,?)', ('snapshot', 'task', '{}'))
                db.execute('INSERT INTO submissions VALUES (?,?,?,?,?,?)', ('submission', 'snapshot', 'completed', '[]',
                    json.dumps([{'position_id': 'position', 'state': 'saved'}]), 'key'))
            copy = root / 'backup'
            backup.backup(archive, store.path, ledger, copy)
            dest = root / 'restore'
            result = backup.restore(copy, dest)
            self.assertEqual(result['reconciliation'], 'required')
            self.assertEqual((dest / 'archive' / 'message.txt').read_bytes(), b'synthetic')
            restored = LocalStore(dest / 'state.sqlite', SimpleNamespace(root=dest / 'archive', namespace=namespace))
            with restored.connect() as db:
                state, result = db.execute('SELECT state,result FROM submissions').fetchone()
                self.assertEqual(state, 'unknown')
                self.assertEqual(json.loads(result)[0]['state'], 'unknown')
                self.assertEqual(json.loads(db.execute('SELECT data FROM drafts').fetchone()[0])['status'], 'unknown')
            with self.assertRaisesRegex(ValueError, "incomplete"):
                backup.acknowledge(dest / "state.sqlite")
            calls = []
            restored_service = SubmissionService(restored, AgentTarget('https://synthetic.invalid', str(uuid4()),
                                                  'a' * 48, transport=lambda *args: calls.append(args)))
            with restored.transaction() as db:
                with self.assertRaises(Fault):
                    restored_service.queue(db, restored, {}, key='key')
            restored_service.resume_queue()
            self.assertEqual(calls, [])
            with closing(sqlite3.connect(dest / 'ledger.sqlite')) as db, db:
                self.assertEqual(db.execute("SELECT value FROM metadata WHERE key='archive_path'").fetchone()[0],
                                 str(dest / 'archive'))
            (copy / 'archive' / 'message.txt').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'integrity'):
                backup.restore(copy, root / 'second-restore')
            self.assertFalse((root / 'second-restore').exists())


    def test_unstarted_restore_requires_explicit_original_queue_resume(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            archive = root / 'archive'
            archive.mkdir()
            namespace = str(uuid4())
            store = LocalStore(root / 'state.sqlite', SimpleNamespace(root=archive, namespace=namespace))
            ledger = root / 'ledger.sqlite'
            with closing(sqlite3.connect(ledger)) as db, db:
                db.execute('CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT)')
                db.execute('INSERT INTO metadata VALUES (?,?)', ('archive_path', str(archive)))
            target = AgentTarget('https://synthetic.invalid', str(uuid4()), 'a' * 48)
            service = SubmissionService(store, target)
            with store.transaction() as db:
                db.execute('INSERT INTO drafts VALUES (?,?,?)', ('task', 'position', json.dumps({'status': 'submitting'})))
                db.execute('INSERT INTO approved_snapshots VALUES (?,?,?)', ('snapshot', 'task', json.dumps({'snapshot': {}})))
                plan = [{'template': {'position_id': 'position'}, 'sources': [], 'files': []}]
                results = [{'position_id': 'position', 'state': 'queued'}]
                db.execute('INSERT INTO submissions VALUES (?,?,?,?,?,?)',
                           ('submission', 'snapshot', 'queued', json.dumps(plan), json.dumps(results), 'original-key'))
            step = StepJournal(store).prepare('submission', 'position', 'position', target,
                                              'position-confirm', {'schema_version': 3})
            backup.backup(archive, store.path, ledger, root / 'copy')
            backup.restore(root / 'copy', root / 'restored')
            dest = root / 'restored'
            restored = LocalStore(dest / 'state.sqlite', SimpleNamespace(root=dest / 'archive', namespace=namespace))
            service = SubmissionService(restored, target)
            calls = []
            service._fresh = lambda *args: None
            service.writer.write = lambda *args, **kwargs: calls.append((args, kwargs)) or {'state': 'unknown'}
            service.work('submission', reconcile=True)
            with restored.connect() as db:
                self.assertEqual(db.execute('SELECT state FROM submissions').fetchone()[0], 'unknown')
            self.assertEqual(calls, [])
            backup.acknowledge(dest / 'state.sqlite')
            service.resume_queue()
            service.work('submission')
            self.assertEqual(calls, [])
            with restored.connect() as db:
                self.assertEqual(db.execute('SELECT state FROM submissions').fetchone()[0], 'queued')
                self.assertEqual(db.execute('SELECT state FROM submission_steps WHERE id=?', (step.id,)).fetchone()[0], 'prepared')
            service.work('submission', explicit_resume=True)
            self.assertEqual(len(calls), 1)
            with restored.connect() as db:
                self.assertEqual(db.execute('SELECT state FROM submissions').fetchone()[0], 'unknown')
                self.assertIsNone(db.execute('SELECT * FROM restored_unstarted').fetchone())

    def test_ledger_failure_during_reconciliation_restores_unknown(self):
        from unittest.mock import patch
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            archive = root / 'archive'
            archive.mkdir()
            store = LocalStore(root / 'state.sqlite', SimpleNamespace(root=archive, namespace=str(uuid4())))
            target = AgentTarget('https://synthetic.invalid', str(uuid4()), 'a' * 48)
            service = SubmissionService(store, target, ledger_path=root / 'ledger.sqlite')
            with store.transaction() as db:
                db.execute('INSERT INTO approved_snapshots VALUES (?,?,?)', ('snapshot', 'task', '{"snapshot":{}}'))
                db.execute('INSERT INTO submissions VALUES (?,?,?,?,?,?)',
                           ('submission', 'snapshot', 'unknown', '[{}]', '[{"state":"unknown"}]', 'original-key'))
            with patch('local_analysis.claims.ClaimCoordinator.recheck', side_effect=OSError('synthetic')) as recheck:
                service.work('submission', reconcile=True)
                recheck.assert_called_once_with('task')
            with store.connect() as db:
                self.assertEqual(db.execute('SELECT state FROM submissions').fetchone()[0], 'unknown')
            with store.transaction() as db:
                db.execute("UPDATE approved_snapshots SET data='{}' WHERE id='snapshot'")
            service.work('submission', reconcile=True)
            with store.connect() as db:
                self.assertEqual(db.execute('SELECT state FROM submissions').fetchone()[0], 'unknown')


    def test_partial_restore_revalidates_confirmed_steps_before_explicit_resume(self):
        import hashlib
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            archive = root / 'archive'
            archive.mkdir()
            namespace = str(uuid4())
            instance = str(uuid4())
            store = LocalStore(root / 'state.sqlite', SimpleNamespace(root=archive, namespace=namespace))
            ledger = root / 'ledger.sqlite'
            with closing(sqlite3.connect(ledger)) as db, db:
                db.execute('CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT)')
                db.execute('INSERT INTO metadata VALUES (?,?)', ('archive_path', str(archive)))
            server_results = {}
            writes = []
            def transport(mode, body, key):
                request = json.loads(body)
                if mode == 'execute':
                    writes.append((body, key))
                    raise TimeoutError()
                if request['command'] == 'capabilities':
                    return 200, json.dumps({'schema_version':3, 'instance_ref':instance, 'commands': [
                        {'command':'position-confirm','versions':[3]}, {'command':'position-show','versions':[3]},
                        {'command':'source-event-register','versions':[1]}, {'command':'source-file-stage','versions':[1]},
                        {'command':'source-file-publish','versions':[1]}]}).encode()
                if request['command'] == 'operation-status':
                    key = request['payload']['idempotency_key']
                    return 200, json.dumps(server_results.get(key, {'found': False})).encode()
                raise AssertionError(request)
            target = AgentTarget('https://synthetic.invalid', instance, 'a' * 48, transport=transport)
            service = SubmissionService(store, target)
            source_id, remote_id, attachment = str(uuid4()), str(uuid4()), str(uuid4())
            raw = b'synthetic'
            digest = hashlib.sha256(raw).hexdigest()
            source = {'schema_version': 1, 'event': {'attachments': [
                {'attachment_version_id': attachment, 'name': 'test.pdf', 'size': len(raw), 'sha256': digest}]}}
            stage = {'schema_version':1,'source_version_id':source_id,'attachment_version_id':attachment,
                     'name':'test.pdf','size':len(raw),'sha256':digest,'data':'c3ludGhldGlj'}
            template = {'position_id':'position', 'source_links':[{'source_version_id':source_id}],
                        'documents':[{'source_version_id':source_id,'attachment_version_id':attachment,'sha256':digest}]}
            plan = [{'template':template,'sources':[[source_id, source]],'files':[[source_id,stage]]}]
            result = [{'position_id':'position','state':'partial'}]
            with store.transaction() as db:
                db.execute('INSERT INTO drafts VALUES (?,?,?)', ('task','position',json.dumps({'status':'partial'})))
                db.execute('INSERT INTO approved_snapshots VALUES (?,?,?)', ('snapshot','task',json.dumps({'snapshot':{'id':str(uuid4()),'hash':'a'*64}})))
                db.execute('INSERT INTO submissions VALUES (?,?,?,?,?,?)',
                           ('submission','snapshot','partial',json.dumps(plan),json.dumps(result),'approval'))
            journal = StepJournal(store)
            first = journal.prepare('submission','position','source:' + source_id,target,'source-event-register',source)
            first = journal._transition(first,'sending')
            response = {'schema_version':1,'current':'yes','observation_id':str(uuid4()),'event_id':str(uuid4()),'source_version_id':remote_id,'revision':'1'}
            first = journal._transition(first,'confirmed',response=response)
            server_results[first.key] = {'found':True,'payload_hash':first.body_sha256,'result':response}
            stage_payload = {**stage, 'source_version_id':remote_id}
            second = journal.prepare('submission','position','stage:' + attachment,target,'source-file-stage',stage_payload)
            backup.backup(archive,store.path,ledger,root/'copy')
            backup.restore(root/'copy',root/'restored')
            restored_root = root/'restored'
            restored = LocalStore(restored_root/'state.sqlite',SimpleNamespace(root=restored_root/'archive',namespace=namespace))
            service = SubmissionService(restored,target)
            service._fresh = lambda *args: None
            original_status = server_results.pop(first.key)
            service.work('submission',reconcile=True)
            with restored.connect() as db:
                self.assertEqual(db.execute('SELECT state FROM submissions').fetchone()[0], 'unknown')
                self.assertEqual(json.loads(db.execute("SELECT response FROM submission_steps WHERE id=?", (first.id,)).fetchone()[0]), response)
                self.assertIsNone(db.execute('SELECT * FROM restored_resumable').fetchone())
            with self.assertRaisesRegex(ValueError, "incomplete"):
                backup.acknowledge(restored_root/'state.sqlite')
            server_results[first.key] = original_status
            service.work('submission',reconcile=True)
            self.assertEqual(writes, [])
            with restored.connect() as db:
                self.assertEqual(db.execute('SELECT state FROM submissions').fetchone()[0], 'partial')
                self.assertIsNotNone(db.execute('SELECT * FROM restored_resumable').fetchone())
            backup.acknowledge(restored_root/'state.sqlite')
            service.resume_queue()
            self.assertEqual(writes, [])
            service.work('submission',explicit_resume=True)
            self.assertEqual(writes, [(second.body, second.key)])
            with restored.connect() as db:
                self.assertIsNone(db.execute('SELECT * FROM restored_resumable').fetchone())
                self.assertEqual(db.execute('SELECT state FROM submissions').fetchone()[0], 'unknown')


class ServerOnlyRestoreTest(unittest.TestCase):
    def test_known_rollback_requires_reconciliation_and_preserves_evidence(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            archive = root / 'archive'
            archive.mkdir()
            instance = str(uuid4())
            store = LocalStore(root / 'state.sqlite', SimpleNamespace(root=archive, namespace=str(uuid4())))
            server = {}
            calls = []

            def transport(mode, body, key):
                request = json.loads(body)
                calls.append(request['command'])
                if request['command'] == 'capabilities':
                    return 200, json.dumps({'schema_version': 3, 'instance_ref': instance,
                                           'commands': [{'command': 'position-confirm', 'versions': [3]}]}).encode()
                if request['command'] == 'operation-status':
                    return 200, json.dumps(server.get(request['payload']['idempotency_key'], {'found': False})).encode()
                raise AssertionError('reconciliation must not write')

            target = AgentTarget('https://synthetic.invalid', instance, 'a' * 48, transport=transport)
            service = SubmissionService(store, target)
            submission, pid, task, sid = (str(uuid4()) for _ in range(4))
            snapshot = {'id': sid, 'hash': 'a' * 64}
            plan = [{'template': {'position_id': pid}, 'sources': [], 'files': []}]
            result = [{'position_id': pid, 'state': 'saved', 'steps': [], 'server_ids':
                       {'offer_id': 1, 'term_ids': [1], 'company_id': 1, 'invoice_id': None},
                       'readback': None, 'reconciliation': None, 'markdown_state': 'not_updated'}]
            with store.transaction() as db:
                db.execute('INSERT INTO drafts VALUES (?,?,?)', (task, pid, json.dumps({'status': 'saved'})))
                db.execute('INSERT INTO approved_snapshots VALUES (?,?,?)', (sid, task, json.dumps({'snapshot': snapshot})))
                db.execute('INSERT INTO submissions VALUES (?,?,?,?,?,?)',
                           (submission, sid, 'completed', json.dumps(plan), json.dumps(result), 'approval'))
            journal = service.journal
            step = journal.prepare(submission, pid, 'position', target, 'position-confirm', {'schema_version': 3})
            journal._transition(step, 'confirmed', response={'saved': True})
            step = journal.load(step.id)

            backup.mark_server_restored(store.path)
            with store.connect() as db:
                old = json.loads(db.execute("SELECT data FROM events WHERE kind='restore_prior_result'").fetchone()[0])
                self.assertEqual(old['submission_id'], submission)
                self.assertEqual(old['result']['server_ids']['offer_id'], 1)
                current = json.loads(db.execute('SELECT result FROM submissions').fetchone()[0])[0]
                self.assertIsNone(current['reconciliation'])
                self.assertIsNone(current['readback'])
            with self.assertRaisesRegex(ValueError, 'already active'):
                backup.mark_server_restored(store.path)
            service.writer.write = lambda *args, **kwargs: {
                'state': journal.verify_confirmed(step.id, target, lambda value: value == {'saved': True}).state,
                'step': step.id,
            }
            service.work(submission, reconcile=True)
            with store.connect() as db:
                view = service.show(db, store, submission)['submission']
            self.assertEqual(view['state'], 'unknown')
            self.assertEqual(view['positions'][0]['reconciliation']['issues'][0]['code'], 'restore_unverified')
            self.assertEqual(journal.load(step.id).response, {'saved': True})
            self.assertEqual(journal.load(step.id).state, 'unknown')
            self.assertNotIn('position-confirm', calls)
            with self.assertRaisesRegex(ValueError, 'incomplete'):
                backup.acknowledge(store.path)

            server[step.key] = {'found': True, 'payload_hash': step.body_sha256, 'result': {'saved': False}}
            mismatched = journal.reconcile(step.id, target, lambda value: isinstance(value, dict))
            self.assertEqual(mismatched.state, 'unknown')
            self.assertEqual(mismatched.response, {'saved': True})
            with self.assertRaisesRegex(ValueError, 'incomplete'):
                backup.acknowledge(store.path)
            server[step.key] = {'found': True, 'payload_hash': step.body_sha256, 'result': {'saved': True}}
            recovered = journal.reconcile(step.id, target, lambda value: value == {'saved': True})
            self.assertEqual(recovered.state, 'confirmed')
            self.assertEqual(recovered.response, {'saved': True})
            self.assertNotIn('position-confirm', calls)
