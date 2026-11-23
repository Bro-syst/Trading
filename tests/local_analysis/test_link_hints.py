import asyncio
import hashlib
import json
import tempfile
import unittest
import uuid
from pathlib import Path

from local_analysis.app import create_app
from local_analysis.run_routes import empty_draft
from test_http import call


class LinkHintsTest(unittest.TestCase):
    def test_position_isolation_shared_file_and_existing_decision(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); events = root/'archive'/'_события'; events.mkdir(parents=True)
            for n in range(1, 4):
                msg = {'message_id':n, 'date':1700000000+n, 'chat':{'id':2}, 'text':str(n)}
                if n == 1: msg['document']={'file_id':'synthetic','file_name':'shared.pdf','mime_type':'application/pdf','file_size':4}
                (events/f'{n}.json').write_text(json.dumps({'update':{'update_id':n,'message':msg}}))
            (root/'archive'/'shared.pdf').write_bytes(b'%PDF')
            states=root/'archive'/'_состояние'/'файлы'; states.mkdir(parents=True)
            (states/'1.json').write_text(json.dumps({'state':'saved','path':'shared.pdf','sha256':hashlib.sha256(b'%PDF').hexdigest(),'expected_size':4,'original_name':'shared.pdf'}))
            origin='http://127.0.0.1:8769'
            app=create_app(root/'archive',root/'state.db',namespace=uuid.uuid4(),password='x',origin=origin)
            store=app.state.store; sources=sorted(app.state.archive.index().values(),key=lambda x:x['message']['message_id'])
            ids=[s['id'] for s in sources]; tid,a,b,rev,foreign=[str(uuid.uuid4()) for _ in range(5)]; file_id=sources[0]['file']['version_id']
            task={'id':tid,'chat_id':sources[0]['chat_id'],'revision':rev,'state':'needs_review','message_versions':ids,'file_versions':[file_id],'run_id':None}
            with store.transaction() as db:
                db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)',(tid,task['chat_id'],rev,task['state'],store.encode(task)))
                for source in sources: db.execute('INSERT INTO membership VALUES (?,?,?,?)',(tid,source['message_id'],source['id'],source['sha256']))
                for pid in (a,b): db.execute('INSERT INTO drafts VALUES (?,?,?)',(tid,pid,store.encode(empty_draft(pid,str(uuid.uuid4()),'company'))))
                for pid, refs, model in ((a,ids[:2],True),(b,ids[1:],False)):
                    candidates={'sources':refs+[foreign], 'files':{file_id:ids[0],foreign:ids[0]}}
                    if model: candidates['model_origins']={'sources':refs,'files':[file_id]}
                    db.execute('INSERT INTO position_candidates VALUES (?,?,?)',(tid,pid,store.encode(candidates)))
                rejected={'link_id':str(uuid.uuid4()),'revision':'r1','position_id':b,'source_version_id':ids[0],'attachment_version_id':file_id,'role':'company','basis':'user','decision':'reject','decision_id':str(uuid.uuid4()),'reason':'rejected'}
                db.execute('INSERT INTO links VALUES (?,?,?)',(tid,rejected['link_id'],store.encode(rejected)))
            async def run():
                _,headers,_=await call(app,'POST','/local/v1/login',{'password':'x'},[('origin',origin)])
                auth=[('cookie',headers[b'set-cookie'].decode().split(';')[0])]
                status,_,body=await call(app,'GET',f'/local/v1/tasks/{tid}',headers=auth)
                self.assertEqual(status,200); self.assertFalse(body['link_candidates_truncated']); self.assertEqual(body['links'][0]['decision'],'reject')
                hints=body['link_candidates']; self.assertEqual(len(hints),6)
                self.assertEqual({h['source_version_id'] for h in hints if h['position_id']==a and h['attachment_version_id'] is None},set(ids[:2]))
                self.assertEqual({h['source_version_id'] for h in hints if h['position_id']==b and h['attachment_version_id'] is None},set(ids[1:]))
                self.assertEqual({h['origin'] for h in hints if h['position_id']==a},{'model'})
                self.assertEqual({h['origin'] for h in hints if h['position_id']==b},{'unknown'})
                self.assertEqual(len([h for h in hints if h['attachment_version_id']==file_id]),2)
                self.assertTrue(all(h['reason'] is None for h in hints))
                # A selected file cannot be attributed to a different selected message.
                with store.transaction() as db:
                    row=db.execute('SELECT data FROM position_candidates WHERE task_id=? AND position_id=?',(tid,b)).fetchone()
                    candidate=json.loads(row[0]); candidate['files'][file_id]=ids[1]
                    db.execute('UPDATE position_candidates SET data=? WHERE task_id=? AND position_id=?',(store.encode(candidate),tid,b))
                _,_,body=await call(app,'GET',f'/local/v1/tasks/{tid}',headers=auth)
                self.assertFalse(any(h['position_id']==b and h['attachment_version_id']==file_id for h in body['link_candidates']))
            asyncio.run(run())

    def test_model_created_origin_keeps_recovery_evidence_format(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); events=root/'archive'/'_события'; events.mkdir(parents=True)
            (events/'1.json').write_text(json.dumps({'update':{'update_id':1,'message':{'message_id':1,'date':1700000000,'chat':{'id':2},'text':'synthetic'}}}))
            def hook(context,readers,cancellation,*,validate_snapshot):
                source=context['message_versions'][0]['source_version_id']
                response={'schema_version':3,'task_id':context['task_id'],'task_revision':context['task_revision'],'reply':'ok','positions':[{'position_id':None,'draft_ref':'a','kind':'company','fields':[],'source_ids':[source],'file_ids':[]}],'questions':[]}
                return {'task_id':context['task_id'],'run_id':context['run_id'],'task_revision':context['task_revision'],'outcome':'completed','extraction_results':[],'analysis_result':{'response':response}}
            origin='http://127.0.0.1:8769'; app=create_app(root/'archive',root/'state.db',namespace=uuid.uuid4(),password='x',origin=origin,analysis_hook=hook,ledger_path=root/'ledger.db')
            async def run():
                _,headers,session=await call(app,'POST','/local/v1/login',{'password':'x'},[('origin',origin)])
                auth=[('cookie',headers[b'set-cookie'].decode().split(';')[0]),('origin',origin),('x-csrf-token',session['csrf_token'])]
                _,_,chats=await call(app,'GET','/local/v1/chats',headers=auth); cid=chats['items'][0]['id']
                _,_,messages=await call(app,'GET',f'/local/v1/chats/{cid}/messages',headers=auth); source=messages['items'][0]['source_version_id']
                scope={'target_instance_ref':str(uuid.uuid4()),'chat_id':8,'mapping_revision':str(uuid.uuid4())}
                with app.state.store.transaction() as db:
                    db.execute('INSERT INTO mappings VALUES (?,?,?)',(cid,app.state.store.encode({'target_chat_id':8,'revision':scope['mapping_revision']}),app.state.store.encode({'target_instance_ref':scope['target_instance_ref']})))
                body={'chat_id':cid,'title':None,'message_versions':[source],'file_versions':[],'instruction_scope':{'kind':'selected_sources','source_version_ids':[source],'position_ids':[]},'kind':None,'source_rate':None,'final_rate':None,'markup_pp':None,'instruction':None}
                _,_,created=await call(app,'POST','/local/v1/tasks',body,auth+[('idempotency-key','create')]); task=created['task']; path=f"/local/v1/tasks/{task['id']}/analysis"
                _,_,started=await call(app,'POST',path,{'expected_revision':task['revision']},auth+[('idempotency-key','run')])
                for _ in range(100):
                    _,_,state=await call(app,'GET',path+'/'+started['run_id'],headers=auth)
                    if state['state'] in ('completed','failed'): break
                    await asyncio.sleep(.01)
                self.assertEqual((state['state'],state['application']),('completed','applied'))
                with app.state.store.connect() as db:
                    evidence=json.loads(db.execute("SELECT data FROM events WHERE kind='position_origin'").fetchone()[0])
                    stored=json.loads(db.execute('SELECT data FROM position_candidates').fetchone()[0])
                self.assertEqual(evidence['candidates'],{'sources':[source],'files':{},'unknown':False})
                self.assertEqual(stored['model_origins']['sources'],[source])
            asyncio.run(run())

    def test_large_candidate_set_is_readable_and_explicitly_truncated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); events=root/'archive'/'_события'; events.mkdir(parents=True)
            for n in range(101):
                msg={'message_id':n+1,'date':1700000000+n,'chat':{'id':2},'text':str(n)}
                (events/f'{n}.json').write_text(json.dumps({'update':{'update_id':n,'message':msg}}))
            origin='http://127.0.0.1:8769'; app=create_app(root/'archive',root/'state.db',namespace=uuid.uuid4(),password='x',origin=origin)
            store=app.state.store; sources=list(app.state.archive.index().values()); ids=[s['id'] for s in sources]
            tid,rev=str(uuid.uuid4()),str(uuid.uuid4()); task={'id':tid,'chat_id':sources[0]['chat_id'],'revision':rev,'state':'needs_review','message_versions':ids,'file_versions':[],'run_id':None}
            with store.transaction() as db:
                db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)',(tid,task['chat_id'],rev,task['state'],store.encode(task)))
                for source in sources: db.execute('INSERT INTO membership VALUES (?,?,?,?)',(tid,source['message_id'],source['id'],source['sha256']))
                for _ in range(100):
                    pid=str(uuid.uuid4()); db.execute('INSERT INTO drafts VALUES (?,?,?)',(tid,pid,store.encode(empty_draft(pid,str(uuid.uuid4()),'company'))))
                    db.execute('INSERT INTO position_candidates VALUES (?,?,?)',(tid,pid,store.encode({'sources':ids,'files':{}})))
            async def run():
                _,headers,_=await call(app,'POST','/local/v1/login',{'password':'x'},[('origin',origin)])
                auth=[('cookie',headers[b'set-cookie'].decode().split(';')[0])]
                status,_,body=await call(app,'GET',f'/local/v1/tasks/{tid}',headers=auth)
                self.assertEqual(status,200); self.assertEqual(len(body['positions']),100)
                self.assertEqual(len(body['link_candidates']),10000); self.assertTrue(body['link_candidates_truncated'])
                _,_,again=await call(app,'GET',f'/local/v1/tasks/{tid}',headers=auth)
                self.assertEqual(body['link_candidates'],again['link_candidates'])
            asyncio.run(run())
