"""Durable injected analysis runs; provider is never enabled implicitly."""
import datetime as dt
import hashlib
import io
import json
import threading
import uuid
from fastapi import Request
from .claims import ClaimCoordinator
from .routes import ident, timestamp, require, exact, task_event, read_page
from .store import Fault

EXTRACTION_ERRORS = {
    code: code for code in (
        'file_missing', 'encrypted_file', 'file_too_large', 'page_limit', 'pixel_limit',
        'time_limit', 'memory_limit', 'budget_exceeded', 'timeout', 'render_failed',
        'incomplete_read', 'resource_limit',
    )
}
EXTRACTION_ERRORS.update(
    unsupported='unsupported_format', corrupt='file_corrupt', integrity_mismatch='hash_mismatch',
)
MODEL_ERRORS = {
    code: code for code in (
        'rate_limited', 'timeout', 'invalid_response', 'incomplete_response',
        'invalid_references', 'authentication', 'forbidden', 'resource_limit',
    )
}
MODEL_ERRORS.update(network='network_error', upstream='provider_unavailable')


def public_run_error(error, expected_stage):
    if isinstance(error, dict) and error.get('stage') == expected_stage:
        code = error.get('code')
        if isinstance(code, str):
            if expected_stage == 'extraction':
                if code == 'ocr_failed':
                    return {'stage': 'ocr', 'code': 'ocr_engine_error'}
                return {'stage': 'extraction', 'code': EXTRACTION_ERRORS.get(code, 'internal_error')}
            return {'stage': 'openrouter', 'code': MODEL_ERRORS.get(code, 'internal_error')}
    stage = 'extraction' if expected_stage == 'extraction' else 'orchestration'
    return {'stage': stage, 'code': 'internal_error'}


def extraction_complete(item, doc):
    """Technical completion requires all known pages and their required OCR operations."""
    if not isinstance(doc, dict) or doc.get('status') != 'complete': return False
    total = doc.get('total_pages'); pages = doc.get('pages')
    if doc.get('mime_type') not in ('application/pdf','image/png','image/jpeg'): return False
    if doc.get('mime_type') != 'application/pdf' and total != 1: return False
    if type(total) is not int or total < 1 or not isinstance(pages, list) or len(pages) != total: return False
    numbers = list(range(1, total + 1))
    if [p.get('page_number') for p in pages if isinstance(p, dict)] != numbers: return False
    if any(p.get('ocr_state') != 'complete' or p.get('text_layer_state') not in ('present','empty','not_applicable') or any(issue != 'coverage_unknown' for issue in p.get('issues',[])) for p in pages): return False
    if any(issue != 'coverage_unknown' for issue in doc.get('issues',[])): return False
    if item.get('ocr_required_page_numbers') != numbers: return False
    for key in ('prepared_pages', 'page_ocr_evidence'):
        entries=item.get(key)
        if not isinstance(entries,list) or [p.get('page_number') for p in entries if isinstance(p,dict)] != numbers: return False
        if any(p.get('file_version_id') != doc.get('file_version_id') for p in entries): return False
    for page in item['prepared_pages']:
        content=page.get('content')
        if not isinstance(content,bytes) or page.get('size_bytes') != len(content) or page.get('sha256') != hashlib.sha256(content).hexdigest(): return False
    return True


def record_failure(db, store, task_id, run_id, public, detail, debug):
    """Keep why an analysis failed: server log, private event with the raw reply, and a note for the operator.

    The public run error stays {stage, code}; the reason travels as a dialogue note so that the screen
    explains the failure without a contract change. The raw reply stays in the local state only.
    """
    import logging
    logging.getLogger('local_analysis').warning('analysis failed: run=%s code=%s detail=%s', run_id, public.get('code'), detail)
    debug = debug or {}
    db.execute('INSERT INTO events(task_id,kind,data) VALUES (?,?,?)', (task_id, 'analysis_failure', store.encode({
        'run_id': run_id, 'code': public.get('code'), 'detail': detail, 'http_status': debug.get('http_status'),
        'content': str(debug.get('content') or '')[:20000], 'at': timestamp()})))
    message = {'id': ident(), 'role': 'agent', 'created_at': timestamp(), 'position_ids': [], 'question_ids': [],
               'text': 'Разбор не завершён: ' + detail + '. Исходные сообщения не изменены; можно запустить разбор заново или добавить заявку вручную.'}
    db.execute('INSERT INTO dialogue VALUES (?,?,?)', (message['id'], task_id, store.encode(message)))


def empty_draft(position_id, revision, kind):
    company={k:None for k in ('existing_id','expected_version','name','inn','confirmation_kind','confirmation_source','kpp','ogrn')};company['inn_status']='missing'
    terms={k:None for k in ('source_rate','source_rate_original','markup_pp','final_rate','subject','payment_purpose','delivery_original','delivery_days_min','delivery_days_max','delivery_day_type','vat_condition','company_vat','restrictions','amount','minimum','currency','color','conditions')};terms['groups']=[]
    card={'kind':kind,'company':company,'bank':{'bik':None,'account':None,'check':'unchecked','decision':None},'terms':terms,'invoice':None,'provenance':[],'issues':[],'group_items':[]}
    return {'position_id':position_id,'revision':revision,'card':card,'client_text':None,'status':'needs_review','company_identity':{'kind':'company_identity','name':None,'inn':None,'kpp':None,'ogrn':None},'dadata_assessment':None,'raw_claims':[],'prior_card_decision':None,'prior_card_review_required':False,'prior_card_scope':None,'prior_card_review_reason':None,'dadata_assessment_freshness':'not_applicable'}


class Cancellation(threading.Event):
    def is_requested(self): return self.is_set()

def register_runs(app,store,archive,mutation,analysis_hook,ledger_path):
    if getattr(archive, 'source', 'telegram') == 'whatsapp':
        from .whatsapp_claims import WhatsAppClaimCoordinator, ledger_factory
        make_coordinator = lambda: WhatsAppClaimCoordinator(store, archive, ledger_path, ledger_factory)
    else:
        make_coordinator = lambda: ClaimCoordinator(store, ledger_path)
    coordinator=make_coordinator() if analysis_hook is not None and ledger_path else None
    preview_coordinator=coordinator or (make_coordinator() if ledger_path else None)
    lock=threading.Lock(); active={}
    # A process restart never repeats a potentially paid call.
    with store.transaction() as db:
        for row in db.execute('SELECT id,data FROM runs'):
            run=json.loads(row['data'])
            if run['state'] in ('queued','running','cancel_requested'):
                run['state']='interrupted';run['application']='not_applied';run['provider_state']='not_sent' if run['provider_state']=='not_sent' else 'unknown';run['error']={'stage':'orchestration','code':'internal_error'};run['updated_at']=timestamp()
                for f in run['files']:
                    if f['state'] in ('pending','processing'): f['state']='interrupted'; f['error']={'stage':'extraction','code':'internal_error'}
                run['ocr_result_revision']=store.revision()
                db.execute('UPDATE runs SET data=? WHERE id=?',(store.encode(run),row['id']))
                taskrow=db.execute('SELECT data FROM tasks WHERE id=?',(run['task_id'],)).fetchone()
                if taskrow:
                    task=json.loads(taskrow[0])
                    if task['run_id']==row['id'] and task['state']=='analyzing': task['state']='failed';store.save_task(db,task)

    if coordinator:
        with store.connect() as db:
            outstanding=[r[0] for r in db.execute("SELECT task_id FROM claim_checks WHERE state IN ('pending','unknown','release_unknown')")]
        for task_id in outstanding:
            try: coordinator.recheck(task_id)
            except Exception: pass

    def context(db,task,run_id,index,dialogue=None,scope_ids=None,question_ids=None):
        messages=[]; files=[]; readers={}
        for vid in task['message_versions']:
            v=index[vid]
            if getattr(archive, 'source', 'telegram') == 'whatsapp':
                messages.append({'source_version_id':vid,'text':v['text'],'author':v['author_name'] or v['author_id'],'sent_at':v['sent_at']})
            else:
                m=v['message'];author=m.get('sender_chat') or m.get('from') or {};name=author.get('title') or ' '.join(filter(None,[author.get('first_name'),author.get('last_name')])) or None
                messages.append({'source_version_id':vid,'text':m.get('text',m.get('caption')),'author':name,'sent_at':dt.datetime.fromtimestamp(m['date'],dt.timezone.utc).isoformat()})
            f=v.get('file')
            if f and f['version_id'] in task['file_versions']:
                files.append({'file_version_id':f['version_id'],'source_version_id':vid,'availability':'available','sha256':f['sha256'],'mime_type':f['mime'],'size_bytes':f['size']})
                readers[f['version_id']]=f.get('_path')
        require({x['file_version_id'] for x in files}==set(task['file_versions']),'snapshot_changed',409)
        selected=[]; questions=[]; manual_values=[]
        chosen=scope_ids if scope_ids is not None else (task['instruction_scope']['position_ids'] if task['instruction_scope']['kind']=='selected_positions' else [])
        if chosen:
            for pid in chosen:
                row=db.execute('SELECT data FROM drafts WHERE task_id=? AND id=?',(task['id'],pid)).fetchone(); require(bool(row))
                draft=json.loads(row[0]); links=[json.loads(r[0]) for r in db.execute('SELECT data FROM links WHERE task_id=?',(task['id'],))]; links=[x for x in links if x['position_id']==pid and x['decision']=='confirm']
                selected.append({'position_id':pid,'position_revision':draft['revision'],'kind':draft['card']['kind'],'summary':store.encode(draft['card']),'source_ids':list(dict.fromkeys(x['source_version_id'] for x in links)),'file_ids':list(dict.fromkeys(x['attachment_version_id'] for x in links if x['attachment_version_id']))})
            selected_ids={x['position_id'] for x in selected}
            heads={}
            for row in db.execute('SELECT position_id,subject_key,data FROM decisions WHERE task_id=? ORDER BY rowid',(task['id'],)):
                if row['position_id'] in selected_ids: heads[(row['position_id'],row['subject_key'])]=json.loads(row['data'])
            for decision in heads.values():
                subject=decision['subject']
                if subject['type']=='field': manual_values.append({'position_id':decision['position_id'],'field':subject['field'],'value':subject['value'],'decision_id':decision['decision_id'],'item_id':subject['item_id']})
            questions=[json.loads(r[0]) for r in db.execute('SELECT data FROM questions WHERE task_id=?',(task['id'],))]; questions=[q for q in questions if (question_ids is None and (not q['position_ids'] or set(q['position_ids'])<=selected_ids)) or (question_ids is not None and q['id'] in question_ids)]
        if question_ids is not None and not chosen:
            questions=[json.loads(r[0]) for r in db.execute('SELECT data FROM questions WHERE task_id=?',(task['id'],)) if json.loads(r[0])['id'] in question_ids]
        return {'task_id':task['id'],'run_id':run_id,'task_revision':task['revision'],'message_versions':messages,'file_versions':files,'parameters':{k:task[k] for k in ('kind','source_rate','final_rate','markup_pp','instruction','instruction_scope')},'dialogue':dialogue or [],'manual_values':manual_values,'selected_positions':selected,'questions':questions},readers

    allowed_claims={'company.name','company.inn','company.kpp','company.ogrn','bank.bik','bank.account','terms.source_rate','terms.source_rate_original','terms.final_rate','terms.markup_pp','terms.subject','terms.payment_purpose','terms.delivery_original','terms.delivery_days_min','terms.delivery_days_max','terms.delivery_day_type','terms.vat_condition','terms.company_vat','terms.color','terms.conditions','terms.restrictions','terms.amount','terms.minimum','terms.currency','terms.groups','invoice.number','invoice.date','invoice.due_date','invoice.amount','invoice.currency','invoice.subject','invoice.vat','invoice.description'}

    def apply_response(db,task,run_id,result):
        from web_core import product_groups
        known_groups=set(product_groups())
        row=db.execute('SELECT data,context FROM runs WHERE id=? AND task_id=?',(run_id,task['id'])).fetchone(); require(bool(row),'not_found',404)
        run=json.loads(row['data']); ctx=json.loads(row['context'])
        ocr_rows=db.execute('SELECT ocr_documents FROM runs WHERE id=?',(run_id,)).fetchone()
        ocr_pages={d['file_version_id']:{page.get('page_number') for page in d.get('pages',[]) if isinstance(page,dict)} for d in json.loads(ocr_rows[0])}
        if run['state']=='cancel_requested': raise Fault(422,'cancelled')
        require(run['state']=='running','blocked')
        response=result.get('analysis_result',{}).get('response'); require(isinstance(response,dict) and set(response)=={'schema_version','task_id','task_revision','reply','positions','questions'})
        require(response['schema_version']==3 and response['task_id']==task['id'] and response['task_revision']==ctx['task_revision'])
        require(isinstance(response['positions'],list) and len(response['positions'])<=100 and isinstance(response['questions'],list) and len(response['questions'])<=100)
        sources={x['source_version_id'] for x in ctx['message_versions']}; files={x['file_version_id'] for x in ctx['file_versions']}; selected={x['position_id']:x['position_revision'] for x in ctx['selected_positions']}; mapping={}; positions=[]; used_positions=set()
        for item in response['positions']:
            exact(item,['position_id','draft_ref','kind','fields','source_ids','file_ids'])
            require(item['kind'] in ('company','invoice',None) and isinstance(item['fields'],list) and len(item['fields'])<=100 and isinstance(item['source_ids'],list) and isinstance(item['file_ids'],list) and all(isinstance(x,str) for x in item['source_ids']+item['file_ids']))
            require(len(item['source_ids'])==len(set(item['source_ids'])) and len(item['file_ids'])==len(set(item['file_ids'])) and set(item['source_ids'])<=sources and set(item['file_ids'])<=files)
            pid=item['position_id']; draft_ref=item['draft_ref']
            require(isinstance(draft_ref,str) and 0<len(draft_ref)<=128 and draft_ref not in mapping)
            if pid is None:
                pid=ident();draft=empty_draft(pid,store.revision(),item['kind'])
                from .prior_cards import current_scope
                from .recovery import record_origin
                draft['prior_card_scope']=current_scope(db,task['chat_id'])
            else:
                require(pid in selected and pid not in used_positions); current=db.execute('SELECT data FROM drafts WHERE task_id=? AND id=?',(task['id'],pid)).fetchone();require(bool(current));draft=json.loads(current[0]);require(draft['revision']==selected[pid],'stale_revision',409)
                require(draft['status'] not in ('already_accounted','submitting','saved','partial','unknown'),'blocked')
            mapping[draft_ref]=pid
            require(pid not in used_positions); used_positions.add(pid)
            for claim in item['fields']:
                exact(claim,['name','value','source_type','reference_id','excerpt','page','uncertain','dialogue_ids'])
                # A product group outside the dictionary is dropped, not fatal: groups are suggestions only.
                if claim['name']=='terms.groups' and claim['value'] not in known_groups: continue
                require(claim['name'] in allowed_claims and (claim['value'] is None or isinstance(claim['value'],str) and len(claim['value'])<=16384) and (claim['excerpt'] is None or isinstance(claim['excerpt'],str) and len(claim['excerpt'])<=16384) and isinstance(claim['uncertain'],bool) and isinstance(claim['dialogue_ids'],list) and len(claim['dialogue_ids'])==len(set(claim['dialogue_ids'])))
                for dialogue_id in claim['dialogue_ids']:
                    require(any(d['dialogue_id']==dialogue_id and d['role']=='user' and pid in d['position_ids'] for d in ctx['dialogue']))
                if claim['source_type']=='message': require(claim['reference_id'] in item['source_ids'])
                elif claim['source_type']=='file': require(claim['reference_id'] in item['file_ids'] and isinstance(claim['page'],int) and not isinstance(claim['page'],bool) and claim['page'] in ocr_pages.get(claim['reference_id'],set()))
                elif claim['source_type']=='user':
                    require(pid in selected and any(x['decision_id']==claim['reference_id'] and x['position_id']==pid and x['field']==claim['name'] and x['value']==claim['value'] for x in ctx['manual_values']))
                else: require(claim['source_type']=='unknown' and claim['reference_id'] is None)
                draft['raw_claims'].append(claim)
            # Model references are candidates only. Preserve earlier candidates across runs.
            previous=db.execute('SELECT data FROM position_candidates WHERE task_id=? AND position_id=?',(task['id'],pid)).fetchone()
            candidates=json.loads(previous[0]) if previous else {'sources':[], 'files':{}, 'unknown': item['position_id'] is not None}
            if not item['source_ids'] and not item['file_ids']: candidates['unknown']=True
            origins = candidates.setdefault('model_origins', {'sources': [], 'files': []})
            # This response explicitly proposes these references, even if an
            # earlier candidate had an unknown or manual origin.
            origins['sources'].extend(sid for sid in item['source_ids'] if sid not in origins['sources'])
            origins['files'].extend(fid for fid in item['file_ids'] if fid not in origins['files'])
            candidates['sources']=list(dict.fromkeys(candidates['sources']+item['source_ids']))
            parents={f['file_version_id']:f['source_version_id'] for f in ctx['file_versions']}
            candidates['files'].update({fid:parents[fid] for fid in item['file_ids']})
            if item['position_id'] is None:
                record_origin(db,task['id'],pid,item['kind'],draft['prior_card_scope'],{key:candidates[key] for key in ('sources','files','unknown') if key in candidates})
            db.execute('INSERT INTO position_candidates VALUES (?,?,?) ON CONFLICT(task_id,position_id) DO UPDATE SET data=excluded.data',(task['id'],pid,store.encode(candidates)))
            draft['revision']=store.revision(); draft['status']='needs_review'
            db.execute('INSERT INTO drafts VALUES (?,?,?) ON CONFLICT(task_id,id) DO UPDATE SET data=excluded.data',(task['id'],pid,store.encode(draft)));positions.append(pid)
            from .question_checks import ensure_bank_question
            ensure_bank_question(db,store,task['id'],draft)
        for q in response['questions']:
            exact(q,['text','position_ids','draft_refs','source_ids','file_ids'])
            require(isinstance(q['text'],str) and bool(q['text']) and len(q['text'])<=50000)
            for key in ('position_ids','draft_refs','source_ids','file_ids'):
                require(isinstance(q[key],list) and len(q[key])<=100 and all(isinstance(x,str) for x in q[key]) and len(q[key])==len(set(q[key])))
            require(set(q['position_ids'])<=set(selected) and set(q['draft_refs'])<=set(mapping) and set(q['source_ids'])<=sources and set(q['file_ids'])<=files)
            targets=list(dict.fromkeys(q['position_ids']+[mapping[x] for x in q['draft_refs']]))
            for pid in targets or [None]:
                question={'id':ident(),'position_ids':[pid] if pid else [],'text':q['text'],'state':'open','source_refs':q['source_ids'],'file_refs':q['file_ids'],'blocking':False}
                db.execute('INSERT INTO questions VALUES (?,?,?)',(task['id'],question['id'],store.encode(question)))
        require(isinstance(response['reply'],str) and len(response['reply'])<=50000)
        message={'id':ident(),'role':'agent','text':response['reply'],'created_at':timestamp(),'position_ids':positions,'question_ids':[]}
        db.execute('INSERT INTO dialogue VALUES (?,?,?)',(message['id'],task['id'],store.encode(message)))
        task['revision']=store.revision();task['state']='needs_review';store.save_task(db,task)
        run['state']='completed';run['application']='applied';run['provider_state']='response_received';run['freshness']='current';run['updated_at']=timestamp()
        db.execute('UPDATE runs SET data=?,applied_revision=? WHERE id=?',(store.encode(run),task['revision'],run_id))
        task_event(db,store,task,'analysis_applied',positions,None,[])
        return positions

    def update_run(db,run):
        run['updated_at']=timestamp();db.execute('UPDATE runs SET data=? WHERE id=?',(store.encode(run),run['run_id']))

    def worker(task_id,run_id,cancel):
        try:
            with store.transaction() as db:
                row=db.execute('SELECT * FROM runs WHERE id=? AND task_id=?',(run_id,task_id)).fetchone();require(bool(row),'not_found',404)
                run=json.loads(row['data']);ctx=json.loads(row['context']);snapshot=json.loads(row['snapshot'])
                if run['state']=='cancel_requested':
                    run['state']='cancelled';run['application']='not_applied'
                    for f in run['files']:
                        if f['state'] in ('pending','processing'): f['state']='cancelled';f['error']=None
                    run['ocr_result_revision']=store.revision();update_run(db,run);return
                require(run['state']=='queued','blocked');run['state']='running';run['provider_state']='unknown';update_run(db,run)
            def fresh(_context):
                try: return coordinator.capture(task_id,ctx['task_revision'])==snapshot and not cancel.is_set()
                except Exception: return False
            index=archive.index(); by_id={v['file']['version_id']:v['file'] for v in index.values() if v.get('file') and v['id'] in [x['source_version_id'] for x in ctx['message_versions']]}
            readers={}
            for entry in ctx['file_versions']:
                f=by_id.get(entry['file_version_id']);require(f and f['received']=='saved' and f['sha256']==entry['sha256'],'snapshot_changed',409)
                if getattr(archive, 'source', 'telegram') == 'whatsapp':
                    readers[entry['file_version_id']] = archive.open_file(entry['file_version_id'], entry['sha256'])
                else:
                    with open(f['_path'],'rb') as file: readers[entry['file_version_id']]=io.BytesIO(file.read(20*1024*1024+1))
            result=analysis_hook(ctx,readers,cancel,validate_snapshot=fresh)
            require(isinstance(result,dict) and result.get('task_id')==task_id and result.get('run_id')==run_id and result.get('task_revision')==ctx['task_revision'])
            with store.transaction() as db:
                row=db.execute('SELECT data FROM runs WHERE id=?',(run_id,)).fetchone();run=json.loads(row[0])
                if run['state']=='cancel_requested' or result.get('outcome')=='cancelled':
                    run['state']='cancelled';run['application']='not_applied'
                    for f in run['files']:
                        if f['state'] in ('pending','processing'): f['state']='cancelled';f['error']=None
                    run['ocr_result_revision']=store.revision();update_run(db,run);return
                extracts=result.get('extraction_results',[]);require(isinstance(extracts,list))
                documents=[]; statuses={x['file_version_id']:x for x in run['files']}; seen=set()
                run_error = None
                for item in extracts:
                    fid=item.get('file_version_id');require(fid in statuses and fid not in seen and item.get('task_id')==task_id and item.get('run_id')==run_id and item.get('task_revision')==ctx['task_revision']);seen.add(fid)
                    doc=item.get('document')
                    if doc is not None:
                        expected=next(x for x in ctx['file_versions'] if x['file_version_id']==fid)
                        require(isinstance(doc,dict) and doc.get('file_version_id')==fid and doc.get('sha256')==expected['sha256'] and isinstance(doc.get('pages'),list) and len(doc['pages'])<=100)
                        documents.append(doc)
                    status=statuses[fid]
                    document_state = doc.get('status') if doc is not None else None
                    if document_state == 'not_attempted' and not doc['pages']:
                        status.update(state='not_attempted', error={'stage':'extraction','code':'file_missing'})
                    elif item.get('outcome') == 'completed' and extraction_complete(item, doc):
                        status.update(state='complete', error=None)
                    else:
                        error = public_run_error(item.get('error'), 'extraction')
                        status.update(state='partial' if doc and doc.get('pages') else 'failed', error=error)
                        if doc is not None: doc['status'] = status['state']
                        run_error = run_error or error
                exhausted = result.get('reason') == 'budget_exceeded'
                for fid,status in statuses.items():
                    if fid not in seen:
                        status.update(state='not_attempted', error={'stage':'extraction','code':'budget_exceeded' if exhausted else 'internal_error'})
                verified_extraction = all(status['state'] == 'complete' for status in statuses.values())
                may_apply = result.get('outcome') == 'completed' and verified_extraction
                if not may_apply:
                    model = result.get('analysis_result')
                    if isinstance(model, dict):
                        require(all(model.get(key) == ctx[key] for key in ('task_id','run_id','task_revision')))
                        run_error = public_run_error(model.get('error'), 'analysis') if model.get('error') else run_error
                        if model.get('error') and model['error'].get('detail'):
                            record_failure(db, store, task_id, run_id, run_error, model['error']['detail'], model.get('debug'))
                        if model.get('error') is None or run_error and run_error['code'] in ('authentication','forbidden','rate_limited','provider_unavailable'):
                            run['provider_state'] = 'response_received'
                    else:
                        run['provider_state'] = 'not_sent'
                    run['state'] = 'failed'
                    run['application'] = 'not_applied'
                    run['freshness'] = 'unknown'
                    run['error'] = run_error or (
                        {'stage':'extraction','code':'budget_exceeded'} if exhausted else
                        {'stage':'orchestration','code':'internal_error'}
                    )
                run['ocr_result_revision']=store.revision();db.execute('UPDATE runs SET ocr_documents=? WHERE id=?',(store.encode(documents),run_id));update_run(db,run)
            if not may_apply: return
            _,post=coordinator.apply(task_id,ctx['task_revision'],snapshot,lambda db,task:apply_response(db,task,run_id,result))
            if post!='current':
                with store.transaction() as db:
                    row=db.execute('SELECT data FROM runs WHERE id=?',(run_id,)).fetchone();run=json.loads(row[0]);run['freshness']='stale' if post=='stale' else 'unknown';update_run(db,run)
        except Exception as exc:
            with store.transaction() as db:
                row=db.execute('SELECT data FROM runs WHERE id=? AND task_id=?',(run_id,task_id)).fetchone()
                if row:
                    run=json.loads(row[0])
                    if run['state'] not in ('completed','cancelled'):
                        cancelled=run['state']=='cancel_requested' or cancel.is_set()
                        run['state']='cancelled' if cancelled else 'failed';run['application']='not_applied';run['freshness']='stale' if isinstance(exc,Fault) and exc.code in ('stale_revision','snapshot_changed') else 'unknown';run['error']=None if cancelled else {'stage':'orchestration','code':'internal_error'}
                        for f in run['files']:
                            if f['state'] in ('pending','processing'):
                                f['state']='cancelled' if cancelled else 'not_attempted';f['error']=None if cancelled else {'stage':'extraction','code':'internal_error'}
                        run['ocr_result_revision']=store.revision();update_run(db,run)
        finally:
            with store.transaction() as db:
                row=db.execute('SELECT data FROM runs WHERE id=? AND task_id=?',(run_id,task_id)).fetchone()
                if row:
                    final=json.loads(row[0]);task=store.task(db,task_id)
                    if task['run_id']==run_id and task['state']=='analyzing' and final['state'] in ('failed','cancelled','interrupted'):
                        task['state']='failed' if final['state']!='cancelled' else 'needs_review';store.save_task(db,task)
            with lock: active.pop(run_id,None)

    def create_run(db,task,dialogue=None,scope_ids=None,question_ids=None):
        if coordinator is None: raise Fault(503,'agent_unavailable')
        require(task['state'] not in ('queued','analyzing','completed','deferred'),'blocked')
        check=db.execute('SELECT state FROM claim_checks WHERE task_id=?',(task['id'],)).fetchone()
        require(not check or check['state'] not in ('pending','unknown','release_unknown'),'blocked')
        components=coordinator._capture(db,task)
        snapshot={'task_revision':task['revision'],'components':[{'members':[list(k) for k in members],'fingerprint':fp} for members,fp in components]}
        run_id=ident();ctx,_=context(db,task,run_id,archive.index(),dialogue,scope_ids,question_ids);stamp=timestamp()
        run={'schema_version':3,'task_id':task['id'],'run_id':run_id,'task_revision':task['revision'],'state':'queued','freshness':'current','application':'pending','provider_state':'not_sent','created_at':stamp,'updated_at':stamp,'files':[{'file_version_id':f['file_version_id'],'state':'pending','error':None} for f in ctx['file_versions']],'error':None,'ocr_result_revision':store.revision()}
        db.execute('INSERT INTO runs VALUES (?,?,?,?,?,?,?)',(run_id,task['id'],store.encode(run),store.encode(ctx),store.encode(snapshot),'[]',None))
        task['run_id']=run_id;task['state']='analyzing';store.save_task(db,task)
        return run_id

    def schedule(task_id,run_id):
        if not run_id: return
        with lock:
            if run_id not in active:
                with store.connect() as db:
                    row=db.execute('SELECT data FROM runs WHERE id=?',(run_id,)).fetchone();state=json.loads(row[0])['state'] if row else None
                if state=='queued':
                    cancel=Cancellation();active[run_id]=cancel
                    threading.Thread(target=worker,args=(task_id,run_id,cancel),daemon=True).start()

    @app.get('/local/v2/tasks/{task_id}/claim-composition')
    @app.get('/local/v1/tasks/{task_id}/claim-composition')
    def claim_composition(request:Request,task_id:str):
        if (request.url.path.startswith('/local/v2/') != (getattr(archive, 'source', 'telegram') == 'whatsapp')): raise Fault(404,'not_found')
        query=request.query_params
        require(set(query.keys()) <= {'source_version_id','cursor','limit'} and all(len(query.getlist(key)) == 1 for key in query.keys()))
        source=query.get('source_version_id'); cursor=query.get('cursor'); raw_limit=query.get('limit','50')
        try:
            uuid.UUID(source)
            limit=int(raw_limit)
            if str(limit)!=raw_limit or not 1<=limit<=100 or (cursor is not None and (not cursor or len(cursor)>2048)): raise ValueError()
        except (ValueError,TypeError,AttributeError): raise Fault(422,'invalid_input')
        if preview_coordinator is None: raise Fault(503,'archive_unavailable')
        return preview_coordinator.preview(task_id,source,cursor,limit)

    @app.post('/local/v1/tasks/{task_id}/analysis')
    async def start_analysis(request:Request,task_id:str):
        def action(db,b):
            exact(b,['expected_revision']);task=store.task(db,task_id,b['expected_revision'])
            run_id=create_run(db,task)
            return 200,{'schema_version':3,'run_id':run_id,'state':'queued'}
        response=await mutation(request,action)
        if response.status_code==200: schedule(task_id,json.loads(response.body)['run_id'])
        return response

    @app.post('/local/v1/tasks/{task_id}/messages')
    async def dialog_message(request:Request,task_id:str):
        def action(db,b):
            exact(b,['expected_revision','text','position_ids','question_ids']);task=store.task(db,task_id,b['expected_revision'])
            require(task['state'] not in ('queued','analyzing','completed','deferred'),'blocked')
            require(isinstance(b['text'],str) and bool(b['text'].strip()) and len(b['text'])<=50000)
            for key in ('position_ids','question_ids'):
                arr=b[key];require(isinstance(arr,list) and len(arr)<=100 and all(isinstance(x,str) for x in arr) and len(arr)==len(set(arr)))
            for pid in b['position_ids']:
                require(bool(db.execute('SELECT 1 FROM drafts WHERE task_id=? AND id=?',(task_id,pid)).fetchone()),'not_found',404)
            for qid in b['question_ids']:
                row=db.execute('SELECT data FROM questions WHERE task_id=? AND id=?',(task_id,qid)).fetchone();require(bool(row),'not_found',404)
                q=json.loads(row[0]);require(set(q['position_ids'])<=set(b['position_ids']))
            message={'id':ident(),'role':'user','text':b['text'],'created_at':timestamp(),'position_ids':b['position_ids'],'question_ids':b['question_ids']}
            db.execute('INSERT INTO dialogue VALUES (?,?,?)',(message['id'],task_id,store.encode(message)))
            task['revision']=store.revision();store.save_task(db,task)
            # With no provider, preserve the user message without pretending it was sent.
            run_id=None
            if coordinator is not None:
                d={'dialogue_id':message['id'],'role':'user','text':message['text'],'position_ids':message['position_ids'],'question_ids':message['question_ids']}
                run_id=create_run(db,task,[d],b['position_ids'],b['question_ids'])
            return 200,{'schema_version':3,'message_id':message['id'],'task_revision':task['revision'],'run_id':run_id}
        response=await mutation(request,action)
        if response.status_code==200: schedule(task_id,json.loads(response.body)['run_id'])
        return response

    @app.get('/local/v1/tasks/{task_id}/messages')
    def dialog_history(task_id:str, request:Request):
        with store.connect() as db:
            store.task(db,task_id)
            items, cursor = read_page(db,store,request,['dialogue',task_id],
                'SELECT rowid,data FROM dialogue WHERE task_id=? ORDER BY rowid',(task_id,))
            return {'schema_version':3,'items':items,'next_cursor':cursor}

    @app.get('/local/v1/tasks/{task_id}/analysis-failure/{run_id}')
    def analysis_failure(task_id:str,run_id:str):
        # An extension outside the v3 schema: why a run failed and what the model answered, kept locally.
        with store.connect() as db:
            store.task(db,task_id)
            for row in db.execute("SELECT data FROM events WHERE task_id=? AND kind='analysis_failure' ORDER BY id DESC",(task_id,)):
                item=json.loads(row[0])
                if item.get('run_id')==run_id:
                    return {'schema_version':3,'failure':{k:item.get(k) for k in ('run_id','at','code','detail','http_status','content')}}
        return {'schema_version':3,'failure':None}

    @app.get('/local/v1/tasks/{task_id}/analysis/{run_id}')
    def get_run(task_id:str,run_id:str):
        with store.connect() as db:
            task=store.task(db,task_id);row=db.execute('SELECT * FROM runs WHERE task_id=? AND id=?',(task_id,run_id)).fetchone()
            if not row: raise Fault(404,'not_found')
            run=json.loads(row['data']);saved=json.loads(row['snapshot']);applied=row['applied_revision']
        try:
            expected=applied if run['application']=='applied' else run['task_revision']
            if task['revision']!=expected: run['freshness']='stale'
            else:
                current=coordinator.capture(task_id,expected) if coordinator else None
                # Successful own application changes only task revision, not components.
                run['freshness']='unknown' if current is None else ('current' if current['components']==saved['components'] else 'stale')
                if applied and coordinator.recheck(task_id)!='current': run['freshness']='unknown'
        except Fault as exc: run['freshness']='stale' if exc.code in ('snapshot_changed','stale_revision') else 'unknown'
        except Exception: run['freshness']='unknown'
        return run

    @app.post('/local/v1/tasks/{task_id}/analysis/{run_id}/cancel')
    async def cancel_run(request:Request,task_id:str,run_id:str):
        def action(db,b):
            exact(b,['expected_revision']);store.task(db,task_id,b['expected_revision']);row=db.execute('SELECT data FROM runs WHERE task_id=? AND id=?',(task_id,run_id)).fetchone()
            if not row: raise Fault(404,'not_found')
            run=json.loads(row[0])
            if run['state'] in ('queued','running'): run['state']='cancel_requested';update_run(db,run)
            return 200,{'schema_version':3,'state':run['state']}
        response=await mutation(request,action)
        if response.status_code==200:
            with lock:
                if run_id in active: active[run_id].set()
        return response
