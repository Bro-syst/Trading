import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from test_whatsapp_app import request
from local_analysis.app import create_app
from local_analysis.whatsapp_source import _canonical

FIX=json.loads((Path(__file__).resolve().parents[2]/'Проект-WhatsApp-контракта'/'fixtures.json').read_text())
def fixture(name): return next(x['value'] for x in FIX if x['definition']==name and x['valid'])

class FakeTarget:
    def __init__(self, platform='whatsapp', commit_on_loss=True):
        self.caps=fixture('capabilities_response'); self.events=[]; self.body=None; self.key=None; self.platform=platform; self.lose_response=True; self.lose_lookup=True; self.commit_on_loss=commit_on_loss; self.committed=False; self.sent=[]
        self.agent=SimpleNamespace(instance_ref=self.caps['instance_ref'],origin='https://fixture.invalid',_transport=self.transport)
    def chat(self, ident): return {'id':ident,'name':'Synthetic','platform':self.platform,'revision':'chat-r1','instance_ref':self.agent.instance_ref}
    def chats(self,query='',cursor=None,limit=50): return {'schema_version':3,'items':[],'next_cursor':None}
    def transport(self, mode, body, key):
        q=json.loads(body); self.events.append((mode,q['command']))
        if q['command']=='capabilities': return 200,json.dumps(self.caps).encode()
        if mode=='execute':
            self.body,self.key=body,key; self.sent.append((body,key))
            if self.lose_response:
                self.lose_response=False; self.committed=self.commit_on_loss; raise OSError('synthetic response loss')
            self.committed=True
            result={'source':q['payload']['source'],'mapping':{'chat_id':q['payload']['chat_id'],'revision':'r1'}}
            return 200,json.dumps({'command':q['command'],'payload':{'schema_version':2,'instance_ref':self.agent.instance_ref,'result':result}}).encode()
        if q['command']=='wa-source-operation-get-v2':
            if self.lose_lookup:
                self.lose_lookup=False; raise OSError('synthetic lookup unavailable')
            if not self.committed:
                return 200,json.dumps({'command':q['command'],'payload':{'schema_version':2,'instance_ref':self.agent.instance_ref,'idempotency_key':self.key,'result':{'status':'unknown'}}}).encode()
            payload=json.loads(self.body)['payload']; result={'source':payload['source'],'mapping':{'chat_id':payload['chat_id'],'revision':'r1'}}
            return 200,json.dumps({'command':q['command'],'payload':{'schema_version':2,'instance_ref':self.agent.instance_ref,'idempotency_key':self.key,
                'result':{'status':'committed','command':'wa-source-mapping-set-v2','result':result,'event_identity':None,
                'operation_sha256':hashlib.sha256(self.body).hexdigest(),'operation_hash_profile':'frozen-request-bytes-sha256-v1'}}}).encode()
        if q['command']=='wa-source-mapping-get-v2':
            payload=json.loads(self.body)['payload']; result={'source':payload['source'],'mapping':{'chat_id':payload['chat_id'],'revision':'r1'}}
            return 200,json.dumps({'command':q['command'],'payload':{'schema_version':2,'instance_ref':self.agent.instance_ref,'result':result}}).encode()
        raise AssertionError(q)

class MappingTest(unittest.TestCase):
    def scenario(self, commit_on_loss):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'archive'; (root/'_события').mkdir(parents=True); ns='00000000-0000-4000-8000-000000000001'
            (root/'_waha_archive.json').write_text(json.dumps({'source':'whatsapp','namespace':ns,'session':'s','timezone':'Europe/Podgorica'}))
            event={'event':'message.any','session':'s','payload':{'id':'opaque','from':'123@g.us','fromMe':False,'timestamp':1795687200,'body':'test'}}
            raw=json.dumps(event).encode(); meta={'received_at':'2026-11-26T10:00:01Z','event':'message.any','session':'s','chat_id':'123@g.us',
                'event_key':hashlib.sha256(_canonical.canonical(raw,webhook=True)).hexdigest(),'source_hash_profile':'waha-event-v1',
                'raw_bytes_sha256':hashlib.sha256(raw).hexdigest(),'raw_file':'a.raw'}
            (root/'_события'/'a.raw').write_bytes(raw); (root/'_события'/'a.json').write_text(json.dumps(meta))
            target=FakeTarget(commit_on_loss=commit_on_loss); app=create_app(root,Path(tmp)/'state.sqlite',namespace=ns,password='pass',origin='http://127.0.0.1:8769',
                source_kind='whatsapp',source_session='s',target_client=target,ledger_path=Path(tmp)/'ledger.sqlite')
            status,headers,data=request(app,'POST','/local/v1/login',json.dumps({'password':'pass'}).encode(),[(b'origin',b'http://127.0.0.1:8769')]); self.assertEqual(status,200)
            auth=[(b'cookie',headers[b'set-cookie'].split(b';')[0])]; csrf=json.loads(data)['csrf_token']
            _,_,data=request(app,'GET','/local/v2/chats',headers=auth); chat=json.loads(data)['items'][0]
            payload={'archive_chat_id':chat['id'],'target_chat_id':1,'expected_revision':None,'reason':'Synthetic'}
            headers=auth+[(b'origin',b'http://127.0.0.1:8769'),(b'x-csrf-token',csrf.encode()),(b'idempotency-key',b'mapping-synthetic-key')]
            status,_,data=request(app,'POST','/local/v2/mappings',json.dumps(payload).encode(),headers)
            self.assertEqual(status,503,data)
            competing=headers[:-1]+[(b'idempotency-key',b'competing-new-key')]
            self.assertEqual(request(app,'POST','/local/v2/mappings',json.dumps(payload).encode(),competing)[0],409)
            self.assertEqual(len(target.sent),1)
            # An older copy must never infer non-commit from a missing result.
            from local_analysis.backup import backup,restore,acknowledge
            from local_analysis.whatsapp_claims import ledger_factory
            initial_ledger=ledger_factory(Path(tmp)/'ledger.sqlite',root,ns,'s'); initial_ledger.close()
            backup(root,Path(tmp)/'state.sqlite',Path(tmp)/'ledger.sqlite',Path(tmp)/'early-backup')
            restore(Path(tmp)/'early-backup',Path(tmp)/'early-restored')
            old=Path(tmp)/'early-restored'
            restored_early=create_app(old/'archive',old/'state.sqlite',namespace=ns,password='pass',origin='http://127.0.0.1:8769',
                source_kind='whatsapp',source_session='s',target_client=target,ledger_path=old/'ledger.sqlite')
            _,eh,ed=request(restored_early,'POST','/local/v1/login',json.dumps({'password':'pass'}).encode(),[(b'origin',b'http://127.0.0.1:8769')])
            early_headers=[(b'cookie',eh[b'set-cookie'].split(b';')[0]),(b'origin',b'http://127.0.0.1:8769'),(b'x-csrf-token',json.loads(ed)['csrf_token'].encode())]
            early_status,_,_=request(restored_early,'POST','/local/v2/mappings/reconcile-restore',json.dumps({'key':'mapping-synthetic-key'}).encode(),early_headers)
            self.assertEqual(early_status,200 if commit_on_loss else 409)
            self.assertEqual(len(target.sent),1)
            if commit_on_loss:
                self.assertEqual(acknowledge(old/'state.sqlite')['reconciliation'],'acknowledged')
            else:
                with self.assertRaises(ValueError): acknowledge(old/'state.sqlite')
            # Crash with a sending marker: a new process recovers it as unknown.
            with app.state.store.transaction() as db:
                db.execute("UPDATE wa_wire_steps SET state='sending' WHERE step_id=?",('mapping:mapping-synthetic-key',))
            app=create_app(root,Path(tmp)/'state.sqlite',namespace=ns,password='pass',origin='http://127.0.0.1:8769',
                source_kind='whatsapp',source_session='s',target_client=target,ledger_path=Path(tmp)/'ledger.sqlite')
            status,login_headers,data=request(app,'POST','/local/v1/login',json.dumps({'password':'pass'}).encode(),[(b'origin',b'http://127.0.0.1:8769')]); self.assertEqual(status,200)
            auth=[(b'cookie',login_headers[b'set-cookie'].split(b';')[0])]; csrf=json.loads(data)['csrf_token']
            _,_,data=request(app,'GET','/local/v2/chats',headers=auth)
            recovery=json.loads(data)['items'][0]['pending_mapping']
            self.assertEqual(recovery['key'],'mapping-synthetic-key'); self.assertEqual(recovery['body'],payload)
            headers=auth+[(b'origin',b'http://127.0.0.1:8769'),(b'x-csrf-token',csrf.encode()),(b'idempotency-key',recovery['key'].encode())]
            status,_,data=request(app,'POST','/local/v2/mappings',json.dumps(recovery['body']).encode(),headers)
            self.assertEqual(status,200,data); self.assertEqual(json.loads(data)['mapping']['revision'],'r1')
            self.assertEqual(request(app,'POST','/local/v2/mappings',json.dumps(payload).encode(),headers)[0],200)
            self.assertEqual(sum(mode=='execute' for mode,_ in target.events),1 if commit_on_loss else 2)
            self.assertTrue(all(item == target.sent[0] for item in target.sent))
            _,_,data=request(app,'GET','/local/v2/chats',headers=auth)
            self.assertEqual(json.loads(data)['items'][0]['mapping']['target_chat_id'],1)
            _,_,data=request(app,'GET','/local/v2/mappings/history',headers=auth)
            self.assertEqual(len(json.loads(data)['items']),1)
            # A prepared review uses the same UI workflow, but remains blocked
            # until the v4 sender and its file/revision guarantees are integrated.
            from uuid import uuid4
            from local_analysis.run_routes import empty_draft
            _,_,data=request(app,'GET',f"/local/v2/chats/{chat['id']}/messages",headers=auth)
            vid=json.loads(data)['items'][0]['source_version_id']
            task_body={'chat_id':chat['id'],'title':'','message_versions':[vid],'file_versions':[],
                'instruction_scope':{'kind':'selected_sources','source_version_ids':[vid],'position_ids':[]},
                'kind':None,'source_rate':None,'final_rate':None,'markup_pp':None,'instruction':None}
            task_headers=auth+[(b'origin',b'http://127.0.0.1:8769'),(b'x-csrf-token',csrf.encode()),(b'idempotency-key',b'task-review-key')]
            status,_,data=request(app,'POST','/local/v1/tasks',json.dumps(task_body).encode(),task_headers); self.assertEqual(status,200,data)
            task=json.loads(data)['task']; pid=str(uuid4()); did=str(uuid4()); lid=str(uuid4())
            draft=empty_draft(pid,'r2','company'); draft['card']['company']['name']='Synthetic'; draft['company_identity']['name']='Synthetic'
            decision={'decision_id':did,'position_id':pid,'draft_revision':'r2','actor_ref':'operator','decided_at':'2026-11-26T10:00:00Z','reason':'checked','supersedes':None,
                'subject':{'type':'source_link','source_version_id':vid,'role':'primary','outcome':'confirm'}}
            link={'position_id':pid,'decision':'confirm','source_version_id':vid,'attachment_version_id':None,'role':'primary','basis':'user','decision_id':did}
            with app.state.store.transaction() as db:
                db.execute('INSERT INTO drafts VALUES (?,?,?)',(task['id'],pid,app.state.store.encode(draft)))
                db.execute('INSERT INTO decisions VALUES (?,?,?,?,?)',(did,task['id'],pid,'source',app.state.store.encode(decision)))
                db.execute('INSERT INTO links VALUES (?,?,?)',(task['id'],lid,app.state.store.encode(link)))
            prepare_headers=task_headers[:-1]+[(b'idempotency-key',b'prepare-review-key')]
            status,_,data=request(app,'POST',f"/local/v2/tasks/{task['id']}/prepare",json.dumps({'expected_revision':task['revision'],'position_ids':[pid]}).encode(),prepare_headers)
            self.assertEqual(status,200,data); review=json.loads(data); self.assertEqual(review['source'],'whatsapp')
            self.assertTrue(any(x['code']=='write_not_available' for x in review['blocking']))
            status,_,data=request(app,'GET',f"/local/v2/tasks/{task['id']}/snapshots/{review['snapshot']['id']}/sources/{vid}/raw-preview",headers=auth)
            self.assertEqual(status,200,data); preview=json.loads(data)
            self.assertEqual(hashlib.sha256(preview['raw_event_json'].encode()).hexdigest(),preview['source_hash'])
            # A detached restored copy verifies the old mapping without execute.
            from local_analysis.backup import backup,restore,acknowledge
            backup(root,Path(tmp)/'state.sqlite',Path(tmp)/'ledger.sqlite',Path(tmp)/'backup')
            restore(Path(tmp)/'backup',Path(tmp)/'restored')
            restored=Path(tmp)/'restored'; send_count=len(target.sent)
            restored_app=create_app(restored/'archive',restored/'state.sqlite',namespace=ns,password='pass',origin='http://127.0.0.1:8769',
                source_kind='whatsapp',source_session='s',target_client=target,ledger_path=restored/'ledger.sqlite')
            _,rh,rd=request(restored_app,'POST','/local/v1/login',json.dumps({'password':'pass'}).encode(),[(b'origin',b'http://127.0.0.1:8769')])
            rauth=[(b'cookie',rh[b'set-cookie'].split(b';')[0])]; rcsrf=json.loads(rd)['csrf_token']
            _,_,rd=request(restored_app,'GET','/local/v2/chats',headers=rauth); pending=json.loads(rd)['items'][0]['pending_mapping']
            self.assertTrue(pending['restore']); self.assertEqual(pending['key'],'mapping-synthetic-key')
            recovery_headers=rauth+[(b'origin',b'http://127.0.0.1:8769'),(b'x-csrf-token',rcsrf.encode())]
            status,_,rd=request(restored_app,'POST','/local/v2/mappings/reconcile-restore',json.dumps({'key':pending['key']}).encode(),recovery_headers)
            self.assertEqual(status,200,rd); self.assertEqual(len(target.sent),send_count)
            self.assertEqual(acknowledge(restored/'state.sqlite')['reconciliation'],'acknowledged')
            # A corrupt delivery has unknown reach; no mapping mutation may
            # be dispatched until it is repaired or investigated.
            corrupt=root/'_события'/'broken.json'; corrupt.write_text('{ invalid json')
            payload['expected_revision']='r1'; payload['reason']='Corrupt archive'
            headers[-1]=(b'idempotency-key',b'corrupt-archive-key')
            before=len(target.sent)
            self.assertEqual(request(app,'POST','/local/v2/mappings',json.dumps(payload).encode(),headers)[0],409)
            self.assertEqual(len(target.sent),before)
            corrupt.unlink()
            target.platform='telegram'
            payload['expected_revision']='r1'; payload['reason']='Other'
            headers[-1]=(b'idempotency-key',b'wrong-platform-key')
            self.assertEqual(request(app,'POST','/local/v2/mappings',json.dumps(payload).encode(),headers)[0],409)
            self.assertEqual(sum(mode=='execute' for mode,_ in target.events),1 if commit_on_loss else 2)
            self.assertTrue(all(item == target.sent[0] for item in target.sent))

    def test_restart_after_commit(self): self.scenario(True)
    def test_restart_before_commit(self): self.scenario(False)

if __name__=='__main__': unittest.main()

class MappingConcurrencyTest(unittest.TestCase):
    def test_same_key_preflight_cannot_reject_inflight_operation(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor
        for unknown in (False, True):
            with self.subTest(unknown=unknown), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)/'archive'; (root/'_события').mkdir(parents=True); ns='00000000-0000-4000-8000-000000000001'
                (root/'_waha_archive.json').write_text(json.dumps({'source':'whatsapp','namespace':ns,'session':'s','timezone':'Europe/Podgorica'}))
                event={'event':'message.any','session':'s','payload':{'id':'opaque','from':'123@g.us','fromMe':False,'timestamp':1795687200}}
                raw=json.dumps(event).encode(); meta={'received_at':'2026-11-26T10:00:01Z','event':'message.any','session':'s','chat_id':'123@g.us',
                    'event_key':hashlib.sha256(_canonical.canonical(raw,webhook=True)).hexdigest(),'source_hash_profile':'waha-event-v1',
                    'raw_bytes_sha256':hashlib.sha256(raw).hexdigest(),'raw_file':'a.raw'}
                (root/'_события'/'a.raw').write_bytes(raw); (root/'_события'/'a.json').write_text(json.dumps(meta))
                class Racing(FakeTarget):
                    def __init__(self):
                        super().__init__(); self.hit=threading.Event(); self.resume=threading.Event(); self.n=0; self.mutex=threading.Lock()
                        self.lose_response=unknown; self.lose_lookup=unknown
                    def chat(self,ident):
                        with self.mutex: self.n+=1; number=self.n
                        if number==1: self.hit.set(); self.resume.wait(3)
                        result=super().chat(ident)
                        if not unknown and number==2: result['platform']='telegram'
                        return result
                target=Racing(); state=Path(tmp)/'state.sqlite'
                app=create_app(root,state,namespace=ns,password='pass',origin='http://127.0.0.1:8769',source_kind='whatsapp',source_session='s',target_client=target)
                _,headers,data=request(app,'POST','/local/v1/login',json.dumps({'password':'pass'}).encode(),[(b'origin',b'http://127.0.0.1:8769')]); csrf=json.loads(data)['csrf_token']
                auth=[(b'cookie',headers[b'set-cookie'].split(b';')[0])]
                _,_,data=request(app,'GET','/local/v2/chats',headers=auth); chat=json.loads(data)['items'][0]
                payload={'archive_chat_id':chat['id'],'target_chat_id':1,'expected_revision':None,'reason':'Synthetic'}
                headers=auth+[(b'origin',b'http://127.0.0.1:8769'),(b'x-csrf-token',csrf.encode()),(b'idempotency-key',b'k1')]
                with ThreadPoolExecutor(2) as workers:
                    first=workers.submit(request,app,'POST','/local/v2/mappings',json.dumps(payload).encode(),headers)
                    self.assertTrue(target.hit.wait(3))
                    app2=create_app(root,state,namespace=ns,password='pass',origin='http://127.0.0.1:8769',source_kind='whatsapp',source_session='s',target_client=target)
                    competing=workers.submit(request,app,'POST','/local/v2/mappings',json.dumps(payload).encode(),headers)
                    self.assertEqual(competing.result()[0],423)
                    target.resume.set(); self.assertIn(first.result()[0],(409,503))
                with app.state.store.connect() as db:
                    self.assertEqual(db.execute('SELECT state FROM mapping_operations').fetchone()[0],'sending')
                headers[-1]=(b'idempotency-key',b'new-key')
                self.assertEqual(request(app,'POST','/local/v2/mappings',json.dumps(payload).encode(),headers)[0],409)
                self.assertEqual(len(target.sent),1)
                # The second process started while the lock was held. A crash
                # left `sending` after startup, so recovery must happen on retry.
                with app.state.store.transaction() as db:
                    db.execute("UPDATE wa_wire_steps SET state='sending' WHERE step_id='mapping:k1'")
                _,login,data=request(app2,'POST','/local/v1/login',json.dumps({'password':'pass'}).encode(),[(b'origin',b'http://127.0.0.1:8769')])
                resume_headers=[(b'cookie',login[b'set-cookie'].split(b';')[0]),(b'origin',b'http://127.0.0.1:8769'),
                    (b'x-csrf-token',json.loads(data)['csrf_token'].encode()),(b'idempotency-key',b'k1')]
                self.assertEqual(request(app2,'POST','/local/v2/mappings',json.dumps(payload).encode(),resume_headers)[0],200)
                self.assertEqual(len(target.sent),1)

    def test_startup_does_not_interrupt_live_sender(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'archive'; (root/'_события').mkdir(parents=True); ns='00000000-0000-4000-8000-000000000001'
            (root/'_waha_archive.json').write_text(json.dumps({'source':'whatsapp','namespace':ns,'session':'s','timezone':'Europe/Podgorica'}))
            event={'event':'message.any','session':'s','payload':{'id':'opaque','from':'123@g.us','fromMe':False,'timestamp':1795687200}}
            raw=json.dumps(event).encode(); meta={'received_at':'2026-11-26T10:00:01Z','event':'message.any','session':'s','chat_id':'123@g.us',
                'event_key':hashlib.sha256(_canonical.canonical(raw,webhook=True)).hexdigest(),'source_hash_profile':'waha-event-v1',
                'raw_bytes_sha256':hashlib.sha256(raw).hexdigest(),'raw_file':'a.raw'}
            (root/'_события'/'a.raw').write_bytes(raw); (root/'_события'/'a.json').write_text(json.dumps(meta))
            class BlockedSend(FakeTarget):
                def __init__(self):
                    super().__init__(); self.lose_response=False; self.lose_lookup=False; self.hit=threading.Event(); self.resume=threading.Event()
                def transport(self,mode,body,key):
                    if mode=='execute': self.hit.set(); self.resume.wait(3)
                    return super().transport(mode,body,key)
            target=BlockedSend(); state=Path(tmp)/'state.sqlite'
            app=create_app(root,state,namespace=ns,password='pass',origin='http://127.0.0.1:8769',source_kind='whatsapp',source_session='s',target_client=target)
            _,headers,data=request(app,'POST','/local/v1/login',json.dumps({'password':'pass'}).encode(),[(b'origin',b'http://127.0.0.1:8769')]); csrf=json.loads(data)['csrf_token']
            auth=[(b'cookie',headers[b'set-cookie'].split(b';')[0])]
            _,_,data=request(app,'GET','/local/v2/chats',headers=auth); chat=json.loads(data)['items'][0]
            payload={'archive_chat_id':chat['id'],'target_chat_id':1,'expected_revision':None,'reason':'Synthetic'}
            headers=auth+[(b'origin',b'http://127.0.0.1:8769'),(b'x-csrf-token',csrf.encode()),(b'idempotency-key',b'k1')]
            with ThreadPoolExecutor(1) as workers:
                first=workers.submit(request,app,'POST','/local/v2/mappings',json.dumps(payload).encode(),headers)
                self.assertTrue(target.hit.wait(3))
                create_app(root,state,namespace=ns,password='pass',origin='http://127.0.0.1:8769',source_kind='whatsapp',source_session='s',target_client=target)
                with app.state.store.connect() as db:
                    self.assertEqual(db.execute('SELECT state FROM wa_wire_steps').fetchone()[0],'sending')
                target.resume.set(); self.assertEqual(first.result()[0],200)
            self.assertEqual(len(target.sent),1)

class MappingHistoryRestoreTest(unittest.TestCase):
    def test_restores_history_and_checks_current_separately(self):
        from local_analysis.backup import backup,restore,acknowledge
        from local_analysis.whatsapp_claims import ledger_factory
        for change_current,pending_second in ((False,False),(True,False),(False,True)):
            with self.subTest(change_current=change_current,pending_second=pending_second), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)/'archive'; (root/'_события').mkdir(parents=True); ns='00000000-0000-4000-8000-000000000001'
                (root/'_waha_archive.json').write_text(json.dumps({'source':'whatsapp','namespace':ns,'session':'s','timezone':'Europe/Podgorica'}))
                event={'event':'message.any','session':'s','payload':{'id':'opaque','from':'123@g.us','fromMe':False,'timestamp':1795687200}}
                raw=json.dumps(event).encode(); meta={'received_at':'2026-11-26T10:00:01Z','event':'message.any','session':'s','chat_id':'123@g.us',
                    'event_key':hashlib.sha256(_canonical.canonical(raw,webhook=True)).hexdigest(),'source_hash_profile':'waha-event-v1',
                    'raw_bytes_sha256':hashlib.sha256(raw).hexdigest(),'raw_file':'a.raw'}
                (root/'_события'/'a.raw').write_bytes(raw); (root/'_события'/'a.json').write_text(json.dumps(meta))
                class HistoryTarget(FakeTarget):
                    def __init__(self):
                        super().__init__(); self.records={}; self.current=None; self.queries=[]; self.lose_response=False; self.lose_lookup=False; self.drop_next=False; self.lookup_down=False
                    def chat(self,ident): return {'id':ident,'name':'Synthetic'+str(ident),'platform':'whatsapp','revision':'chat-r1','instance_ref':self.agent.instance_ref}
                    def transport(self,mode,body,key):
                        q=json.loads(body); self.events.append((mode,q['command'])); self.queries.append(q['command'])
                        if q['command']=='capabilities': return 200,json.dumps(self.caps).encode()
                        if mode=='execute':
                            self.sent.append((body,key)); rev='r'+str(len(self.records)+1)
                            result={'source':q['payload']['source'],'mapping':{'chat_id':q['payload']['chat_id'],'revision':rev}}
                            self.records[key]=(body,result); self.current=result
                            if self.drop_next:
                                self.drop_next=False; raise OSError('response lost after commit')
                            return 200,json.dumps({'command':q['command'],'payload':{'schema_version':2,'instance_ref':self.agent.instance_ref,'result':result}}).encode()
                        if q['command']=='wa-source-operation-get-v2':
                            if self.lookup_down:
                                self.lookup_down=False; raise OSError('lookup unavailable')
                            item=self.records[q['payload']['idempotency_key']]; saved,result=item
                            response={'status':'committed','command':'wa-source-mapping-set-v2','result':result,'event_identity':None,
                                      'operation_sha256':hashlib.sha256(saved).hexdigest(),'operation_hash_profile':'frozen-request-bytes-sha256-v1'}
                            return 200,json.dumps({'command':q['command'],'payload':{'schema_version':2,'instance_ref':self.agent.instance_ref,
                                'idempotency_key':q['payload']['idempotency_key'],'result':response}}).encode()
                        if q['command']=='wa-source-mapping-get-v2':
                            return 200,json.dumps({'command':q['command'],'payload':{'schema_version':2,'instance_ref':self.agent.instance_ref,'result':self.current}}).encode()
                        raise AssertionError(q)
                target=HistoryTarget(); state=Path(tmp)/'state.sqlite'; ledger=Path(tmp)/'ledger.sqlite'
                ledger_factory(ledger,root,ns,'s').close()
                app=create_app(root,state,namespace=ns,password='pass',origin='http://127.0.0.1:8769',source_kind='whatsapp',source_session='s',target_client=target,ledger_path=ledger)
                _,h,d=request(app,'POST','/local/v1/login',json.dumps({'password':'pass'}).encode(),[(b'origin',b'http://127.0.0.1:8769')]); auth=[(b'cookie',h[b'set-cookie'].split(b';')[0])]; csrf=json.loads(d)['csrf_token']
                _,_,d=request(app,'GET','/local/v2/chats',headers=auth); chat=json.loads(d)['items'][0]
                headers=auth+[(b'origin',b'http://127.0.0.1:8769'),(b'x-csrf-token',csrf.encode()),(b'idempotency-key',b'k1')]
                body={'archive_chat_id':chat['id'],'target_chat_id':1,'expected_revision':None,'reason':'First'}
                self.assertEqual(request(app,'POST','/local/v2/mappings',json.dumps(body).encode(),headers)[0],200)
                body.update(target_chat_id=2,expected_revision='r1',reason='Second'); headers[-1]=(b'idempotency-key',b'k2')
                target.drop_next=pending_second; target.lookup_down=pending_second
                self.assertEqual(request(app,'POST','/local/v2/mappings',json.dumps(body).encode(),headers)[0],503 if pending_second else 200)
                backup(root,state,ledger,Path(tmp)/'backup'); restore(Path(tmp)/'backup',Path(tmp)/'restored')
                restored=Path(tmp)/'restored'; target.queries.clear(); sends=len(target.sent)
                if change_current: target.current={'source':target.current['source'],'mapping':{'chat_id':2,'revision':'r3'}}
                app2=create_app(restored/'archive',restored/'state.sqlite',namespace=ns,password='pass',origin='http://127.0.0.1:8769',source_kind='whatsapp',source_session='s',target_client=target,ledger_path=restored/'ledger.sqlite')
                _,h,d=request(app2,'POST','/local/v1/login',json.dumps({'password':'pass'}).encode(),[(b'origin',b'http://127.0.0.1:8769')]); a=[(b'cookie',h[b'set-cookie'].split(b';')[0])]; c=json.loads(d)['csrf_token']
                rh=a+[(b'origin',b'http://127.0.0.1:8769'),(b'x-csrf-token',c.encode())]
                _,_,d=request(app2,'GET','/local/v2/chats',headers=a); self.assertEqual(json.loads(d)['items'][0]['pending_mapping']['key'],'k1')
                status,_,d=request(app2,'POST','/local/v2/mappings/reconcile-restore',json.dumps({'key':'k1'}).encode(),rh)
                self.assertEqual(status,200,d); self.assertEqual(target.queries.count('wa-source-mapping-get-v2'),0)
                with self.assertRaises(ValueError): acknowledge(restored/'state.sqlite')
                _,_,d=request(app2,'GET','/local/v2/chats',headers=a); self.assertEqual(json.loads(d)['items'][0]['pending_mapping']['key'],'k2')
                status,_,d=request(app2,'POST','/local/v2/mappings/reconcile-restore',json.dumps({'key':'k2'}).encode(),rh)
                if change_current:
                    self.assertNotEqual(status,200); self.assertRaises(ValueError,acknowledge,restored/'state.sqlite')
                else:
                    self.assertEqual(status,200,d); self.assertEqual(acknowledge(restored/'state.sqlite')['reconciliation'],'acknowledged')
                self.assertEqual(len(target.sent),sends)
