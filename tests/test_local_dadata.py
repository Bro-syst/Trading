import json
from pathlib import Path
import unittest
from local_analysis.dadata import classify

class DadataVectors(unittest.TestCase):
    def test_all_project_vectors(self):
        data=json.loads(Path('Проект-локального-разбора/схемы/dadata-классификация.векторы.json').read_text())
        for vector in data['vectors']:
            with self.subTest(vector=vector['id']):
                status, classes=classify(vector['identity_snapshot'], vector['candidates'])
                self.assertEqual(status, vector['expected_status'])
                self.assertEqual(classes, vector['candidate_classes'])

class DadataRoute(unittest.TestCase):
    def test_route_replay_and_stale_response(self):
        import asyncio, tempfile, uuid
        from local_analysis.app import create_app
        from tests.local_analysis.test_http import call
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); events=root/'archive'/'_события'; events.mkdir(parents=True)
            (events/'1.json').write_text(json.dumps({'update':{'update_id':1,'message':{'message_id':3,'date':1700000000,'chat':{'id':2},'text':'synthetic'}}}))
            instance=str(uuid.uuid4()); calls=[]; mutate=[False]; app_ref=[]
            def hook(target, payload):
                calls.append((target,payload))
                if mutate[0]:
                    with app_ref[0].state.store.transaction() as db:
                        row=db.execute('SELECT task_id,id,data FROM drafts').fetchone(); d=json.loads(row['data']);d['revision']=str(uuid.uuid4())
                        db.execute('UPDATE drafts SET data=? WHERE task_id=? AND id=?',(json.dumps(d),row['task_id'],row['id']))
                return {'kind':'dadata_lookup_response','schema_version':3,'request_id':payload['request_id'],'provider':'dadata','state':'ok','checked_at':'2026-11-22T10:00:00Z','candidates':[{'name':'Synthetic','inn':'7707083893','kpp':None,'ogrn':None}],'error_code':None}
            app=create_app(root/'archive',root/'state/db',namespace=str(uuid.uuid4()),password='synthetic',origin='http://127.0.0.1:8769',company_dadata_hook=hook,company_suggest_hook=hook);app_ref.append(app)
            async def run():
                _,h,s=await call(app,'POST','/local/v1/login',{'password':'synthetic'},[('origin','http://127.0.0.1:8769')])
                auth=[('cookie',h[b'set-cookie'].decode().split(';')[0]),('origin','http://127.0.0.1:8769'),('x-csrf-token',s['csrf_token'])]
                _,_,chats=await call(app,'GET','/local/v1/chats',headers=auth);cid=chats['items'][0]['id']
                _,_,messages=await call(app,'GET',f'/local/v1/chats/{cid}/messages',headers=auth);vid=messages['items'][0]['source_version_id']
                payload={'chat_id':cid,'title':None,'message_versions':[vid],'file_versions':[],'instruction_scope':{'kind':'selected_sources','source_version_ids':[vid],'position_ids':[]},'kind':None,'source_rate':None,'final_rate':None,'markup_pp':None,'instruction':None}
                _,_,task=await call(app,'POST','/local/v1/tasks',payload,auth+[('idempotency-key','task')]); tid=task['task']['id']
                _,_,draft=await call(app,'POST',f'/local/v1/tasks/{tid}/drafts',{'expected_revision':task['task']['revision'],'source_version_id':vid,'reason':None},auth+[('idempotency-key','draft')]);pid=draft['draft']['position_id']
                with app.state.store.transaction() as db:
                    row=db.execute('SELECT data FROM drafts WHERE task_id=? AND id=?',(tid,pid)).fetchone();d=json.loads(row[0]);d['company_identity'].update(name='Synthetic',inn='7707083893');db.execute('UPDATE drafts SET data=? WHERE task_id=? AND id=?',(json.dumps(d),tid,pid))
                    db.execute('INSERT INTO mappings VALUES (?,?,?)',(cid,'{}',json.dumps({'target_instance_ref':instance})))
                path=f'/local/v1/tasks/{tid}/drafts/{pid}/company-check';body={'expected_revision':d['revision']}
                a=await call(app,'POST',path,body,auth+[('idempotency-key','check')]);b=await call(app,'POST',path,body,auth+[('idempotency-key','check')])
                self.assertEqual(a[0],200);self.assertEqual(a[2],b[2]);self.assertEqual(a[2]['assessment']['status'],'match');self.assertEqual(len(calls),1)
                self.assertEqual(set(calls[0][1]['identifiers']),{'inn','kpp','ogrn'})
                search_path=f'/local/v1/tasks/{tid}/drafts/{pid}/company-suggest'
                search=await call(app,'POST',search_path,{'expected_revision':d['revision'],'query':'ООО Пример'},auth)
                self.assertEqual(search[0],200);self.assertEqual(search[2]['candidates'][0]['name'],'Synthetic')
                self.assertEqual(calls[-1][1]['query'],'ООО Пример')
                self.assertNotIn('identifiers',calls[-1][1])
                search=await call(app,'POST',search_path,{'expected_revision':'old','query':'Тест'},auth)
                self.assertEqual(search[0],409)
                mutate[0]=True
                result=await call(app,'POST',path,body,auth+[('idempotency-key','later')]);self.assertEqual(result[2]['assessment_freshness'],'stale')
                with app.state.store.connect() as db:
                    d=json.loads(db.execute('SELECT data FROM drafts WHERE task_id=? AND id=?',(tid,pid)).fetchone()[0]);self.assertEqual(d['dadata_assessment']['assessment_id'],a[2]['assessment']['assessment_id'])
            asyncio.run(run())
