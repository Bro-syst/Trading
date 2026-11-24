"""Manual creation keeps provenance, supports invoices, and prevents retry duplicates."""
import unittest
import http.client
import json
import threading
import time
from contextlib import closing
import test_invoice_independent as fixtures
import web_core as core
import web

class ManualCreate(unittest.TestCase):
    cli=fixtures.InvoiceIndependent.cli
    setUp=fixtures.InvoiceIndependent.setUp
    snapshot=fixtures.InvoiceIndependent.snapshot
    message=fixtures.InvoiceIndependent.message
    company_offer=fixtures.InvoiceIndependent.company_offer

    def data(self,kind='company'):
        return {'operation_id':'manual_create_test_001','date':fixtures.DAY,'chat_id':self.a,'offer_type':kind,
                'company':{'id':None,'name':'Новая компания','inn':'7601001509'},'company_vat':None,'source_text':'Исходное сообщение\n','source_rate':None,'markup':None,
                'fields':{'subject':'стройматериалы','final_rate':'12.5','delivery':'Через день','bik':None,'account':None},
                'vat_condition':'НДС 10%','groups':[],'color':'green','comment':'Для клиента',
                'invoice':{'number':'42','date':fixtures.DAY,'amount':'1000.00','currency':'RUB','due_date':None,'subject':'стройматериалы','vat':None,'description':None} if kind=='invoice' else None}

    def test_company_create_and_retry(self):
        p=self.data(); p['source_rate']='10.5'; p['markup']='2'; p['fields']['final_rate']=None
        with closing(core.connect(self.root)) as db:
            db.execute('BEGIN IMMEDIATE')
            created=core.create_manual_offer(db,self.root,p)
            self.assertEqual(created['item']['source_chat_id'],self.a)
            self.assertEqual(created['item']['final_rate'],'12.5')
            self.assertEqual(created['item']['client_comment']['text'],'Для клиента')
            self.assertEqual(db.execute('SELECT text FROM messages WHERE id=?',(created['message_id'],)).fetchone()[0],p['source_text'])
            self.assertTrue(core.create_manual_offer(db,self.root,p)['duplicate'])
            with self.assertRaises(ValueError):core.create_manual_offer(db,self.root,{**p,'comment':'Изменено'})
            db.commit()

    def test_request_type_is_optional_and_defaults_to_receive_payment(self):
        with closing(core.connect(self.root)) as db:
            db.execute('BEGIN IMMEDIATE')
            created=core.create_manual_offer(db,self.root,self.data())
            self.assertEqual(created['item']['request_type'],'receive_payment')
            self.assertEqual(db.execute("SELECT count(*) FROM history WHERE entity='request_type'").fetchone()[0],0)
            send=core.create_manual_offer(db,self.root,{**self.data(),'operation_id':'manual_create_test_002','request_type':'send_payment'})
            self.assertEqual(send['item']['request_type'],'send_payment')
            self.assertNotIn('send_payment',send['item']['public_text']['preview'])
            with self.assertRaises(ValueError):core.create_manual_offer(db,self.root,{**self.data(),'operation_id':'manual_create_test_003','request_type':'refund'})
            db.rollback()

    def test_invoice_is_linked_explicitly(self):
        with closing(core.connect(self.root)) as db:
            db.execute('BEGIN IMMEDIATE')
            created=core.create_manual_offer(db,self.root,self.data('invoice'))
            self.assertEqual(created['item']['offer_type'],'invoice')
            self.assertIsNotNone(created['invoice_id'])
            result=core.edit_invoice(db,self.root,created['term_id'],{'date':fixtures.DAY,'version':created['item']['version'],'fields':{'amount':'2000.00'}})
            self.assertEqual(result['item']['invoice']['amount'],'2000.00')
            self.assertEqual(result['item']['invoice']['number'],'42')
            with self.assertRaises(ValueError):core.edit_invoice(db,self.root,created['term_id'],{'date':fixtures.DAY,'version':created['item']['version'],'fields':{'amount':'1'}})
            db.commit()

    def test_existing_company_requires_explicit_matching_selection(self):
        with closing(core.connect(self.root)) as db:
            db.execute('BEGIN IMMEDIATE')
            c=db.execute('SELECT * FROM companies WHERE id=?',(self.cid,)).fetchone()
            p=self.data(); p['company']={'id':c['id'],'name':c['name'],'inn':c['inn']}
            created=core.create_manual_offer(db,self.root,p)
            self.assertEqual(created['item']['company_id'],self.cid)
            db.commit()

    def test_invoice_and_card_changes_are_atomic(self):
        with closing(core.connect(self.root)) as db:
            db.execute('BEGIN IMMEDIATE')
            created=core.create_manual_offer(db,self.root,self.data('invoice'))
            db.commit()
            item=created['item']
            payload={'date':fixtures.DAY,'version':item['version'],'public_revision':item['public_text']['revision'],
                     'comment_revision':item['client_comment']['revision'],'review_revision':item['operator_review']['revision'],
                     'changes':{'invoice':{'amount':'3000.00'},'client_fields':{'delivery':'Некорректно'}}}
            db.execute('BEGIN IMMEDIATE')
            with self.assertRaises(ValueError):core.save_card(db,self.root,created['term_id'],payload)
            db.rollback()
            current=next(x for x in core.search(db,self.root,{'date':fixtures.DAY})['items'] if x['term_id']==created['term_id'])
            self.assertEqual(current['invoice']['amount'],'1000.00')
            payload['changes']['client_fields']={'delivery':'День в день'}
            db.execute('BEGIN IMMEDIATE')
            result=core.save_card(db,self.root,created['term_id'],payload)['item']
            self.assertEqual(result['invoice']['amount'],'3000.00')
            self.assertEqual(result['client_fields']['delivery'],'День в день')
            db.commit()

    def test_company_changes_affect_shared_company_without_losing_history(self):
        with closing(core.connect(self.root)) as db:
            db.execute('BEGIN IMMEDIATE')
            c=db.execute('SELECT * FROM companies WHERE id=?',(self.cid,)).fetchone()
            p=self.data(); p['company']={'id':c['id'],'name':c['name'],'inn':c['inn']}
            created=core.create_manual_offer(db,self.root,p)
            item=created['item']
            payload={'date':fixtures.DAY,'version':item['version'],'public_revision':item['public_text']['revision'],
                     'comment_revision':item['client_comment']['revision'],'review_revision':item['operator_review']['revision'],
                     'changes':{'company':{'name':'Новое название','inn':'7601001509'},'company_vat':'НДС 10%'}}
            result=core.save_card(db,self.root,created['term_id'],payload)['item']
            self.assertEqual(result['company'],'Новое название')
            self.assertEqual(result['inn_status'],'unverified')
            shared=next(x for x in core.search(db,self.root,{'date':fixtures.DAY})['items'] if x['term_id']==self.old_tid)
            self.assertEqual(shared['company'],'Новое название')
            self.assertEqual(shared['company_vat']['value'],'НДС 10%')
            self.assertEqual(db.execute('SELECT status FROM documents WHERE id=?',(self.old_doc['document_id'],)).fetchone()[0],'unverified')
            self.assertTrue(db.execute("SELECT 1 FROM history WHERE entity='company' AND entity_id=? AND action='manual_details'",(self.cid,)).fetchone())
            db.commit()

    def test_withdraw_and_restore_preserve_original_and_history(self):
        with closing(core.connect(self.root)) as db:
            db.execute('BEGIN IMMEDIATE')
            created=core.create_manual_offer(db,self.root,self.data())
            item=created['item']; tid=created['term_id']
            revisions={'public_revision':item['public_text']['revision'],'comment_revision':item['client_comment']['revision'],'review_revision':item['operator_review']['revision']}
            stale={**revisions,'date':fixtures.DAY,'version':item['version'],'action':'withdraw','reason':'Не актуально'}
            core.save_client_comment(db,self.root,tid,{'date':fixtures.DAY,'version':item['version'],'revision':item['client_comment']['revision'],'text':'Изменённый комментарий'})
            with self.assertRaises(ValueError):core.offer_lifecycle(db,self.root,tid,stale)
            item=next(x for x in core.search(db,self.root,{'date':fixtures.DAY})['items'] if x['term_id']==tid)
            revisions.update(comment_revision=item['client_comment']['revision'])
            core.offer_lifecycle(db,self.root,tid,{**revisions,'date':fixtures.DAY,'version':item['version'],'action':'withdraw','reason':'Не актуально'})
            self.assertFalse(any(x['term_id']==tid for x in core.search(db,self.root,{'date':fixtures.DAY})['items']))
            removed=next(x for x in core.withdrawn_offers(db,fixtures.DAY)['items'] if x['term_id']==tid)
            no_revisions={'public_revision':None,'comment_revision':None,'review_revision':None}
            with self.assertRaises(ValueError):core.offer_lifecycle(db,self.root,tid,{**no_revisions,'date':fixtures.DAY,'version':'outdated','action':'reopen','reason':'Вернуть'})
            core.offer_lifecycle(db,self.root,tid,{**no_revisions,'date':fixtures.DAY,'version':removed['version'],'action':'reopen','reason':'Вернуть'})
            self.assertTrue(any(x['term_id']==tid for x in core.search(db,self.root,{'date':fixtures.DAY})['items']))
            self.assertEqual(db.execute('SELECT text FROM messages WHERE id=?',(created['message_id'],)).fetchone()[0],'Исходное сообщение\n')
            self.assertEqual(db.execute("SELECT COUNT(*) FROM history WHERE entity='term' AND entity_id=? AND action IN ('withdraw','reopen')",(tid,)).fetchone()[0],2)
            db.commit()

    def test_http_failed_creation_removes_file_and_rolls_back_database(self):
        server=web.ThreadingHTTPServer(('127.0.0.1',0),web.Handler); server.root=self.root
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        web.SESSIONS['test-session']={'csrf':'test-csrf','expires':time.time()+60}
        self.addCleanup(lambda:web.SESSIONS.pop('test-session',None))
        with closing(core.connect(self.root)) as db:
            before=db.execute('SELECT COUNT(*) FROM messages').fetchone()[0]
        files_before={str(x.relative_to(self.root)) for x in self.root.rglob('*.txt')}
        payload=self.data(); payload['fields']['delivery']='invalid'
        port=server.server_port; conn=http.client.HTTPConnection('127.0.0.1',port,timeout=10)
        conn.request('POST','/api/offers/create',json.dumps(payload),{'Host':f'127.0.0.1:{port}','Origin':f'http://127.0.0.1:{port}','Cookie':'session=test-session','X-CSRF-Token':'test-csrf','Content-Type':'application/json'})
        response=conn.getresponse(); self.assertEqual(response.status,409); response.read(); conn.close()
        with closing(core.connect(self.root)) as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM messages').fetchone()[0],before)
        self.assertEqual(files_before,{str(x.relative_to(self.root)) for x in self.root.rglob('*.txt')})

    def test_markup_saved_through_card_and_withdrawn_version_tracks_shared_changes(self):
        with closing(core.connect(self.root)) as db:
            db.execute('BEGIN IMMEDIATE')
            item=next(x for x in core.search(db,self.root,{'date':fixtures.DAY})['items'] if x['term_id']==self.old_tid)
            payload={'date':fixtures.DAY,'version':item['version'],'public_revision':item['public_text']['revision'],
                     'comment_revision':item['client_comment']['revision'],'review_revision':item['operator_review']['revision'],'changes':{'markup':'1.5'}}
            item=core.save_card(db,self.root,self.old_tid,payload)['item']
            self.assertEqual(item['markup'],'1.5')
            revisions={'public_revision':item['public_text']['revision'],'comment_revision':item['client_comment']['revision'],'review_revision':item['operator_review']['revision']}
            core.offer_lifecycle(db,self.root,self.old_tid,{**revisions,'date':fixtures.DAY,'version':item['version'],'action':'withdraw','reason':'Проверка'})
            removed=next(x for x in core.withdrawn_offers(db,fixtures.DAY)['items'] if x['term_id']==self.old_tid)
            core.t.hist(db,'offer_review',self.old_tid,'manual_test',{'source':'test'})
            changed=next(x for x in core.withdrawn_offers(db,fixtures.DAY)['items'] if x['term_id']==self.old_tid)
            self.assertNotEqual(removed['version'],changed['version'])
            core.t.execute(db,self.root,'pricing',{'term_id':self.old_tid,'markup':'2','reason':'test','source':'test'})
            changed2=next(x for x in core.withdrawn_offers(db,fixtures.DAY)['items'] if x['term_id']==self.old_tid)
            self.assertNotEqual(changed['version'],changed2['version'])
            db.commit()

    def test_source_rate_edit_preserves_source_and_stales_manual_text(self):
        with closing(core.connect(self.root)) as db:
            db.execute('BEGIN IMMEDIATE')
            item=next(x for x in core.search(db,self.root,{'date':fixtures.DAY})['items'] if x['term_id']==self.old_tid)
            source=db.execute('SELECT text FROM messages WHERE id=?',(item['message_id'],)).fetchone()[0]
            core.save_public_text(db,self.root,self.old_tid,{'date':fixtures.DAY,'version':item['version'],'revision':None,'text':'Ручной текст'})
            item=next(x for x in core.search(db,self.root,{'date':fixtures.DAY})['items'] if x['term_id']==self.old_tid)
            p={'date':fixtures.DAY,'version':item['version'],'public_revision':item['public_text']['revision'],'comment_revision':item['client_comment']['revision'],'review_revision':item['operator_review']['revision'],'changes':{'source_rate':'15.5','markup':'1'}}
            edited=core.save_card(db,self.root,self.old_tid,p)['item']
            self.assertEqual(edited['terms']['rate'],'15.5')
            self.assertEqual(edited['final_rate'],'16.5')
            self.assertTrue(edited['public_text']['stale'])
            self.assertEqual(db.execute('SELECT text FROM messages WHERE id=?',(item['message_id'],)).fetchone()[0],source)
            self.assertTrue(db.execute("SELECT 1 FROM history WHERE entity='term' AND entity_id=? AND action='source_rate_edit'",(self.old_tid,)).fetchone())
            db.commit()

    def test_source_rate_is_not_changed_after_recorded_send_even_when_cancelled(self):
        with closing(core.connect(self.root)) as db:
            db.execute('BEGIN IMMEDIATE')
            block=db.execute("INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at) VALUES(?,?,?,?,?,?,?,?)",(self.b,fixtures.DAY,'[]','[]','{}','hash','text','test')).lastrowid
            send=db.execute("INSERT INTO sends(block_id,term_id,recorded_at) VALUES(?,?,?)",(block,self.old_tid,'test')).lastrowid
            db.execute("INSERT INTO corrections(send_id,reason,cancels,recorded_at) VALUES(?,?,1,?)",(send,'test','test'))
            item=next(x for x in core.search(db,self.root,{'date':fixtures.DAY})['items'] if x['term_id']==self.old_tid)
            p={'date':fixtures.DAY,'version':item['version'],'public_revision':item['public_text']['revision'],'comment_revision':item['client_comment']['revision'],'review_revision':item['operator_review']['revision'],'changes':{'source_rate':'15'}}
            with self.assertRaisesRegex(ValueError,'ранее отправленного'):core.save_card(db,self.root,self.old_tid,p)
            self.assertEqual(next(x for x in core.search(db,self.root,{'date':fixtures.DAY})['items'] if x['term_id']==self.old_tid)['terms']['rate'],'10')
            db.rollback()

if __name__=='__main__':unittest.main()
