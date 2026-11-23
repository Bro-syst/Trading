import asyncio
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from urllib.parse import urlencode

from local_analysis.app import create_app

async def call(app, path, query=None, cookie=None, method='GET', body=None):
    raw = json.dumps(body).encode() if body else b''
    headers = [(b'host', b'127.0.0.1:8769'), (b'content-type',b'application/json')]
    if cookie: headers.append((b'cookie',cookie.encode()))
    if method == 'POST': headers.append((b'origin',b'http://127.0.0.1:8769'))
    scope = {'type':'http','asgi':{'version':'3.0'},'http_version':'1.1','method':method,'scheme':'http',
        'path':path,'raw_path':path.encode(),'query_string':urlencode(query or {}).encode(), 'headers':headers,
        'client':('127.0.0.1',1234),'server':('127.0.0.1',8769),'root_path':''}
    messages=[]; sent=False
    async def receive():
        nonlocal sent
        if not sent: sent=True; return {'type':'http.request','body':raw,'more_body':False}
        await asyncio.sleep(100)
    async def send(m): messages.append(m)
    await app(scope,receive,send)
    start=next(m for m in messages if m['type']=='http.response.start')
    data=b''.join(m.get('body',b'') for m in messages if m['type']=='http.response.body')
    return start['status'],dict(start['headers']),json.loads(data) if data else None

class PaginationTest(unittest.TestCase):
    def test_scoped_cursor_snapshots_and_restart(self):
        async def run(root):
            archive=root/'archive'; (archive/'_события').mkdir(parents=True)
            (archive/'_события'/'1.json').write_text(json.dumps({'received_at':'2026-01-01T00:00:00Z','update':{'update_id':1,'message':{'message_id':1,'date':1700000000,'chat':{'id':123},'text':'test'}}}))
            namespace=str(uuid.uuid4()); state=root/'state.db'
            def app(): return create_app(archive,state,namespace=namespace,password='synthetic',origin='http://127.0.0.1:8769')
            service=app()
            async def login(s):
                status,headers,_=await call(s,'/local/v1/login',method='POST',body={'password':'synthetic'})
                self.assertEqual(status,200); return headers[b'set-cookie'].decode().split(';')[0]
            cookie=await login(service)
            _,_,chats=await call(service,'/local/v1/chats',cookie=cookie); cid=chats['items'][0]['id']
            _,_,msgs=await call(service,f'/local/v1/chats/{cid}/messages',cookie=cookie)
            vid=msgs['items'][0]['source_version_id']; mid=msgs['items'][0]['id']; tid=str(uuid.uuid4())
            with service.state.store.transaction() as db:
                for i in range(105):
                    taskid=tid if i==0 else str(uuid.uuid4()); obj={'id':taskid,'chat_id':cid,'revision':f'r{i}','state':'draft' if i%2==0 else 'deferred'}
                    db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)',(taskid,cid,obj['revision'],obj['state'],json.dumps(obj)))
                    db.execute('INSERT INTO membership VALUES (?,?,?,?)',(taskid,mid,vid,'hash'))
                    db.execute('INSERT INTO mapping_events(data) VALUES (?)',(json.dumps({'n':i}),))
                    db.execute('INSERT INTO events(task_id,kind,data) VALUES (?,?,?)',(tid,'event',json.dumps({'task_revision':'r','n':i})))
                    db.execute('INSERT INTO link_events(task_id,data) VALUES (?,?)',(tid,json.dumps({'n':i})))
                    db.execute('INSERT INTO dialogue VALUES (?,?,?)',(str(uuid.uuid4()),tid,json.dumps({'n':i})))
            paths=[f'/local/v1/chats/{cid}/tasks', '/local/v1/mappings/history',
                   f'/local/v1/chats/{cid}/messages/{mid}/versions/{vid}/tasks',
                   f'/local/v1/tasks/{tid}/history',f'/local/v1/tasks/{tid}/links/history',f'/local/v1/tasks/{tid}/messages']
            for path in paths:
                status,_,first=await call(service,path,{'limit':50},cookie); self.assertEqual(status,200,path)
                self.assertEqual(len(first['items']),50); self.assertIsNotNone(first['next_cursor'])
                status,_,second=await call(service,path,{'limit':50,'cursor':first['next_cursor']},cookie)
                self.assertEqual(status,200,path); self.assertEqual(len(second['items']),50)
                status,_,third=await call(service,path,{'limit':50,'cursor':second['next_cursor']},cookie)
                self.assertEqual(status,200,path); self.assertEqual(len(third['items']),5); self.assertIsNone(third['next_cursor'])
                self.assertEqual((await call(service,path,{'limit':49,'cursor':first['next_cursor']},cookie))[0],422)
                self.assertEqual((await call(service,path,{'limit':50,'cursor':first['next_cursor'][:-2]+'xx'},cookie))[0],422)
            _,_,first=await call(service,paths[1],{'limit':1},cookie)
            self.assertEqual((await call(service,paths[3],{'limit':1,'cursor':first['next_cursor']},cookie))[0],422)
            with service.state.store.transaction() as db: db.execute('INSERT INTO mapping_events(data) VALUES (?)',(json.dumps({'n':999}),))
            self.assertEqual((await call(service,paths[1],{'limit':1,'cursor':first['next_cursor']},cookie))[0],200)
            restarted=app(); cookie2=await login(restarted)
            self.assertEqual((await call(restarted,paths[1],{'limit':1,'cursor':first['next_cursor']},cookie2))[0],200)
            _,_,member=await call(service,paths[2],{'limit':1},cookie)
            with service.state.store.transaction() as db: db.execute('UPDATE tasks SET revision=? WHERE id=?',('changed',tid))
            self.assertEqual((await call(service,paths[2],{'limit':1,'cursor':member['next_cursor']},cookie))[0],409)
            status,_,filtered=await call(service,paths[0],{'limit':100,'state':'deferred'},cookie)
            self.assertEqual(status,200); self.assertEqual(len(filtered['items']),52)
            self.assertEqual((await call(service,paths[0],{'state':'bogus'},cookie))[0],422)
            self.assertEqual((await call(service,paths[0],{'limit':'101'},cookie))[0],422)
            self.assertEqual((await call(service,paths[0],{'other':'1'},cookie))[0],400)
        with tempfile.TemporaryDirectory() as tmp: asyncio.run(run(Path(tmp)))

if __name__=='__main__': unittest.main()
