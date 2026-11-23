import json
import hashlib
import tempfile
import unittest
import uuid
from pathlib import Path

from local_analysis.archive import Archive
from local_analysis.store import Fault, LocalStore

class FoundationTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); root=Path(self.temp.name)
        self.events=root/'archive'/'_события'; self.events.mkdir(parents=True)
        self.write_event(1,10,'message')
        self.archive=Archive(root/'archive',uuid.uuid4())
        self.store=LocalStore(root/'state'/'local.db',self.archive)
    def tearDown(self): self.temp.cleanup()
    def write_event(self,uid,mid,kind):
        msg={'message_id':mid,'date':1700000000,'chat':{'id':22,'title':'Synthetic'},'text':'test'}
        if kind=='edited_message': msg['edit_date']=1700000010
        (self.events/f'{uid}.json').write_text(json.dumps({'received_at':'2026-01-01T00:00:00+00:00','update':{'update_id':uid,kind:msg}}))
    def test_new_version_changes_current_and_ids_survive_restart(self):
        old=next(iter(self.archive.index().values())); self.write_event(2,10,'edited_message')
        index=self.archive.index(); self.assertFalse(index[old['id']]['current']); self.assertEqual(sum(v['current'] for v in index.values()),1)
        self.assertEqual(set(index),set(Archive(self.archive.root,self.archive.namespace).index()))
    def test_conflicting_edits_in_one_second_have_no_current_version(self):
        self.write_event(2,10,'edited_message')
        self.write_event(3,10,'edited_message')
        event_path = self.events/'3.json'
        event = json.loads(event_path.read_text())
        event['update']['edited_message']['text'] = 'another synthetic edit'
        event_path.write_text(json.dumps(event))
        versions = self.archive.index().values()
        self.assertTrue(all(version['order_ambiguous'] and not version['current'] for version in versions))

        event['update']['edited_message']['edit_date'] += 1
        event_path.write_text(json.dumps(event))
        current = [version for version in self.archive.index().values() if version['current']]
        self.assertEqual([version['update_id'] for version in current], [3])
    def test_late_attachment_is_new_file_version(self):
        event=json.loads((self.events/'1.json').read_text())
        event['update']['message']['document']={'file_id':'synthetic','file_name':'synthetic.pdf','mime_type':'application/pdf','file_size':4}
        (self.events/'1.json').write_text(json.dumps(event))
        pending=next(iter(self.archive.index().values()))['file']
        self.assertEqual(pending['received'],'pending')
        source=self.archive.root/'document.pdf'; source.write_bytes(b'%PDF')
        state=self.archive.root/'_состояние'/'файлы'; state.mkdir(parents=True)
        (state/'1.json').write_text(json.dumps({'state':'saved','path':'document.pdf','sha256':hashlib.sha256(b'%PDF').hexdigest(),'expected_size':4,'original_name':'synthetic.pdf'}))
        saved=next(iter(self.archive.index().values()))['file']
        self.assertEqual(saved['received'],'saved'); self.assertNotEqual(saved['version_id'],pending['version_id'])
        source.write_bytes(b'bad!')
        self.assertEqual(next(iter(self.archive.index().values()))['file']['received'],'corrupt')
    def test_transaction_idempotency_and_conflict(self):
        count=[]
        def action(db):
            count.append(1); db.execute("INSERT INTO events(kind,data) VALUES ('synthetic','{}')"); return 200,{'schema_version':3}
        self.assertEqual(self.store.mutate('key','POST','/local/v1/tasks',{},action),self.store.mutate('key','POST','/local/v1/tasks',{},action))
        self.assertEqual(len(count),1)
        with self.assertRaises(Fault): self.store.mutate('key','POST','/local/v1/tasks',{'changed':1},action)
        with self.store.connect() as db: self.assertEqual(db.execute('SELECT COUNT(*) FROM events').fetchone()[0],1)
    def test_failed_action_rolls_back_before_saving_result(self):
        def action(db):
            db.execute("INSERT INTO events(kind,data) VALUES ('synthetic','{}')")
            raise Fault(409,'snapshot_changed')
        status, result=self.store.mutate('key','POST','/local/v1/tasks',{},action)
        self.assertEqual((status,result['code']),(409,'snapshot_changed'))
        with self.store.connect() as db: self.assertEqual(db.execute('SELECT COUNT(*) FROM events').fetchone()[0],0)
    def test_explicit_null_revision_is_never_a_cas_bypass(self):
        with self.store.transaction() as db:
            db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)',('t','c','r','draft',self.store.encode({'revision':'r'})))
            self.assertEqual(self.store.task(db,'t')['revision'],'r')
            for expected in (None, '', 1, False):
                with self.assertRaises(Fault) as error: self.store.task(db,'t',expected)
                self.assertEqual(error.exception.code,'invalid_input')
            with self.assertRaises(Fault) as error: self.store.task(db,'t','old')
            self.assertEqual(error.exception.code,'stale_revision')

    def test_current_selection_and_overlap(self):
        v=next(iter(self.archive.index().values()))
        with self.store.transaction() as db:
            self.store.validate_selection(db,v['chat_id'],[v['id']],[])
            db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)',('t',v['chat_id'],'r','draft','{}'))
            db.execute('INSERT INTO membership VALUES (?,?,?,?)',('t',v['message_id'],v['id'],v['sha256']))
        with self.store.transaction() as db:
            with self.assertRaises(Fault) as e: self.store.validate_selection(db,v['chat_id'],[v['id']],[])
            self.assertEqual(e.exception.code,'overlap')
        self.write_event(2,10,'edited_message')
        with self.store.transaction() as db:
            with self.assertRaises(Fault) as e: self.store.validate_selection(db,v['chat_id'],[v['id']],[])
            self.assertEqual(e.exception.code,'snapshot_changed')

class ClaimTest(FoundationTest):
    def test_claim_postcheck_and_immutable_snapshot(self):
        from local_analysis.claims import ClaimCoordinator
        v=next(iter(self.archive.index().values()))
        task={'id':'t','chat_id':v['chat_id'],'revision':'r','state':'draft','message_versions':[v['id']],'file_versions':[]}
        with self.store.transaction() as db:
            db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)',('t',v['chat_id'],'r','draft',self.store.encode(task)))
            db.execute('INSERT INTO membership VALUES (?,?,?,?)',('t',v['message_id'],v['id'],v['sha256']))
        coordinator=ClaimCoordinator(self.store,Path(self.temp.name)/'collector-ledger.db')
        snapshot=coordinator.capture('t','r')
        result,status=coordinator.apply('t','r',snapshot,lambda db,task:'synthetic')
        self.assertEqual((result,status),('synthetic','current'))
        self.write_event(2,10,'edited_message')
        self.assertEqual(coordinator.recheck('t'),'stale')
        with self.assertRaises(Fault) as e: coordinator.apply('t','r',snapshot,lambda db,task:None)
        self.assertEqual(e.exception.code,'snapshot_changed')

class FrozenSourceTest(FoundationTest):
    def test_selected_reviewed_bytes_and_original_event(self):
        from local_analysis.claims import ClaimCoordinator
        from local_analysis.frozen_sources import compile_sources
        event=json.loads((self.events/'1.json').read_text());event['update']['message']['document']={'file_id':'synthetic','file_name':'a.pdf','mime_type':'application/pdf','file_size':4};(self.events/'1.json').write_text(json.dumps(event))
        data=b'%PDF'; (self.archive.root/'document.pdf').write_bytes(data)
        state=self.archive.root/'_состояние'/'файлы';state.mkdir(parents=True)
        (state/'1.json').write_text(json.dumps({'state':'saved','path':'document.pdf','sha256':hashlib.sha256(data).hexdigest(),'expected_size':4,'original_name':'a.pdf'}))
        version=next(iter(self.archive.index().values())); f=version['file']; source=version['id'];fid=f['version_id']; target=str(uuid.uuid4());pid=str(uuid.uuid4()); d1=str(uuid.uuid4());d2=str(uuid.uuid4())
        task={'id':'task','chat_id':version['chat_id'],'revision':'rev','state':'draft','message_versions':[source],'file_versions':[fid]}
        card={'kind':'company'};draft={'revision':'draftrev','card':card,'client_text':None}
        l1={'link_id':str(uuid.uuid4()),'revision':'r1','position_id':pid,'source_version_id':source,'attachment_version_id':None,'role':'primary','basis':'user','decision':'confirm','decision_id':d1,'reason':None}
        l2={'link_id':str(uuid.uuid4()),'revision':'r2','position_id':pid,'source_version_id':source,'attachment_version_id':fid,'role':'company','basis':'user','decision':'confirm','decision_id':d2,'reason':None}
        decisions=[{'decision_id':d1},{'decision_id':d2}]
        with self.store.transaction() as db:
            db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)',('task',version['chat_id'],'rev','draft',self.store.encode(task)))
            db.execute('INSERT INTO membership VALUES (?,?,?,?)',('task',version['message_id'],source,version['sha256']))
            db.execute('INSERT INTO drafts VALUES (?,?,?)',('task',pid,self.store.encode(draft)))
            for link in (l1,l2): db.execute('INSERT INTO links VALUES (?,?,?)',('task',link['link_id'],self.store.encode(link)))
            for decision in decisions: db.execute('INSERT INTO decisions VALUES (?,?,?,?,?)',(decision['decision_id'],'task',pid,decision['decision_id'],self.store.encode(decision)))
            db.execute('INSERT INTO file_uses VALUES (?,?,?,?,?)',('task',pid,fid,'reviewed','selected'))
            db.execute('INSERT INTO mappings VALUES (?,?,?)',(version['chat_id'],self.store.encode({'target_chat_id':42,'revision':'maprev'}),self.store.encode({'target_instance_ref':target,'target_platform':'telegram'})))
        coordinator=ClaimCoordinator(self.store,Path(self.temp.name)/'collector.db'); capture=coordinator.capture('task','rev');self.assertEqual(coordinator.apply('task','rev',capture,lambda db,task:None)[1],'current')
        pos={'position_id':pid,'draft_revision':'draftrev','card':card,'client_text':None,'sources':[{'local_source_version_id':source,'role':'primary','basis':'user','decision_id':d1}],'files':[{'local_attachment_version_id':fid,'source_version_id':source,'role':'company','basis':'user','decision_id':d2,'sha256':f['sha256'],'attach':True}],'decisions':decisions}
        snapshot={'target':{'target_chat_id':42,'mapping_revision':'maprev','instance_ref':target,'archive_chat_id':version['chat_id']},'task_input':{'chat_id':version['chat_id'],'message_versions':[source],'file_versions':[fid]},'task_revision':'rev','positions':[pos]}
        with self.store.connect() as db: sources,files=compile_sources(db,self.store,snapshot,pid)
        self.assertEqual(sources[0][1]['event']['raw_event'],event['update']);self.assertEqual(files[0][1]['data'],'JVBERg==')
        (self.archive.root/'document.pdf').write_bytes(b'nope')
        with self.store.connect() as db:
            with self.assertRaises(Fault): compile_sources(db,self.store,snapshot,pid)

    def test_busy_second_component_releases_first(self):
        from local_analysis.claims import ClaimCoordinator, _collector
        self.write_event(2,11,'message'); versions=list(self.archive.index().values());task={'id':'task2','chat_id':versions[0]['chat_id'],'revision':'rev','state':'draft','message_versions':[x['id'] for x in versions],'file_versions':[]}
        with self.store.transaction() as db:
            db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)',('task2',task['chat_id'],'rev','draft',self.store.encode(task)))
            db.executemany('INSERT INTO membership VALUES (?,?,?,?)',[('task2',x['message_id'],x['id'],x['sha256']) for x in versions])
        path=Path(self.temp.name)/'collector-busy.db';coordinator=ClaimCoordinator(self.store,path);snapshot=coordinator.capture('task2','rev')
        second=snapshot['components'][1]; key=tuple(second['members'][0]); ledger=_collector.Ledger(path)
        token=ledger.claim(key,second['fingerprint'],'other',members=[tuple(x) for x in second['members']])
        with self.assertRaises(Fault) as error: coordinator.apply('task2','rev',snapshot,lambda db,task:None)
        self.assertEqual(error.exception.code,'busy')
        rows=ledger.db.execute('SELECT chat_id,message_id FROM claims').fetchall();self.assertEqual([tuple(row) for row in rows],[key])
        ledger.release(key,token);ledger.close()

    def test_late_result_never_overwrites_manual_revision(self):
        from local_analysis.claims import ClaimCoordinator
        v=next(iter(self.archive.index().values()));task={'id':'task-late','chat_id':v['chat_id'],'revision':'r0','state':'draft','message_versions':[v['id']],'file_versions':[]}
        with self.store.transaction() as db:
            db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)',(task['id'],task['chat_id'],'r0','draft',self.store.encode(task)))
            db.execute('INSERT INTO membership VALUES (?,?,?,?)',(task['id'],v['message_id'],v['id'],v['sha256']))
        coordinator=ClaimCoordinator(self.store,Path(self.temp.name)/'collector-late.db');snapshot=coordinator.capture(task['id'],'r0')
        with self.store.transaction() as db:
            task['revision']='r1';self.store.save_task(db,task)
        called=[]
        with self.assertRaises(Fault) as error: coordinator.apply(task['id'],'r0',snapshot,lambda db,current:called.append(True))
        self.assertEqual(error.exception.code,'stale_revision');self.assertEqual(called,[])

    def test_archive_change_before_commit_rolls_back_callback(self):
        from local_analysis.claims import ClaimCoordinator
        v=next(iter(self.archive.index().values()));task={'id':'task-race','chat_id':v['chat_id'],'revision':'r0','state':'draft','message_versions':[v['id']],'file_versions':[]}
        with self.store.transaction() as db:
            db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)',(task['id'],task['chat_id'],'r0','draft',self.store.encode(task)))
            db.execute('INSERT INTO membership VALUES (?,?,?,?)',(task['id'],v['message_id'],v['id'],v['sha256']))
        coordinator=ClaimCoordinator(self.store,Path(self.temp.name)/'collector-race.db');snapshot=coordinator.capture(task['id'],'r0')
        def callback(db,current):
            db.execute("INSERT INTO events(task_id,kind,data) VALUES (?, 'test', '{}')",(task['id'],))
            self.write_event(2,10,'edited_message')
        with self.assertRaises(Fault) as error: coordinator.apply(task['id'],'r0',snapshot,callback)
        self.assertEqual(error.exception.code,'snapshot_changed')
        with self.store.connect() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM events WHERE task_id=?',(task['id'],)).fetchone()[0],0)
