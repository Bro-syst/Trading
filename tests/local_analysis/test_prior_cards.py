import asyncio
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from local_analysis.app import create_app
from test_http import call

class PriorCardsTest(unittest.TestCase):
    def test_search_decision_replay_reopen_and_mapping_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);events=root/'archive'/'_события';events.mkdir(parents=True)
            (events/'1.json').write_text(json.dumps({'update':{'update_id':1,'message':{'message_id':3,'date':1700000000,'chat':{'id':2},'text':'synthetic'}}}))
            instance=str(uuid.uuid4());calls=[];provider={'enabled':True,'revision':'candidate-r1','mapping_revision':'target-rev','mutate_task':None}
            def target_hook(cid):return {'id':cid,'name':'Target','platform':'telegram','revision':provider['mapping_revision'],'instance_ref':instance}
            ref={'term_id':8,'offer_id':7,'message_id':6}
            candidate={'ref':ref,'revision':'candidate-r1','chat_id':42,'date':'2026-01-01','state':'inactive','card_type':'company','company_name':' Synthetic ','inn':'  ','inn_status':'missing','invoice_number':None,'subject':'raw','source_rate':'1E+3','source_rate_status':'valid'}
            def hook(scope,query):
                calls.append((scope,query))
                if provider['mutate_task']:
                    with app.state.store.transaction() as db:
                        task=app.state.store.task(db,provider['mutate_task']);task['revision']=app.state.store.revision();app.state.store.save_task(db,task)
                    provider['mutate_task']=None
                if not provider['enabled']:raise RuntimeError('unavailable')
                return {'instance_ref':instance,'chat_id':42,'result':{'schema_version':3,'items':[dict(candidate,revision=provider['revision'])],'next_cursor':None}}
            app=create_app(root/'archive',root/'state.db',namespace=str(uuid.uuid4()),password='pw',origin='http://127.0.0.1:8769',target_chats_hook=target_hook,prior_card_hook=hook)
            async def run():
                _,hdr,session=await call(app,'POST','/local/v1/login',{'password':'pw'},[('origin','http://127.0.0.1:8769')]);cookie=hdr[b'set-cookie'].decode().split(';')[0];auth=[('cookie',cookie),('origin','http://127.0.0.1:8769'),('x-csrf-token',session['csrf_token'])]
                _,_,chats=await call(app,'GET','/local/v1/chats',headers=auth);cid=chats['items'][0]['id'];_,_,feed=await call(app,'GET',f'/local/v1/chats/{cid}/messages',headers=auth);vid=feed['items'][0]['source_version_id']
                body={'chat_id':cid,'title':None,'message_versions':[vid],'file_versions':[],'instruction_scope':{'kind':'selected_sources','source_version_ids':[vid],'position_ids':[]},'kind':None,'source_rate':None,'final_rate':None,'markup_pp':None,'instruction':None}
                _,_,created=await call(app,'POST','/local/v1/tasks',body,auth+[('idempotency-key','task')]);task=created['task'];task_id=task['id']
                _,_,a=await call(app,'POST',f'/local/v1/tasks/{task_id}/drafts',{'expected_revision':task['revision'],'source_version_id':vid,'reason':None},auth+[('idempotency-key','a')])
                _,_,b=await call(app,'POST',f'/local/v1/tasks/{task_id}/drafts',{'expected_revision':a['task_revision'],'source_version_id':vid,'reason':None},auth+[('idempotency-key','b')])
                _,_,mapping=await call(app,'POST','/local/v1/mappings',{'archive_chat_id':cid,'target_chat_id':42,'expected_revision':None,'reason':'chosen'},auth+[('idempotency-key','mapping')])
                path=f"/local/v1/tasks/{task_id}/drafts/{a['draft']['position_id']}/prior-cards"
                status,_,search=await call(app,'POST',path+'/search',{'expected_revision':a['draft']['revision'],'filter':{'kind':'by_term','term_id':8}},auth)
                self.assertEqual(status,200);self.assertEqual(search['result']['items'][0]['source_rate'],'1E+3');self.assertEqual(search['result']['items'][0]['inn'],'  ')
                proposal={'expected_revision':a['draft']['revision'],'scope':search['scope'],'outcome':'already_accounted','reason':'same item','candidate':{'ref':ref,'revision':'candidate-r1'}}
                provider['revision']='candidate-r2'
                status,_,changed=await call(app,'POST',path+'/decision',proposal,auth+[('idempotency-key','changed')]);self.assertEqual((status,changed['code']),(409,'prior_card_changed'))
                provider['revision']='candidate-r1'
                status,_,accepted=await call(app,'POST',path+'/decision',proposal,auth+[('idempotency-key','decision')]);self.assertEqual(status,200);self.assertEqual(accepted['draft']['status'],'already_accounted')
                provider['mutate_task']=task_id
                status,_,raced=await call(app,'POST',f"/local/v1/tasks/{task_id}/drafts/{b['draft']['position_id']}/prior-cards/search",{'expected_revision':b['draft']['revision'],'filter':{'kind':'by_term','term_id':8}},auth)
                self.assertEqual((status,raced['code']),(409,'stale_revision'))
                provider['enabled']=False;count=len(calls)
                status,_,replay=await call(app,'POST',path+'/decision',proposal,auth+[('idempotency-key','decision')]);self.assertEqual(status,200);self.assertEqual(accepted,replay);self.assertEqual(count,len(calls))
                bad=dict(proposal,reason='changed');status,_,_=await call(app,'POST',path+'/decision',bad,auth+[('idempotency-key','decision')]);self.assertEqual(status,409)
                bpath=f"/local/v1/tasks/{task_id}/drafts/{b['draft']['position_id']}/prior-cards/decision"
                separate={'expected_revision':b['draft']['revision'],'scope':search['scope'],'outcome':'separate','reason':'different terms','candidate':None}
                status,_,separated=await call(app,'POST',bpath,separate,auth+[('idempotency-key','separate')]);self.assertEqual(status,200)
                patch={'expected_revision':separated['draft']['revision'],'changes':{'client_text':'synthetic client text'},'reason':None}
                status,_,untouched=await call(app,'PATCH',f"/local/v1/tasks/{task_id}/drafts/{b['draft']['position_id']}",patch,auth+[('idempotency-key','text-only')]);self.assertEqual(status,200);self.assertEqual(untouched['draft']['prior_card_decision']['outcome'],'separate')
                _,_,same=await call(app,'POST','/local/v1/mappings',{'archive_chat_id':cid,'target_chat_id':42,'expected_revision':mapping['mapping']['revision'],'reason':'no change'},auth+[('idempotency-key','mapping-same')])
                _,_,detail=await call(app,'GET',f'/local/v1/tasks/{task_id}',headers=auth);same_b=next(x for x in detail['positions'] if x['position_id']==b['draft']['position_id']);self.assertEqual(same_b['prior_card_decision']['outcome'],'separate')
                provider['mapping_revision']='target-rev-2'
                _,_,mapped2=await call(app,'POST','/local/v1/mappings',{'archive_chat_id':cid,'target_chat_id':42,'expected_revision':mapping['mapping']['revision'],'reason':'updated'},auth+[('idempotency-key','mapping2')])
                _,_,detail=await call(app,'GET',f'/local/v1/tasks/{task_id}',headers=auth);items={x['position_id']:x for x in detail['positions']}
                self.assertEqual(items[a['draft']['position_id']]['status'],'already_accounted');self.assertTrue(items[b['draft']['position_id']]['prior_card_review_required']);self.assertEqual(items[b['draft']['position_id']]['prior_card_review_reason'],'context_changed')
                reopen={'expected_revision':items[a['draft']['position_id']]['revision'],'scope':None,'outcome':'reopen','reason':'recheck','candidate':None}
                status,_,reopened=await call(app,'POST',path+'/decision',reopen,auth+[('idempotency-key','reopen')]);self.assertEqual(status,200);self.assertTrue(reopened['draft']['prior_card_review_required']);self.assertEqual(reopened['decision']['scope'],search['scope'])
                _,_,history=await call(app,'GET',f'/local/v1/tasks/{task_id}/history',headers=auth);self.assertEqual(history['items'][-1]['prior_card_decision']['outcome'],'reopen')
                with app.state.store.transaction() as db:
                    row=db.execute('SELECT data FROM drafts WHERE task_id=? AND id=?',(task_id,a['draft']['position_id'])).fetchone();held=json.loads(row[0]);held['status']='submitting';db.execute('UPDATE drafts SET data=? WHERE task_id=? AND id=?',(app.state.store.encode(held),task_id,a['draft']['position_id']))
                proposal={'expected_revision':reopened['draft']['revision'],'scope':reopened['draft']['prior_card_scope'],'outcome':'separate','reason':'cannot override write','candidate':None}
                status,_,blocked=await call(app,'POST',path+'/decision',proposal,auth+[('idempotency-key','blocked')]);self.assertEqual((status,blocked['code']),(422,'blocked'))
            asyncio.run(run())

class PriorCardValidationTest(unittest.TestCase):
    def test_lossless_historical_fields_and_scope_rejection(self):
        from local_analysis.prior_cards import result_ok
        from local_analysis.store import Fault
        scope={'target_instance_ref':str(uuid.uuid4()),'chat_id':42,'mapping_revision':'r'};query={'kind':'by_term','term_id':8}
        item={'ref':{'term_id':8,'offer_id':7,'message_id':6},'revision':'r','chat_id':42,'date':'2026-01-01','state':'active','card_type':'company','company_name':'  Long  ','inn':'not canonical','inn_status':'invalid_format','invoice_number':None,'subject':'','source_rate':'1E+3','source_rate_status':'valid'}
        result={'schema_version':3,'items':[item],'next_cursor':None}
        self.assertEqual(result_ok(result,scope,query)['items'][0],item)
        with self.assertRaises(Fault) as err:result_ok({'schema_version':3,'items':[dict(item,chat_id=43)],'next_cursor':None},scope,query)
        self.assertEqual((err.exception.status,err.exception.code),(503,'server_unavailable'))
        with self.assertRaises(Fault) as err:result_ok({'schema_version':3,'items':[dict(item,subject='x'*1_000_000)],'next_cursor':None},scope,query)
        self.assertEqual((err.exception.status,err.exception.code),(422,'result_too_large'))
