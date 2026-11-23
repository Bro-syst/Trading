import json
import hashlib
import sqlite3
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

from local_analysis.backup import recover_position, _mark_restoration
from local_analysis.recovery import identity_digest, record_origin
from local_analysis.store import LocalStore


def uid(): return str(uuid.uuid4())


class LostPositionRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); root = Path(self.temp.name)
        class Archive: pass
        archive = Archive(); archive.root = root / 'archive'; archive.root.mkdir(); archive.namespace = uid()
        self.store = LocalStore(root / 'state.sqlite', archive)
        self.task, self.old, target, self.source = uid(), uid(), uid(), uid()
        self.scope = {'target_instance_ref': target, 'chat_id': 8, 'mapping_revision': uid()}
        task = {'id': self.task, 'chat_id': 'local-chat', 'revision': uid(), 'state': 'open', 'message_versions': [self.source], 'file_versions': []}
        with self.store.transaction() as db:
            db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)', (self.task, task['chat_id'], task['revision'], task['state'], self.store.encode(task)))
            db.execute('INSERT INTO membership VALUES (?,?,?,?)', (self.task, 'message', self.source, 'hash'))
            db.execute('INSERT INTO mappings VALUES (?,?,?)', (task['chat_id'], self.store.encode({'target_chat_id': 8, 'revision': self.scope['mapping_revision']}), self.store.encode({'target_instance_ref': target})))
            db.execute("INSERT INTO metadata VALUES ('restore_barrier','required')")
            record_origin(db, self.task, self.old, 'company', self.scope, {'sources':[self.source], 'files':{}})
            self.event = db.execute("SELECT id FROM events WHERE kind='position_origin'").fetchone()[0]

    def tearDown(self): self.temp.cleanup()
    def rows(self, sql, args=()):
        with self.store.connect() as db: return db.execute(sql, args).fetchall()
    def recover(self): return recover_position(self.store.path, self.task, self.event)

    def test_recovery_and_replay(self):
        result = self.recover()
        draft = json.loads(self.rows('SELECT data FROM drafts WHERE id=?', (result['position_id'],))[0][0])
        self.assertNotEqual(draft['position_id'], self.old)
        self.assertEqual(draft['card']['kind'], 'company'); self.assertIsNone(draft['card']['company']['name'])
        self.assertEqual(draft['prior_card_scope'], self.scope); self.assertTrue(draft['prior_card_review_required'])
        self.assertEqual(draft['prior_card_review_reason'], 'lost_position_id')
        candidates = json.loads(self.rows('SELECT data FROM position_candidates WHERE position_id=?', (result['position_id'],))[0][0])
        self.assertEqual(candidates, {'sources':[self.source], 'files':{}})
        self.assertTrue(self.rows("SELECT 1 FROM metadata WHERE key='restore_barrier'"))
        with self.assertRaisesRegex(ValueError, 'already recovered'): self.recover()
        self.assertEqual(len(self.rows('SELECT id FROM drafts')), 1)

    def test_concurrent_recovery_emits_one_draft_and_one_event(self):
        start = Barrier(2)

        def recover_once():
            start.wait(timeout=5)
            try:
                return self.recover()['position_id']
            except ValueError as error:
                self.assertIn('already recovered', str(error))
                return None

        with ThreadPoolExecutor(2) as executor:
            outcomes = list(executor.map(lambda _: recover_once(), range(2)))
        positions = [position for position in outcomes if position is not None]
        self.assertEqual(len(positions), 1)
        self.assertEqual([row[0] for row in self.rows('SELECT id FROM drafts')], positions)
        self.assertEqual(len(self.rows("SELECT id FROM events WHERE kind='position_recovered'")), 1)

    def test_surviving_uuid_is_never_reconstructed(self):
        for location in ('event', 'snapshot', 'draft', 'operation'):
            with self.subTest(location=location):
                with self.store.transaction() as db:
                    if location == 'event': db.execute("INSERT INTO events(task_id,kind,data) VALUES (?,'manual_draft',?)", (self.task, json.dumps({'position_ids':[self.old]})))
                    elif location == 'snapshot':
                        db.execute('CREATE TABLE approved_snapshots(id TEXT PRIMARY KEY, task_id TEXT, data TEXT)')
                        db.execute('CREATE TABLE submissions(id TEXT PRIMARY KEY, snapshot_id TEXT, state TEXT, result TEXT)')
                        db.execute('INSERT INTO approved_snapshots VALUES (?,?,?)', (uid(), self.task, json.dumps({'positions':[{'position_id':self.old}]})))
                    elif location == 'draft': db.execute('INSERT INTO drafts VALUES (?,?,?)', (self.task, self.old, '{"status":"draft"}'))
                    else: db.execute('INSERT INTO operations VALUES (?,?,?,?)', ('key', 'fingerprint', 200, json.dumps({'position_id': self.old})))
                with self.assertRaisesRegex(ValueError, 'UUID survives'): self.recover()
                with self.store.transaction() as db:
                    if location == 'event': db.execute("DELETE FROM events WHERE kind='manual_draft'")
                    elif location == 'snapshot': db.execute('DROP TABLE submissions'); db.execute('DROP TABLE approved_snapshots')
                    elif location == 'draft': db.execute('DELETE FROM drafts WHERE id=?', (self.old,))
                    else: db.execute("DELETE FROM operations WHERE key='key'")
                self.assertFalse(self.rows("SELECT id FROM events WHERE kind='position_recovered'"))

    def test_scope_membership_and_barrier_required(self):
        with self.assertRaises(ValueError): recover_position(self.store.path, uid(), self.event)
        with self.assertRaises(ValueError): recover_position(self.store.path, self.task, self.event + 100)
        with self.store.transaction() as db: db.execute('DELETE FROM membership')
        with self.assertRaisesRegex(ValueError, 'scope'): self.recover()
        with self.store.transaction() as db:
            db.execute('INSERT INTO membership VALUES (?,?,?,?)', (self.task, 'message', self.source, 'hash'))
            db.execute('UPDATE mappings SET data=?', (self.store.encode({'target_chat_id':9,'revision':self.scope['mapping_revision']}),))
        with self.assertRaisesRegex(ValueError, 'scope'): self.recover()
        with self.store.transaction() as db: db.execute("DELETE FROM metadata WHERE key='restore_barrier'")
        with self.assertRaisesRegex(ValueError, 'barrier'): self.recover()

    def test_submission_and_atomic_failure(self):
        with self.store.transaction() as db:
            db.execute('CREATE TABLE approved_snapshots(id TEXT PRIMARY KEY, task_id TEXT, data TEXT)')
            db.execute('CREATE TABLE submissions(id TEXT PRIMARY KEY, snapshot_id TEXT, state TEXT, result TEXT)')
            db.execute('INSERT INTO approved_snapshots VALUES (?,?,?)', ('s', self.task, '{}'))
            db.execute('INSERT INTO submissions VALUES (?,?,?,?)', ('sub', 's', 'unknown', '[]'))
        with self.assertRaisesRegex(ValueError, 'reconciliation'): self.recover()
        with self.store.transaction() as db:
            db.execute('DELETE FROM submissions')
            db.execute("CREATE TRIGGER abort_recovery BEFORE INSERT ON events WHEN NEW.kind='position_recovered' BEGIN SELECT RAISE(ABORT, 'injected'); END")
        before = self.rows('SELECT revision FROM tasks WHERE id=?', (self.task,))[0][0]
        with self.assertRaises(sqlite3.IntegrityError): self.recover()
        self.assertFalse(self.rows('SELECT * FROM drafts'))
        self.assertEqual(self.rows('SELECT revision FROM tasks WHERE id=?', (self.task,))[0][0], before)

    def test_reconciled_completed_sibling_is_allowed(self):
        import glob
        from local_analysis.prepare_snapshot import snapshot_hash
        from local_analysis.readback import validate_v3
        snapshots=json.loads(Path(glob.glob('Проект-локального-разбора/схемы/fingerprint-v3*векторы.json')[0]).read_text())
        snapshot=snapshots['cases'][0]['input']
        examples=json.loads(Path(glob.glob('Проект-локального-разбора/схемы/серверны*примеры.json')[0]).read_text())
        readback=next(x['value']['position'] for x in examples if x['name']=='show_response')
        readback['chat_id'] = self.scope['chat_id']
        readback['mapping_revision'] = self.scope['mapping_revision']
        self.assertTrue(validate_v3('server','PositionSnapshotV3',readback))
        sibling=readback['summary']['position_id']
        snapshot['positions'][0]['position_id']=sibling
        snapshot['target']['instance_ref']=self.scope['target_instance_ref']
        snapshot['target']['archive_chat_id']='local-chat'
        snapshot['target']['target_chat_id']=self.scope['chat_id']
        snapshot['target']['mapping_revision']=self.scope['mapping_revision']
        snapshot['id']=uid(); snapshot['hash']=snapshot_hash(snapshot)
        result={'position_id':sibling,'state':'saved','readback':readback,'reconciliation':{'comparison':{'status':'match'},'snapshot_id':snapshot['id'],'snapshot_hash':snapshot['hash'],'target_instance_ref':self.scope['target_instance_ref']}}
        with self.store.transaction() as db:
            db.execute('CREATE TABLE approved_snapshots(id TEXT PRIMARY KEY,task_id TEXT,data TEXT)')
            db.execute('CREATE TABLE submissions(id TEXT PRIMARY KEY,snapshot_id TEXT,state TEXT,result TEXT)')
            db.execute('CREATE TABLE submission_steps(id TEXT,submission_id TEXT,position_id TEXT,name TEXT,key TEXT,target_origin TEXT,target_instance TEXT,body BLOB,body_sha256 TEXT,state TEXT,response TEXT)')
            db.execute('INSERT INTO approved_snapshots VALUES (?,?,?)',(snapshot['id'],self.task,json.dumps({'snapshot':snapshot})))
            db.execute('INSERT INTO submissions VALUES (?,?,?,?)',('sub',snapshot['id'],'completed',json.dumps([result])))
            source=snapshot['positions'][0]['sources'][0]['local_source_version_id']
            attachment=snapshot['positions'][0]['files'][0]['local_attachment_version_id']
            payloads=[('position','position-confirm',{'position_id':sibling,'confirmation':{'snapshot_id':snapshot['id'],'snapshot_hash':snapshot['hash']},'target':{'chat_id':self.scope['chat_id'],'mapping_revision':self.scope['mapping_revision']}}),
                      ('source:'+source,'source-event-register',{}),
                      ('stage:'+attachment,'source-file-stage',{'attachment_version_id':attachment}),
                      ('publish:'+attachment,'source-file-publish',{'attachment_version_id':attachment})]
            for name,command,payload in payloads:
                body=json.dumps({'command':command,'payload':payload}).encode()
                db.execute('INSERT INTO submission_steps VALUES (?,?,?,?,?,?,?,?,?,?,?)',(uid(),'sub',sibling,name,uid(),snapshot['target']['origin'],self.scope['target_instance_ref'],body,hashlib.sha256(body).hexdigest(),'confirmed',json.dumps({'verified': True})))
            db.execute('INSERT INTO drafts VALUES (?,?,?)',(self.task,sibling,json.dumps({'status':'saved'})))
        # Historical result without a post-comparison receipt cannot be used.
        with self.assertRaisesRegex(ValueError,'reconciliation'): self.recover()
        from local_analysis.submission_service import SubmissionService
        service=SubmissionService.__new__(SubmissionService); service.store=self.store
        service._save('sub',self.task,result,[result])
        self.assertEqual(len(self.rows("SELECT id FROM events WHERE kind='l4_journal_receipt'")),1)
        with self.store.transaction() as db:
            missing=db.execute("SELECT * FROM submission_steps WHERE name LIKE 'publish:%'").fetchone()
            db.execute('DELETE FROM submission_steps WHERE id=?',(missing['id'],))
        with self.assertRaisesRegex(ValueError,'reconciliation'): self.recover()
        with self.store.transaction() as db:
            db.execute('INSERT INTO submission_steps VALUES (?,?,?,?,?,?,?,?,?,?,?)',tuple(missing))
        with self.store.transaction() as db:
            db.execute("UPDATE submission_steps SET response=? WHERE id=?",(json.dumps({'verified':False}),missing['id']))
        with self.assertRaisesRegex(ValueError,'reconciliation'): self.recover()
        with self.store.transaction() as db:
            db.execute('UPDATE submission_steps SET response=? WHERE id=?',(missing['response'],missing['id']))
            db.execute('UPDATE submission_steps SET body=?,body_sha256=? WHERE id=?',(b'{}',hashlib.sha256(b'{}').hexdigest(),missing['id']))
        with self.assertRaisesRegex(ValueError,'reconciliation'): self.recover()
        with self.store.transaction() as db:
            db.execute('UPDATE submission_steps SET body=?,body_sha256=? WHERE id=?',(missing['body'],missing['body_sha256'],missing['id']))
        new=self.recover()
        self.assertNotEqual(new['position_id'], sibling)
        self.assertEqual(json.loads(self.rows('SELECT data FROM drafts WHERE id=?',(sibling,))[0][0]), {'status':'saved'})


class RecoveryHttpTest(unittest.TestCase):
    def test_manual_origin_copy_restore_and_review(self):
        import asyncio
        from local_analysis.app import create_app
        from tests.local_analysis.test_http import call
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); archive = root/'archive'; events = archive/'_события'; events.mkdir(parents=True)
            (events/'1.json').write_text(json.dumps({'update':{'update_id':1,'message':{'message_id':3,'date':1700000000,'chat':{'id':2},'text':'synthetic'}}}))
            instance, namespace = uid(), uid()
            def target_hook(cid): return {'id':cid,'name':'Target','platform':'telegram','revision':'rev','instance_ref':instance}
            app = create_app(archive, root/'original.sqlite', namespace=namespace, password='pw', origin='http://127.0.0.1:8769', target_chats_hook=target_hook)
            async def login(client):
                _,hdr,session=await call(client,'POST','/local/v1/login',{'password':'pw'},[('origin','http://127.0.0.1:8769')])
                return [('cookie',hdr[b'set-cookie'].decode().split(';')[0]),('origin','http://127.0.0.1:8769'),('x-csrf-token',session['csrf_token'])]
            async def run():
                auth=await login(app)
                _,_,chats=await call(app,'GET','/local/v1/chats',headers=auth); cid=chats['items'][0]['id']
                _,_,feed=await call(app,'GET',f'/local/v1/chats/{cid}/messages',headers=auth); vid=feed['items'][0]['source_version_id']
                _,_,mapping=await call(app,'POST','/local/v1/mappings',{'archive_chat_id':cid,'target_chat_id':42,'expected_revision':None,'reason':'test'},auth+[('idempotency-key','map')])
                body={'chat_id':cid,'title':None,'message_versions':[vid],'file_versions':[],'instruction_scope':{'kind':'selected_sources','source_version_ids':[vid],'position_ids':[]},'kind':None,'source_rate':None,'final_rate':None,'markup_pp':None,'instruction':None}
                _,_,created=await call(app,'POST','/local/v1/tasks',body,auth+[('idempotency-key','task')]); task=created['task']; tid=task['id']
                _,_,a=await call(app,'POST',f'/local/v1/tasks/{tid}/drafts',{'expected_revision':task['revision'],'source_version_id':vid,'reason':None},auth+[('idempotency-key','a')]); old=a['draft']['position_id']
                _,_,b=await call(app,'POST',f'/local/v1/tasks/{tid}/drafts',{'expected_revision':a['task_revision'],'source_version_id':vid,'reason':None},auth+[('idempotency-key','b')]); sibling=b['draft']
                copy = root/'copy.sqlite'
                with closing(sqlite3.connect(app.state.store.path)) as source, closing(sqlite3.connect(copy)) as dest:
                    source.backup(dest)
                with closing(sqlite3.connect(copy)) as db, db:
                    event = db.execute("""SELECT id FROM events WHERE task_id=? AND kind='position_origin'
                        AND json_extract(data,'$.identity_digest')=?""", (tid, identity_digest(old))).fetchone()[0]
                    # Simulate selective loss of the old identity in the copied private journal.
                    for table in ('drafts','position_candidates','question_checks','questions','events','operations'):
                        for row in db.execute(f'SELECT rowid,* FROM {table}').fetchall():
                            if any(old in str(v) for v in row[1:]): db.execute(f'DELETE FROM {table} WHERE rowid=?',(row[0],))
                    _mark_restoration(db)
                recovered=recover_position(copy,tid,event)
                app2=create_app(archive,copy,namespace=namespace,password='pw',origin='http://127.0.0.1:8769',target_chats_hook=target_hook)
                auth2=await login(app2)
                _,_,detail=await call(app2,'GET',f'/local/v1/tasks/{tid}',headers=auth2)
                positions={x['position_id']:x for x in detail['positions']}
                self.assertEqual(positions[sibling['position_id']],sibling)
                draft=positions[recovered['position_id']]; self.assertTrue(draft['prior_card_review_required'])
                self.assertEqual(draft['prior_card_review_reason'],'lost_position_id')
                with app2.state.store.transaction() as db:
                    db.execute('INSERT OR REPLACE INTO claim_checks VALUES (?,?,?)',(tid,'current',json.dumps({'task_revision':detail['task']['revision']})))
                status,_,blocked=await call(app2,'POST',f'/local/v1/tasks/{tid}/prepare',{'expected_revision':detail['task']['revision'],'position_ids':[draft['position_id']]},auth2+[('idempotency-key','prepare')])
                self.assertEqual((status,blocked['code']),(422,'prior_card_review_required'))
                decision={'expected_revision':draft['revision'],'scope':draft['prior_card_scope'],'outcome':'separate','reason':'independently reviewed','candidate':None}
                status,_,result=await call(app2,'POST',f"/local/v1/tasks/{tid}/drafts/{draft['position_id']}/prior-cards/decision",decision,auth2+[('idempotency-key','review')])
                self.assertEqual(status,200); self.assertFalse(result['draft']['prior_card_review_required'])
            asyncio.run(run())
