import asyncio
import json
import tempfile
import unittest
from pathlib import Path


def request(app, method, path, body=b'', headers=()):
    async def call():
        sent = []
        scope = {'type':'http', 'asgi':{'version':'3.0'}, 'http_version':'1.1', 'method':method, 'scheme':'http',
                 'path':path, 'raw_path':path.encode(), 'query_string':b'', 'server':('127.0.0.1', 8769),
                 'client':('127.0.0.1', 1234), 'headers':[(b'host',b'127.0.0.1:8769'), *headers]}
        received = False
        async def receive():
            nonlocal received
            if not received:
                received = True
                return {'type':'http.request', 'body':body, 'more_body':False}
            await asyncio.sleep(3600)
        async def send(event): sent.append(event)
        await app(scope, receive, send)
        start = next(e for e in sent if e['type']=='http.response.start')
        content = b''.join(e.get('body', b'') for e in sent if e['type']=='http.response.body')
        return start['status'], dict(start['headers']), content
    return asyncio.run(call())


class IntegratedAppTest(unittest.TestCase):
    def test_feed_and_task_in_shared_app(self):
        import hashlib
        from local_analysis.app import create_app
        from local_analysis.whatsapp_source import _canonical
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'archive'; (root / '_события').mkdir(parents=True)
            namespace='00000000-0000-4000-8000-000000000001'
            (root / '_waha_archive.json').write_text(json.dumps({'source':'whatsapp','namespace':namespace,'session':'s','timezone':'Europe/Podgorica'}))
            event={'event':'message.any','session':'s','engine':'WEBJS','payload':{'id':'false_123@g.us_A1_999@lid','from':'123@g.us','fromMe':False,'body':'тест','timestamp':1795687200}}
            raw=json.dumps(event).encode(); key=hashlib.sha256(_canonical.canonical(raw,webhook=True)).hexdigest()
            meta={'received_at':'2026-11-26T10:00:01+00:00','event':event['event'],'session':'s','chat_id':'123@g.us','event_key':key,'source_hash_profile':'waha-event-v1','raw_bytes_sha256':hashlib.sha256(raw).hexdigest(),'raw_file':'a.raw'}
            (root/'_события'/'a.raw').write_bytes(raw); (root/'_события'/'a.json').write_text(json.dumps(meta))
            def fake_analysis(context, readers, cancellation, validate_snapshot):
                assert validate_snapshot(context)
                assert context['message_versions'][0]['text'] == 'тест'
                assert context['message_versions'][0]['author'] is None
                return {'task_id':context['task_id'],'run_id':context['run_id'],'task_revision':context['task_revision'],
                        'outcome':'completed','extraction_results':[], 'analysis_result':{'response':{
                            'schema_version':3,'task_id':context['task_id'],'task_revision':context['task_revision'],
                            'reply':'Синтетический разбор','positions':[],'questions':[]}}}
            app=create_app(root,Path(directory)/'state.sqlite',namespace=namespace,password='pass',origin='http://127.0.0.1:8769',source_kind='whatsapp',source_session='s',analysis_hook=fake_analysis,ledger_path=Path(directory)/'ledger.sqlite')
            status,headers,data=request(app,'POST','/local/v1/login',json.dumps({'password':'pass'}).encode(),[(b'origin',b'http://127.0.0.1:8769')])
            self.assertEqual(status,200); csrf=json.loads(data)['csrf_token']; cookie=headers[b'set-cookie'].split(b';')[0]
            auth=[(b'cookie',cookie)]
            status,_,data=request(app,'GET','/local/v2/chats',headers=auth)
            self.assertEqual(status,200); chat=json.loads(data)['items'][0]
            status,_,data=request(app,'GET',f"/local/v2/chats/{chat['id']}/messages",headers=auth)
            self.assertEqual(status,200); message=json.loads(data)['items'][0]
            self.assertNotIn('telegram_chat_id',message)
            payload={'chat_id':chat['id'],'title':'','message_versions':[message['source_version_id']],'file_versions':[],
                     'instruction_scope':{'kind':'selected_sources','source_version_ids':[message['source_version_id']],'position_ids':[]},
                     'kind':None,'source_rate':None,'final_rate':None,'markup_pp':None,'instruction':None}
            headers=auth+[(b'origin',b'http://127.0.0.1:8769'),(b'x-csrf-token',csrf.encode()),(b'idempotency-key',b'synthetic-task-key')]
            status,_,data=request(app,'POST','/local/v1/tasks',json.dumps(payload).encode(),headers)
            self.assertEqual(status,200, data)
            task=json.loads(data)['task']
            status,_,data=request(app,'GET',f"/local/v1/tasks/{task['id']}",headers=auth)
            self.assertEqual(status,200,data)
            self.assertEqual(request(app,'GET','/local/v1/chats',headers=auth)[0],422)
            analysis_headers=auth+[(b'origin',b'http://127.0.0.1:8769'),(b'x-csrf-token',csrf.encode()),(b'idempotency-key',b'synthetic-analysis-key')]
            status,_,data=request(app,'POST',f"/local/v1/tasks/{task['id']}/analysis",json.dumps({'expected_revision':task['revision']}).encode(),analysis_headers)
            self.assertEqual(status,200,data)
            import time
            deadline=time.monotonic()+3
            while time.monotonic() < deadline:
                with app.state.store.connect() as db:
                    row=db.execute('SELECT data FROM runs WHERE id=?',(json.loads(data)['run_id'],)).fetchone()
                    run=json.loads(row['data'])
                if run['state'] not in ('queued','running'): break
                time.sleep(.01)
            self.assertEqual(run['state'],'completed',run)
            self.assertEqual(run['freshness'],'current')
            while time.monotonic() < deadline:
                with app.state.store.connect() as db:
                    check=db.execute("SELECT state FROM claim_checks WHERE task_id=?",(task['id'],)).fetchone()
                if check and check['state']=='current': break
                time.sleep(.01)
            time.sleep(.05)  # worker releases its journal before fixture cleanup


class PartialArchiveTest(unittest.TestCase):
    def test_corrupt_delivery_keeps_feed_visible_and_blocks_marks(self):
        import hashlib
        from local_analysis.app import create_app
        from local_analysis.whatsapp_source import _canonical
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)/'archive'; (root/'_события').mkdir(parents=True)
            ns='00000000-0000-4000-8000-000000000001'
            (root/'_waha_archive.json').write_text(json.dumps({'source':'whatsapp','namespace':ns,'session':'s','timezone':'Europe/Podgorica'}))
            event={'event':'message.any','session':'s','payload':{'id':'opaque','from':'123@g.us','fromMe':False,'timestamp':1795687200,'body':'test'}}
            raw=json.dumps(event).encode(); meta={'received_at':'2026-11-26T10:00:01Z','event':'message.any','session':'s','chat_id':'123@g.us',
              'event_key':hashlib.sha256(_canonical.canonical(raw,webhook=True)).hexdigest(),'source_hash_profile':'waha-event-v1',
              'raw_bytes_sha256':hashlib.sha256(raw).hexdigest(),'raw_file':'a.raw'}
            (root/'_события'/'a.raw').write_bytes(raw); (root/'_события'/'a.json').write_text(json.dumps(meta))
            (root/'_события'/'broken.json').write_text('{ invalid json')
            app=create_app(root,Path(directory)/'state.sqlite',namespace=ns,password='pass',origin='http://127.0.0.1:8769',source_kind='whatsapp',source_session='s')
            _,headers,data=request(app,'POST','/local/v1/login',json.dumps({'password':'pass'}).encode(),[(b'origin',b'http://127.0.0.1:8769')])
            auth=[(b'cookie',headers[b'set-cookie'].split(b';')[0])]; csrf=json.loads(data)['csrf_token']
            status,_,data=request(app,'GET','/local/v2/chats',headers=auth); self.assertEqual(status,200)
            chats=json.loads(data); self.assertIn('archive_event_unreadable',chats['archive_problems']); chat=chats['items'][0]
            status,_,data=request(app,'GET',f"/local/v2/chats/{chat['id']}/messages",headers=auth); self.assertEqual(status,200)
            message=json.loads(data)['items'][0]; self.assertEqual(message['text'],'test'); self.assertFalse(message['is_current'])
            self.assertIn('archive_event_unreadable',message['problems'])
            _,_,data=request(app,'GET','/local/v1/status',headers=auth); self.assertEqual(json.loads(data)['archive']['state'],'partial')
            mutation_headers=auth+[(b'origin',b'http://127.0.0.1:8769'),(b'x-csrf-token',csrf.encode()),(b'idempotency-key',b'mark-test-key')]
            status,_,_=request(app,'POST',f"/local/v1/chats/{chat['id']}/messages/{message['id']}/view",json.dumps({'expected_source_version_id':message['source_version_id']}).encode(),mutation_headers)
            self.assertEqual(status,409)


class ManualInputOffInWahaModeTest(unittest.TestCase):
    """Manual input attaches to the Telegram archive only; WAHA mode refuses it."""
    def _archive(self, directory):
        root=Path(directory)/'archive'; (root/'_события').mkdir(parents=True)
        ns='00000000-0000-4000-8000-000000000001'
        (root/'_waha_archive.json').write_text(json.dumps({'source':'whatsapp','namespace':ns,'session':'s','timezone':'Europe/Podgorica'}))
        return root, ns

    def test_manual_routes_answer_unsupported_capability(self):
        from local_analysis.app import create_app
        with tempfile.TemporaryDirectory() as directory:
            root, ns = self._archive(directory)
            state=Path(directory)/'state.sqlite'
            app=create_app(root,state,namespace=ns,password='pass',origin='http://127.0.0.1:8769',source_kind='whatsapp',source_session='s')
            _,headers,data=request(app,'POST','/local/v1/login',json.dumps({'password':'pass'}).encode(),[(b'origin',b'http://127.0.0.1:8769')])
            csrf=json.loads(data)['csrf_token']
            mutation=[(b'cookie',headers[b'set-cookie'].split(b';')[0]),(b'origin',b'http://127.0.0.1:8769'),
                      (b'x-csrf-token',csrf.encode()),(b'idempotency-key',b'manual-key'),(b'content-type',b'application/json')]
            for path in ('/local/v1/manual/messages','/local/v1/manual/uploads'):
                status,_,data=request(app,'POST',path,json.dumps({'chat_name':'Ромашка','text':'тест'}).encode(),mutation)
                self.assertEqual(status,422,path); self.assertIn('unsupported_capability',data.decode())
            self.assertFalse(Path(f'{state}.manual').exists())

    def test_manual_path_with_whatsapp_source_is_an_error(self):
        from local_analysis.app import create_app
        with tempfile.TemporaryDirectory() as directory:
            root, ns = self._archive(directory)
            with self.assertRaises(ValueError):
                create_app(root,Path(directory)/'state.sqlite',namespace=ns,password='pass',origin='http://127.0.0.1:8769',
                           source_kind='whatsapp',source_session='s',manual_path=Path(directory)/'manual')
