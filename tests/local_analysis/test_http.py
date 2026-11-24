import asyncio
import json
import hashlib
import tempfile
import unittest
import uuid
from pathlib import Path
from local_analysis.app import create_app

async def call(app,method,path,body=None,headers=()):
    raw=json.dumps(body).encode() if body is not None else b''
    hdr=[(b'host',b'127.0.0.1:8769'),(b'content-type',b'application/json')]+[(k.encode(),v.encode()) for k,v in headers]
    scope={'type':'http','asgi':{'version':'3.0'},'http_version':'1.1','method':method,'scheme':'http','path':path,'raw_path':path.encode(),'query_string':b'','headers':hdr,'client':('127.0.0.1',1234),'server':('127.0.0.1',8769),'root_path':''}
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

class HttpTest(unittest.TestCase):
    def test_ready_position_requires_current_prepared_snapshot(self):
        from local_analysis.claims import ClaimCoordinator
        from local_analysis.run_routes import empty_draft
        from local_analysis.submission import AgentTarget

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            events = root/'archive'/'_события'
            events.mkdir(parents=True)
            message = {'message_id': 1, 'date': 1700000000, 'chat': {'id': -1}, 'text': 'synthetic'}
            (events/'1.json').write_text(json.dumps({'update': {'update_id': 1, 'message': message}}))
            instance = str(uuid.uuid4())
            origin = 'http://127.0.0.1:8769'
            app = create_app(root/'archive', root/'state.db', namespace=uuid.uuid4(), password='synthetic',
                             origin=origin, ledger_path=root/'ledger.db',
                             submission_target=AgentTarget('https://synthetic.invalid', instance, 'x'*48))
            store = app.state.store
            source = next(iter(app.state.archive.index().values()))
            cid, vid = source['chat_id'], source['id']
            tid, pid, revision = [str(uuid.uuid4()) for _ in range(3)]
            draft = empty_draft(pid, str(uuid.uuid4()), 'company')
            task = {'id': tid, 'chat_id': cid, 'revision': revision, 'state': 'needs_review',
                    'message_versions': [vid], 'file_versions': [], 'run_id': None}
            mapping = {'archive_chat_id': cid, 'target_chat_id': 1, 'target_name': 'the target', 'revision': 'map'}
            prepared = {'blocking': [], 'snapshot': {'task_revision': revision,
                        'target': {'instance_ref': instance, 'target_chat_id': 1, 'mapping_revision': 'map'},
                        'positions': [{'position_id': pid, 'draft_revision': draft['revision']}]}}
            with store.transaction() as db:
                db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)', (tid,cid,revision,task['state'],store.encode(task)))
                db.execute('INSERT INTO drafts VALUES (?,?,?)', (tid,pid,store.encode(draft)))
                db.execute('INSERT INTO membership VALUES (?,?,?,?)', (tid,source['message_id'],vid,source['sha256']))
                db.execute('INSERT INTO mappings VALUES (?,?,?)', (cid,store.encode(mapping),store.encode({'target_instance_ref':instance})))
            claims = ClaimCoordinator(store, root/'ledger.db')
            captured = claims.capture(tid, revision)
            with store.transaction() as db:
                db.execute('INSERT INTO claim_checks VALUES (?,?,?)', (tid,'current',store.encode(captured)))

            async def run():
                _, headers, _ = await call(app, 'POST', '/local/v1/login', {'password':'synthetic'}, [('origin', origin)])
                auth = [('cookie', headers[b'set-cookie'].decode().split(';')[0])]
                async def check(count, draft_state):
                    _, _, chats = await call(app, 'GET', '/local/v1/chats', headers=auth)
                    self.assertEqual(chats['items'][0]['ready_positions'], count)
                    _, _, detail = await call(app, 'GET', f'/local/v1/tasks/{tid}', headers=auth)
                    self.assertEqual(detail['positions'][0]['status'], draft_state)
                await check(0,'needs_review')
                with store.transaction() as db:
                    db.execute('INSERT INTO approved_snapshots VALUES (?,?,?)', (str(uuid.uuid4()),tid,store.encode(prepared)))
                await check(1,'ready')
                reply_path = events/'2.json'
                reply = {**message, 'message_id': 2, 'text': 'synthetic related message', 'reply_to_message': message}
                reply_path.write_text(json.dumps({'update': {'update_id': 2, 'message': reply}}))
                await check(0,'needs_review')
                reply_path.unlink()
                edit = {**message, 'edit_date': 1700000001, 'text': 'synthetic edit'}
                (events/'2.json').write_text(json.dumps({'update': {'update_id': 2, 'edited_message': edit}}))
                await check(0,'needs_review')
            asyncio.run(run())

    def test_auth_and_task_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); events=root/'archive'/'_события';events.mkdir(parents=True)
            (events/'1.json').write_text(json.dumps({'received_at':'2026-01-01T00:00:00+00:00','update':{'update_id':1,'message':{'message_id':3,'date':1700000000,'chat':{'id':2},'text':'synthetic'}}}))
            for number in (2,3,4):
                msg={'message_id':number+2,'date':1700000000+number,'chat':{'id':2},'text':f'synthetic {number}'}
                if number==2: msg['document']={'file_id':'synthetic','file_name':'a.pdf','mime_type':'application/pdf','file_size':4}
                (events/f'{number}.json').write_text(json.dumps({'received_at':'2026-01-01T00:00:00+00:00','update':{'update_id':number,'message':msg}}))
            (root/'archive'/'a.pdf').write_bytes(b'%PDF')
            states=root/'archive'/'_состояние'/'файлы';states.mkdir(parents=True)
            (states/'2.json').write_text(json.dumps({'state':'saved','path':'a.pdf','sha256':hashlib.sha256(b'%PDF').hexdigest(),'expected_size':4,'original_name':'a.pdf'}))
            target_instance=str(uuid.uuid4())
            hook=lambda target_id:{'id':target_id,'name':'Synthetic target','platform':'telegram','revision':'server-rev','instance_ref':target_instance}
            company_hook=lambda instance,cid:{'id':cid,'revision':'company-rev','name':'Synthetic A','inn':None,'kpp':None,'ogrn':None}
            search_calls=[]
            def search_hook(instance,inn,name,cursor,limit):
                search_calls.append((instance,inn,name,cursor,limit))
                return {'items':[{'company_id':7,'company_revision':'company-rev','name':'Synthetic A','inn':None,'inn_status':'missing','kpp':None,'ogrn':None}],'next_cursor':None}
            app=create_app(root/'archive',root/'state'/'local.db',namespace=str(uuid.uuid4()),password='synthetic',origin='http://127.0.0.1:8769',target_chats_hook=hook,company_lookup_hook=company_hook,company_search_hook=search_hook)
            async def run():
                status,_,_=await call(app,'GET','/local/v1/chats');self.assertEqual(status,401)
                status,_,_=await call(app,'POST','/local/v1/login',{'password':'synthetic'});self.assertEqual(status,403)
                status,headers,session=await call(app,'POST','/local/v1/login',{'password':'synthetic'},[('origin','http://127.0.0.1:8769')]);self.assertEqual(status,200)
                cookie=headers[b'set-cookie'].decode().split(';')[0]; auth=[('cookie',cookie),('origin','http://127.0.0.1:8769'),('x-csrf-token',session['csrf_token'])]
                status,_,chats=await call(app,'GET','/local/v1/chats',headers=auth);self.assertEqual(status,200)
                cid=chats['items'][0]['id']; status,_,messages=await call(app,'GET',f'/local/v1/chats/{cid}/messages',headers=auth);self.assertEqual(status,200)
                vid=messages['items'][0]['source_version_id']
                versions=[m['source_version_id'] for m in messages['items']]; pdf=next(m for m in messages['items'] if m['attachments']); file_id=pdf['attachments'][0]['version_id']
                request={'chat_id':cid,'title':None,'message_versions':versions,'file_versions':[file_id],'instruction_scope':{'kind':'selected_sources','source_version_ids':versions,'position_ids':[]},'kind':None,'source_rate':None,'final_rate':None,'markup_pp':None,'instruction':None}
                args=auth+[('idempotency-key','one')]
                a=await call(app,'POST','/local/v1/tasks',request,args); b=await call(app,'POST','/local/v1/tasks',request,args)
                self.assertEqual(a[0],200); self.assertEqual(a[2],b[2])
                draft={'expected_revision':a[2]['task']['revision'],'source_version_id':vid,'reason':None}
                c=await call(app,'POST',f"/local/v1/tasks/{a[2]['task']['id']}/drafts",draft,auth+[('idempotency-key','two')]); self.assertEqual(c[0],200)
                task_id=a[2]['task']['id']; draft_a=c[2]['draft']; rev=c[2]['task_revision']
                d=await call(app,'POST',f'/local/v1/tasks/{task_id}/drafts',{'expected_revision':rev,'source_version_id':vid,'reason':None},auth+[('idempotency-key','three')]); self.assertEqual(d[0],200)
                draft_b=d[2]['draft']; rev=d[2]['task_revision']
                patch={'expected_revision':draft_a['revision'],'changes':{'kind':'company','company':{'name':'Synthetic A'},'bank':{'bik':'123456789','account':'40700000000000000007'},'provenance':[]},'reason':None}
                p=await call(app,'PATCH',f"/local/v1/tasks/{task_id}/drafts/{draft_a['position_id']}",patch,auth+[('idempotency-key','patch-a')]); self.assertEqual(p[0],200); self.assertEqual(len(p[2]['decisions']),3)
                bad=dict(patch,expected_revision=None)
                rejected=await call(app,'PATCH',f"/local/v1/tasks/{task_id}/drafts/{draft_a['position_id']}",bad,auth+[('idempotency-key','bad-cas')]); self.assertEqual(rejected[0],422)
                read=await call(app,'GET',f'/local/v1/tasks/{task_id}',headers=auth);rev=read[2]['task']['revision']
                changes=[{'link_id':None,'expected_link_revision':None,'position_id':draft_a['position_id'],'source_version_id':vid,'attachment_version_id':None,'action':'confirm','basis':'user','reason':None,'role':'primary'}, {'link_id':None,'expected_link_revision':None,'position_id':draft_b['position_id'],'source_version_id':vid,'attachment_version_id':None,'action':'confirm','basis':'user','reason':None,'role':'primary'}]
                changes.append({'link_id':None,'expected_link_revision':None,'position_id':draft_a['position_id'],'source_version_id':pdf['source_version_id'],'attachment_version_id':None,'action':'confirm','basis':'user','reason':None,'role':'supporting'})
                changes.append({'link_id':None,'expected_link_revision':None,'position_id':draft_a['position_id'],'source_version_id':pdf['source_version_id'],'attachment_version_id':file_id,'action':'confirm','basis':'user','reason':None,'role':'company'})
                preview=await call(app,'POST',f'/local/v1/tasks/{task_id}/links/preview',{'expected_revision':rev,'changes':changes},auth+[('idempotency-key','preview')]); self.assertEqual(preview[0],200)
                apply={'expected_revision':rev,'preview_id':preview[2]['preview_id'],'preview_hash':preview[2]['preview_hash']}
                linked=await call(app,'POST',f'/local/v1/tasks/{task_id}/links/apply',apply,auth+[('idempotency-key','apply')]); self.assertEqual(linked[0],200); self.assertEqual(len(linked[2]['decisions']),4)
                repeated=await call(app,'POST',f'/local/v1/tasks/{task_id}/links/apply',apply,auth+[('idempotency-key','apply')]); self.assertEqual(linked[2],repeated[2])
                read=await call(app,'GET',f'/local/v1/tasks/{task_id}',headers=auth); self.assertEqual(len(read[2]['links']),4); self.assertEqual(read[2]['positions'][0]['card']['company']['name'],'Synthetic A')
                history=await call(app,'GET',f'/local/v1/tasks/{task_id}/links/history',headers=auth);self.assertEqual(len(history[2]['items']),4)
                read=await call(app,'GET',f'/local/v1/tasks/{task_id}',headers=auth); task_rev=read[2]['task']['revision']
                review=await call(app,'POST',f'/local/v1/tasks/{task_id}/files/{file_id}/review',{'position_id':draft_a['position_id'],'expected_revision':task_rev,'action':'reviewed'},auth+[('idempotency-key','review')]);self.assertEqual(review[0],200)
                read=await call(app,'GET',f'/local/v1/tasks/{task_id}',headers=auth);task_rev=read[2]['task']['revision']
                selected=await call(app,'POST',f'/local/v1/tasks/{task_id}/files/{file_id}/attachment',{'position_id':draft_a['position_id'],'expected_revision':task_rev,'action':'select'},auth+[('idempotency-key','attach')]);self.assertEqual(selected[0],200)
                read=await call(app,'GET',f'/local/v1/tasks/{task_id}',headers=auth);task_rev=read[2]['task']['revision']
                question_id=str(uuid.uuid4()); question={'id':question_id,'position_ids':[draft_b['position_id']],'text':'Synthetic question','state':'open','source_refs':[vid],'file_refs':[],'blocking':True}
                with app.state.store.transaction() as db:
                    db.execute('INSERT INTO questions VALUES (?,?,?)',(task_id,question_id,app.state.store.encode(question)))
                answer={'expected_revision':task_rev,'position_ids':[draft_b['position_id']],'action':'answer','reason':None}
                answered=await call(app,'POST',f'/local/v1/tasks/{task_id}/questions/{question_id}/transition',answer,auth+[('idempotency-key','answer')]);self.assertEqual(answered[0],200);self.assertFalse(answered[2]['question']['blocking'])
                reopen={'expected_revision':answered[2]['task_revision'],'position_ids':[draft_b['position_id']],'action':'reopen','reason':None}
                opened=await call(app,'POST',f'/local/v1/tasks/{task_id}/questions/{question_id}/transition',reopen,auth+[('idempotency-key','reopen')]);self.assertEqual(opened[0],200);self.assertFalse(opened[2]['question']['blocking']);self.assertIsNone(opened[2]['question']['blocking_issue'])
                history=await call(app,'GET',f'/local/v1/tasks/{task_id}/history',headers=auth);self.assertEqual(history[2]['items'][-1]['question_transition']['to_state'],'open')
                legacy_id=str(uuid.uuid4())
                with app.state.store.transaction() as db:
                    legacy=dict(question,id=legacy_id,state='answered',blocking=False)
                    db.execute('INSERT INTO questions VALUES (?,?,?)',(task_id,legacy_id,app.state.store.encode(legacy)))
                legacy_reopen={**reopen,'expected_revision':opened[2]['task_revision']}
                status,_,legacy_result=await call(app,'POST',f'/local/v1/tasks/{task_id}/questions/{legacy_id}/transition',legacy_reopen,auth+[('idempotency-key','reopen-legacy')])
                self.assertEqual(status,200)
                self.assertEqual(legacy_result['question']['state'],'open')
                self.assertIsNone(legacy_result['question']['blocking_issue'])
                mapping={'archive_chat_id':cid,'target_chat_id':42,'expected_revision':None,'reason':'Explicit choice'}
                mapped=await call(app,'POST','/local/v1/mappings',mapping,auth+[('idempotency-key','map')]);self.assertEqual(mapped[0],200)
                map_history=await call(app,'GET','/local/v1/mappings/history',headers=auth);self.assertEqual(map_history[2]['items'][0]['current']['target_instance_ref'],target_instance)
                mapping['expected_revision']='stale'; mapped=await call(app,'POST','/local/v1/mappings',mapping,auth+[('idempotency-key','map-stale')]);self.assertEqual(mapped[0],409)
                from local_analysis.claims import ClaimCoordinator
                from local_analysis.prepare_snapshot import build_snapshot
                with app.state.store.connect() as db:
                    current=app.state.store.task(db,task_id);saved_map=json.loads(db.execute('SELECT data FROM mappings WHERE chat_id=?',(cid,)).fetchone()[0])
                coordinator=ClaimCoordinator(app.state.store,root/'claim-ledger.db');capture=coordinator.capture(task_id,current['revision']);self.assertEqual(coordinator.apply(task_id,current['revision'],capture,lambda db,task:None)[1],'current')
                target={'label':'Synthetic','origin':'Synthetic','instance_ref':target_instance,'mapping_revision':saved_map['revision'],'archive_chat_id':cid,'target_chat_id':42}
                with app.state.store.transaction() as db:
                    result=build_snapshot(db,app.state.store,app.state.store.task(db,task_id),[draft_a['position_id']],target)
                self.assertEqual(result['snapshot']['positions'][0]['files'][0]['attach'],True)
                self.assertEqual(result['snapshot']['positions'][0]['enrichment']['company_resolution']['action'],'unresolved')
                self.assertIn('company_resolution_required',[x['code'] for x in result['blocking']]);self.assertNotIn('bank_unverified',[x['code'] for x in result['blocking']])
                draft_now=next(x for x in result['snapshot']['positions'] if x['position_id']==draft_a['position_id'])
                search={'expected_revision':draft_now['draft_revision'],'cursor':None,'limit':10}
                status,_,found=await call(app,'POST',f"/local/v1/tasks/{task_id}/drafts/{draft_a['position_id']}/existing-companies",search,auth)
                self.assertEqual(status,200);self.assertEqual(found['items'][0]['company_id'],7);self.assertEqual(search_calls,[(target_instance,None,'Synthetic A',None,10)])
                choice={'expected_revision':draft_now['draft_revision'],'changes':{'company':{'existing_id':7,'expected_version':'company-rev'},'provenance':[]},'reason':'Explicit selection'}
                status,_,chosen=await call(app,'PATCH',f"/local/v1/tasks/{task_id}/drafts/{draft_a['position_id']}",choice,auth+[('idempotency-key','company-choice')]);self.assertEqual(status,200)
                with app.state.store.connect() as db:current=app.state.store.task(db,task_id)
                capture=coordinator.capture(task_id,current['revision']);self.assertEqual(coordinator.apply(task_id,current['revision'],capture,lambda db,task:None)[1],'current')
                with app.state.store.transaction() as db:result=build_snapshot(db,app.state.store,app.state.store.task(db,task_id),[draft_a['position_id']],target)
                self.assertEqual(result['snapshot']['positions'][0]['enrichment']['company_resolution']['action'],'use_existing')
                # The INN is required (the incoming rate is not); without it the position is not ready.
                self.assertEqual([x['code'] for x in result['blocking']],['missing_inn'])  # unit-tested in test_required_fields
                self.assertEqual(result['blocking'][0]['code'],'missing_inn')
                # Preparation must preserve the draft exactly and block missing,
                # conflicting or negative totals before confirmation.
                with app.state.store.transaction() as db:
                    row = db.execute('SELECT data FROM drafts WHERE task_id=? AND id=?', (task_id, draft_a['position_id'])).fetchone()
                    original = row[0]
                    for source, markup, final, blocked in [('3.5','1','4.5',False), ('3.5','1',None,True), ('3.5','1','5',True), ('1','-2',None,True), (None,'1',None,False)]:
                        edited = json.loads(original)
                        edited['card']['terms'].update(source_rate=source, markup_pp=markup, final_rate=final)
                        db.execute('UPDATE drafts SET data=? WHERE task_id=? AND id=?', (json.dumps(edited), task_id, draft_a['position_id']))
                        prepared = build_snapshot(db, app.state.store, app.state.store.task(db,task_id), [draft_a['position_id']], target)
                        self.assertEqual('invalid_rates' in [x['code'] for x in prepared['blocking']], blocked)
                        self.assertEqual(prepared['snapshot']['positions'][0]['card']['terms']['final_rate'], final)
                    # The send confirms the files it lists: a selected file without a "viewed" mark is attached, not blocked.
                    db.execute("UPDATE file_uses SET human_review='unreviewed' WHERE task_id=? AND position_id=?", (task_id, draft_a['position_id']))
                    prepared = build_snapshot(db, app.state.store, app.state.store.task(db,task_id), [draft_a['position_id']], target)
                    self.assertNotIn('file_unreviewed', [x['code'] for x in prepared['blocking']])
                    self.assertEqual(prepared['snapshot']['positions'][0]['files'][0]['attach'], True)
                    # A DaData check is sent only for this exact draft revision; otherwise it is a warning and stays local.
                    draft_revision = json.loads(original)['revision']
                    for freshness, bound, kept in [('current', draft_revision, True), ('stale', draft_revision, False), ('current', 'older-revision', False)]:
                        edited = json.loads(original)
                        edited['dadata_assessment'] = {'kind': 'dadata_assessment', 'position_revision': bound, 'status': 'match'}
                        edited['dadata_assessment_freshness'] = freshness
                        db.execute('UPDATE drafts SET data=? WHERE task_id=? AND id=?', (json.dumps(edited), task_id, draft_a['position_id']))
                        prepared = build_snapshot(db, app.state.store, app.state.store.task(db,task_id), [draft_a['position_id']], target)
                        sent = prepared['snapshot']['positions'][0]['enrichment']['dadata_assessment']
                        self.assertEqual(sent is not None, kept)
                        self.assertNotIn('dadata_stale', [x['code'] for x in prepared['blocking']])
                        self.assertEqual([x['code'] for x in prepared['warnings']], [] if kept else ['dadata_stale'])
                        if not kept: self.assertFalse(prepared['warnings'][0]['blocking'])
                    db.execute('UPDATE drafts SET data=? WHERE task_id=? AND id=?', (original,task_id,draft_a['position_id']))
                revision = json.loads(original)['revision']
                clear = {'expected_revision':revision,'changes':{'terms':{'source_rate':None,'markup_pp':None,'final_rate':None},'provenance':[]},'reason':'Очищено оператором'}
                status,_,cleared = await call(app,'PATCH',f"/local/v1/tasks/{task_id}/drafts/{draft_a['position_id']}",clear,auth+[('idempotency-key','clear-null-rates')])
                self.assertEqual(status,200)
                self.assertEqual([d['subject']['outcome'] for d in cleared['decisions']],['clear']*3)
                status,_,reloaded = await call(app,'GET',f'/local/v1/tasks/{task_id}',headers=auth)
                self.assertEqual(status,200)
                loaded = next(x for x in reloaded['positions'] if x['position_id']==draft_a['position_id'])
                self.assertEqual({e['field'] for e in loaded['card']['provenance'] if e['value'] is None and e['source']['type']=='user'}, {'terms.source_rate','terms.markup_pp','terms.final_rate'})
                return c
            asyncio.run(run())

class RunTest(unittest.TestCase):
    def test_successful_analysis_does_not_apply_contradictory_ocr(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / 'archive'
            events = archive / '_события'; events.mkdir(parents=True)
            files = archive / '_состояние' / 'файлы'; files.mkdir(parents=True)
            content = b'%PDF-1.4\nSynthetic invalid extraction fixture'
            digest = hashlib.sha256(content).hexdigest()
            (archive / 'test.pdf').write_bytes(content)
            (files / '1.json').write_text(json.dumps({'state':'saved','path':'test.pdf','sha256':digest,
                'expected_size':len(content),'original_name':'test.pdf'}))
            (events / '1.json').write_text(json.dumps({'update': {'update_id':1,'message': {
                'message_id':1,'date':1700000000,'chat':{'id':2},'document':{'file_id':'synthetic',
                'file_name':'test.pdf','mime_type':'application/pdf','file_size':len(content)},
            }}}))
            def hook(context, readers, cancellation, *, validate_snapshot):
                metadata = {key:context[key] for key in ('task_id','run_id','task_revision')}
                fid = next(iter(readers))
                doc = {'kind':'ocr_document','file_version_id':fid,'sha256':digest,'mime_type':'application/pdf',
                       'status':'failed','total_pages':2,'pages':[{'page_number':1,'text_layer_state':'present',
                       'ocr_state':'failed','coverage':'unknown','text_layer':'Synthetic text',
                       'ocr_text':None,'issues':['coverage_unknown','ocr_failed']}],'issues':['ocr_failed']}
                raw_source = context['message_versions'][0]['source_version_id']
                response = {'schema_version':3,'task_id':context['task_id'],'task_revision':context['task_revision'],
                    'reply':'synthetic','positions':[{'position_id':None,'draft_ref':'x','kind':'company',
                    'fields':[],'source_ids':[raw_source],'file_ids':[fid]}],'questions':[]}
                return {**metadata,'outcome':'completed','analysis_result':{**metadata,'response':response},
                        'extraction_results':[{**metadata,'file_version_id':fid,'outcome':'completed','document':doc}]}
            origin = 'http://127.0.0.1:8769'
            app = create_app(archive, root/'local.db', namespace=uuid.uuid4(), password='synthetic', origin=origin,
                             analysis_hook=hook, ledger_path=root/'ledger.db')
            async def run():
                _, headers, session = await call(app,'POST','/local/v1/login',{'password':'synthetic'},[('origin',origin)])
                auth = [('cookie',headers[b'set-cookie'].decode().split(';')[0]),('origin',origin),
                        ('x-csrf-token',session['csrf_token'])]
                _, _, chats = await call(app,'GET','/local/v1/chats',headers=auth)
                chat_id = chats['items'][0]['id']
                _, _, messages = await call(app,'GET',f'/local/v1/chats/{chat_id}/messages',headers=auth)
                message = messages['items'][0]; ids = [message['source_version_id']]
                body={'chat_id':chat_id,'title':None,'message_versions':ids,'file_versions':[message['attachments'][0]['version_id']],
                    'instruction_scope':{'kind':'selected_sources','source_version_ids':ids,'position_ids':[]},
                    'kind':None,'source_rate':None,'final_rate':None,'markup_pp':None,'instruction':None}
                code, _, created = await call(app,'POST','/local/v1/tasks',body,auth+[('idempotency-key','create')])
                self.assertEqual(code,200,created)
                task = created['task']; path = f"/local/v1/tasks/{task['id']}"
                code, _, started = await call(app,'POST',path+'/analysis',{'expected_revision':task['revision']},
                                              auth+[('idempotency-key','analysis')])
                self.assertEqual(code,200,started)
                for _ in range(100):
                    _, _, state = await call(app,'GET',path+'/analysis/'+started['run_id'],headers=auth)
                    if state['state'] not in ('queued','running'): break
                    await asyncio.sleep(.01)
                self.assertEqual((state['state'],state['application']),('failed','not_applied'))
                self.assertEqual(state['files'][0]['state'],'partial')
                _, _, detail = await call(app,'GET',path,headers=auth)
                self.assertEqual(detail['positions'],[])
                self.assertEqual(detail['ocr_documents'][0]['status'],'partial')
            asyncio.run(run())

    def test_synthetic_run_creates_two_review_drafts_under_claim(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);events=root/'archive'/'_события';events.mkdir(parents=True)
            (events/'1.json').write_text(json.dumps({'received_at':'2026-01-01T00:00:00+00:00','update':{'update_id':1,'message':{'message_id':3,'date':1700000000,'chat':{'id':2},'text':'synthetic'}}}))
            def hook(context,readers,cancellation,*,validate_snapshot):
                assert validate_snapshot(context)
                source=context['message_versions'][0]['source_version_id']
                if context['dialogue']:
                    position=context['selected_positions'][0]['position_id'];dialog=context['dialogue'][0]
                    assert dialog['position_ids']==[position]
                    claim={'name':'terms.subject','value':'synthetic reply','source_type':'unknown','reference_id':None,'excerpt':None,'page':None,'uncertain':True,'dialogue_ids':[dialog['dialogue_id']]}
                    positions=[{'position_id':position,'draft_ref':'existing-b','kind':'company','fields':[claim],'source_ids':[source],'file_ids':[]}];questions=[]
                else:
                    positions=[{'position_id':None,'draft_ref':label,'kind':'company','fields':[],'source_ids':[source],'file_ids':[]} for label in ('a','b')];questions=[{'text':'Synthetic?','position_ids':[],'draft_refs':['b'],'source_ids':[source],'file_ids':[]}]
                response={'schema_version':3,'task_id':context['task_id'],'task_revision':context['task_revision'],'reply':'synthetic','positions':positions,'questions':questions}
                return {'task_id':context['task_id'],'run_id':context['run_id'],'task_revision':context['task_revision'],'outcome':'completed','extraction_results':[],'analysis_result':{'response':response}}
            app=create_app(root/'archive',root/'state'/'local.db',namespace=str(uuid.uuid4()),password='synthetic',origin='http://127.0.0.1:8769',analysis_hook=hook,ledger_path=root/'collector-ledger.db')
            async def run():
                _,headers,session=await call(app,'POST','/local/v1/login',{'password':'synthetic'},[('origin','http://127.0.0.1:8769')]);cookie=headers[b'set-cookie'].decode().split(';')[0];auth=[('cookie',cookie),('origin','http://127.0.0.1:8769'),('x-csrf-token',session['csrf_token'])]
                _,_,chats=await call(app,'GET','/local/v1/chats',headers=auth);cid=chats['items'][0]['id']
                _,_,messages=await call(app,'GET',f'/local/v1/chats/{cid}/messages',headers=auth);vid=messages['items'][0]['source_version_id']
                body={'chat_id':cid,'title':None,'message_versions':[vid],'file_versions':[],'instruction_scope':{'kind':'selected_sources','source_version_ids':[vid],'position_ids':[]},'kind':None,'source_rate':None,'final_rate':None,'markup_pp':None,'instruction':None}
                _,_,created=await call(app,'POST','/local/v1/tasks',body,auth+[('idempotency-key','create')]);task=created['task'];path=f"/local/v1/tasks/{task['id']}/analysis"
                status,_,started=await call(app,'POST',path,{'expected_revision':task['revision']},auth+[('idempotency-key','run')]);self.assertEqual(status,200)
                for _ in range(100):
                    _,_,state=await call(app,'GET',path+'/'+started['run_id'],headers=auth)
                    if state['state'] in ('completed','failed'): break
                    await asyncio.sleep(.01)
                self.assertEqual((state['state'],state['application']),('completed','applied'))
                _,_,detail=await call(app,'GET',f"/local/v1/tasks/{task['id']}",headers=auth)
                self.assertEqual(len(detail['positions']),2);self.assertEqual(len(detail['questions']),3)
                model_question=next(q for q in detail['questions'] if q['text']=='Synthetic?')
                self.assertEqual(model_question['position_ids'],[detail['positions'][1]['position_id']]);self.assertFalse(model_question['blocking'])
                self.assertEqual(len([q for q in detail['questions'] if q['blocking']]),2)
                position=detail['positions'][1]['position_id'];question=model_question['id']
                message={'expected_revision':detail['task']['revision'],'text':'Synthetic follow-up','position_ids':[position],'question_ids':[question]}
                status,_,sent=await call(app,'POST',f"/local/v1/tasks/{task['id']}/messages",message,auth+[('idempotency-key','dialog')]);self.assertEqual(status,200);self.assertIsNotNone(sent['run_id'])
                for _ in range(100):
                    _,_,state=await call(app,'GET',path+'/'+sent['run_id'],headers=auth)
                    if state['state'] in ('completed','failed'):break
                    await asyncio.sleep(.01)
                self.assertEqual((state['state'],state['application']),('completed','applied'))
                _,_,detail=await call(app,'GET',f"/local/v1/tasks/{task['id']}",headers=auth)
                by_id={p['position_id']:p for p in detail['positions']};self.assertEqual(len(by_id[position]['raw_claims']),1);self.assertEqual(next(q for q in detail['questions'] if q['id']==question)['state'],'open')
                _,_,dialog=await call(app,'GET',f"/local/v1/tasks/{task['id']}/messages",headers=auth);self.assertEqual([x['role'] for x in dialog['items']],['agent','user','agent'])
            asyncio.run(run())

    def test_cancel_inflight_run_does_not_apply(self):
        import threading
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);events=root/'archive'/'_события';events.mkdir(parents=True)
            (events/'1.json').write_text(json.dumps({'received_at':'2026-01-01T00:00:00+00:00','update':{'update_id':1,'message':{'message_id':3,'date':1700000000,'chat':{'id':2},'text':'synthetic'}}}))
            entered=threading.Event();release=threading.Event()
            def hook(context,readers,cancellation,*,validate_snapshot):
                entered.set();release.wait(3)
                source=context['message_versions'][0]['source_version_id']
                response={'schema_version':3,'task_id':context['task_id'],'task_revision':context['task_revision'],'reply':'synthetic','positions':[{'position_id':None,'draft_ref':'x','kind':'company','fields':[],'source_ids':[source],'file_ids':[]}], 'questions':[]}
                return {'task_id':context['task_id'],'run_id':context['run_id'],'task_revision':context['task_revision'],'outcome':'completed','extraction_results':[],'analysis_result':{'response':response}}
            app=create_app(root/'archive',root/'state'/'local.db',namespace=str(uuid.uuid4()),password='synthetic',origin='http://127.0.0.1:8769',analysis_hook=hook,ledger_path=root/'ledger.db')
            async def run():
                _,headers,session=await call(app,'POST','/local/v1/login',{'password':'synthetic'},[('origin','http://127.0.0.1:8769')]);cookie=headers[b'set-cookie'].decode().split(';')[0];auth=[('cookie',cookie),('origin','http://127.0.0.1:8769'),('x-csrf-token',session['csrf_token'])]
                _,_,chats=await call(app,'GET','/local/v1/chats',headers=auth);cid=chats['items'][0]['id'];_,_,messages=await call(app,'GET',f'/local/v1/chats/{cid}/messages',headers=auth);vid=messages['items'][0]['source_version_id']
                body={'chat_id':cid,'title':None,'message_versions':[vid],'file_versions':[],'instruction_scope':{'kind':'selected_sources','source_version_ids':[vid],'position_ids':[]},'kind':None,'source_rate':None,'final_rate':None,'markup_pp':None,'instruction':None}
                _,_,created=await call(app,'POST','/local/v1/tasks',body,auth+[('idempotency-key','create')]);task=created['task'];path=f"/local/v1/tasks/{task['id']}/analysis"
                _,_,started=await call(app,'POST',path,{'expected_revision':task['revision']},auth+[('idempotency-key','run')]);self.assertTrue(await asyncio.to_thread(entered.wait,2))
                _,_,cancelled=await call(app,'POST',path+'/'+started['run_id']+'/cancel',{'expected_revision':task['revision']},auth+[('idempotency-key','cancel')]);self.assertEqual(cancelled['state'],'cancel_requested');release.set()
                for _ in range(100):
                    _,_,state=await call(app,'GET',path+'/'+started['run_id'],headers=auth)
                    if state['state']=='cancelled': break
                    await asyncio.sleep(.01)
                self.assertEqual((state['state'],state['application']),('cancelled','not_applied'))
                _,_,detail=await call(app,'GET',f"/local/v1/tasks/{task['id']}",headers=auth);self.assertEqual(detail['positions'],[])
            asyncio.run(run())
