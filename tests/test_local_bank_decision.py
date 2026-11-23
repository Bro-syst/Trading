import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

from local_analysis.app import create_app
from platform_pg_position_validation import validate_bank
from tests.local_analysis.test_http import call


class BankDecisionTest(unittest.IsolatedAsyncioTestCase):
    async def test_explicit_review_cas_and_invalidation(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            events = root / 'archive' / '_события'
            events.mkdir(parents=True)
            (events / '1.json').write_text(json.dumps({'received_at':'2026-01-01T00:00:00Z',
                'update':{'update_id':1,'message':{'message_id':3,'date':1700000000,'chat':{'id':2},'text':'synthetic'}}}))
            app = create_app(root/'archive',root/'state.db',namespace=str(uuid4()),password='test',origin='http://127.0.0.1:8769')
            _, headers, session = await call(app,'POST','/local/v1/login',{'password':'test'},[('origin','http://127.0.0.1:8769')])
            auth = [('cookie',headers[b'set-cookie'].decode().split(';')[0]),('origin','http://127.0.0.1:8769'),('x-csrf-token',session['csrf_token'])]
            async def req(method, url, body=None, key=None):
                return await call(app,method,'/local/v1'+url,body,auth+([('idempotency-key',key or str(uuid4()))] if method!='GET' else []))
            _,_,chats=await req('GET','/chats'); cid=chats['items'][0]['id']
            _,_,feed=await req('GET',f'/chats/{cid}/messages'); vid=feed['items'][0]['source_version_id']
            data={'chat_id':cid,'title':None,'message_versions':[vid],'file_versions':[],'instruction_scope':{'kind':'selected_sources','source_version_ids':[vid],'position_ids':[]},'kind':None,'source_rate':None,'final_rate':None,'markup_pp':None,'instruction':None}
            _,_,created=await req('POST','/tasks',data)
            tid=created['task']['id']; url=f'/tasks/{tid}/drafts'
            _,_,created=await req('POST',url,{'expected_revision':created['task']['revision'],'source_version_id':vid,'reason':None})
            pos=created['draft']; url += '/'+pos['position_id']
            async def edit(rev, bank, reason='synthetic review', key=None):
                return await req('PATCH',url,{'expected_revision':rev,'changes':{'bank':bank,'provenance':[]},'reason':reason},key)
            status,_,out=await edit(pos['revision'],{'bik':'044525225','account':'40700000000000000001'})
            self.assertEqual(status,200); pos=out['draft']; self.assertEqual(pos['card']['bank']['check'],'invalid')
            with self.assertRaises(ValueError): validate_bank(pos['card']['bank'])
            decision={'kind':'mismatch_reviewed','bik':'044525225','account':'40700000000000000001','actor_ref':'local-operator','reason':'synthetic review','source':'synthetic document','decided_at':'2026-01-01T00:00:00Z'}
            status,_,_=await edit(pos['revision'],{'decision':{**decision,'kind':'unsupported_reviewed'}})
            self.assertEqual(status,422)
            status,_,_=await edit(pos['revision'],{'decision':{**decision,'account':'40700000000000000002'}})
            self.assertEqual(status,422)
            status,_,_=await edit(pos['revision'],{'decision':{**decision,'source':'  '}})
            self.assertEqual(status,422)
            status,_,_=await edit(pos['revision'],{'decision':{**decision,'decided_at':'2026-01-01T00:00:00'}})
            self.assertEqual(status,422)
            status,_,_=await edit(pos['revision'],{'decision':decision,'account':decision['account']})
            self.assertEqual(status,422)
            old=pos['revision']; body={'decision':decision}
            status,_,out=await edit(old,body,key='review')
            self.assertEqual(status,200,out); pos=out['draft']; validate_bank(pos['card']['bank'])
            status,_,again=await edit(old,body,key='review'); self.assertEqual(status,200); self.assertEqual(again,out)
            status,_,_=await edit(old,body); self.assertEqual(status,409)
            status,_,out=await edit(pos['revision'],{'account':decision['account']}); self.assertEqual(status,200); pos=out['draft']; self.assertEqual(pos['card']['bank']['decision'],decision)
            status,_,out=await edit(pos['revision'],{'account':'30100000000000000000'}); self.assertEqual(status,200); pos=out['draft']; self.assertIsNone(pos['card']['bank']['decision']); self.assertEqual(pos['card']['bank']['check'],'unsupported')
            with self.assertRaises(ValueError): validate_bank(pos['card']['bank'])
            unsupported={**decision,'kind':'unsupported_reviewed','account':'30100000000000000000'}
            status,_,out=await edit(pos['revision'],{'decision':unsupported}); self.assertEqual(status,200,out); validate_bank(out['draft']['card']['bank'])
