"""Explicit, correlated local DaData lookup; no default network transport."""
import asyncio
import hashlib
import json
import re
import unicodedata
from uuid import uuid4

from fastapi import Request
from fastapi.responses import JSONResponse
import trading
from .routes import exact, require, row_data, timestamp
from .store import Fault
from .readback import validate_v3


def candidate_class(identity, candidate):
    missing = False
    for field in ('inn', 'name', 'kpp', 'ogrn'):
        expected, actual = identity[field], candidate[field]
        if field == 'name':
            expected = None if expected is None or not expected.strip(' ') else unicodedata.normalize('NFC', expected)
            actual = None if actual is None or not actual.strip(' ') else unicodedata.normalize('NFC', actual)
        if field != 'inn' and expected is None:
            continue
        if actual is None:
            missing = True
        elif actual != expected:
            return 'conflict'
    return 'partial' if missing else 'exact'


def classify(identity, candidates):
    if not candidates:
        raise ValueError('empty successful result')
    classes = [candidate_class(identity, candidate) for candidate in candidates]
    if 'partial' in classes or classes.count('exact') > 1:
        status = 'ambiguous'
    elif classes.count('exact') == 1:
        status = 'match'
    else:
        status = 'mismatch'
    return status, classes


def register_dadata(app, store, body_parser, hook, suggest_hook=None, details_hook=None):
    # This protected table survives process death; pending requests are never
    # silently resent. The operations table keeps completed idempotent replies.
    with store.transaction() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS company_checks (
            operation_key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, context TEXT NOT NULL,
            response TEXT, result TEXT)''')
        db.execute('''CREATE TABLE IF NOT EXISTS company_details_cache (
            instance_ref TEXT NOT NULL, identifiers TEXT NOT NULL, response TEXT NOT NULL,
            stored_at TEXT NOT NULL, request_order INTEGER NOT NULL,
            PRIMARY KEY(instance_ref, identifiers))''')

    def details_context(db, task_id, position_id, body):
        exact(body, ['expected_revision', 'identifiers'])
        identifiers = body['identifiers']
        exact(identifiers, ['inn', 'kpp', 'ogrn'])
        patterns = {'inn': r'(?:[0-9]{10}|[0-9]{12})', 'kpp': r'[0-9]{9}', 'ogrn': r'(?:[0-9]{13}|[0-9]{15})'}
        require(bool(identifiers['inn'] or identifiers['ogrn']))
        require(all(value is None or isinstance(value, str) and re.fullmatch(patterns[key], value)
                    for key, value in identifiers.items()))
        task = store.task(db, task_id)
        draft = row_data(db, 'drafts', task_id, position_id)
        require(draft['revision'] == body['expected_revision'], 'stale_revision', 409)
        mapping = db.execute('SELECT scope FROM mappings WHERE chat_id=?', (task['chat_id'],)).fetchone()
        require(bool(mapping), 'blocked')
        return identifiers, task, json.loads(mapping['scope'])

    @app.post('/local/v1/tasks/{task_id}/drafts/{position_id}/company-details/saved')
    async def saved_company_details(request: Request, task_id: str, position_id: str):
        body = await body_parser(request)
        with store.connect() as db:
            identifiers, _, scope = details_context(db, task_id, position_id, body)
            clauses = ['instance_ref=?']
            params = [scope['target_instance_ref']]
            for key, value in identifiers.items():
                if value is not None:
                    clauses.append("json_extract(identifiers,'$." + key + "')=?")
                    params.append(value)
            rows = db.execute('SELECT response,stored_at FROM company_details_cache WHERE '
                              + ' AND '.join(clauses)
                              + " ORDER BY json_extract(response,'$.possibly_truncated') ASC, request_order DESC", params).fetchall()
        items = []
        seen = set()
        for row in rows:
            snapshot = json.loads(row['response'])
            groups = {}
            for candidate in snapshot['candidates']:
                if any(value is not None and candidate[key] != value for key, value in identifiers.items()):
                    continue
                identity = store.encode({key: candidate[key] for key in ('inn', 'kpp', 'ogrn')})
                groups.setdefault(identity, []).append(candidate)
            for identity, matching in groups.items():
                if identity in seen:
                    continue
                seen.add(identity)
                items.append({'snapshot': {**snapshot, 'candidates': matching}, 'stored_at': row['stored_at']})
        result = {'items': items}
        require(len(store.encode(result).encode('utf-8')) <= 1_000_000, 'result_too_large')
        return JSONResponse(result)

    @app.post('/local/v1/tasks/{task_id}/drafts/{position_id}/company-details')
    async def company_details(request: Request, task_id: str, position_id: str):
        body = await body_parser(request)
        with store.transaction() as db:
            identifiers, task, scope = details_context(db, task_id, position_id, body)
            instance = scope['target_instance_ref']
            task_revision = task['revision']
            db.execute("INSERT OR IGNORE INTO metadata(key,value) VALUES ('company_details_request_order','0')")
            db.execute("UPDATE metadata SET value=CAST(value AS INTEGER)+1 WHERE key='company_details_request_order'")
            order = int(db.execute("SELECT value FROM metadata WHERE key='company_details_request_order'").fetchone()[0])
        if not callable(details_hook): raise Fault(503, 'server_unavailable')
        lookup = {'kind':'dadata_details_request','schema_version':3,'request_id':str(uuid4()),'identifiers':identifiers}
        try:
            response = await asyncio.to_thread(details_hook, instance, lookup)
            if (not validate_v3('enrichment','DadataDetailsResponse',response)
                    or response['request_id'] != lookup['request_id']
                    or any(any(value is not None and candidate[key] != value for key, value in identifiers.items())
                           or any(candidate[key] is not None and candidate['data'].get(key) != candidate[key]
                                  for key in identifiers)
                           for candidate in response['candidates'])):
                raise ValueError('invalid response')
        except Exception:
            raise Fault(503, 'server_unavailable')
        with store.transaction() as db:
            _, task, latest_scope = details_context(db, task_id, position_id, body)
            require(task['revision'] == task_revision and latest_scope == scope, 'stale_revision', 409)
            if response['state'] == 'ok':
                stored_at = timestamp()
                entries = {store.encode(identifiers): response}
                candidates = {}
                for candidate in response['candidates']:
                    identity = {key: candidate[key] for key in ('inn', 'kpp', 'ogrn')}
                    if identity['inn'] or identity['ogrn']:
                        candidates.setdefault(store.encode(identity), []).append(candidate)
                for key, matching in candidates.items():
                    if key not in entries:
                        entries[key] = {**response, 'candidates': matching}
                for key, snapshot in entries.items():
                    db.execute('''INSERT INTO company_details_cache VALUES (?,?,?,?,?)
                                  ON CONFLICT(instance_ref,identifiers) DO UPDATE SET
                                  response=excluded.response,stored_at=excluded.stored_at,request_order=excluded.request_order
                                  WHERE excluded.request_order > company_details_cache.request_order
                                    AND (json_extract(excluded.response,'$.possibly_truncated')=0
                                         OR json_extract(company_details_cache.response,'$.possibly_truncated')=1)''',
                               (instance, key, store.encode(snapshot), stored_at, order))
        return JSONResponse(response)

    @app.post('/local/v1/tasks/{task_id}/drafts/{position_id}/company-suggest')
    async def company_suggest(request: Request, task_id: str, position_id: str):
        body = await body_parser(request)
        exact(body, ['expected_revision', 'query'])
        query = body['query']
        require(isinstance(query, str) and bool(query.strip()) and len(query) <= 512)
        with store.transaction() as db:
            task = store.task(db, task_id)
            draft = row_data(db, 'drafts', task_id, position_id)
            require(draft['revision'] == body['expected_revision'], 'stale_revision', 409)
            require(draft['status'] not in ('already_accounted','submitting','saved','partial','unknown'), 'blocked')
            mapping = db.execute('SELECT scope FROM mappings WHERE chat_id=?', (task['chat_id'],)).fetchone()
            require(bool(mapping), 'blocked')
            instance = json.loads(mapping['scope'])['target_instance_ref']
            task_revision = task['revision']
        if not callable(suggest_hook): raise Fault(503, 'server_unavailable')
        lookup = {'kind':'dadata_suggest_request','schema_version':3,'request_id':str(uuid4()),'query':query.strip()}
        try:
            response = await asyncio.to_thread(suggest_hook, instance, lookup)
            if not validate_v3('enrichment','DadataLookupResponse',response) or response['request_id'] != lookup['request_id'] or len(response['candidates']) > 20:
                raise ValueError('invalid response')
        except Exception:
            raise Fault(503, 'server_unavailable')
        with store.transaction() as db:
            task = store.task(db, task_id)
            draft = row_data(db, 'drafts', task_id, position_id)
            mapping = db.execute('SELECT scope FROM mappings WHERE chat_id=?', (task['chat_id'],)).fetchone()
            require(task['revision'] == task_revision and draft['revision'] == body['expected_revision']
                    and bool(mapping) and json.loads(mapping['scope'])['target_instance_ref'] == instance,
                    'stale_revision', 409)
        return JSONResponse(response)

    @app.post('/local/v1/tasks/{task_id}/drafts/{position_id}/company-check')
    async def company_check(request: Request, task_id: str, position_id: str):
        body = await body_parser(request)
        exact(body, ['expected_revision'])
        key = request.headers.get('idempotency-key')
        require(isinstance(key, str) and 0 < len(key) <= 200, 'invalid_input', 400)
        require(isinstance(body['expected_revision'], str) and bool(body['expected_revision']))
        digest = hashlib.sha256(store.encode({'method':request.method,'path':request.url.path,'query':[],
                    'body':{'present':True,'value':body}}).encode()).hexdigest()
        with store.transaction() as db:
            op = db.execute('SELECT * FROM operations WHERE key=?', (key,)).fetchone()
            if op:
                require(op['fingerprint'] == digest, 'idempotency_conflict', 409)
                return JSONResponse(json.loads(op['response']), status_code=op['status'])
            prior = db.execute('SELECT * FROM company_checks WHERE operation_key=?', (key,)).fetchone()
            if prior:
                require(prior['fingerprint'] == digest, 'idempotency_conflict', 409)
                raise Fault(409, 'blocked')
            task = store.task(db, task_id)
            draft = row_data(db, 'drafts', task_id, position_id)
            require(draft['revision'] == body['expected_revision'], 'stale_revision', 409)
            require(draft['status'] not in ('already_accounted','submitting','saved','partial','unknown'), 'blocked')
            identity = draft['company_identity']
            require(isinstance(identity['inn'], str) and trading.valid_inn(identity['inn']))
            mapping = db.execute('SELECT scope FROM mappings WHERE chat_id=?', (task['chat_id'],)).fetchone()
            require(bool(mapping), 'blocked')
            instance = json.loads(mapping['scope'])['target_instance_ref']
            if not callable(hook): raise Fault(503, 'server_unavailable')
            lookup = {'kind':'dadata_lookup_request','schema_version':3,'request_id':str(uuid4()),
                      'identifiers':{k:identity[k] for k in ('inn','kpp','ogrn')}}
            require(validate_v3('enrichment','DadataLookupRequest',lookup))
            context = {'task_id':task_id,'task_revision':task['revision'],'position_id':position_id,
                       'position_revision':draft['revision'],'target_instance_ref':instance,
                       'identity_snapshot':identity,'request':lookup}
            db.execute('INSERT INTO company_checks VALUES (?,?,?,NULL,NULL)', (key,digest,store.encode(context)))
            pending = {'code':'blocked','request_id':str(uuid4()),'fields':None}
            db.execute('INSERT INTO operations VALUES (?,?,?,?)',(key,digest,409,store.encode(pending)))
        error_code = 'invalid_response'
        try:
            response = await asyncio.to_thread(hook, instance, lookup)
            if not validate_v3('enrichment','DadataLookupResponse',response) or response['request_id'] != lookup['request_id']:
                raise ValueError('invalid response')
        except Exception as exc:
            if isinstance(exc, TimeoutError): error_code = 'timeout'
            elif isinstance(exc, OSError): error_code = 'network'
            response = None
        state = response['state'] if response is not None else ('unavailable' if error_code in ('network','timeout') else 'error')
        candidates = response['candidates'] if response is not None else []
        checked_at = response['checked_at'] if response is not None else timestamp()
        assessment_error = response['error_code'] if response is not None else error_code
        status = classify(identity,candidates)[0] if state == 'ok' else state
        assessment = {'kind':'dadata_assessment','assessment_id':str(uuid4()),'position_id':position_id,
            'position_revision':context['position_revision'],'target_instance_ref':instance,'identity_snapshot':identity,
            'lookup_request_id':lookup['request_id'],'checked_at':checked_at,'status':status,
            'candidates':candidates,'selected_candidate_index':None,'selection_reason':None,
            'error_code':assessment_error}
        require(validate_v3('enrichment','DadataAssessment',assessment), 'invalid_input')
        with store.transaction() as db:
            task = store.task(db,task_id)
            draft = row_data(db,'drafts',task_id,position_id)
            mapping = db.execute('SELECT scope FROM mappings WHERE chat_id=?',(task['chat_id'],)).fetchone()
            current = (task['revision']==context['task_revision'] and draft['revision']==context['position_revision']
                       and draft['company_identity']==identity and bool(mapping)
                       and json.loads(mapping['scope'])['target_instance_ref']==instance)
            freshness = 'current' if current else 'stale'
            result = {'schema_version':3,'assessment':assessment,'assessment_freshness':freshness}
            if current:
                draft['dadata_assessment'] = assessment
                draft['dadata_assessment_freshness'] = 'current'
                db.execute('UPDATE drafts SET data=? WHERE task_id=? AND id=?',(store.encode(draft),task_id,position_id))
            db.execute('UPDATE company_checks SET response=?,result=? WHERE operation_key=?',
                       (store.encode(response) if response is not None else None,store.encode(result),key))
            db.execute('UPDATE operations SET status=200,response=? WHERE key=? AND fingerprint=?',
                       (store.encode(result),key,digest))
        return JSONResponse(result)
