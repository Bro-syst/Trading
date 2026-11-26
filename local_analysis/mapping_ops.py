"""Durable, idempotent server chat-mapping operations."""
import asyncio
import hashlib
import json
import fcntl
import os
from contextlib import contextmanager
from uuid import uuid4
from fastapi.responses import JSONResponse
from .store import Fault
from .submission import DefiniteRejection, UnknownReply


# Server commands for sources (source-mapping-set, source-event-register) accept only Telegram chats.
SUPPORTED_PLATFORM = 'telegram'


def _error(code):
    return {'code': code, 'request_id': str(uuid4()), 'fields': None}


def _digest(store, method, path, body):
    return hashlib.sha256(store.encode({'method': method, 'path': path, 'query': [],
        'body': {'present': True, 'value': body}}).encode()).hexdigest()


async def update(request, store, archive, target_client, body_parser, action):
    body = await body_parser(request)
    if not isinstance(body, dict) or set(body) != {'archive_chat_id', 'target_chat_id', 'expected_revision', 'reason'}:
        raise Fault(422, 'invalid_input')
    key = request.headers.get('idempotency-key')
    if not isinstance(key, str) or not 0 < len(key) <= 200:
        raise Fault(400, 'invalid_input')
    if (type(body['target_chat_id']) is not int or body['target_chat_id'] <= 0 or
            not isinstance(body['reason'], str) or not body['reason'].strip() or len(body['reason']) > 4096):
        raise Fault(422, 'invalid_input')
    digest = _digest(store, request.method, request.url.path, body)
    with store.transaction() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS mapping_operations (
            key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, context TEXT NOT NULL, state TEXT NOT NULL)''')
        existing = db.execute('SELECT * FROM operations WHERE key=?', (key,)).fetchone()
        pending = db.execute('SELECT * FROM mapping_operations WHERE key=?', (key,)).fetchone()
        if existing:
            if existing['fingerprint'] != digest:
                raise Fault(409, 'idempotency_conflict')
            if not pending or pending['state'] not in ('pending', 'sending'):
                return JSONResponse(json.loads(existing['response']), status_code=existing['status'])
            context = json.loads(pending['context'])
            if context['instance_ref'] != target_client.agent.instance_ref:
                raise Fault(409, 'snapshot_changed')
        else:
            if db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone():
                raise Fault(409, 'snapshot_changed')
            index = archive.index()
            versions = [v for v in index.values() if v['chat_id'] == body['archive_chat_id']]
            if not versions:
                raise Fault(404, 'not_found')
            telegram = versions[0]['telegram_chat_id']
            previous = db.execute('SELECT data,scope FROM mappings WHERE chat_id=?', (body['archive_chat_id'],)).fetchone()
            if previous:
                old = json.loads(previous['data'])
                if not isinstance(body['expected_revision'], str) or old['revision'] != body['expected_revision']:
                    raise Fault(409, 'stale_revision')
                expected = {'data': previous['data'], 'scope': previous['scope']}
            else:
                if body['expected_revision'] is not None:
                    raise Fault(409, 'stale_revision')
                expected = None
            busy = db.execute("SELECT context FROM mapping_operations WHERE state IN ('pending','sending')").fetchall()
            if any(json.loads(row['context'])['archive_chat_id'] == body['archive_chat_id'] for row in busy):
                raise Fault(409, 'blocked')
            context = {'archive_chat_id': body['archive_chat_id'], 'telegram_chat_id': telegram,
                       'instance_ref': target_client.agent.instance_ref, 'expected': expected,
                       'body': body, 'namespace': str(archive.namespace)}
            db.execute('INSERT INTO mapping_operations VALUES (?,?,?,?)', (key, digest, store.encode(context), 'pending'))
            db.execute('INSERT INTO operations VALUES (?,?,?,?)', (key, digest, 409, store.encode(_error('blocked'))))
        # Restored state may contain a pending mapping whose remote outcome is unknown.
        # New writes must wait for the restore barrier, including retrying a pending key.
        if db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone():
            raise Fault(409, 'snapshot_changed')
    try:
        target = await asyncio.to_thread(target_client.chat, body['target_chat_id'])
    except DefiniteRejection as exc:
        if exc.code == 'not_found':
            # This is a definitive read-only preflight result. No server write
            # was attempted, so a different operation can proceed for the chat.
            with store.transaction() as db:
                pending = db.execute('SELECT state FROM mapping_operations WHERE key=?', (key,)).fetchone()
                existing = db.execute('SELECT status,response FROM operations WHERE key=?', (key,)).fetchone()
                if pending['state'] == 'sending':
                    raise Fault(503, 'server_unavailable')
                if pending['state'] != 'pending':
                    return JSONResponse(json.loads(existing['response']), status_code=existing['status'])
                error = _error('not_found')
                db.execute("UPDATE mapping_operations SET state='rejected' WHERE key=?", (key,))
                db.execute('UPDATE operations SET status=404,response=? WHERE key=?', (store.encode(error), key))
            return JSONResponse(error, status_code=404)
        raise Fault(503, 'server_unavailable') from None
    except (UnknownReply, OSError, ValueError):
        raise Fault(503, 'server_unavailable') from None
    if target.get('platform') != SUPPORTED_PLATFORM:
        # The server registers sources only for Telegram chats. Refusing here, before any write, is
        # definite and leaves nothing half-sent; an unknown outcome would block this chat for good.
        with store.transaction() as db:
            pending = db.execute('SELECT state FROM mapping_operations WHERE key=?', (key,)).fetchone()
            existing = db.execute('SELECT status,response FROM operations WHERE key=?', (key,)).fetchone()
            if pending['state'] == 'sending':
                raise Fault(503, 'server_unavailable')
            if pending['state'] != 'pending':
                return JSONResponse(json.loads(existing['response']), status_code=existing['status'])
            error = _error('target_platform_unsupported')
            db.execute("UPDATE mapping_operations SET state='rejected' WHERE key=?", (key,))
            db.execute('UPDATE operations SET status=422,response=? WHERE key=?', (store.encode(error), key))
        return JSONResponse(error, status_code=422)
    with store.transaction() as db:
        pending = db.execute('SELECT state FROM mapping_operations WHERE key=?', (key,)).fetchone()
        existing = db.execute('SELECT status,response FROM operations WHERE key=?', (key,)).fetchone()
        if pending['state'] not in ('pending', 'sending'):
            return JSONResponse(json.loads(existing['response']), status_code=existing['status'])
        if db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone():
            raise Fault(409, 'snapshot_changed')
        db.execute("UPDATE mapping_operations SET state='sending' WHERE key=?", (key,))
    try:
        revision = await asyncio.to_thread(target_client.set_mapping, context['namespace'],
            context['telegram_chat_id'], body['target_chat_id'], body['expected_revision'], body['reason'], key)
        target['revision'] = revision
    except DefiniteRejection:
        # A server-side conflict may describe a later update following a
        # previously committed attempt whose response was lost. Preserve the
        # dispatch marker until that original operation is reconciled.
        raise Fault(503, 'server_unavailable') from None
    except (UnknownReply, OSError, ValueError):
        raise Fault(503, 'server_unavailable') from None
    with store.transaction() as db:
        existing = db.execute('SELECT * FROM operations WHERE key=?', (key,)).fetchone()
        pending = db.execute('SELECT * FROM mapping_operations WHERE key=?', (key,)).fetchone()
        if pending['state'] not in ('pending', 'sending'):
            return JSONResponse(json.loads(existing['response']), status_code=existing['status'])
        current = db.execute('SELECT data,scope FROM mappings WHERE chat_id=?', (body['archive_chat_id'],)).fetchone()
        actual = {'data': current['data'], 'scope': current['scope']} if current else None
        try:
            if (db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone()
                    or actual != context['expected'] or target.get('instance_ref') != context['instance_ref']):
                raise Fault(409, 'snapshot_changed')
            versions = [v for v in archive.index().values() if v['chat_id'] == context['archive_chat_id']]
            if not versions or versions[0]['telegram_chat_id'] != context['telegram_chat_id']:
                raise Fault(409, 'snapshot_changed')
            status, result = action(db, body, target_override=target)
        except Fault as exc:
            status, result = exc.status, _error(exc.code)
        db.execute("UPDATE mapping_operations SET state=? WHERE key=?", ('confirmed' if status == 200 else 'conflict', key))
        db.execute('UPDATE operations SET status=?,response=? WHERE key=?', (status, store.encode(result), key))
    return JSONResponse(result, status_code=status)


@contextmanager
def whatsapp_mapping_lock(store):
    """One in-flight mapping operation per state DB, across processes."""
    path = str(store.path) + '.mapping.lock'
    try:
        fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            raise Fault(423, 'busy') from None
    except OSError as exc:
        raise Fault(503, 'server_unavailable') from exc
    try:
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


async def update_whatsapp(request, store, archive, target_client, body_parser, action):
    with whatsapp_mapping_lock(store):
        from .whatsapp_wire import WhatsAppWire
        WhatsAppWire(store, target_client.agent).interrupted_mapping()
        return await _update_whatsapp(request, store, archive, target_client, body_parser, action)


async def _update_whatsapp(request, store, archive, target_client, body_parser, action):
    """Persist one user mapping attempt and reconcile its exact v2 operation."""
    from .whatsapp_wire import WhatsAppWire
    from .submission import DefiniteRejection, UnknownReply
    body = await body_parser(request)
    if not isinstance(body,dict) or set(body) != {'archive_chat_id','target_chat_id','expected_revision','reason'}:
        raise Fault(422,'invalid_input')
    key=request.headers.get('idempotency-key')
    if not isinstance(key,str) or not 0 < len(key) <= 200 or type(body['target_chat_id']) is not int or body['target_chat_id'] <= 0 or not isinstance(body['reason'],str) or not body['reason'].strip() or len(body['reason']) > 4096:
        raise Fault(422,'invalid_input')
    digest=_digest(store,request.method,request.url.path,body)
    if any(problem.get('source_chat_id') is None for problem in archive.problems()):
        raise Fault(409,'snapshot_changed')
    with store.transaction() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS mapping_operations (
            key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, context TEXT NOT NULL, state TEXT NOT NULL)''')
        if db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone(): raise Fault(409,'snapshot_changed')
        existing=db.execute('SELECT * FROM operations WHERE key=?',(key,)).fetchone()
        pending=db.execute('SELECT * FROM mapping_operations WHERE key=?',(key,)).fetchone()
        if existing:
            if existing['fingerprint'] != digest or not pending: raise Fault(409,'idempotency_conflict')
            if pending['state'] not in ('pending','sending'):
                return JSONResponse(json.loads(existing['response']),status_code=existing['status'])
            context=json.loads(pending['context'])
            if context['instance_ref'] != target_client.agent.instance_ref: raise Fault(409,'snapshot_changed')
        else:
            versions=[v for v in archive.index().values() if v['chat_id']==body['archive_chat_id']]
            if not versions: raise Fault(404,'not_found')
            source_ids={v['source_chat_id'] for v in versions}
            if len(source_ids)!=1: raise Fault(409,'snapshot_changed')
            previous=db.execute('SELECT data,scope FROM mappings WHERE chat_id=?',(body['archive_chat_id'],)).fetchone()
            if previous:
                prior=json.loads(previous['data'])
                if body['expected_revision'] != prior['revision']: raise Fault(409,'stale_revision')
                expected={'data':previous['data'],'scope':previous['scope']}
            else:
                if body['expected_revision'] is not None: raise Fault(409,'stale_revision')
                expected=None
            if any(json.loads(row['context'])['archive_chat_id']==body['archive_chat_id'] for row in db.execute("SELECT context FROM mapping_operations WHERE state IN ('pending','sending')")):
                raise Fault(409,'blocked')
            context={'archive_chat_id':body['archive_chat_id'],'source_chat_id':next(iter(source_ids)),
                     'namespace':str(archive.namespace),'session':archive.session,'expected':expected,
                     'instance_ref':target_client.agent.instance_ref,'body':body,'target':None}
            db.execute('INSERT INTO mapping_operations VALUES (?,?,?,?)',(key,digest,store.encode(context),'pending'))
            db.execute('INSERT INTO operations VALUES (?,?,?,?)',(key,digest,409,store.encode(_error('blocked'))))
    try:
        target=await asyncio.to_thread(target_client.chat,body['target_chat_id'])
        if target.get('platform') != 'whatsapp' or target.get('instance_ref') != context['instance_ref']:
            with store.transaction() as db:
                row=db.execute('SELECT state FROM mapping_operations WHERE key=?',(key,)).fetchone()
                if row['state']=='pending':
                    db.execute("UPDATE mapping_operations SET state='rejected' WHERE key=?",(key,))
                    db.execute('UPDATE operations SET status=409,response=? WHERE key=?',(store.encode(_error('snapshot_changed')),key))
            raise Fault(409,'snapshot_changed')
        if context['target'] is None:
            with store.transaction() as db:
                row=db.execute('SELECT context,state FROM mapping_operations WHERE key=?',(key,)).fetchone()
                current=json.loads(row['context'])
                if row['state'] not in ('pending','sending'): raise Fault(409,'snapshot_changed')
                if current['target'] is None:
                    if row['state'] != 'pending': raise Fault(409,'snapshot_changed')
                    current['target']=target
                    changed=db.execute("UPDATE mapping_operations SET context=? WHERE key=? AND state='pending'",(store.encode(current),key))
                    if changed.rowcount != 1: raise Fault(409,'snapshot_changed')
                context=current
        if context['target'] != target: raise Fault(409,'snapshot_changed')
        wire=WhatsAppWire(store,target_client.agent)
        source={'platform':'whatsapp','archive_namespace':context['namespace'],'session_id':context['session'],'source_chat_id':context['source_chat_id']}
        step=wire.prepare('mapping:'+key,'wa-source-mapping-set-v2',{'source':source,'chat_id':body['target_chat_id'],
                              'expected_revision':body['expected_revision'],'reason':body['reason']})
        with store.transaction() as db:
            if db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone(): raise Fault(409,'snapshot_changed')
            changed=db.execute("UPDATE mapping_operations SET state='sending' WHERE key=? AND state='pending'",(key,))
            if changed.rowcount != 1:
                state=db.execute('SELECT state FROM mapping_operations WHERE key=?',(key,)).fetchone()
                if not state or state['state'] != 'sending': raise Fault(409,'snapshot_changed')
        resuming_unknown = step['state']=='unknown'
        if any(problem.get('source_chat_id') is None for problem in archive.problems()): raise Fault(409,'snapshot_changed')
        if step['state']=='prepared': step=await asyncio.to_thread(wire.send,'mapping:'+key)
        if step['state'] in ('received','unknown'): step=await asyncio.to_thread(wire.reconcile,'mapping:'+key)
        if step['state']=='unknown' and resuming_unknown:
            step=await asyncio.to_thread(wire.retry_unknown,'mapping:'+key)
            if step['state']=='received': step=await asyncio.to_thread(wire.reconcile,'mapping:'+key)
        if step['state'] not in ('operation_confirmed','verified'): raise Fault(503,'server_unavailable')
        remote=await asyncio.to_thread(wire.read_mapping,'mapping:'+key)
        target_after=await asyncio.to_thread(target_client.chat,body['target_chat_id'])
        if target_after != context['target']: raise Fault(409,'snapshot_changed')
        override={**target_after,'revision':remote['mapping']['revision']}
    except Fault: raise
    except DefiniteRejection as exc:
        if exc.code in ('unsupported_capability','target_changed','snapshot_changed','idempotency_conflict'):
            # A capability rejection before dispatch is definite. Never clear a
            # previously sent or unknown operation on a later failure.
            with store.transaction() as db:
                step=db.execute('SELECT state FROM wa_wire_steps WHERE step_id=?',('mapping:'+key,)).fetchone()
                pending=db.execute('SELECT state FROM mapping_operations WHERE key=?',(key,)).fetchone()
                if pending and pending['state'] in ('pending','sending') and (step is None or step['state']=='prepared'):
                    db.execute("UPDATE mapping_operations SET state='rejected' WHERE key=?",(key,))
                    db.execute('UPDATE operations SET status=409,response=? WHERE key=?',(store.encode(_error(exc.code)),key))
            raise Fault(409,exc.code) from None
        raise Fault(503,'server_unavailable') from None
    except (UnknownReply,OSError,ValueError): raise Fault(503,'server_unavailable') from None
    with store.transaction() as db:
        existing=db.execute('SELECT * FROM operations WHERE key=?',(key,)).fetchone()
        pending=db.execute('SELECT * FROM mapping_operations WHERE key=?',(key,)).fetchone()
        if pending['state'] not in ('pending','sending'):
            return JSONResponse(json.loads(existing['response']),status_code=existing['status'])
        if db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone(): raise Fault(409,'snapshot_changed')
        current=db.execute('SELECT data,scope FROM mappings WHERE chat_id=?',(body['archive_chat_id'],)).fetchone()
        actual={'data':current['data'],'scope':current['scope']} if current else None
        versions=[v for v in archive.index().values() if v['chat_id']==context['archive_chat_id']]
        if any(problem.get('source_chat_id') is None for problem in archive.problems()): raise Fault(409,'snapshot_changed')
        if actual != context['expected'] or not versions or {v['source_chat_id'] for v in versions}!={context['source_chat_id']}:
            raise Fault(409,'snapshot_changed')
        status,result=action(db,body,target_override=override)
        result={'schema_version':2,'source':'whatsapp','mapping':result['mapping']}
        db.execute("UPDATE mapping_operations SET state='confirmed' WHERE key=?",(key,))
        db.execute('UPDATE operations SET status=?,response=? WHERE key=?',(status,store.encode(result),key))
        return JSONResponse(result,status_code=status)


def _restored_mapping_history(db, key, context, remote):
    """Prove local history and determine whether this result was superseded."""
    operation=db.execute('SELECT status,response FROM operations WHERE key=?',(key,)).fetchone()
    if not operation: raise Fault(409,'snapshot_changed')
    if operation['status'] != 200:
        return None  # The remote commit preceded the local mapping update.
    saved=json.loads(operation['response'])
    if saved.get('schema_version')!=2 or saved.get('source')!='whatsapp' or not isinstance(saved.get('mapping'),dict):
        raise Fault(409,'snapshot_changed')
    mapping=saved['mapping']; target=context['target']; body=context['body']
    if (mapping.get('archive_chat_id') != context['archive_chat_id'] or mapping.get('target_chat_id') != body['target_chat_id'] or
        mapping.get('target_name') != target['name'] or mapping.get('revision') != remote['mapping']['revision'] or
        remote['mapping']['chat_id'] != mapping['target_chat_id'] or target['platform'] != 'whatsapp' or target['instance_ref'] != context['instance_ref']):
        raise Fault(409,'snapshot_changed')
    before=None
    if context['expected'] is not None:
        before={'mapping':json.loads(context['expected']['data']),**json.loads(context['expected']['scope'])}
    after={'mapping':mapping,'target_instance_ref':context['instance_ref'],'target_platform':'whatsapp'}
    events=[json.loads(r['data']) for r in db.execute('SELECT data FROM mapping_events ORDER BY id')]
    events=[event for event in events if event.get('archive_chat_id') == context['archive_chat_id']]
    matches=[i for i,event in enumerate(events) if event.get('previous')==before and event.get('current')==after and
             event.get('revision')==mapping['revision'] and event.get('reason')==body['reason']]
    if len(matches)!=1: raise Fault(409,'snapshot_changed')
    index=matches[0]; current=after
    for event in events[index+1:]:
        if event.get('previous') != current or not isinstance(event.get('current'),dict): raise Fault(409,'snapshot_changed')
        current=event['current']
    row=db.execute('SELECT data,scope FROM mappings WHERE chat_id=?',(context['archive_chat_id'],)).fetchone()
    if not row or current != {'mapping':json.loads(row['data']),**json.loads(row['scope'])}:
        raise Fault(409,'snapshot_changed')
    # A locally unfinished successor can be identified only by its saved CAS
    # predecessor, not by timestamps, list order, or SQLite rowid.
    later=False
    for item in db.execute("SELECT key,context FROM mapping_operations WHERE key!=? AND state IN ('restore_unverified','confirmed','pending','sending')",(key,)):
        successor=json.loads(item['context']); expected=successor.get('expected')
        if successor.get('archive_chat_id')!=context['archive_chat_id'] or not isinstance(expected,dict): continue
        try: predecessor={'mapping':json.loads(expected['data']),**json.loads(expected['scope'])}
        except (ValueError,KeyError,TypeError): raise Fault(409,'snapshot_changed') from None
        if predecessor == current: later=True
    return {'mapping':mapping,'historical':index < len(events)-1 or later}


async def reconcile_whatsapp_restore(request,store,archive,target_client,body_parser,action):
    """Read-only remote reconciliation of a mapping from a restored copy."""
    from .whatsapp_wire import WhatsAppWire
    from .submission import DefiniteRejection, UnknownReply
    body=await body_parser(request)
    if not isinstance(body,dict) or set(body)!={'key'} or not isinstance(body['key'],str) or not 0<len(body['key'])<=200:
        raise Fault(422,'invalid_input')
    key=body['key']
    with whatsapp_mapping_lock(store):
        wire=WhatsAppWire(store,target_client.agent)
        wire.interrupted_mapping()
        if any(problem.get('source_chat_id') is None for problem in archive.problems()): raise Fault(409,'snapshot_changed')
        with store.connect() as db:
            if not db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone(): raise Fault(409,'snapshot_changed')
            row=db.execute('SELECT state,context FROM mapping_operations WHERE key=?',(key,)).fetchone()
            if not row: raise Fault(404,'not_found')
            context=json.loads(row['context'])
            if row['state']=='confirmed':
                current=db.execute('SELECT data FROM mappings WHERE chat_id=?',(context['archive_chat_id'],)).fetchone()
                if not current: raise Fault(409,'snapshot_changed')
                return JSONResponse({'schema_version':2,'source':'whatsapp','mapping':json.loads(current['data'])})
            if row['state']!='restore_unverified' or context['instance_ref'] != target_client.agent.instance_ref or context['target'] is None:
                raise Fault(409,'snapshot_changed')
            if context['namespace'] != str(archive.namespace) or context['session'] != archive.session:
                raise Fault(409,'snapshot_changed')
            step_exists=db.execute('SELECT 1 FROM wa_wire_steps WHERE step_id=?',('mapping:'+key,)).fetchone()
            if not step_exists: raise Fault(409,'snapshot_changed')
        try:
            step=wire.prepare('mapping:'+key,'wa-source-mapping-set-v2',{
                'source':{'platform':'whatsapp','archive_namespace':context['namespace'],'session_id':context['session'],'source_chat_id':context['source_chat_id']},
                'chat_id':context['body']['target_chat_id'],'expected_revision':context['body']['expected_revision'],'reason':context['body']['reason']})
            # A prepared/unknown historical copy never proves that the server
            # did not commit later. Restore reconciliation performs no execute.
            # Even a prior partial local verification must obtain a fresh typed
            # lookup from this instance before concluding this restore pass.
            if step['state'] in ('operation_confirmed','verified'):
                with store.transaction() as db:
                    db.execute("UPDATE wa_wire_steps SET state='unknown' WHERE step_id=? AND state IN ('operation_confirmed','verified')",('mapping:'+key,))
                step={**step,'state':'unknown'}
            if step['state'] in ('unknown','received'): step=await asyncio.to_thread(wire.reconcile,'mapping:'+key)
            if step['state'] not in ('operation_confirmed','verified'): raise Fault(409,'snapshot_changed')
            # A past result need not equal the currently active mapping. Its
            # operation lookup and preserved local history establish that fact.
            operation=json.loads(step['response'])['payload']['result']['result']
            with store.connect() as db:
                history=_restored_mapping_history(db,key,context,operation)
            if history and history['historical']:
                remote=await asyncio.to_thread(wire.verify_historical_mapping,'mapping:'+key)
                target=context['target']
            else:
                remote=await asyncio.to_thread(wire.read_mapping,'mapping:'+key)
                target=await asyncio.to_thread(target_client.chat,context['body']['target_chat_id'])
                if target != context['target'] or target['platform']!='whatsapp': raise Fault(409,'snapshot_changed')
            versions=[v for v in archive.index().values() if v['chat_id']==context['archive_chat_id']]
            if not versions or {v['source_chat_id'] for v in versions}!={context['source_chat_id']}:
                raise Fault(409,'snapshot_changed')
        except Fault: raise
        except (DefiniteRejection,UnknownReply,OSError,ValueError): raise Fault(503,'server_unavailable') from None
        with store.transaction() as db:
            if not db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone(): raise Fault(409,'snapshot_changed')
            row=db.execute('SELECT state,context FROM mapping_operations WHERE key=?',(key,)).fetchone()
            if not row or row['state']!='restore_unverified' or json.loads(row['context']) != context: raise Fault(409,'snapshot_changed')
            current=db.execute('SELECT data,scope FROM mappings WHERE chat_id=?',(context['archive_chat_id'],)).fetchone()
            actual={'data':current['data'],'scope':current['scope']} if current else None
            history_now=_restored_mapping_history(db,key,context,remote)
            if history_now != history: raise Fault(409,'snapshot_changed')
            expected_mapping={'archive_chat_id':context['archive_chat_id'],'target_chat_id':remote['mapping']['chat_id'],
                              'target_name':target['name'],'revision':remote['mapping']['revision']}
            expected_scope={'target_instance_ref':target['instance_ref'],'target_platform':'whatsapp'}
            if history and history['historical']:
                mapping=history['mapping']
            elif actual and json.loads(actual['data'])==expected_mapping and json.loads(actual['scope'])==expected_scope:
                mapping=expected_mapping
            elif actual==context['expected']:
                override={**target,'revision':remote['mapping']['revision']}
                _,value=action(db,context['body'],target_override=override)
                mapping=value['mapping']
            else: raise Fault(409,'snapshot_changed')
            response={'schema_version':2,'source':'whatsapp','mapping':mapping}
            db.execute("UPDATE mapping_operations SET state='confirmed' WHERE key=? AND state='restore_unverified'",(key,))
            db.execute('UPDATE operations SET status=200,response=? WHERE key=?',(store.encode(response),key))
            db.execute("INSERT INTO events(task_id,kind,data) VALUES (NULL,'restore_mapping_verified',?)",(store.encode({'archive_chat_id':context['archive_chat_id'],'key':key,'instance_ref':context['instance_ref']}),))
            return JSONResponse(response)
