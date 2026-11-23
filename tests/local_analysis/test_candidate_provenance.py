import asyncio
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from local_analysis.app import create_app
from local_analysis.run_routes import empty_draft
from local_analysis.readback import validate_v3
from test_http import call


class CandidateProvenanceTest(unittest.TestCase):
    def test_exact_candidate_is_bound_to_user_decision_and_survives_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); events=root/'archive'/'_события'; events.mkdir(parents=True)
            (events/'1.json').write_text(json.dumps({'update':{'update_id':1,'message':{'message_id':1,'date':1700000000,'chat':{'id':2},'text':'synthetic'}}}))
            namespace=str(uuid.uuid4()); origin='http://127.0.0.1:8769'
            def app(): return create_app(root/'archive',root/'state.db',namespace=namespace,password='synthetic',origin=origin)
            service=app(); store=service.state.store; source=next(iter(service.state.archive.index().values()))
            tid,pid,revision=[str(uuid.uuid4()) for _ in range(3)]
            task={'id':tid,'chat_id':source['chat_id'],'revision':revision,'state':'needs_review','message_versions':[source['id']],'file_versions':[],'run_id':None}
            draft=empty_draft(pid,str(uuid.uuid4()),'company')
            claim={'name':'company.name','value':'Synthetic','source_type':'message','reference_id':source['id'],'excerpt':'synthetic','page':None,'uncertain':False,'dialogue_ids':[]}
            draft['raw_claims']=[claim]
            with store.transaction() as db:
                db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)',(tid,source['chat_id'],revision,task['state'],store.encode(task)))
                db.execute('INSERT INTO drafts VALUES (?,?,?)',(tid,pid,store.encode(draft)))
                db.execute('INSERT INTO membership VALUES (?,?,?,?)',(tid,source['message_id'],source['id'],source['sha256']))
            async def run():
                _,headers,session=await call(service,'POST','/local/v1/login',{'password':'synthetic'},[('origin',origin)])
                auth=[('cookie',headers[b'set-cookie'].decode().split(';')[0]),('origin',origin),('x-csrf-token',session['csrf_token'])]
                path=f'/local/v1/tasks/{tid}/drafts/{pid}'
                body={'expected_revision':draft['revision'],'changes':{'company':{'name':'Synthetic'},'provenance':[dict(claim,excerpt='forged')]},'reason':'reviewed'}
                rejected=await call(service,'PATCH',path,body,auth+[('idempotency-key','bad')]); self.assertEqual(rejected[0],422)
                body['changes']['provenance']=[claim]
                self.assertTrue(validate_v3('local','DraftPatch',body['changes']))
                result=await call(service,'PATCH',path,body,auth+[('idempotency-key','good')]); self.assertEqual(result[0],200)
                ev=result[2]['draft']['card']['provenance'][0]; self.assertEqual(ev['source']['type'],'user')
                decision=ev['source']['decision_id']
                restarted=app()
                _,headers,session=await call(restarted,'POST','/local/v1/login',{'password':'synthetic'},[('origin',origin)])
                auth2=[('cookie',headers[b'set-cookie'].decode().split(';')[0])]
                history=await call(restarted,'GET',f'/local/v1/tasks/{tid}/history',headers=auth2)
                self.assertEqual(history[2]['items'][-1]['accepted_claims'],[{'decision_id':decision,'claim':claim}])
                self.assertTrue(validate_v3('local','TaskHistoryResponse',history[2]))
            asyncio.run(run())
