"""Agent API authorization, operation replay, provenance and isolated files."""
import base64
from contextlib import closing
import http.client
import json
from pathlib import Path
import re
import threading
import unittest
from unittest.mock import patch

import test_invoice_independent as fixture
import web
import web_core as core

KEY='a'*43
ID='0123456789abcdef'

class AgentAPI(unittest.TestCase):
    cli=fixture.InvoiceIndependent.cli
    setUp=fixture.InvoiceIndependent.setUp
    snapshot=fixture.InvoiceIndependent.snapshot
    message=fixture.InvoiceIndependent.message
    company_offer=fixture.InvoiceIndependent.company_offer

    def start(self):
        env=patch.dict('os.environ',{'AGENT_API_PROXY_HOST':'agent-gateway.invalid'}); env.start(); self.addCleanup(env.stop)
        server=web.ThreadingHTTPServer(('127.0.0.1',0),web.Handler); server.root=self.root
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        self.port=server.server_port

    def req(self,path,payload,headers=None):
        conn=http.client.HTTPConnection('127.0.0.1',self.port,timeout=10)
        conn.request('POST',path,json.dumps(payload),{'Host':'agent-gateway.invalid','Content-Type':'application/json',**(headers or {})})
        r=conn.getresponse(); status=r.status; body=json.loads(r.read()); conn.close(); return status,body

    def test_auth_and_rejected_commands(self):
        self.start(); body={'command':'status','payload':{}}
        with patch.dict('os.environ',{'AGENT_API_KEY':''}):
            self.assertEqual(self.req('/agent/v1/query',body,{'Authorization':'Bearer '+KEY})[0],401)
        with patch.dict('os.environ',{'AGENT_API_KEY':KEY}):
            self.assertEqual(self.req('/agent/v1/query',body)[0],401)
            self.assertEqual(self.req('/agent/v1/query',body,{'Authorization':'Bearer '+'b'*43})[0],401)
            auth={'Authorization':'Bearer '+KEY}
            self.assertEqual(self.req('/agent/v1/query',body,auth)[0],200)
            self.assertEqual(self.req('/agent/v1/query',body,{**auth,'Host':'127.0.0.1:8765'})[0],401)
            with patch.dict('os.environ',{'AGENT_API_PROXY_HOST':''}): self.assertEqual(self.req('/agent/v1/query',body,auth)[0],401)
            with patch.dict('os.environ',{'AGENT_API_PROXY_HOST':'127.0.0.1'}): self.assertEqual(self.req('/agent/v1/query',body,auth)[0],401)
            self.assertEqual(self.req('/agent/v1/execute',{'command':'backup','payload':{}},{**auth,'Idempotency-Key':ID})[0],422)
            self.assertEqual(self.req('/agent/v1/execute',{'command':'web-confirm','payload':{}},{**auth,'Idempotency-Key':ID})[0],422)
            self.assertEqual(self.req('/agent/v1/execute',{'command':'ingest','payload':{'chat_id':self.a,'date':fixture.DAY,'text':'x','source_file':'/etc/passwd'}},{**auth,'Idempotency-Key':ID})[0],422)
            self.assertEqual(self.req('/agent/v1/execute',{'command':'chat','payload':{'name':'test'}},auth)[0],422)

    def test_ingest_import_idempotency_and_search(self):
        self.start(); auth={'Authorization':'Bearer '+KEY,'Idempotency-Key':ID}
        with patch.dict('os.environ',{'AGENT_API_KEY':KEY}):
            body={'command':'ingest','payload':{'chat_id':self.a,'date':fixture.DAY,'text':'API TEST source'}}
            code,result=self.req('/agent/v1/execute',body,auth); self.assertEqual(code,200)
            self.assertEqual(self.req('/agent/v1/execute',body,auth),(200,result))
            self.assertEqual(self.req('/agent/v1/execute',{'command':'ingest','payload':{**body['payload'],'text':'changed'}},auth)[0],409)
            query={'command':'operation-status','payload':{'idempotency_key':ID}}
            found=self.req('/agent/v1/query',query,auth)[1]; self.assertTrue(found['found']); self.assertEqual(found['result'],result)
            preview={'message_id':result['message_id'],'offers':[{'company':{'name':'API TEST'},'terms':[{'category':'услуги','rate':'11','rate_unit':'%','scope_confirmed':True,'review':False}]}]}
            self.assertEqual(self.req('/agent/v1/query',{'command':'import-preview','payload':preview},auth)[0],200)
            imported=self.req('/agent/v1/execute',{'command':'import','payload':preview},{**auth,'Idempotency-Key':'1111111111111111'})
            self.assertEqual(imported[0],200)
            query=self.req('/agent/v1/query',{'command':'card-search','payload':{'date':fixture.DAY}},auth)
            self.assertEqual(query[0],200); self.assertTrue(any(x['term_id']==imported[1]['term_ids'][0] and x['version'] for x in query[1]['items']))

    def test_portable_package_workflow_examples(self):
        self.start();auth={'Authorization':'Bearer '+KEY}
        package=Path(__file__).resolve().parents[1]/'Комплект-агента'
        examples=[json.loads(block) for block in re.findall(r'```json\n(.*?)\n```',(package/'ПРИМЕРЫ.md').read_text(encoding='utf-8'),re.S)]
        self.assertEqual([x['command'] for x in examples],['chat','ingest','import-preview','entity-version','pricing','card-search','card-save'])
        with patch.dict('os.environ',{'AGENT_API_KEY':KEY}):
            code,chat=self.req('/agent/v1/execute',examples[0],{**auth,'Idempotency-Key':'pack_chat_0000001'});self.assertEqual(code,200)
            examples[1]['payload']['chat_id']=chat['chat_id']
            code,message=self.req('/agent/v1/execute',examples[1],{**auth,'Idempotency-Key':'pack_ingest_00001'});self.assertEqual(code,200)
            examples[2]['payload']['message_id']=message['message_id']
            self.assertEqual(self.req('/agent/v1/query',examples[2],auth)[0],200)
            imported={**examples[2],'command':'import'}
            code,result=self.req('/agent/v1/execute',imported,{**auth,'Idempotency-Key':'pack_import_00001'});self.assertEqual(code,200)
            tid=result['term_ids'][0];examples[3]['payload']['id']=tid
            code,version=self.req('/agent/v1/query',examples[3],auth);self.assertEqual(code,200)
            price=examples[4];price['payload']['term_id']=tid;price['payload']['expected_versions']={str(tid):version['version']}
            self.assertEqual(self.req('/agent/v1/execute',price,{**auth,'Idempotency-Key':'pack_pricing_0001'})[0],200)
            code,found=self.req('/agent/v1/query',examples[5],auth)
            self.assertEqual(code,200)
            item=next(x for x in found['items'] if x['term_id']==tid)
            self.assertEqual(item['final_rate'],'12')
            save=examples[6];save['payload']['term_id']=tid
            card=save['payload']['card']
            card.update(date=item['date'],version=item['version'],public_revision=item['public_text']['revision'],
                        comment_revision=item['client_comment']['revision'],review_revision=item['operator_review']['revision'])
            self.assertEqual(self.req('/agent/v1/execute',save,{**auth,'Idempotency-Key':'pack_card_0000001'})[0],200)
            code,found=self.req('/agent/v1/query',examples[5],auth);self.assertEqual(code,200)
            item=next(x for x in found['items'] if x['term_id']==tid)
            self.assertEqual(item['client_fields']['bik'],card['changes']['client_fields']['bik'])
            self.assertEqual(item['client_fields']['account'],card['changes']['client_fields']['account'])
            self.assertEqual(item['bank_key_status'],'valid')

    def test_upload_and_replay(self):
        self.start(); auth={'Authorization':'Bearer '+KEY,'Idempotency-Key':ID}
        with patch.dict('os.environ',{'AGENT_API_KEY':KEY}):
            with closing(core.connect(self.root)) as db:
                item=next(x for x in core.search(db,self.root,{'date':fixture.DAY})['items'] if x['term_id']==self.old_tid)
            body={'command':'document-upload','payload':{'term_id':self.old_tid,'date':fixture.DAY,'version':item['version'],'files':[{'name':'test.txt','data':base64.b64encode(b'fictional').decode()}]}}
            code,result=self.req('/agent/v1/execute',body,auth); self.assertEqual(code,200)
            self.assertEqual(self.req('/agent/v1/execute',body,auth),(200,result))
            self.assertEqual((self.root/result['documents'][0]['path']).read_bytes(),b'fictional')
            with closing(core.connect(self.root)) as db: self.assertEqual(db.execute('SELECT count(*) FROM documents WHERE name=?',('test.txt',)).fetchone()[0],1)

    def test_rollback_ingest_file(self):
        self.start(); auth={'Authorization':'Bearer '+KEY,'Idempotency-Key':ID}
        before={p for p in self.root.rglob('*.txt')}
        with patch.dict('os.environ',{'AGENT_API_KEY':KEY}), patch('trading.hist',side_effect=ValueError('simulated error')):
            status,body=self.req('/agent/v1/execute',{'command':'ingest','payload':{'chat_id':self.a,'date':fixture.DAY,'text':'rollback'}},auth)
            self.assertEqual(status,422);self.assertNotIn('simulated',str(body))
        self.assertEqual(before,{p for p in self.root.rglob('*.txt')})
        with closing(core.connect(self.root)) as db: self.assertEqual(db.execute("SELECT count(*) FROM messages WHERE text='rollback'").fetchone()[0],0)

    def test_attachment_and_document_read(self):
        self.start(); auth={'Authorization':'Bearer '+KEY,'Idempotency-Key':ID}
        with patch.dict('os.environ',{'AGENT_API_KEY':KEY}):
            ingest=self.req('/agent/v1/execute',{'command':'ingest','payload':{'chat_id':self.a,'date':fixture.DAY,'text':'new raw'}},auth)[1]
            body={'command':'ingest-attachment','payload':{'message_id':ingest['message_id'],'name':'original.jpeg','data':base64.b64encode(b'original').decode()}}
            headers={**auth,'Idempotency-Key':'attachment_key_01'}
            code,result=self.req('/agent/v1/execute',body,headers);self.assertEqual(code,200)
            self.assertEqual(self.req('/agent/v1/execute',body,headers),(200,result))
            shown=self.req('/agent/v1/query',{'command':'message-show','payload':{'message_id':ingest['message_id']}},auth)[1]
            self.assertEqual(shown['attachment']['name'],'original.jpeg')
            source=self.req('/agent/v1/query',{'command':'source-read','payload':{'message_id':ingest['message_id']}},auth)[1]
            self.assertEqual(base64.b64decode(source['data']),b'original')
            self.assertEqual(self.req('/agent/v1/execute',body,{**auth,'Idempotency-Key':'attachment_key_02'})[0],422)
            with closing(core.connect(self.root)) as db:
                message=core.t.row(db,'messages',ingest['message_id']);self.assertEqual((self.root/message['source_copy_path']).read_bytes(),b'original')
            read={'command':'document-read','payload':{'document_id':self.old_doc['document_id']}}
            self.assertEqual(self.req('/agent/v1/query',read)[0],401)
            code,response=self.req('/agent/v1/query',read,auth);self.assertEqual(code,200)
            self.assertEqual(base64.b64decode(response['data']),b'TEST old company document')
            with closing(core.connect(self.root)) as db: path=core.t.row(db,'documents',self.old_doc['document_id'])['path']
            (self.root/path).write_bytes(b'tampered')
            self.assertEqual(self.req('/agent/v1/query',read,auth)[0],422)

    def test_invoice_update_compare_and_swap(self):
        self.start(); auth={'Authorization':'Bearer '+KEY,'Idempotency-Key':ID}
        mid=self.message(self.a,'invoice for CAS')
        iid=self.cli('invoice-create',{'company_id':self.cid,'message_id':mid,'data':{'number':'1'},'reason':'TEST'})['invoice_id']
        with patch.dict('os.environ',{'AGENT_API_KEY':KEY}):
            show={'command':'invoice-show','payload':{'invoice_id':iid}}
            version=self.req('/agent/v1/query',show,auth)[1]['version']
            p={'invoice_id':iid,'reason':'test','data':{'number':'2'},'expected_version':version}
            self.assertEqual(self.req('/agent/v1/execute',{'command':'invoice-update','payload':p},auth)[0],200)
            p['data']={'number':'3'}
            self.assertEqual(self.req('/agent/v1/execute',{'command':'invoice-update','payload':p},{**auth,'Idempotency-Key':'another_key_0001'})[0],409)
            self.assertEqual(self.req('/agent/v1/query',show,auth)[1]['invoice']['number'],'2')

    def test_concurrent_invoice_update_only_one_wins(self):
        self.start(); auth={'Authorization':'Bearer '+KEY}
        mid=self.message(self.a,'concurrent invoice')
        iid=self.cli('invoice-create',{'company_id':self.cid,'message_id':mid,'data':{'number':'1'},'reason':'TEST'})['invoice_id']
        with patch.dict('os.environ',{'AGENT_API_KEY':KEY}):
            version=self.req('/agent/v1/query',{'command':'invoice-show','payload':{'invoice_id':iid}},auth)[1]['version']
            barrier=threading.Barrier(2); results=[]; errors=[]
            def attempt(number,key):
                try:
                    barrier.wait(timeout=5)
                    payload={'invoice_id':iid,'reason':'TEST','data':{'number':number},'expected_version':version}
                    results.append(self.req('/agent/v1/execute',{'command':'invoice-update','payload':payload},{**auth,'Idempotency-Key':key})[0])
                except Exception as e: errors.append(str(e))
            threads=[threading.Thread(target=attempt,args=(str(i),f'parallel_op_{i:04d}')) for i in (2,3)]
            for thread in threads:thread.start()
            for thread in threads:thread.join(timeout=10)
            self.assertFalse(errors);self.assertEqual(sorted(results),[200,409])

    def test_share_tokens_redacted_in_general_queries(self):
        self.start(); auth={'Authorization':'Bearer '+KEY}
        with patch.dict('os.environ',{'AGENT_API_KEY':KEY,'PUBLIC_BASE_URL':'https://public.example'}):
            with closing(core.connect(self.root)) as db:
                core.set_document_share(db,self.root,self.old_tid,self.old_doc['document_id'],{'selected':True})
                token=core.share_state(db,self.old_tid,self.old_doc['document_id'])['token']
            for command,payload in [('history',{}),('card-search',{'date':fixture.DAY}),('status',{})]:
                code,result=self.req('/agent/v1/query',{'command':command,'payload':payload},auth)
                self.assertEqual(code,200);self.assertNotIn(token,json.dumps(result,ensure_ascii=False))

    def test_pricing_compare_and_swap(self):
        self.start(); auth={'Authorization':'Bearer '+KEY,'Idempotency-Key':ID}
        with patch.dict('os.environ',{'AGENT_API_KEY':KEY}):
            query={'command':'entity-version','payload':{'entity':'term','id':self.old_tid}}
            version=self.req('/agent/v1/query',query,auth)[1]['version']
            payload={'term_id':self.old_tid,'markup':'1','reason':'TEST','source':'TEST','expected_versions':{str(self.old_tid):version}}
            self.assertEqual(self.req('/agent/v1/execute',{'command':'pricing','payload':payload},auth)[0],200)
            payload['markup']='2'
            self.assertEqual(self.req('/agent/v1/execute',{'command':'pricing','payload':payload},{**auth,'Idempotency-Key':'another_key_0002'})[0],409)

    def test_card_save_and_queue_redact_share_tokens(self):
        self.start();auth={'Authorization':'Bearer '+KEY,'Idempotency-Key':ID}
        with patch.dict('os.environ',{'AGENT_API_KEY':KEY,'PUBLIC_BASE_URL':'https://public.example'}):
            with closing(core.connect(self.root)) as db:
                core.set_document_share(db,self.root,self.old_tid,self.old_doc['document_id'],{'selected':True})
                token=core.share_state(db,self.old_tid,self.old_doc['document_id'])['token']
                item=next(x for x in core.search(db,self.root,{'date':fixture.DAY})['items'] if x['term_id']==self.old_tid)
            card={'date':fixture.DAY,'version':item['version'],'public_revision':item['public_text']['revision'],
                  'comment_revision':item['client_comment']['revision'],'review_revision':item['operator_review']['revision'],
                  'changes':{'client_comment':'test'}}
            status,result=self.req('/agent/v1/execute',{'command':'card-save','payload':{'term_id':self.old_tid,'card':card}},auth)
            self.assertEqual(status,200);self.assertNotIn(token,json.dumps(result,ensure_ascii=False))
            status,queue=self.req('/agent/v1/execute',{'command':'queue','payload':{'chat_id':self.b,'date':fixture.DAY}},{**auth,'Idempotency-Key':'queue_operation01'})
            self.assertEqual(status,200);self.assertNotIn(token,json.dumps(queue,ensure_ascii=False))
            replay=self.req('/agent/v1/query',{'command':'operation-status','payload':{'idempotency_key':ID}},auth)[1]
            self.assertNotIn(token,json.dumps(replay,ensure_ascii=False))

    def test_invoice_partial_update_preserves_other_fields_and_null_clears(self):
        self.start(); auth={'Authorization':'Bearer '+KEY,'Idempotency-Key':ID}
        mid=self.message(self.a,'invoice partial update')
        iid=self.cli('invoice-create',{'company_id':self.cid,'message_id':mid,'data':{'number':'A','amount':'123.45','currency':'RUB','subject':'тест','discrepancies':['неясно']},'reason':'TEST'})['invoice_id']
        with patch.dict('os.environ',{'AGENT_API_KEY':KEY}):
            query={'command':'invoice-show','payload':{'invoice_id':iid}}
            before=self.req('/agent/v1/query',query,auth)[1]
            update={'invoice_id':iid,'reason':'TEST','expected_version':before['version'],'data':{'number':'B','subject':None,'discrepancies':[]}}
            self.assertEqual(self.req('/agent/v1/execute',{'command':'invoice-update','payload':update},auth)[0],200)
            current=self.req('/agent/v1/query',query,auth)[1]
            self.assertEqual(current['invoice']['number'],'B')
            self.assertEqual(current['invoice']['amount'],'123.45')
            self.assertEqual(current['invoice']['currency'],'RUB')
            self.assertIsNone(current['invoice']['subject'])
            self.assertEqual(current['invoice']['discrepancies'],[])
            self.assertEqual(self.req('/agent/v1/execute',{'command':'invoice-update','payload':update},{**auth,'Idempotency-Key':'stale_invoice_001'})[0],409)
            self.assertEqual(self.req('/agent/v1/query',query,auth)[1]['invoice'],current['invoice'])

    def test_invoice_provenance_requires_explicit_change(self):
        self.start(); auth={'Authorization':'Bearer '+KEY,'Idempotency-Key':ID}
        mid=self.message(self.a,'invoice provenance')
        iid=self.cli('invoice-create',{'company_id':self.cid,'message_id':mid,'data':{'number':'A','subject':'материалы'},'reason':'TEST'})['invoice_id']
        path=self.root/'invoice-evidence.pdf';path.write_bytes(b'fictional invoice')
        did=self.cli('document',{'message_id':mid,'company_id':self.cid,'path':str(path),'classification':'invoice','invoice_id':iid})['document_id']
        evidence={'number':{'document_id':did,'operator_text':'Номер A'},'subject':{'document_id':did,'operator_text':'Материалы'}}
        self.cli('invoice-update',{'invoice_id':iid,'reason':'TEST','data':{'number':'A','subject':'материалы','field_provenance':evidence}})
        with patch.dict('os.environ',{'AGENT_API_KEY':KEY}):
            query={'command':'invoice-show','payload':{'invoice_id':iid}}
            version=self.req('/agent/v1/query',query,auth)[1]['version']
            payload={'invoice_id':iid,'reason':'TEST','expected_version':version,'data':{'number':'B'}}
            self.assertEqual(self.req('/agent/v1/execute',{'command':'invoice-update','payload':payload},auth)[0],422)
            current=self.req('/agent/v1/query',query,auth)[1]['invoice']
            self.assertEqual(current['number'],'A');self.assertEqual(current['field_provenance'],evidence)
            payload['data']['field_provenance']={'subject':evidence['subject']}
            self.assertEqual(self.req('/agent/v1/execute',{'command':'invoice-update','payload':payload},{**auth,'Idempotency-Key':'partial_evidence1'})[0],422)
            payload['data']['field_provenance']={'number':None}
            self.assertEqual(self.req('/agent/v1/execute',{'command':'invoice-update','payload':payload},{**auth,'Idempotency-Key':'new_provenance01'})[0],200)
            current=self.req('/agent/v1/query',query,auth)[1]['invoice']
            self.assertEqual(current['number'],'B');self.assertEqual(current['field_provenance'],{'subject':evidence['subject']})
            next_version=self.req('/agent/v1/query',query,auth)[1]['version']
            invalid={'invoice_id':iid,'reason':'TEST','expected_version':next_version,'data':{'number':None,'field_provenance':{'number':evidence['number']}}}
            self.assertEqual(self.req('/agent/v1/execute',{'command':'invoice-update','payload':invalid},{**auth,'Idempotency-Key':'null_evidence001'})[0],422)
