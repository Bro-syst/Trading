import json
import hashlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from local_analysis.store import LocalStore
from local_analysis.whatsapp_wire import WhatsAppWire
from local_analysis.submission import DefiniteRejection

FIX = json.loads((Path(__file__).resolve().parents[2]/'Проект-WhatsApp-контракта'/'fixtures.json').read_text())
def fixture(name): return next(x['value'] for x in FIX if x['definition']==name and x['valid'])

class WireTest(unittest.TestCase):
    def test_frozen_mapping_timeout_and_reconcile(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive=SimpleNamespace(root=Path(tmp)/'archive',namespace='00000000-0000-4000-8000-000000000001')
            store=LocalStore(Path(tmp)/'state.sqlite',archive)
            caps=fixture('capabilities_response'); calls=[]
            mapping_response=fixture('response_wa-source-mapping-set-v2')
            def transport(mode, body, key):
                request=json.loads(body); calls.append((mode,body,key))
                if request['command']=='capabilities': return 200,json.dumps(caps).encode()
                if mode=='execute': raise OSError('synthetic timeout after commit')
                return 200,json.dumps({'command':'wa-source-operation-get-v2','payload':{
                    'schema_version':2,'instance_ref':caps['instance_ref'],'idempotency_key':key_saved,
                    'result':{'status':'committed','command':'wa-source-mapping-set-v2',
                       'result':mapping_response['payload']['result'],'operation_sha256':digest,
                       'operation_hash_profile':'frozen-request-bytes-sha256-v1','event_identity':None}}}).encode()
            target=SimpleNamespace(instance_ref=caps['instance_ref'],origin='https://fixture.invalid',_transport=transport)
            wire=WhatsAppWire(store,target)
            req=fixture('request_wa-source-mapping-set-v2')['payload'].copy()
            for k in ('schema_version','instance_ref','idempotency_key'): req.pop(k)
            step=wire.prepare('one','wa-source-mapping-set-v2',req); key_saved=step['key']; digest=step['sha256']
            self.assertEqual(wire.prepare('one','wa-source-mapping-set-v2',req)['body'],step['body'])
            self.assertEqual(wire.send('one')['state'],'unknown')
            self.assertEqual(wire.reconcile('one')['state'],'operation_confirmed')
            sent=[c for c in calls if c[0]=='execute']; self.assertEqual(len(sent),1); self.assertEqual(sent[0][1],step['body']); self.assertEqual(sent[0][2],key_saved)
            with self.assertRaises(DefiniteRejection): wire.prepare('one','wa-source-mapping-set-v2',dict(req,chat_id=2))

    def test_event_registration_timeout_identity_readback(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive=SimpleNamespace(root=Path(tmp)/'archive',namespace='00000000-0000-4000-8000-000000000001')
            store=LocalStore(Path(tmp)/'state.sqlite',archive); caps=fixture('capabilities_response')
            committed=fixture('response_wa-source-event-register-v2')['payload']['result']; sent=[]
            def transport(mode,body,key):
                request=json.loads(body)
                if request['command']=='capabilities': return 200,json.dumps(caps).encode()
                if mode=='execute': sent.append((body,key)); raise OSError('response lost')
                if request['command']=='wa-source-observation-get-v2': return 200,json.dumps(fixture('response_wa-source-observation-get-v2')).encode()
                if request['command']=='wa-source-event-get-v2':
                    response=fixture('response_wa-source-event-get-v2').copy(); response=json.loads(json.dumps(response)); response['payload']['result']['event']=payload['event']; return 200,json.dumps(response).encode()
                return 200,json.dumps({'command':'wa-source-operation-get-v2','payload':{'schema_version':2,
                    'instance_ref':caps['instance_ref'],'idempotency_key':step['key'],'result':{
                    'status':'committed','command':'wa-source-event-register-v2','result':committed,
                    'operation_sha256':step['sha256'],'operation_hash_profile':'frozen-request-bytes-sha256-v1',
                    'event_identity':{'observation':payload['observation'],'event_key':payload['event']['event_key']}}}}).encode()
            target=SimpleNamespace(instance_ref=caps['instance_ref'],origin='https://fixture.invalid',_transport=transport)
            wire=WhatsAppWire(store,target)
            payload=fixture('request_wa-source-event-register-v2')['payload'].copy()
            payload['event']=dict(payload['event'], sent_at='2026-11-26T10:00:00+00:00')
            for key in ('schema_version','instance_ref','idempotency_key'): payload.pop(key)
            step=wire.prepare('event','wa-source-event-register-v2',payload)
            self.assertEqual(wire.send('event')['state'],'unknown')
            self.assertEqual(wire.reconcile('event')['state'],'operation_confirmed')
            self.assertEqual(sent,[(step['body'],step['key'])])
            from local_analysis.whatsapp_source import WhatsAppSource, _canonical
            import hashlib
            root=Path(tmp)/'archive'; (root/'_события').mkdir(parents=True)
            (root/'_waha_archive.json').write_text(json.dumps({'source':'whatsapp','namespace':payload['observation']['archive_namespace'],
                'session':payload['observation']['session_id'],'timezone':'Europe/Podgorica'}))
            raw=json.dumps(payload['event']['raw_event'],ensure_ascii=False).encode()
            meta={'received_at':payload['event']['received_at'],'event':'message.any','session':payload['observation']['session_id'],
                'chat_id':payload['observation']['source_chat_id'],'event_key':hashlib.sha256(_canonical.canonical(raw,webhook=True)).hexdigest(),
                'raw_bytes_sha256':hashlib.sha256(raw).hexdigest(),'source_hash_profile':'waha-event-v1','raw_file':'a.raw'}
            (root/'_события'/'a.raw').write_bytes(raw); (root/'_события'/'a.json').write_text(json.dumps(meta))
            source=WhatsAppSource(root,payload['observation']['archive_namespace'],payload['observation']['session_id'])
            version=source.versions()[0]
            result=wire.read_event('event',version['version_id'],source)
            self.assertEqual(result['source_version_id'],committed['source_version_id'])
            self.assertEqual(wire.current_source_precondition('event',version['version_id'],source)['source_version_id'],committed['source_version_id'])
            from local_analysis.backup import mark_server_restored, acknowledge
            from local_analysis.whatsapp_restore import reconcile_source
            mark_server_restored(Path(tmp)/'state.sqlite')
            send_count=len(sent)
            self.assertEqual(reconcile_source(store,source,target,'event')['precondition']['source_version_id'],committed['source_version_id'])
            self.assertEqual(len(sent),send_count)
            self.assertEqual(acknowledge(Path(tmp)/'state.sqlite')['reconciliation'],'acknowledged')
            with store.connect() as db:
                row=db.execute('SELECT * FROM wa_verified_sources').fetchone()
                self.assertEqual(row['local_version_id'],version['version_id'])

    def test_concurrent_same_step_dispatches_once(self):
        import threading
        with tempfile.TemporaryDirectory() as tmp:
            archive=SimpleNamespace(root=Path(tmp)/'archive',namespace='00000000-0000-4000-8000-000000000001')
            store=LocalStore(Path(tmp)/'state.sqlite',archive); caps=fixture('capabilities_response')
            entered=threading.Event(); release=threading.Event(); sends=[]
            def transport(mode,body,key):
                q=json.loads(body)
                if q['command']=='capabilities': return 200,json.dumps(caps).encode()
                sends.append((body,key)); entered.set(); release.wait(2)
                payload=q['payload']; result={'source':payload['source'],'mapping':{'chat_id':payload['chat_id'],'revision':'r1'}}
                return 200,json.dumps({'command':q['command'],'payload':{'schema_version':2,'instance_ref':caps['instance_ref'],'result':result}}).encode()
            target=SimpleNamespace(instance_ref=caps['instance_ref'],origin='https://fixture.invalid',_transport=transport)
            wire=WhatsAppWire(store,target); req=fixture('request_wa-source-mapping-set-v2')['payload'].copy()
            for key in ('schema_version','instance_ref','idempotency_key'): req.pop(key)
            wire.prepare('one','wa-source-mapping-set-v2',req)
            worker=threading.Thread(target=lambda: wire.send('one')); worker.start()
            self.assertTrue(entered.wait(2))
            self.assertEqual(wire.send('one')['state'],'sending')
            release.set(); worker.join(2)
            self.assertFalse(worker.is_alive()); self.assertEqual(len(sends),1)

    def test_file_read_uses_file_limit_and_compares_full_bytes(self):
        import base64, io
        with tempfile.TemporaryDirectory() as tmp:
            archive=SimpleNamespace(root=Path(tmp)/'archive',namespace='00000000-0000-4000-8000-000000000001')
            store=LocalStore(Path(tmp)/'state.sqlite',archive); caps=fixture('capabilities_response')
            content=b'x'*(1024*1024); digest=hashlib.sha256(content).hexdigest()
            fid='00000000-0000-4000-8000-000000000001'; eid='00000000-0000-4000-8000-000000000003'; blob='00000000-0000-4000-8000-000000000004'
            source=SimpleNamespace(open_file=lambda file,sha:io.BytesIO(content)); changed={'value':False}
            def transport(mode,body,key):
                q=json.loads(body)
                if q['command']=='capabilities': return 200,json.dumps(caps).encode()
                data=content[:-1]+b'y' if changed['value'] else content
                result={'event_id':eid,'version_id':fid,'blob_id':blob,'sha256':digest,'size':len(content),'data_base64':base64.b64encode(data).decode()}
                return 200,json.dumps({'command':'wa-source-file-read-v2','payload':{'schema_version':2,'instance_ref':caps['instance_ref'],'result':result}}).encode()
            target=SimpleNamespace(instance_ref=caps['instance_ref'],origin='https://fixture.invalid',_transport=transport)
            wire=WhatsAppWire(store,target)
            self.assertEqual(wire.read_file(source,fid,digest,eid,blob)['size'],len(content))
            changed['value']=True
            with self.assertRaises(DefiniteRejection): wire.read_file(source,fid,digest,eid,blob)

    def test_restore_does_not_treat_old_prepared_operation_as_unsent(self):
        from local_analysis.backup import mark_server_restored, acknowledge
        with tempfile.TemporaryDirectory() as tmp:
            archive=SimpleNamespace(root=Path(tmp)/'archive',namespace='00000000-0000-4000-8000-000000000001',source='whatsapp',session='s')
            state=Path(tmp)/'state.sqlite'; store=LocalStore(state,archive); caps=fixture('capabilities_response')
            target=SimpleNamespace(instance_ref=caps['instance_ref'],origin='https://fixture.invalid',_transport=lambda *args:None)
            wire=WhatsAppWire(store,target); payload=fixture('request_wa-source-mapping-set-v2')['payload'].copy()
            for key in ('schema_version','instance_ref','idempotency_key'): payload.pop(key)
            wire.prepare('mapping','wa-source-mapping-set-v2',payload)
            with store.transaction() as db:
                db.execute('CREATE TABLE mapping_operations(key TEXT PRIMARY KEY,fingerprint TEXT,context TEXT,state TEXT)')
                db.execute("INSERT INTO mapping_operations VALUES ('key','fp','{}','confirmed')")
            mark_server_restored(state)
            with store.connect() as db:
                self.assertEqual(db.execute('SELECT state FROM wa_wire_steps').fetchone()[0],'unknown')
                self.assertEqual(db.execute('SELECT state FROM mapping_operations').fetchone()[0],'restore_unverified')
            with self.assertRaises(ValueError): acknowledge(state)

    def test_missing_capability_blocks_before_network_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive=SimpleNamespace(root=Path(tmp)/'archive',namespace='00000000-0000-4000-8000-000000000001')
            store=LocalStore(Path(tmp)/'state.sqlite',archive); caps=fixture('capabilities_response').copy(); caps['features']=[]; calls=[]
            def transport(mode,body,key): calls.append(mode); return 200,json.dumps(caps).encode()
            target=SimpleNamespace(instance_ref=caps['instance_ref'],origin='https://fixture.invalid',_transport=transport)
            wire=WhatsAppWire(store,target)
            req=fixture('request_wa-source-mapping-set-v2')['payload'].copy()
            for k in ('schema_version','instance_ref','idempotency_key'): req.pop(k)
            wire.prepare('one','wa-source-mapping-set-v2',req)
            with self.assertRaises(DefiniteRejection): wire.send('one')
            self.assertNotIn('execute',calls)

if __name__ == '__main__': unittest.main()
