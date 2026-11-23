import asyncio
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from local_analysis.app import create_app
from tests.local_analysis.test_http import call
from web_core import product_groups

class Groups(unittest.TestCase):
    def test_decisions_and_tombstones(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); events=root/'archive'/'_события';events.mkdir(parents=True)
            (events/'1.json').write_text(json.dumps({'received_at':'2026-01-01T00:00:00+00:00','update':{'update_id':1,'message':{'message_id':3,'date':1700000000,'chat':{'id':2},'text':'sample'}}}))
            app=create_app(root/'archive',root/'state'/'local.db',namespace=str(uuid.uuid4()),password='test',origin='http://127.0.0.1:8769')
            async def go():
                _,h,s=await call(app,'POST','/local/v1/login',{'password':'test'},[('origin','http://127.0.0.1:8769')])
                auth=[('cookie',h[b'set-cookie'].decode().split(';')[0]),('origin','http://127.0.0.1:8769'),('x-csrf-token',s['csrf_token'])]
                _,_,chats=await call(app,'GET','/local/v1/chats',headers=auth);cid=chats['items'][0]['id']
                _,_,feed=await call(app,'GET',f'/local/v1/chats/{cid}/messages',headers=auth);vid=feed['items'][0]['source_version_id']
                values={'chat_id':cid,'title':None,'message_versions':[vid],'file_versions':[],'instruction_scope':{'kind':'selected_sources','source_version_ids':[vid],'position_ids':[]},'kind':None,'source_rate':None,'final_rate':None,'markup_pp':None,'instruction':None}
                _,_,created=await call(app,'POST','/local/v1/tasks',values,auth+[('idempotency-key','create')])
                tid=created['task']['id']; url=f'/local/v1/tasks/{tid}/drafts'
                _,_,draft=await call(app,'POST',url,{'expected_revision':created['task']['revision'],'source_version_id':vid,'reason':None},auth+[('idempotency-key','draft')])
                pos=draft['draft'];url+='/'+pos['position_id'];name=product_groups()[0]; requested=str(uuid.uuid4())
                change={'terms':{'groups':[name]},'group_items':[{'item_id':requested,'value':name}],'provenance':[]}
                status,_,res=await call(app,'PATCH',url,{'expected_revision':pos['revision'],'changes':change,'reason':'manual'},auth+[('idempotency-key','g1')])
                self.assertEqual(status,200,res);pos=res['draft']; active=pos['card']['group_items'][0]['item_id']
                self.assertNotEqual(active,requested);self.assertEqual(res['decisions'][0]['subject']['item_id'],active)
                status,_,res=await call(app,'PATCH',url,{'expected_revision':pos['revision'],'changes':{'terms':{'groups':[]},'group_items':[],'provenance':[]},'reason':'remove'},auth+[('idempotency-key','g2')])
                self.assertEqual(status,200,res);pos=res['draft'];self.assertEqual(res['decisions'][0]['subject']['item_id'],active);self.assertEqual(res['decisions'][0]['subject']['outcome'],'clear')
                status,_,res=await call(app,'PATCH',url,{'expected_revision':pos['revision'],'changes':{'terms':{'groups':[name]},'group_items':[{'item_id':active,'value':name}],'provenance':[]},'reason':'retry'},auth+[('idempotency-key','g3')])
                self.assertEqual(status,422,res)
            asyncio.run(go())
