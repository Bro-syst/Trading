"""Operator-owned edits: immutable decisions, explicit links and target mapping."""
import asyncio
import hashlib
import base64
import hmac
import secrets
import copy
import json
import re
import uuid
from datetime import datetime, timezone
from fastapi import Request
from .store import Fault


def ident(): return str(uuid.uuid4())
def timestamp(): return datetime.now(timezone.utc).isoformat()
def require(test, code='invalid_input', status=422):
    if not test: raise Fault(status,code)
def exact(obj, names): require(isinstance(obj,dict) and set(obj)==set(names))
def row_data(db, table, task_id, item_id):
    row = db.execute(f'SELECT data FROM {table} WHERE task_id=? AND id=?',(task_id,item_id)).fetchone()
    if not row: raise Fault(404,'not_found')
    return json.loads(row[0])

def save_decision(db, store, task_id, draft, subject, reason):
    # The subject key intentionally excludes role/value: a changed answer supersedes it.
    typ=subject['type']
    if typ=='field': subject_key=[typ,subject['field'],subject['item_id']]
    elif typ=='source_link': subject_key=[typ,subject['source_version_id']]
    else: subject_key=[typ,subject['source_version_id'],subject['attachment_version_id']]
    skey=store.encode(subject_key)
    previous=db.execute('SELECT id FROM decisions WHERE task_id=? AND position_id=? AND subject_key=? ORDER BY rowid DESC LIMIT 1',(task_id,draft['position_id'],skey)).fetchone()
    decision={'decision_id':ident(),'position_id':draft['position_id'],'draft_revision':draft['revision'],'actor_ref':'local-operator','decided_at':timestamp(),'reason':reason,'supersedes':previous[0] if previous else None,'subject':subject}
    db.execute('INSERT INTO decisions VALUES (?,?,?,?,?)',(decision['decision_id'],task_id,draft['position_id'],skey,store.encode(decision)))
    return decision

def task_event(db,store,task,action,positions,reason,decisions,extra=None):
    event={'id':ident(),'task_revision':task['revision'],'occurred_at':timestamp(),'action':action,'position_ids':positions,'message_ids':[],'reason':reason,'decisions':decisions}
    if extra: event.update(extra)
    db.execute('INSERT INTO events(task_id,kind,data) VALUES (?,?,?)',(task['id'],action,store.encode(event)))

def verify_source(db, archive, task, source_id, file_id=None, *, with_record=False):
    require(source_id in task['message_versions'])
    index=archive.index(); version=index.get(source_id)
    saved=db.execute('SELECT source_hash FROM membership WHERE task_id=? AND version_id=?',(task['id'],source_id)).fetchone()
    require(version is not None and version['current'] and saved and saved[0]==version['sha256'],'snapshot_changed',409)
    if file_id is not None:
        f=version.get('file'); require(file_id in task['file_versions'] and f and f['version_id']==file_id and f['received']=='saved','snapshot_changed',409)
        return f
    return version if with_record else None


def verify_link_change(db, archive, task, change):
    if change['action'] != 'unlink':
        return verify_source(db, archive, task, change['source_version_id'], change['attachment_version_id'])
    # Removing an existing link neither reads nor attaches changed archive bytes.
    # Its historic identity is proved by the link CAS and the recorded decision.
    link = row_data(db, 'links', task['id'], change['link_id'])
    require(link['revision'] == change['expected_link_revision'], 'stale_revision', 409)
    require(all(link[key] == change[key] for key in ('position_id', 'source_version_id', 'attachment_version_id')))
    if link['attachment_version_id'] is None:
        return None
    record = db.execute('SELECT data FROM decisions WHERE id=? AND task_id=? AND position_id=?',
                        (link['decision_id'], task['id'], link['position_id'])).fetchone()
    subject = json.loads(record[0])['subject'] if record else {}
    require(subject.get('type') == 'document_link' and subject.get('attachment_version_id') == link['attachment_version_id']
            and subject.get('source_version_id') == link['source_version_id'] and subject.get('sha256'), 'blocked')
    return {'sha256': subject['sha256']}

# Cursors authenticate scope and a snapshot fingerprint, and survive a process restart.
def page_key(store):
    with store.transaction() as db:
        db.execute("INSERT OR IGNORE INTO metadata VALUES ('read_cursor_key',?)", (secrets.token_hex(32),))
        return bytes.fromhex(db.execute("SELECT value FROM metadata WHERE key='read_cursor_key'").fetchone()[0])

def read_page(db, store, request, scope, sql, params, *, state_filter=False):
    query = dict(request.query_params)
    limit_text = query.get('limit', '50')
    require(bool(re.fullmatch(r'[1-9][0-9]{0,2}', limit_text)) and int(limit_text) <= 100)
    limit = int(limit_text)
    state = query.get('state') if state_filter else None
    if state_filter and state is not None:
        require(state in ('draft','queued','analyzing','needs_review','ready','deferred','completed','failed'))
    key = bytes.fromhex(db.execute("SELECT value FROM metadata WHERE key='read_cursor_key'").fetchone()[0])
    scope = [*scope, limit, state]
    cursor = query.get('cursor')
    after, upper, expected = 0, None, None
    if cursor is not None:
        try:
            if not 1 <= len(cursor) <= 1024: raise ValueError()
            raw = base64.b64decode(cursor, altchars=b'-_', validate=True)
            payload, signature = raw.rsplit(b'.', 1)
            if not hmac.compare_digest(signature, hmac.new(key, payload, hashlib.sha256).hexdigest().encode()): raise ValueError()
            data = json.loads(payload)
            if set(data) != {'scope','after','upper','fingerprint'} or data['scope'] != scope: raise ValueError()
            after, upper, expected = data['after'], data['upper'], data['fingerprint']
            if type(after) is not int or type(upper) is not int or not 0 < after <= upper or not isinstance(expected,str): raise ValueError()
        except (ValueError, TypeError, KeyError, UnicodeError):
            raise Fault(422,'invalid_input') from None
    # A read transaction ensures the fingerprint and page come from one snapshot.
    db.execute('BEGIN')
    try:
        rows = db.execute(sql, params)
        digest = hashlib.sha256(); items = []; used = 2048; last = None; more = False; max_id = 0
        for row in rows:
            rid, value = row[0], row[1]
            if upper is not None and rid > upper: continue
            max_id = max(max_id, rid)
            item = json.loads(value)
            if state_filter and state is not None and item.get('state') != state: continue
            digest.update(store.encode([rid,item]).encode('utf-8')); digest.update(b'\n')
            if rid <= after: continue
            size = len(store.encode(item).encode('utf-8')) + 2
            if len(items) >= limit or used + size > 1_000_000:
                if last is None: raise Fault(422,'result_too_large')
                more = True; continue
            if not more:
                items.append(item); used += size; last = rid
        fingerprint = digest.hexdigest()
        if expected is not None and fingerprint != expected: raise Fault(409,'snapshot_changed')
        if not more: return items, None
        data = {'scope':scope,'after':last,'upper':upper if upper is not None else max_id,'fingerprint':fingerprint}
        payload = store.encode(data).encode('utf-8')
        signature = hmac.new(key,payload,hashlib.sha256).hexdigest().encode()
        return items, base64.urlsafe_b64encode(payload+b'.'+signature).decode('ascii')
    finally:
        db.rollback()

def register(app,store,archive,mutation,target_chats_hook=None,company_lookup_hook=None,company_search_hook=None,body_parser=None,target_client=None):
    page_key(store)
    @app.get('/local/v1/requests-export')
    def requests_export(request:Request):
        from .requests_export import export_day, parse_interval
        query=request.query_params
        try: start,end,zone=parse_interval(query.get('from'),query.get('to'),query.get('offset'))
        except ValueError: raise Fault(400,'invalid_input')
        with store.connect() as db:
            return {'schema_version':3, **export_day(db,archive,start,end,zone)}

    @app.get('/local/v1/product-groups')
    def product_groups():
        from web_core import product_groups as load_groups, product_group_keywords
        return {'schema_version':3,'items':load_groups(),'keywords':product_group_keywords()}

    @app.post('/local/v1/tasks/{task_id}/links/preview')
    async def links_preview(request:Request,task_id:str):
        def action(db,b):
            exact(b,['expected_revision','changes']); task=store.task(db,task_id,b['expected_revision']); changes=b['changes']
            require(isinstance(changes,list) and 0<len(changes)<=100)
            seen=set(); positions=[]
            for c in changes:
                exact(c,['link_id','expected_link_revision','position_id','source_version_id','attachment_version_id','action','basis','reason','role'])
                require(c['action'] in ('confirm','reject','unknown','unlink') and c['basis']=='user')
                require(c['reason'] is None or isinstance(c['reason'],str) and len(c['reason'])<=4096)
                if c['action'] in ('reject','unlink'): require(bool(c['reason'] and c['reason'].strip()))
                source,file_id=c['source_version_id'],c['attachment_version_id']
                require(c['role'] in (('primary','supporting') if file_id is None else ('company','invoice','supporting')))
                draft = row_data(db,'drafts',task_id,c['position_id'])
                require(draft['status'] not in ('submitting','saved','partial','unknown','already_accounted'), 'blocked')
                if c['action'] == 'unlink':
                    require(isinstance(c['link_id'], str))
                verify_link_change(db, archive, task, c)
                subject=(c['position_id'],source,file_id); require(subject not in seen); seen.add(subject)
                old=db.execute('SELECT data FROM links WHERE task_id=? AND id=?',(task_id,c['link_id'])).fetchone() if c['link_id'] else None
                if c['link_id']:
                    require(bool(old),'not_found',404); old=json.loads(old[0])
                    require(old['revision']==c['expected_link_revision'],'stale_revision',409)
                    require((old['position_id'],old['source_version_id'],old['attachment_version_id'])==subject)
                else:
                    require(c['expected_link_revision'] is None and c['action']!='unlink')
                    for row in db.execute('SELECT data FROM links WHERE task_id=?',(task_id,)):
                        link=json.loads(row[0]); require((link['position_id'],link['source_version_id'],link['attachment_version_id'])!=subject)
                if c['position_id'] not in positions: positions.append(c['position_id'])
            payload={'task_id':task_id,'revision':task['revision'],'changes':changes}
            digest=hashlib.sha256(store.encode(payload).encode()).hexdigest(); pid=ident()
            db.execute('INSERT INTO previews VALUES (?,?,?,?,?)',(pid,task_id,task['revision'],digest,store.encode(payload)))
            return 200,{'schema_version':3,'preview_id':pid,'preview_hash':digest,'affected_positions':positions,'warnings':[]}
        return await mutation(request,action)

    @app.post('/local/v1/tasks/{task_id}/links/apply')
    async def links_apply(request:Request,task_id:str):
        def action(db,b):
            exact(b,['expected_revision','preview_id','preview_hash']); task=store.task(db,task_id,b['expected_revision'])
            row=db.execute('SELECT * FROM previews WHERE id=? AND task_id=?',(b['preview_id'],task_id)).fetchone()
            require(bool(row),'not_found',404); require(row['hash']==b['preview_hash'] and row['revision']==task['revision'],'snapshot_changed',409)
            changes=json.loads(row['data'])['changes']; decisions=[]; touched={}
            # First validate every member so any failure leaves the entire group unchanged.
            for c in changes:
                file = verify_link_change(db, archive, task, c)
                draft=row_data(db,'drafts',task_id,c['position_id']); touched[c['position_id']]=draft
                require(draft['status'] not in ('submitting','saved','partial','unknown','already_accounted'), 'blocked')
                if c['link_id']:
                    old=row_data(db,'links',task_id,c['link_id']); require(old['revision']==c['expected_link_revision'],'stale_revision',409)
                if file is not None: require(file['sha256'] is not None,'snapshot_changed',409)
            # Calculate the final state before mutating; only one confirmed primary per position.
            final=[json.loads(r[0]) for r in db.execute('SELECT data FROM links WHERE task_id=?',(task_id,))]
            for c in changes:
                final=[link for link in final if link['link_id']!=c['link_id']]
                if c['action']!='unlink': final.append({'link_id':c['link_id'] or ident(),'position_id':c['position_id'],'decision':c['action'],'role':c['role']})
            for position in touched:
                require(sum(link['position_id']==position and link['decision']=='confirm' and link['role']=='primary' for link in final)<=1,'blocked')
            new_task_revision=store.revision();changed_context=set()
            for c in changes:
                before=row_data(db,'links',task_id,c['link_id']) if c['link_id'] else None
                if before is None or c['action']=='unlink' or before['decision']!=c['action'] or before['role']!=c['role'] or before['basis']!=c['basis']: changed_context.add(c['position_id'])
                draft=touched[c['position_id']]; file=verify_link_change(db, archive, task, c)
                subject={'type':'document_link' if file else 'source_link','source_version_id':c['source_version_id'],'role':c['role'],'outcome':c['action']}
                if file: subject.update(attachment_version_id=c['attachment_version_id'],sha256=file['sha256'])
                decision=save_decision(db,store,task_id,draft,subject,c['reason']); decisions.append(decision)
                link=None
                if c['action']=='unlink': db.execute('DELETE FROM links WHERE task_id=? AND id=?',(task_id,c['link_id']))
                else:
                    link={'link_id':c['link_id'] or ident(),'revision':store.revision(),'position_id':c['position_id'],'source_version_id':c['source_version_id'],'attachment_version_id':c['attachment_version_id'],'basis':'user','decision':c['action'],'reason':c['reason'],'decision_id':decision['decision_id'],'role':c['role']}
                    db.execute('INSERT INTO links VALUES (?,?,?) ON CONFLICT(task_id,id) DO UPDATE SET data=excluded.data',(task_id,link['link_id'],store.encode(link)))
                if c['attachment_version_id'] is not None and c['action']!='confirm':
                    db.execute("UPDATE file_uses SET attachment='not_selected' WHERE task_id=? AND position_id=? AND file_version_id=?",(task_id,c['position_id'],c['attachment_version_id']))
                event={'id':ident(),'task_revision':new_task_revision,'occurred_at':timestamp(),'action':c['action'],'before':before,'after':link,'reason':c['reason'],'decisions':[decision]}
                db.execute('INSERT INTO link_events(task_id,data) VALUES (?,?)',(task_id,store.encode(event)))
            for draft in touched.values():
                if draft['position_id'] in changed_context:
                    from .prior_cards import invalidate_separate
                    invalidate_separate(draft)
                draft['revision']=store.revision()
                if draft['status'] in ('ready','checked'): draft['status']='needs_review'
                db.execute('UPDATE drafts SET data=? WHERE task_id=? AND id=?',(store.encode(draft),task_id,draft['position_id']))
            task['revision']=new_task_revision; store.save_task(db,task); task_event(db,store,task,'links_apply',list(touched),None,decisions)
            return 200,{'schema_version':3,'task_revision':task['revision'],'decisions':decisions}
        return await mutation(request,action)

    @app.patch('/local/v1/tasks/{task_id}/drafts/{position_id}')
    async def patch_draft(request:Request,task_id:str,position_id:str):
        def action(db,b):
            exact(b,['expected_revision','changes','reason']); task=store.task(db,task_id)
            draft=row_data(db,'drafts',task_id,position_id)
            original_card=copy.deepcopy(draft['card'])
            require(isinstance(b['expected_revision'],str) and bool(b['expected_revision']))
            require(draft['revision']==b['expected_revision'],'stale_revision',409)
            require(draft['status'] not in ('already_accounted','submitting','saved','partial','unknown'),'blocked')
            reason=b['reason']; require(reason is None or isinstance(reason,str) and 0<len(reason)<=4096)
            changes=b['changes']; require(isinstance(changes,dict) and bool(changes))
            require(set(changes) <= {'kind','request_type','company','bank','terms','invoice','client_text','provenance','group_items'})
            if set(changes)-{'client_text','request_type'}: require('provenance' in changes and isinstance(changes['provenance'],list))
            # Request type: receive or send a payment. Kept beside the card, so the server snapshot is unchanged.
            if 'request_type' in changes: require(changes['request_type'] in ('receive_payment','send_payment'))
            allowed={'company':{'name','inn','kpp','ogrn','existing_id','expected_version'},'bank':{'bik','account','decision'},'terms':{'source_rate','source_rate_original','markup_pp','final_rate','subject','payment_purpose','delivery_original','delivery_days_min','delivery_days_max','delivery_day_type','vat_condition','company_vat','restrictions','amount','minimum','currency','color','conditions','groups'},'invoice':{'number','date','due_date','amount','currency','subject','vat','description','link_reason'}}
            pending=[]
            group_change=None
            company_choice=None
            bank_has_decision = isinstance(changes.get('bank'), dict) and 'decision' in changes['bank']
            if bank_has_decision:
                # A review applies to already-saved digits; never combine it with edits.
                require(set(changes['bank']) == {'decision'} and isinstance(reason, str) and bool(reason.strip()))
            bank_decision = changes['bank']['decision'] if bank_has_decision else None
            has_groups=isinstance(changes.get('terms'),dict) and 'groups' in changes['terms']
            require(has_groups == ('group_items' in changes))
            if has_groups:
                from web_core import product_groups
                names=changes['terms']['groups']; items=changes['group_items']
                allowed_groups=set(product_groups())
                require(isinstance(names,list) and isinstance(items,list) and len(names)==len(items)
                        and all(isinstance(value,str) and value in allowed_groups for value in names)
                        and len(names)==len(set(names)) and len(items)<=100)
                for item in items:
                    require(isinstance(item,dict) and set(item)=={'item_id','value'} and isinstance(item['item_id'],str))
                    try: require(str(uuid.UUID(item['item_id']))==item['item_id'])
                    except (ValueError,AttributeError): require(False)
                ids=[item['item_id'] for item in items]; values=[item['value'] for item in items]
                require(len(set(ids))==len(ids) and len(set(values))==len(values) and set(values)==set(names))
                old={item['item_id']:item for item in draft['card']['group_items']}
                require(all(item['value']==old[item['item_id']]['value'] for item in items if item['item_id'] in old))
                historic=set()
                for row in db.execute('SELECT data FROM decisions WHERE task_id=? AND position_id=?',(task_id,position_id)):
                    subject=json.loads(row[0])['subject']
                    if subject['type']=='field' and subject['field']=='terms.groups': historic.add(subject['item_id'])
                require(all(item['item_id'] in old or item['item_id'] not in historic for item in items))
                # UUID for each added element is allocated by the local service.
                fresh=[{'item_id':ident(),'value':item['value']} if item['item_id'] not in old else item for item in items]
                group_change=(old,fresh)

            if 'company' in changes: require(isinstance(changes['company'],dict))
            if 'company' in changes and (set(changes['company']) & {'existing_id','expected_version'}):
                c=changes['company'];require('existing_id' in c and 'expected_version' in c and isinstance(reason,str) and bool(reason.strip()))
                if c['existing_id'] is None: require(c['expected_version'] is None)
                else: require(type(c['existing_id']) is int and c['existing_id']>0 and isinstance(c['expected_version'],str) and bool(c['expected_version']))
                company_choice=(c['existing_id'],c['expected_version'])
            if 'kind' in changes: require(changes['kind'] in ('company','invoice'))
            if 'invoice' in changes:
                invoice=changes['invoice']; require(isinstance(invoice,dict) and isinstance(invoice.get('link_reason'),str) and bool(invoice['link_reason'].strip()))
                if draft['card']['invoice'] is None:
                    draft['card']['invoice']={k:None for k in ('existing_id','expected_version','number','date','due_date','amount','currency','subject','vat','description')}
                draft['card']['invoice']['link_reason']=invoice['link_reason']
            for group in ('company','bank','terms','invoice'):
                if group not in changes: continue
                obj=changes[group]; require(isinstance(obj,dict) and bool(obj) and set(obj)<=allowed[group])
                for field,value in obj.items():
                    if (group=='bank' and field=='decision') or (group=='invoice' and field=='link_reason') or (group=='company' and field in ('existing_id','expected_version')) or (group=='terms' and field=='groups'): continue
                    require(value is None or isinstance(value,str) and len(value)<=16384)
                    if value is None: require(bool(reason and reason.strip()))
                    if group=='company' and field=='name': require(isinstance(value,str) and bool(value))
                    if group=='bank': require(isinstance(value,str) and bool(re.fullmatch(r'[0-9]{9}' if field=='bik' else r'[0-9]{20}',value)))
                    if group=='company' and value is not None:
                        formats = {'inn': r'(?:[0-9]{10}|[0-9]{12})', 'kpp': r'[0-9]{9}', 'ogrn': r'(?:[0-9]{13}|[0-9]{15})'}
                        if field in formats:
                            require(bool(re.fullmatch(formats[field], value)))
                    if group=='terms' and field in ('source_rate','final_rate','markup_pp') and value is not None:
                        pattern={'source_rate':r'(0|[1-9][0-9]{0,5})(\.[0-9]{1,6})?','final_rate':r'(0|[1-9][0-9]{0,6})(\.[0-9]{1,6})?','markup_pp':r'-?(0|[1-9][0-9]{0,5})(\.[0-9]{1,6})?'}[field]; require(bool(re.fullmatch(pattern,value)))
                    if group=='terms' and field in ('delivery_days_min','delivery_days_max','amount','minimum') and value is not None: require(bool(re.fullmatch(r'-?(0|[1-9][0-9]*)(\.[0-9]+)?',value)))
                    if group=='invoice' and field in ('date','due_date') and value is not None:
                        try: datetime.strptime(value,'%Y-%m-%d')
                        except ValueError: require(False)
                    if group=='invoice' and field=='amount' and value is not None: require(bool(re.fullmatch(r'-?(0|[1-9][0-9]*)(\.[0-9]+)?',value)))
                    if field=='color': require(value in (None,'green','yellow'))
                    if field=='delivery_day_type': require(value in (None,'working','calendar','unspecified'))
                    pending.append((group,field,value))
            if 'client_text' in changes: require(changes['client_text'] is None or isinstance(changes['client_text'],str) and len(changes['client_text'])<=16384)
            require(bool(pending) or 'client_text' in changes or 'kind' in changes or 'request_type' in changes or company_choice is not None or group_change is not None or bank_has_decision)
            # Only exact, previously saved candidates can supply source assertions.
            accepted={}
            for claim in changes.get('provenance', []):
                require(isinstance(claim,dict) and claim in draft['raw_claims'])
                name=claim.get('name'); require(name not in accepted and name not in ('company.kpp','company.ogrn'))
                require(claim.get('source_type') in ('message','file') and any(name==group+'.'+field and value==claim.get('value') for group,field,value in pending))
                accepted[name]=claim
            # Never apply an edit to a stale selected snapshot.
            for source in task['message_versions']: verify_source(db,archive,task,source)
            decisions=[]
            accepted_history=[]
            if 'kind' in changes: draft['card']['kind']=changes['kind']
            for group,field,value in pending:
                if group == 'company' and field in ('kpp', 'ogrn'):
                    db.execute('INSERT INTO events(task_id,kind,data) VALUES (?,?,?)',
                               (task_id, 'company_identity_edit', store.encode(
                                   {'position_id': position_id, 'field': field, 'value': value,
                                    'previous': draft['company_identity'][field], 'reason': reason, 'at': timestamp()})))
                    draft['company_identity'][field] = value
                    draft['card']['company'][field] = value
                    continue
                subject={'type':'field','field':group+'.'+field,'item_id':None,'outcome':'clear' if value is None else 'set','value':value}
                decision=save_decision(db,store,task_id,draft,subject,reason); decisions.append(decision)
                draft['card'][group][field]=value
                # Keep prior assertions in protected history, not in the current projection.
                old_evidence=[x for x in draft['card']['provenance'] if x['field']==group+'.'+field]
                db.execute('INSERT INTO events(task_id,kind,data) VALUES (?,?,?)',(task_id,'superseded_evidence',store.encode({'position_id':position_id,'items':old_evidence})))
                draft['card']['provenance']=[x for x in draft['card']['provenance'] if x['field']!=group+'.'+field]
                source={'type':'user','local_source_version_id':None,'local_attachment_version_id':None,'quote':None,'start':None,'end':None,'page':None,'region':None,'decision_id':decision['decision_id'],'scope':[position_id],'decided_at':decision['decided_at']}
                claim=accepted.get(group+'.'+field)
                if claim: accepted_history.append({'decision_id':decision['decision_id'],'claim':claim})
                draft['card']['provenance'].append({'assertion_id':ident(),'field':group+'.'+field,'value':value,'source':source,'item_id':None})
                if group=='company' and field in ('name','inn'): draft['company_identity'][field]=value
                if group=='company' and field=='inn': draft['card']['company']['inn_status']='unverified' if value else 'missing'
                if group=='bank' and original_card['bank'].get(field) != value:
                    draft['card']['bank']['check']='unchecked'; draft['card']['bank']['decision']=None
            if group_change is not None:
                old, fresh = group_change
                fresh_ids={item['item_id'] for item in fresh}
                for item_id in old.keys()-fresh_ids:
                    require(bool(reason and reason.strip()))
                    subject={'type':'field','field':'terms.groups','item_id':item_id,'outcome':'clear','value':None}
                    decisions.append(save_decision(db,store,task_id,draft,subject,reason))
                    old_evidence=[x for x in draft['card']['provenance'] if x['field']=='terms.groups' and x['item_id']==item_id]
                    db.execute('INSERT INTO events(task_id,kind,data) VALUES (?,?,?)',(task_id,'superseded_evidence',store.encode({'position_id':position_id,'items':old_evidence})))
                    draft['card']['provenance']=[x for x in draft['card']['provenance'] if not (x['field']=='terms.groups' and x['item_id']==item_id)]
                for item in fresh:
                    if item['item_id'] in old: continue
                    subject={'type':'field','field':'terms.groups','item_id':item['item_id'],'outcome':'set','value':item['value']}
                    decision=save_decision(db,store,task_id,draft,subject,reason); decisions.append(decision)
                    source={'type':'user','local_source_version_id':None,'local_attachment_version_id':None,'quote':None,'start':None,'end':None,'page':None,'region':None,'decision_id':decision['decision_id'],'scope':[position_id],'decided_at':decision['decided_at']}
                    draft['card']['provenance'].append({'assertion_id':ident(),'field':'terms.groups','value':item['value'],'source':source,'item_id':item['item_id']})
                draft['card']['group_items']=fresh
                draft['card']['terms']['groups']=[item['value'] for item in fresh]
            if any(group=='company' for group,field,value in pending):
                db.execute('DELETE FROM company_resolutions WHERE task_id=? AND position_id=?',(task_id,position_id))
                draft['card']['company']['existing_id']=None;draft['card']['company']['expected_version']=None
            if company_choice is not None:
                cid,revision=company_choice
                mapping=db.execute('SELECT scope FROM mappings WHERE chat_id=?',(task['chat_id'],)).fetchone()
                require(bool(mapping),'blocked');instance=json.loads(mapping[0])['target_instance_ref']
                if cid is None:
                    require(bool(draft['company_identity']['name']),'blocked')
                    resolution={'action':'create','existing_company_id':None,'existing_company_revision':None,'reason':reason}
                else:
                    try:
                        if callable(company_lookup_hook):
                            candidate = company_lookup_hook(instance, cid)
                        elif target_client is not None:
                            candidate = target_client.company(instance, cid, draft['company_identity'])
                        else:
                            raise Fault(503, 'server_unavailable')
                    except Fault:
                        raise
                    except Exception:
                        raise Fault(503, 'server_unavailable') from None
                    require(isinstance(candidate,dict) and set(candidate)=={'id','revision','name','inn','kpp','ogrn'} and candidate['id']==cid and candidate['revision']==revision,'stale_revision',409)
                    for field in ('name','inn','kpp','ogrn'):
                        local=draft['company_identity'][field]
                        require(local is None or candidate[field]==local,'blocked')
                    resolution={'action':'use_existing','existing_company_id':cid,'existing_company_revision':revision,'reason':reason}
                draft['card']['company']['existing_id']=cid;draft['card']['company']['expected_version']=revision
                db.execute('INSERT INTO company_resolutions VALUES (?,?,?,?,?) ON CONFLICT(task_id,position_id) DO UPDATE SET instance_ref=excluded.instance_ref,identity=excluded.identity,data=excluded.data',(task_id,position_id,instance,store.encode(draft['company_identity']),store.encode(resolution)))
            if any(group=='bank' and original_card['bank'].get(field) != value for group,field,value in pending):
                from web_core import bank_key_status
                draft['card']['bank']['check']=bank_key_status(draft['card']['bank'])
                draft['card']['bank']['decision']=None
            if bank_has_decision:
                from web_core import bank_key_status
                from platform_pg_position_validation import validate_bank
                bank = draft['card']['bank']
                before = copy.deepcopy(bank['decision'])
                actual = bank_key_status(bank)
                if bank_decision is not None:
                    required = {'kind', 'bik', 'account', 'actor_ref', 'reason', 'source', 'decided_at'}
                    require(isinstance(bank_decision, dict) and set(bank_decision) == required)
                    require(bank_decision['actor_ref'] == 'local-operator' and bank_decision['reason'] == reason)
                    require(all(isinstance(bank_decision[k], str) and bool(bank_decision[k].strip()) and len(bank_decision[k]) <= 4096
                                for k in ('reason', 'source', 'decided_at')))
                    try:
                        decided = datetime.fromisoformat(bank_decision['decided_at'].replace('Z', '+00:00'))
                        require(decided.tzinfo is not None and decided.utcoffset() is not None)
                    except ValueError:
                        require(False)
                    require(actual in ('invalid', 'unsupported'))
                    candidate = {**bank, 'check': actual, 'decision': bank_decision}
                    try: validate_bank(candidate)
                    except ValueError: require(False)
                bank['check'] = actual
                bank['decision'] = copy.deepcopy(bank_decision)
                db.execute('INSERT INTO events(task_id,kind,data) VALUES (?,?,?)',
                           (task_id, 'bank_review', store.encode({'position_id': position_id, 'before': before,
                            'after': bank_decision, 'bik': bank['bik'], 'account': bank['account'],
                            'check': actual, 'reason': reason, 'actor_ref': 'local-operator', 'at': timestamp()})))
            if 'client_text' in changes: draft['client_text']=changes['client_text']
            # The request type lives beside the card: alone it changes neither the card nor its review state.
            type_only=set(changes)=={'request_type'}
            if type_only and changes['request_type']==draft.get('request_type','receive_payment'):
                return 200,{'schema_version':3,'draft':draft,'decisions':decisions}
            if 'request_type' in changes and changes['request_type']!=draft.get('request_type','receive_payment'):
                db.execute('INSERT INTO events(task_id,kind,data) VALUES (?,?,?)',(task_id,'request_type_edit',store.encode(
                    {'position_id':position_id,'before':draft.get('request_type'),'after':changes['request_type'],'reason':reason,'at':timestamp()})))
            if 'request_type' in changes: draft['request_type']=changes['request_type']
            if draft['dadata_assessment'] is not None and not type_only: draft['dadata_assessment_freshness']='stale'
            old_compare={k:v for k,v in original_card.items() if k not in ('provenance','issues')}
            new_compare={k:v for k,v in draft['card'].items() if k not in ('provenance','issues')}
            if old_compare!=new_compare:
                from .prior_cards import invalidate_separate
                invalidate_separate(draft)
            if draft['status'] in ('ready','checked') and not type_only: draft['status']='needs_review'
            from .prior_cards import current_scope
            draft['prior_card_scope']=current_scope(db,task['chat_id'])
            draft['revision']=store.revision(); task['revision']=store.revision(); store.save_task(db,task)
            db.execute('UPDATE drafts SET data=? WHERE task_id=? AND id=?',(store.encode(draft),task_id,position_id))
            from .question_checks import ensure_bank_question
            ensure_bank_question(db,store,task_id,draft)
            task_event(db,store,task,'draft_patch',[position_id],reason,decisions, {'accepted_claims':accepted_history} if accepted_history else None)
            return 200,{'schema_version':3,'draft':draft,'decisions':decisions}
        return await mutation(request,action)

    @app.get('/local/v1/tasks/{task_id}/history')
    def task_history(task_id:str, request:Request):
        with store.connect() as db:
            store.task(db,task_id)
            items, cursor = read_page(db,store,request,['task-history',task_id],
                "SELECT id,data FROM events WHERE task_id=? AND json_type(data,'$.task_revision') IS NOT NULL ORDER BY id",(task_id,))
            return {'schema_version':3,'items':items,'next_cursor':cursor}

    @app.get('/local/v1/mappings')
    def mappings():
        with store.connect() as db:
            return {'schema_version':3,'items':[json.loads(r[0]) for r in db.execute('SELECT data FROM mappings ORDER BY chat_id')]}

    @app.get('/local/v2/mappings/history')
    @app.get('/local/v1/mappings/history')
    def mapping_history(request:Request):
        with store.connect() as db:
            items, cursor = read_page(db,store,request,['mapping-history'],
                'SELECT id,data FROM mapping_events ORDER BY id',())
            if request.url.path.startswith('/local/v2/'):
                require(getattr(archive,'source','telegram') == 'whatsapp','not_found',404)
                return {'schema_version':2,'source':'whatsapp','items':items,'next_cursor':cursor}
            return {'schema_version':3,'items':items,'next_cursor':cursor}

    def mapping_action(db,b,target_override=None):
        exact(b,['archive_chat_id','target_chat_id','expected_revision','reason'])
        require(isinstance(b['target_chat_id'],int) and not isinstance(b['target_chat_id'],bool) and isinstance(b['reason'],str) and bool(b['reason'].strip()) and len(b['reason'])<=4096)
        index=archive.index(); require(any(v['chat_id']==b['archive_chat_id'] for v in index.values()),'not_found',404)
        old=db.execute('SELECT data,scope FROM mappings WHERE chat_id=?',(b['archive_chat_id'],)).fetchone()
        if old:
            previous=json.loads(old['data']); previous_scope=json.loads(old['scope'])
            require(isinstance(b['expected_revision'],str) and previous['revision']==b['expected_revision'],'stale_revision',409)
        else:
            require(b['expected_revision'] is None,'stale_revision',409); previous=None; previous_scope=None
        if target_override is not None:
            target = target_override
        else:
            if not target_chats_hook: raise Fault(503,'server_unavailable')
            try: target=target_chats_hook(b['target_chat_id'])
            except Exception: raise Fault(503,'server_unavailable')
        require(isinstance(target,dict) and set(target)=={'id','name','platform','revision','instance_ref'},'server_unavailable',503)
        require(target['id']==b['target_chat_id'] and isinstance(target['name'],str) and target['platform'] in ('telegram','whatsapp','unknown') and isinstance(target['revision'],str) and bool(target['revision']),'server_unavailable',503)
        try: uuid.UUID(target['instance_ref'])
        except (ValueError,TypeError,AttributeError): raise Fault(503,'server_unavailable')
        mapping={'archive_chat_id':b['archive_chat_id'],'target_chat_id':target['id'],'target_name':target['name'],'revision':target['revision']}
        scope={'target_instance_ref':target['instance_ref'],'target_platform':target['platform']}
        db.execute('INSERT INTO mappings VALUES (?,?,?) ON CONFLICT(chat_id) DO UPDATE SET data=excluded.data,scope=excluded.scope',(b['archive_chat_id'],store.encode(mapping),store.encode(scope)))
        before={'mapping':previous,**previous_scope} if previous else None
        after={'mapping':mapping,**scope}
        event={'id':ident(),'archive_chat_id':b['archive_chat_id'],'revision':mapping['revision'],'occurred_at':timestamp(),'action':'changed' if previous else 'created','previous':before,'current':after,'reason':b['reason']}
        db.execute('INSERT INTO mapping_events(data) VALUES (?)',(store.encode(event),))
        if previous and (previous['target_chat_id']!=mapping['target_chat_id'] or previous['revision']!=mapping['revision'] or previous_scope['target_instance_ref']!=scope['target_instance_ref']):
            from .prior_cards import invalidate_separate
            for task_row in db.execute('SELECT data FROM tasks WHERE chat_id=?',(b['archive_chat_id'],)).fetchall():
                task=json.loads(task_row[0]);invalidated=[]
                for row in db.execute('SELECT id,data FROM drafts WHERE task_id=?',(task['id'],)).fetchall():
                    draft=json.loads(row['data'])
                    if invalidate_separate(draft):
                        draft['revision']=store.revision();db.execute('UPDATE drafts SET data=? WHERE task_id=? AND id=?',(store.encode(draft),task['id'],row['id']));invalidated.append(row['id'])
                if invalidated:
                    task['revision']=store.revision();store.save_task(db,task);task_event(db,store,task,'prior_card_context_changed',invalidated,None,[])
        return 200,{'schema_version':3,'mapping':mapping}

    @app.post('/local/v2/mappings')
    @app.post('/local/v1/mappings')
    async def update_mapping(request:Request):
        if request.url.path.startswith('/local/v2/'):
            require(getattr(archive,'source','telegram') == 'whatsapp','not_found',404)
            if target_client is None: raise Fault(503,'server_unavailable')
            from .mapping_ops import update_whatsapp
            return await update_whatsapp(request, store, archive, target_client, body_parser, mapping_action)
        if target_client is not None:
            from .mapping_ops import update
            return await update(request, store, archive, target_client, body_parser, mapping_action)
        def guarded(db, body):
            if db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone():
                raise Fault(409, 'snapshot_changed')
            return mapping_action(db, body)
        return await mutation(request, guarded)

    @app.post('/local/v2/mappings/reconcile-restore')
    async def reconcile_restored_mapping(request:Request):
        require(getattr(archive,'source','telegram') == 'whatsapp','not_found',404)
        if target_client is None: raise Fault(503,'server_unavailable')
        from .mapping_ops import reconcile_whatsapp_restore
        return await reconcile_whatsapp_restore(request,store,archive,target_client,body_parser,mapping_action)

    @app.get('/local/v1/tasks/{task_id}/links/history')
    def link_history(task_id:str, request:Request):
        with store.connect() as db:
            store.task(db,task_id)
            items, cursor = read_page(db,store,request,['link-history',task_id],
                'SELECT id,data FROM link_events WHERE task_id=? ORDER BY id',(task_id,))
            return {'schema_version':3,'items':items,'next_cursor':cursor}

    @app.get('/local/v1/chats/{chat_id}/tasks')
    def chat_tasks(chat_id:str, request:Request):
        with store.connect() as db:
            items, cursor = read_page(db,store,request,['chat-tasks',chat_id],
                'SELECT rowid,data FROM tasks WHERE chat_id=? ORDER BY rowid',(chat_id,),state_filter=True)
            return {'schema_version':3,'items':items,'next_cursor':cursor}

    @app.get('/local/v1/chats/{chat_id}/messages/{message_id}/versions/{source_version_id}/tasks')
    def message_membership(chat_id:str,message_id:str,source_version_id:str,request:Request):
        from .archive import ArchiveUnavailable
        state='available'
        try:
            version=archive.index().get(source_version_id)
            require(version is not None and version['chat_id']==chat_id and version['message_id']==message_id,'not_found',404)
        except ArchiveUnavailable:
            state='unknown'
        with store.connect() as db:
            sql = """SELECT t.rowid,json_object('task_id',t.id,'task_revision',t.revision,'task_state',t.state)
                FROM membership m JOIN tasks t ON t.id=m.task_id
                WHERE t.chat_id=? AND m.message_id=? AND m.version_id=? ORDER BY t.rowid"""
            items, cursor = read_page(db,store,request,['membership',chat_id,message_id,source_version_id],
                sql,(chat_id,message_id,source_version_id))
            if state=='unknown' and not items and not request.query_params.get('cursor'): raise Fault(503,'archive_unavailable')
            return {'schema_version':3,'items':items,'next_cursor':cursor,'chat_id':chat_id,'message_id':message_id,'source_version_id':source_version_id,'archive_state':state}

    async def file_use_action(request,task_id,version_id,operation):
        def action(db,b):
            exact(b,['position_id','expected_revision','action']);task=store.task(db,task_id,b['expected_revision']);draft=row_data(db,'drafts',task_id,b['position_id'])
            require(draft['status'] not in ('already_accounted','submitting','saved','partial','unknown'),'blocked')
            if operation=='review': require(b['action'] in ('reviewed','unreviewed'))
            else: require(b['action'] in ('select','deselect'))
            links=[json.loads(r[0]) for r in db.execute('SELECT data FROM links WHERE task_id=?',(task_id,))]
            matching=[x for x in links if x['position_id']==b['position_id'] and x['attachment_version_id']==version_id and x['decision']=='confirm']
            require(len(matching)==1,'unconfirmed_link');verify_source(db,archive,task,matching[0]['source_version_id'],version_id)
            row=db.execute('SELECT human_review,attachment FROM file_uses WHERE task_id=? AND position_id=? AND file_version_id=?',(task_id,b['position_id'],version_id)).fetchone()
            review=row['human_review'] if row else 'unreviewed'; attachment=row['attachment'] if row else 'not_selected'
            if operation=='review': review=b['action']
            else: attachment='selected' if b['action']=='select' else 'not_selected'
            db.execute('INSERT INTO file_uses VALUES (?,?,?,?,?) ON CONFLICT(task_id,position_id,file_version_id) DO UPDATE SET human_review=excluded.human_review,attachment=excluded.attachment',(task_id,b['position_id'],version_id,review,attachment))
            from .prior_cards import current_scope
            draft['prior_card_scope']=current_scope(db,task['chat_id'])
            draft['revision']=store.revision()
            if draft['status'] in ('ready','checked'): draft['status']='needs_review'
            db.execute('UPDATE drafts SET data=? WHERE task_id=? AND id=?',(store.encode(draft),task_id,b['position_id']))
            task['revision']=store.revision();store.save_task(db,task);task_event(db,store,task,'file_'+operation,[b['position_id']],None,[])
            return 200,{'schema_version':3,'draft':draft}
        return await mutation(request,action)

    @app.post('/local/v1/tasks/{task_id}/files/{version_id}/review')
    async def review_file(request:Request,task_id:str,version_id:str):
        return await file_use_action(request,task_id,version_id,'review')

    @app.post('/local/v1/tasks/{task_id}/files/{version_id}/attachment')
    async def choose_file(request:Request,task_id:str,version_id:str):
        return await file_use_action(request,task_id,version_id,'attachment')

    @app.post('/local/v1/tasks/{task_id}/drafts/{position_id}/existing-companies')
    async def existing_companies(request:Request,task_id:str,position_id:str):
        b=await body_parser(request);exact(b,['expected_revision','cursor','limit'])
        require(isinstance(b['expected_revision'],str) and bool(b['expected_revision']) and (b['cursor'] is None or isinstance(b['cursor'],str) and 0<len(b['cursor'])<=1024) and type(b['limit']) is int and 1<=b['limit']<=100)
        with store.connect() as db:
            task=store.task(db,task_id);draft=row_data(db,'drafts',task_id,position_id)
            require(draft['revision']==b['expected_revision'],'stale_revision',409)
            row=db.execute('SELECT data,scope FROM mappings WHERE chat_id=?',(task['chat_id'],)).fetchone();require(bool(row),'blocked')
            mapping=json.loads(row['data']);scope=json.loads(row['scope']);identity=draft['company_identity']
            inn=identity['inn'] if isinstance(identity['inn'],str) and re.fullmatch(r'(?:[0-9]{10}|[0-9]{12})',identity['inn']) else None
            name=None if inn else identity['name'];require(inn is not None or isinstance(name,str) and bool(name.strip()))
        if not callable(company_search_hook): raise Fault(503,'server_unavailable')
        # The search is a network call: run it off the event loop so other requests are not held up.
        try: result=await asyncio.to_thread(company_search_hook,scope['target_instance_ref'],inn,name,b['cursor'],b['limit'])
        except Exception: raise Fault(503,'server_unavailable')
        require(isinstance(result,dict) and set(result)=={'items','next_cursor'} and isinstance(result['items'],list) and len(result['items'])<=b['limit'] and (result['next_cursor'] is None or isinstance(result['next_cursor'],str) and 0<len(result['next_cursor'])<=1024),'server_unavailable',503)
        for item in result['items']:
            require(isinstance(item,dict) and set(item)=={'company_id','company_revision','name','inn','inn_status','kpp','ogrn'} and type(item['company_id']) is int and item['company_id']>0 and isinstance(item['company_revision'],str) and 0<len(item['company_revision'])<=128 and item['inn_status'] in ('missing','unverified','verified','conflict') and all(item[k] is None or isinstance(item[k],str) for k in ('name','inn','kpp','ogrn')),'server_unavailable',503)
        with store.connect() as db:
            current_task=store.task(db,task_id);current=row_data(db,'drafts',task_id,position_id);row=db.execute('SELECT data,scope FROM mappings WHERE chat_id=?',(current_task['chat_id'],)).fetchone()
            require(current['revision']==draft['revision'] and current_task['revision']==task['revision'] and row and json.loads(row['data'])==mapping and json.loads(row['scope'])==scope,'stale_revision',409)
        return {'schema_version':3,'items':result['items'],'next_cursor':result['next_cursor']}
