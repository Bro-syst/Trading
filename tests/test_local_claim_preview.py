import json
import tempfile
import unittest
import uuid
from pathlib import Path

from local_analysis.archive import Archive
from local_analysis.claims import ClaimCoordinator, _collector
from local_analysis.store import LocalStore, Fault
from local_analysis.readback import validate_v3

class ClaimPreviewTest(unittest.TestCase):
    def test_read_only_pages_problems_and_stale_cursor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); events=root/'archive'/'_события'; events.mkdir(parents=True)
            def event(uid, chat, mid, **extra):
                msg={'message_id':mid,'date':1700000000,'chat':{'id':chat},'text':'synthetic',**extra}
                (events/f'{uid}.json').write_text(json.dumps({'received_at':'2026-01-01T00:00:00+00:00','update':{'update_id':uid,'message':msg}}))
            event(1,22,1,reply_to_message={'message_id':99})
            event(2,33,2,external_reply={'chat':{'id':22},'message_id':1},document={'file_id':'x'})
            event(3,22,3)
            archive=Archive(root/'archive',uuid.uuid4()); store=LocalStore(root/'state'/'local.db',archive)
            index=archive.index(); first=next(x for x in index.values() if x['update_id']==1); other=next(x for x in index.values() if x['update_id']==3)
            task={'id':str(uuid.uuid4()),'chat_id':first['chat_id'],'revision':'r','state':'draft','message_versions':[first['id'],other['id']],'file_versions':[]}
            with store.transaction() as db:
                db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)',(task['id'],task['chat_id'],'r','draft',store.encode(task)))
                for version in (first,other): db.execute('INSERT INTO membership VALUES (?,?,?,?)',(task['id'],version['message_id'],version['id'],version['sha256']))
            ledger_path=root/'ledger.db'; coordinator=ClaimCoordinator(store,ledger_path)
            with self.assertRaises(Fault) as error: coordinator.preview(task['id'],first['id'])
            self.assertEqual(error.exception.code,'archive_unavailable'); self.assertFalse(ledger_path.exists())
            ledger=_collector.Ledger(ledger_path); ledger.close(); before=ledger_path.read_bytes()
            page=coordinator.preview(task['id'],first['id'],limit=1)
            self.assertTrue(validate_v3('local','ClaimCompositionResponse',page)); self.assertIsNotNone(page['next_cursor'])
            second=coordinator.preview(task['id'],first['id'],page['next_cursor'],1)
            self.assertEqual(page['component_fingerprint'],second['component_fingerprint'])
            self.assertEqual({m['selected'] for m in page['members']+second['members']},{True,False})
            self.assertEqual({p['type'] for p in page['problems']},{'missing_parent','attachment'})
            self.assertEqual(ledger_path.read_bytes(),before)
            with self.assertRaises(Fault): coordinator.preview(task['id'],other['id'],page['next_cursor'],1)
            with self.assertRaises(Fault): coordinator.preview(task['id'],str(uuid.uuid4()))
            event(4,33,4,external_reply={'chat':{'id':22},'message_id':1})
            with self.assertRaises(Fault) as error: coordinator.preview(task['id'],first['id'],page['next_cursor'],1)
            self.assertEqual(error.exception.code,'snapshot_changed')


class ClaimPreviewHttpTest(unittest.IsolatedAsyncioTestCase):
    async def test_route_requires_session_and_query(self):
        import asyncio
        from urllib.parse import urlencode
        from local_analysis.app import create_app
        async def call(app,method,path,query='',body=None,headers=()):
            raw=json.dumps(body).encode() if body is not None else b''
            hdr=[(b'host',b'127.0.0.1:8769'),(b'content-type',b'application/json')]+[(k.encode(),v.encode()) for k,v in headers]
            scope={'type':'http','asgi':{'version':'3.0'},'http_version':'1.1','method':method,'scheme':'http','path':path,'raw_path':path.encode(),'query_string':query.encode(),'headers':hdr,'client':('127.0.0.1',1234),'server':('127.0.0.1',8769),'root_path':''}
            sent=[]; delivered=False
            async def receive():
                nonlocal delivered
                if not delivered: delivered=True; return {'type':'http.request','body':raw,'more_body':False}
                await asyncio.sleep(100)
            async def send(msg): sent.append(msg)
            await app(scope,receive,send)
            start=next(m for m in sent if m['type']=='http.response.start')
            data=b''.join(m.get('body',b'') for m in sent if m['type']=='http.response.body')
            return start['status'],dict(start['headers']),json.loads(data) if data else None
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); events=root/'archive'/'_события'; events.mkdir(parents=True)
            (events/'1.json').write_text(json.dumps({'received_at':'2026-01-01T00:00:00+00:00','update':{'update_id':1,'message':{'message_id':1,'date':1700000000,'chat':{'id':22}}}}))
            ledger=_collector.Ledger(root/'ledger.db'); ledger.close()
            app=create_app(root/'archive',root/'state'/'state.db',namespace=str(uuid.uuid4()),password='synthetic',origin='http://127.0.0.1:8769',ledger_path=root/'ledger.db')
            version=next(iter(app.state.store.archive.index().values())); tid=str(uuid.uuid4())
            task={'id':tid,'chat_id':version['chat_id'],'revision':'r','state':'draft','message_versions':[version['id']],'file_versions':[]}
            with app.state.store.transaction() as db:
                db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)',(tid,version['chat_id'],'r','draft',app.state.store.encode(task)))
                db.execute('INSERT INTO membership VALUES (?,?,?,?)',(tid,version['message_id'],version['id'],version['sha256']))
            path=f'/local/v1/tasks/{tid}/claim-composition'; query=urlencode({'source_version_id':version['id'],'limit':1})
            self.assertEqual((await call(app,'GET',path,query))[0],401)
            status,headers,_=await call(app,'POST','/local/v1/login',body={'password':'synthetic'},headers=[('origin','http://127.0.0.1:8769')]); self.assertEqual(status,200)
            auth=[('cookie',headers[b'set-cookie'].decode().split(';')[0])]
            status,_,result=await call(app,'GET',path,query,headers=auth); self.assertEqual(status,200); self.assertEqual(result['members'][0]['source_version_id'],version['id'])
            self.assertEqual((await call(app,'GET',path,query+'&limit=2',headers=auth))[0],400)
