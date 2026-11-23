"""Scoped, read-only prior-card search and explicit local operator decisions."""
import datetime as dt
import json
import copy
from decimal import Decimal, InvalidOperation
import re
from uuid import UUID
from fastapi import Request
from .routes import exact, ident, require, row_data, task_event, timestamp
from .store import Fault

MAX_RESULT=1_000_000

def current_scope(db,chat_id):
    row=db.execute('SELECT data,scope FROM mappings WHERE chat_id=?',(chat_id,)).fetchone()
    if not row:return None
    mapping=json.loads(row['data']);scope=json.loads(row['scope'])
    return {'target_instance_ref':scope['target_instance_ref'],'chat_id':mapping['target_chat_id'],'mapping_revision':mapping['revision']}

def invalidate_separate(draft):
    active=draft.get('prior_card_decision')
    if active and active['outcome']=='separate':
        draft['prior_card_decision']=None;draft['prior_card_review_required']=True;draft['prior_card_review_reason']='context_changed'
        if draft['status'] in ('ready','checked'): draft['status']='needs_review'
        return True
    return False

def project(draft,db,chat_id):
    result=dict(draft);result['prior_card_scope']=current_scope(db,chat_id)
    return result

def filter_ok(value):
    require(isinstance(value,dict))
    if value.get('kind')=='by_term':
        exact(value,['kind','term_id']);require(type(value['term_id']) is int and value['term_id']>0)
    elif value.get('kind')=='by_text':
        exact(value,['kind','from','to','q','cursor','limit'])
        try: start=dt.date.fromisoformat(value['from']);end=dt.date.fromisoformat(value['to'])
        except (TypeError,ValueError):raise Fault(422,'invalid_input')
        require(start.isoformat()==value['from'] and end.isoformat()==value['to'] and 0 <= (end-start).days <= 30)
        require(isinstance(value['q'],str) and 0<len(value['q'])<=256 and bool(value['q'].strip()) and (value['cursor'] is None or isinstance(value['cursor'],str) and 0<len(value['cursor'])<=1024) and type(value['limit']) is int and 1<=value['limit']<=100)
    else:raise Fault(422,'invalid_input')

def result_ok(result,scope,query):
    require(isinstance(result,dict) and set(result)=={'schema_version','items','next_cursor'} and result['schema_version']==3 and isinstance(result['items'],list) and len(result['items'])<=100 and (result['next_cursor'] is None or isinstance(result['next_cursor'],str) and 0<len(result['next_cursor'])<=1024),'server_unavailable',503)
    if len(json.dumps(result,ensure_ascii=False,separators=(',',':')).encode())>MAX_RESULT:raise Fault(422,'result_too_large')
    if query['kind']=='by_term':require(len(result['items'])<=1 and result['next_cursor'] is None,'server_unavailable',503)
    else:require(len(result['items'])<=query['limit'],'server_unavailable',503)
    expected={'ref','revision','chat_id','date','state','card_type','company_name','inn','inn_status','invoice_number','subject','source_rate','source_rate_status'}
    seen=set();order=[]
    for item in result['items']:
        require(isinstance(item,dict) and set(item)==expected,'server_unavailable',503)
        ref=item['ref'];require(isinstance(ref,dict) and set(ref)=={'term_id','offer_id','message_id'} and all(type(v) is int and v>0 for v in ref.values()),'server_unavailable',503)
        require(type(item['chat_id']) is int and item['chat_id']==scope['chat_id'] and isinstance(item['revision'],str) and 0<len(item['revision'])<=128,'server_unavailable',503)
        try:date=dt.date.fromisoformat(item['date']);require(date.isoformat()==item['date'],'server_unavailable',503)
        except (ValueError,TypeError):raise Fault(503,'server_unavailable')
        require(item['state'] in ('active','inactive') and item['card_type'] in ('company','invoice') and item['inn_status'] in ('present','missing','invalid_format') and item['source_rate_status'] in ('valid','missing','invalid_format'),'server_unavailable',503)
        require(all(item[k] is None or isinstance(item[k],str) for k in ('company_name','inn','invoice_number','subject','source_rate')),'server_unavailable',503)
        require(item['card_type']!='company' or item['invoice_number'] is None,'server_unavailable',503)
        require(item['source_rate_status']=='missing' or isinstance(item['source_rate'],str),'server_unavailable',503)
        inn=item['inn'];inn_status='missing' if inn is None or not inn.strip() else ('present' if re.fullmatch(r'(?:[0-9]{10}|[0-9]{12})',inn) else 'invalid_format')
        require(item['inn_status']==inn_status,'server_unavailable',503)
        rate=item['source_rate'];rate_status='missing'
        if rate is not None and rate.strip():
            try:
                number=Decimal(rate.strip().replace(',','.'));rate_status='valid' if number.is_finite() and number>=0 else 'invalid_format'
            except (InvalidOperation,ValueError):rate_status='invalid_format'
        require(item['source_rate_status']==rate_status,'server_unavailable',503)
        require(ref['term_id'] not in seen,'server_unavailable',503);seen.add(ref['term_id']);order.append((item['date'],ref['term_id']))
        if query['kind']=='by_term':require(ref['term_id']==query['term_id'],'server_unavailable',503)
        else:require(query['from']<=item['date']<=query['to'],'server_unavailable',503)
    if query['kind']=='by_text':require(order==sorted(order,reverse=True),'server_unavailable',503)
    return result

def register_prior(app,store,mutation,body_parser,prior_card_hook):
    def read_scope(task_id,position_id,expected):
        with store.connect() as db:
            task=store.task(db,task_id);draft=row_data(db,'drafts',task_id,position_id)
            require(isinstance(expected,str) and bool(expected));require(draft['revision']==expected,'stale_revision',409)
            scope=current_scope(db,task['chat_id']);return task,draft,scope
    def remote(scope,query):
        if not callable(prior_card_hook):raise Fault(503,'server_unavailable')
        try: result=prior_card_hook(copy.deepcopy(scope),copy.deepcopy(query))
        except Fault as exc:
            if exc.code=='result_too_large': raise Fault(422,'result_too_large')
            raise Fault(503,'server_unavailable')
        except Exception:raise Fault(503,'server_unavailable')
        require(isinstance(result,dict) and set(result)=={'instance_ref','chat_id','result'} and result['instance_ref']==scope['target_instance_ref'] and result['chat_id']==scope['chat_id'],'server_unavailable',503)
        return result_ok(result['result'],scope,query)

    @app.post('/local/v1/tasks/{task_id}/drafts/{position_id}/prior-cards/search')
    async def search(request:Request,task_id:str,position_id:str):
        body=await body_parser(request);exact(body,['expected_revision','filter']);filter_ok(body['filter'])
        task,draft,scope=read_scope(task_id,position_id,body['expected_revision'])
        if scope is None:raise Fault(503,'server_unavailable')
        result=remote(scope,body['filter'])
        task2,draft2,scope2=read_scope(task_id,position_id,body['expected_revision'])
        require(task2['revision']==task['revision'] and scope2==scope,'stale_revision',409)
        return {'schema_version':3,'position_revision':draft['revision'],'scope':scope,'result':result}

    @app.post('/local/v1/tasks/{task_id}/drafts/{position_id}/prior-cards/decision')
    async def decision(request:Request,task_id:str,position_id:str):
        body=await body_parser(request);exact(body,['expected_revision','scope','outcome','reason','candidate'])
        require(body['outcome'] in ('already_accounted','separate','reopen') and isinstance(body['reason'],str) and 0<len(body['reason'])<=2000 and bool(body['reason'].strip()))
        require(isinstance(body['expected_revision'],str) and bool(body['expected_revision']))
        if body['outcome']=='reopen':require(body['scope'] is None and body['candidate'] is None)
        else:
            exact(body['scope'],['target_instance_ref','chat_id','mapping_revision'])
            require(type(body['scope']['chat_id']) is int and body['scope']['chat_id']>0 and isinstance(body['scope']['mapping_revision'],str) and bool(body['scope']['mapping_revision']))
            try: UUID(body['scope']['target_instance_ref'])
            except (ValueError,TypeError,AttributeError): raise Fault(422,'invalid_input')
            if body['outcome']=='separate':require(body['candidate'] is None)
            else:
                exact(body['candidate'],['ref','revision']);exact(body['candidate']['ref'],['term_id','offer_id','message_id'])
                require(all(type(v) is int and v>0 for v in body['candidate']['ref'].values()) and isinstance(body['candidate']['revision'],str) and 0<len(body['candidate']['revision'])<=128)
        # A recorded operation must return before any repeated external read.
        key=request.headers.get('idempotency-key')
        with store.connect() as db: exists=db.execute('SELECT 1 FROM operations WHERE key=?',(key,)).fetchone() if key else None
        read_error=None;checked=None;preflight_revision=None
        if not exists and body['outcome']=='already_accounted':
            try:
                task,draft,scope=read_scope(task_id,position_id,body['expected_revision']);preflight_revision=task['revision']
                require(scope is not None and body['scope']==scope,'stale_revision',409)
                require(draft['status'] not in ('submitting','saved','partial','unknown','already_accounted'),'blocked')
                query={'kind':'by_term','term_id':body['candidate']['ref']['term_id']};result=remote(scope,query)
                require(len(result['items'])==1,'prior_card_changed',409);item=result['items'][0]
                require(item['ref']==body['candidate']['ref'] and item['revision']==body['candidate']['revision'],'prior_card_changed',409)
                checked={'ref':item['ref'],'revision':item['revision'],'checked_at':timestamp()}
            except Fault as exc: read_error=exc
        def action(db,b):
            if read_error:raise read_error
            task=store.task(db,task_id);draft=row_data(db,'drafts',task_id,position_id)
            require(draft['revision']==b['expected_revision'] and (preflight_revision is None or task['revision']==preflight_revision),'stale_revision',409)
            require(draft['status'] not in ('submitting','saved','partial','unknown'),'blocked')
            scope=current_scope(db,task['chat_id']);previous=draft['prior_card_decision']
            if b['outcome']=='reopen':
                require(previous is not None,'blocked');event_scope=previous['scope'];supersedes=previous['decision_id']
            else:
                require(scope is not None and b['scope']==scope,'stale_revision',409)
                require(draft['status']!='already_accounted','blocked')
                if b['outcome']=='already_accounted':require(checked is not None,'server_unavailable',503)
                event_scope=scope;supersedes=previous['decision_id'] if previous else None
                if supersedes is None:
                    for old in db.execute("SELECT data FROM events WHERE task_id=? AND kind='prior_card_decision' ORDER BY id DESC",(task_id,)):
                        prior=json.loads(old[0]).get('prior_card_decision')
                        if prior and prior['position_id']==position_id: supersedes=prior['decision_id'];break
            input_revision=draft['revision'];draft['revision']=store.revision();task['revision']=store.revision()
            event={'decision_id':ident(),'position_id':position_id,'input_revision':input_revision,'result_revision':draft['revision'],'scope':event_scope,'outcome':b['outcome'],'reason':b['reason'],'actor_ref':'local-operator','decided_at':timestamp(),'supersedes':supersedes,'candidate':checked if b['outcome']=='already_accounted' else None}
            if b['outcome']=='reopen':
                draft['prior_card_decision']=None;draft['prior_card_review_required']=True;draft['prior_card_review_reason']='reopened';draft['status']='needs_review'
            else:
                draft['prior_card_decision']=event;draft['prior_card_review_required']=False;draft['prior_card_review_reason']=None;draft['status']='already_accounted' if b['outcome']=='already_accounted' else 'needs_review'
            draft['prior_card_scope']=scope
            db.execute('UPDATE drafts SET data=? WHERE task_id=? AND id=?',(store.encode(draft),task_id,position_id));store.save_task(db,task)
            task_event(db,store,task,'prior_card_decision',[position_id],b['reason'],[],{'prior_card_decision':event})
            return 200,{'schema_version':3,'draft':draft,'task_revision':task['revision'],'decision':event}
        return await mutation(request,action)
