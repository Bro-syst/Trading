"""Local-only FastAPI boundary for the isolated analysis store.

Run only with a loopback bind. This module does not send Telegram messages.
"""
import asyncio
import base64
import datetime as dt
import hmac
import hashlib
import json
import re
import secrets
import socket
import threading
from pathlib import Path
import time
import uuid
from urllib.parse import urlsplit
from fastapi import FastAPI, Request
from starlette.exceptions import HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from .archive import Archive, ArchiveUnavailable, edited_at, source_edits
from .manual_source import ManualSource
from .store import Fault, LocalStore
from .routes import task_event
from .telegram_health import TelegramHealth


def now(): return dt.datetime.now(dt.timezone.utc).isoformat()
def uid(): return str(uuid.uuid4())
def ok(**values): return {'schema_version':3, **values}
def fault(code, status=422): raise Fault(status, code)
def keys(body, names):
    if not isinstance(body, dict) or set(body) != set(names): fault('invalid_input')

def validate_task_values(body):
    if body['kind'] not in (None,'company','invoice'): fault('invalid_input')
    for field in ('title','instruction'):
        if body[field] is not None and (not isinstance(body[field],str) or len(body[field])>16384): fault('invalid_input')
    for field,pattern in (('source_rate',r'(0|[1-9][0-9]{0,5})(\.[0-9]{1,6})?'),('final_rate',r'(0|[1-9][0-9]{0,6})(\.[0-9]{1,6})?'),('markup_pp',r'-?(0|[1-9][0-9]{0,5})(\.[0-9]{1,6})?')):
        value=body[field]
        if value is not None and (not isinstance(value,str) or not re.fullmatch(pattern,value)): fault('invalid_input')

def validate_scope(db,task_id,scope,versions):
    if not isinstance(scope,dict) or set(scope)!={'kind','source_version_ids','position_ids'}: fault('invalid_input')
    sources,positions=scope['source_version_ids'],scope['position_ids']
    if not isinstance(sources,list) or not isinstance(positions,list) or not all(isinstance(x,str) for x in sources+positions) or len(sources)!=len(set(sources)) or len(positions)!=len(set(positions)): fault('invalid_input')
    if scope['kind']=='selected_sources':
        if not sources or positions or not set(sources)<=set(versions): fault('invalid_input')
    elif scope['kind']=='selected_positions' and task_id:
        if sources or not positions: fault('invalid_input')
        for position in positions:
            if not db.execute('SELECT 1 FROM drafts WHERE task_id=? AND id=?',(task_id,position)).fetchone(): fault('invalid_input')
    else: fault('invalid_input')

def create_app(archive_path, state_path, *, namespace, password, origin, analysis_hook=None, submission_hook=None, target_chats_hook=None, ledger_path=None, company_lookup_hook=None, company_search_hook=None, submission_target=None, prior_card_hook=None, company_dadata_hook=None, company_suggest_hook=None, company_details_hook=None, target_client=None, manual_path=None, collector_port=None, source_kind='telegram', source_session=None):
    parsed = urlsplit(origin)
    if parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1','localhost','::1') or parsed.path or parsed.query or parsed.fragment or not password:
        raise ValueError('loopback origin and nonempty password required')
    host = parsed.netloc
    # Messages added by hand live beside the local state, never inside the collector archive.
    # Manual input is a Telegram-mode feature: WhatsAppSource has no extra roots and a
    # different ident() signature, so in WhatsApp mode the manual routes are not registered.
    if manual_path and source_kind != 'telegram': raise ValueError('manual input applies only to Telegram mode')
    manual = ManualSource(manual_path or f'{Path(state_path).expanduser()}.manual') if source_kind == 'telegram' else None
    if source_kind == 'whatsapp':
        from .whatsapp_source import WhatsAppSource
        archive = WhatsAppSource(archive_path, namespace, source_session)
    elif source_kind == 'telegram':
        archive = Archive(archive_path, namespace, extra_roots=[manual.root])
    else: raise ValueError('unsupported source')
    store = LocalStore(state_path, archive)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store, app.state.archive = store, archive
    if source_kind == 'whatsapp' and target_client is not None:
        from .whatsapp_wire import WhatsAppWire
        from .mapping_ops import whatsapp_mapping_lock
        try:
            with whatsapp_mapping_lock(store):
                WhatsAppWire(store, target_client.agent).interrupted_mapping()
        except Fault as exc:
            if exc.code != 'busy': raise
    sessions, attempts = {}, []
    message_cursor_secret = secrets.token_bytes(32)
    media_types = {'.mjs': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml'}
    assets = {
        f'/assets/{name}': media_types[name[name.rindex('.'):]]
        for name in ('icon-close.svg', 'icon-collapse.svg', 'icon-expand.svg', 'icon-clock.svg', 'icon-resume.svg', 'workspace.mjs', 'feed.mjs', 'intake.mjs', 'prefill.mjs', 'bank-check.mjs', 'editor.mjs', 'rates.mjs', 'company-details.mjs', 'groups.mjs', 'requests-export.mjs', 'approval.mjs', 'response-validation.mjs', 'response-routes.mjs', 'response-validators.mjs', 'workspace.css')
    }
    static = Path(__file__).with_name('static')
    ui_routes = re.compile(rb'/|/chats/[0-9a-fA-F-]{36}(?:/tasks/[0-9a-fA-F-]{36})?')
    ui_policy = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:; "
                 "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")

    @app.middleware('http')
    async def guard(request, call_next):
        try:
            raw_path = request.scope.get('raw_path', b'')
            if request.headers.get('host') != host:
                raise Fault(403, 'forbidden')
            if request.client and request.client.host not in ('127.0.0.1','::1','testclient'):
                raise Fault(403, 'forbidden')
            path = request.url.path
            if request.method == 'GET' and not request.scope.get('query_string') and (
                    ui_routes.fullmatch(raw_path) or path in assets and raw_path == path.encode()):
                media = assets.get(path, 'text/html')
                filename = path.rsplit('/', 1)[-1] if path in assets else 'index.html'
                response = Response((static / filename).read_bytes(), media_type=media)
                response.headers.update({'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
                                         'X-Frame-Options': 'DENY', 'Content-Security-Policy': ui_policy,
                                         'Referrer-Policy': 'no-referrer'})
                return response
            if not re.fullmatch(rb'/local/v[12](?:/[A-Za-z0-9_-]+)*', raw_path):
                raise Fault(403,'forbidden')
            if request.scope.get('query_string'):
                pairs = request.query_params.multi_items()
                preview = re.fullmatch(r'/local/v1/files/[A-Za-z0-9_-]+/preview', request.url.path)
                freshness = re.fullmatch(r'/local/v[12]/(?:chats|tasks/[A-Za-z0-9_-]+/analysis/[A-Za-z0-9_-]+)',
                                         request.url.path)
                target_query = request.url.path == '/local/v1/target-chats' and all(
                    k in ('query', 'cursor', 'limit') for k, _ in pairs
                ) and len({k for k, _ in pairs}) == len(pairs)
                messages_query = re.fullmatch(r'/local/v[12]/chats/[A-Za-z0-9_-]+/messages', request.url.path) and all(
                    k in ('cursor', 'limit', 'from', 'to') for k, _ in pairs
                ) and len({k for k, _ in pairs}) == len(pairs)
                submissions_query = request.url.path == '/local/v1/submissions' and all(
                    k in ('task_id', 'cursor', 'limit') for k, _ in pairs
                ) and len({k for k, _ in pairs}) == len(pairs)
                cursor_query = (request.url.path in ('/local/v1/mappings/history','/local/v2/mappings/history') or
                    re.fullmatch(r'/local/v1/tasks/[A-Za-z0-9_-]+/(?:history|links/history|messages)', request.url.path) or
                    re.fullmatch(r'/local/v1/chats/[A-Za-z0-9_-]+/messages/[A-Za-z0-9_-]+/versions/[A-Za-z0-9_-]+/tasks', request.url.path)) and all(
                    k in ('cursor', 'limit') for k, _ in pairs
                ) and len({k for k, _ in pairs}) == len(pairs)
                task_query = re.fullmatch(r'/local/v1/chats/[A-Za-z0-9_-]+/tasks', request.url.path) and all(
                    k in ('cursor', 'limit', 'state') for k, _ in pairs
                ) and len({k for k, _ in pairs}) == len(pairs)
                claim_query = re.fullmatch(r'/local/v[12]/tasks/[A-Za-z0-9_-]+/claim-composition', path) and all(
                    k in ('source_version_id', 'cursor', 'limit') for k, _ in pairs
                ) and len({k for k, _ in pairs}) == len(pairs)
                # The export of a day takes the same half-open UTC interval and the browser offset for the times shown.
                export_query = request.url.path == '/local/v1/requests-export' and {k for k, _ in pairs} == {'from', 'to', 'offset'} and len(pairs) == 3
                # The chat list may count a day: a half-open UTC interval [from, to) chosen by the browser.
                chats_query = request.url.path == '/local/v1/chats' and len({k for k, _ in pairs}) == len(pairs) and all(
                    k in ('refresh', 'from', 'to') for k, _ in pairs
                ) and all(v == 'force' for k, v in pairs if k == 'refresh')
                valid = request.method == 'GET' and (
                    preview and len(pairs) == 1 and pairs[0][0] == 'version_id' and pairs[0][1]
                    or chats_query or export_query
                    or freshness and pairs == [('refresh', 'force')]
                    or target_query or submissions_query or messages_query or cursor_query or task_query or claim_query
                )
                if not valid:
                    raise Fault(400,'invalid_input')
            if source_kind == 'whatsapp' and (path in ('/local/v1/chats', '/local/v1/mappings') or path.startswith('/local/v1/manual/') or re.fullmatch(r'/local/v1/chats/[A-Za-z0-9_-]+/messages', path) or path.startswith('/local/v1/submissions') or path.startswith('/local/v1/mappings') or re.fullmatch(r'/local/v1/tasks/[A-Za-z0-9_-]+/prepare', path)):
                raise Fault(422, 'unsupported_capability')
            token = request.cookies.get('local_session')
            session = sessions.get(token)
            stamp = time.monotonic()
            if session and (stamp-session['created'] > 28800 or stamp-session['used'] > 1800):
                sessions.pop(token,None); session = None
            if session: session['used'] = stamp
            request.state.session = session
            path = request.url.path
            if path not in ('/local/v1/login','/local/v1/session') and not session: raise Fault(401,'session_expired')
            if request.method in ('POST','PATCH'):
                if request.headers.get('origin') != origin: raise Fault(403,'forbidden')
                if path != '/local/v1/login' and (not session or not hmac.compare_digest(request.headers.get('x-csrf-token',''),session['csrf'])): raise Fault(403,'forbidden')
                limit = 21*1024*1024 if path == '/local/v1/manual/uploads' else 1000000
                if int(request.headers.get('content-length','0')) > limit: raise Fault(413,'file_too_large' if limit > 1000000 else 'result_too_large')
            response = await call_next(request)
        except Fault as e:
            response = JSONResponse({'code':e.code,'request_id':uid(),'fields':e.fields},status_code=e.status)
        except (ValueError, TypeError):
            response = JSONResponse({'code':'invalid_input','request_id':uid(),'fields':None},status_code=400)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Content-Security-Policy'] = "default-src 'none'; frame-ancestors 'none'"
        return response

    @app.exception_handler(Fault)
    async def handle_fault(request, e): return JSONResponse({'code':e.code,'request_id':uid(),'fields':e.fields},status_code=e.status)
    @app.exception_handler(HTTPException)
    async def handle_http(request,e): return JSONResponse({'code':'not_found' if e.status_code==404 else 'invalid_input','request_id':uid(),'fields':None},status_code=e.status_code)
    @app.exception_handler(RequestValidationError)
    async def handle_validation(request,e): return JSONResponse({'code':'invalid_input','request_id':uid(),'fields':None},status_code=422)
    @app.exception_handler(ArchiveUnavailable)
    async def handle_archive(request,e): return JSONResponse({'code':'archive_unavailable','request_id':uid(),'fields':None},status_code=503)

    async def body(request):
        raw = await request.body()
        if len(raw)>1000000: fault('result_too_large',413)
        def pairs(items):
            result = {}
            for k,v in items:
                if k in result: raise ValueError()
                result[k]=v
            return result
        try:
            data=json.loads(raw.decode('utf-8'),object_pairs_hook=pairs,parse_constant=lambda x: (_ for _ in ()).throw(ValueError()))
            json.dumps(data,ensure_ascii=False,allow_nan=False).encode('utf-8')
            return data
        except (UnicodeError, ValueError, TypeError): fault('invalid_input',400)

    async def mutation(request, action):
        value = await body(request)
        status, result = await asyncio.to_thread(
            store.mutate, request.headers.get('idempotency-key'), request.method, request.url.path, value,
            lambda db: action(db, value))
        return JSONResponse(result,status_code=status)

    @app.get('/local/v1/session')
    def session(request:Request):
        s = request.state.session
        return ok(authenticated=bool(s), csrf_token=s['csrf'] if s else None)

    @app.post('/local/v1/login')
    async def login(request:Request):
        payload=await body(request); keys(payload,['password'])
        stamp=time.monotonic(); attempts[:] = [x for x in attempts if stamp-x<60]
        if len(attempts)>=5: fault('rate_limited',429)
        attempts.append(stamp)
        if not isinstance(payload['password'],str) or not hmac.compare_digest(payload['password'], password): fault('session_expired',401)
        token=secrets.token_urlsafe(32); csrf=secrets.token_urlsafe(32)
        sessions[token]={'csrf':csrf,'created':stamp,'used':stamp}
        response=JSONResponse(ok(authenticated=True,csrf_token=csrf)); response.set_cookie('local_session',token,httponly=True,samesite='strict',path='/')
        return response

    @app.post('/local/v1/logout')
    async def logout(request:Request):
        sessions.pop(request.cookies.get('local_session'),None)
        r=JSONResponse(ok(authenticated=False,csrf_token=None)); r.delete_cookie('local_session',path='/'); return r

    def version_state(db, version):
        row = db.execute('SELECT * FROM marks WHERE version_id=?', (version['id'],)).fetchone()
        mark = row['mark'] if row else None
        if version['order_ambiguous']:
            return {'view':'unknown','disposition':'unknown','archive_state':'unknown',
                    'disposition_basis':None,'work_state':'unknown','manual_mark':mark}
        work, resolved = 'idle', False
        for task in db.execute("""SELECT t.id,t.state FROM membership m JOIN tasks t ON m.task_id=t.id
            WHERE m.version_id=?""", (version['id'],)):
            drafts = [json.loads(r[0]) for r in db.execute('SELECT data FROM drafts WHERE task_id=?',(task['id'],))]
            links = [json.loads(r[0]) for r in db.execute('SELECT data FROM links WHERE task_id=?',(task['id'],))]
            if not drafts and task['state'] != 'completed': work = 'in_progress'
            for draft in drafts:
                pid = draft['position_id']
                related = [x for x in links if x['position_id']==pid and x['source_version_id']==version['id']]
                confirmed = any(x['decision']=='confirm' for x in related)
                candidate_row = db.execute('SELECT data FROM position_candidates WHERE task_id=? AND position_id=?',(task['id'],pid)).fetchone()
                if candidate_row:
                    candidates = json.loads(candidate_row[0])
                    subjects = []
                    if version['id'] in candidates['sources']: subjects.append(None)
                    subjects += [fid for fid, parent in candidates['files'].items() if parent == version['id']]
                    pending = any(not any(x['attachment_version_id']==fid and x['decision'] in ('confirm','reject') for x in related) for fid in subjects)
                    if candidates.get('unknown') and not confirmed and not any(x['attachment_version_id'] is None and x['decision']=='reject' for x in related): pending = True
                    applies = confirmed or pending
                else:
                    # Legacy/manual drafts have no complete candidate coverage. An explicit
                    # rejection of the message is the only evidence of non-applicability.
                    rejected = any(x['attachment_version_id'] is None and x['decision']=='reject' for x in related)
                    applies = confirmed or not rejected
                    pending = not confirmed and not rejected
                if not applies: continue
                status = draft['status']
                if status in ('unknown','partial','submitting'):
                    work = 'needs_reconciliation'
                elif pending or status not in ('saved','already_accounted'):
                    if work != 'needs_reconciliation': work = 'in_progress'
                elif confirmed:
                    resolved = True
        basis = ('resolved_positions' if resolved else mark) if work == 'idle' else None
        return {'view':'viewed' if row and row['viewed'] else 'unviewed',
                'disposition':'processed' if basis else 'unprocessed','archive_state':'available',
                'disposition_basis':basis,'work_state':work,'manual_mark':mark}

    @app.get('/local/v1/status')
    def status():
        try:
            index=archive.index(); state='ready'; last=max((v['received_at'] for v in index.values() if v['received_at']),default=None)
            if source_kind == 'whatsapp' and (archive.problems() or any(v['problems'] for v in index.values())): state='partial'
        except ArchiveUnavailable: state='unavailable'; last=None
        return ok(archive={'state':state,'last_received_at':last},agent={'state':'unknown'},target={'label':None,'confirmed':False},markdown='manual')

    collector_probe = {'at': 0.0, 'value': {'state': 'unknown', 'observed_at': None}}
    collector_lock = threading.Lock()

    def probe_collector():
        """Does the collector's loopback port accept a connection? Nothing is sent, so nothing is written or logged there."""
        if collector_port is None:
            return {'state': 'unknown', 'observed_at': None}
        with collector_lock:
            if time.monotonic() - collector_probe['at'] < 5:
                return collector_probe['value']
            try:
                socket.create_connection(('127.0.0.1', collector_port), timeout=1).close()
                state = 'available'
            except ConnectionRefusedError:
                state = 'unavailable'
            except OSError:
                state = 'unknown'
            collector_probe.update(at=time.monotonic(), value={'state': state, 'observed_at': now()})
            return collector_probe['value']

    telegram_health = TelegramHealth()

    @app.get('/local/v1/telegram-health')
    def telegram_health_status():
        return telegram_health.read()

    @app.get('/local/v1/diagnostics')
    def diagnostics():
        # An accepting port does not establish that the collector or delivery works.
        signals = {name: {'state': 'unknown', 'observed_at': None} for name in ('delivery', 'tunnel', 'webhook')}
        return ok(collector=probe_collector(), **signals)

    def sources_changed(db, task, index):
        rows = db.execute('SELECT version_id,source_hash FROM membership WHERE task_id=?', (task['id'],))
        hashes = {row['version_id']: row['source_hash'] for row in rows}
        selected = [index.get(vid) for vid in task['message_versions']]
        if any(not version or not version['current'] or version['sha256'] != hashes.get(version['id'])
               for version in selected):
            return True
        files = {version['file']['version_id'] for version in selected
                 if version['file'] and version['file']['received'] == 'saved'}
        return not set(task['file_versions']) <= files

    def ready_positions(db, task, index, changed=None):
        # Reuse the approved preparation checks. Never promote a different
        # revision or a position that already progressed to publication.
        if submission_target is None or task['state'] in ('deferred', 'completed'):
            return set()
        candidates = db.execute("""
            SELECT DISTINCT d.id,c.data AS claim FROM approved_snapshots a
            JOIN json_each(a.data,'$.snapshot.positions') p
            JOIN drafts d ON d.task_id=a.task_id AND d.id=json_extract(p.value,'$.position_id')
            JOIN mappings m ON m.chat_id=?
            JOIN claim_checks c ON c.task_id=a.task_id
            WHERE a.task_id=? AND json_extract(a.data,'$.snapshot.task_revision')=?
              AND json_array_length(a.data,'$.blocking')=0
              AND json_extract(a.data,'$.snapshot.target.instance_ref')=json_extract(m.scope,'$.target_instance_ref')
              AND json_extract(a.data,'$.snapshot.target.instance_ref')=?
              AND json_extract(a.data,'$.snapshot.target.mapping_revision')=json_extract(m.data,'$.revision')
              AND json_extract(a.data,'$.snapshot.target.target_chat_id')=json_extract(m.data,'$.target_chat_id')
              AND c.state='current' AND json_extract(c.data,'$.task_revision')=?
              AND json_extract(p.value,'$.draft_revision')=json_extract(d.data,'$.revision')
              AND json_extract(d.data,'$.status') IN ('needs_review','ready')
              AND NOT EXISTS (SELECT 1 FROM metadata WHERE key='restore_barrier')
        """, (task['chat_id'], task['id'], task['revision'], submission_target.instance_ref, task['revision'])).fetchall()
        if not candidates or (sources_changed(db, task, index) if changed is None else changed):
            return set()
        from .claims import ClaimCoordinator
        try:
            current = ClaimCoordinator(store, ledger_path).capture(task['id'], task['revision'])
        except ArchiveUnavailable:
            return None
        except Fault as exc:
            return set() if exc.code in ('snapshot_changed','stale_revision','blocked','not_found') else None
        expected = json.loads(candidates[0]['claim'])
        return {row['id'] for row in candidates} if current['components'] == expected.get('components') else set()

    def instant(value):
        if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})', value): fault('invalid_input')
        try: return dt.datetime.fromisoformat(value.replace('Z','+00:00')).timestamp()
        except ValueError: fault('invalid_input')

    @app.get('/local/v2/source')
    def source_info():
        return {'schema_version': 2, 'source': source_kind}

    @app.get('/local/v2/chats')
    def chats_v2():
        if source_kind != 'whatsapp': fault('not_found', 404)
        index = archive.index(); grouped = {}
        for v in index.values(): grouped.setdefault(v['chat_id'], []).append(v)
        with store.connect() as db:
            items = []
            for cid, versions in sorted(grouped.items()):
                current = [v for v in versions if v['current']]
                states = [version_state(db, v) for v in current]
                uncertain = any(v['order_ambiguous'] for v in versions)
                pending_mapping = None
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mapping_operations'").fetchone():
                    pending = [r for r in db.execute("SELECT key,context,state FROM mapping_operations WHERE state IN ('pending','sending','restore_unverified') ORDER BY rowid")
                               if json.loads(r['context'])['archive_chat_id'] == cid]
                    if len(pending) > 1 and any(r['state'] != 'restore_unverified' for r in pending): fault('snapshot_changed',409)
                    if pending:
                        saved = json.loads(pending[0]['context'])
                        pending_mapping = {'key':pending[0]['key'],'body':saved['body'],'restore':pending[0]['state']=='restore_unverified'}
                items.append({'id': cid, 'source_chat_id': versions[0]['source_chat_id'], 'name': versions[0]['chat_name'],
                    'pending_mapping': pending_mapping,
                    'unseen': None if uncertain else sum(s['view']=='unviewed' for s in states),
                    'unanalysed': None if uncertain else sum(s['disposition']=='unprocessed' for s in states),
                    'questions': db.execute("SELECT COUNT(*) FROM questions q JOIN tasks t ON t.id=q.task_id WHERE t.chat_id=? AND json_extract(q.data,'$.state')='open'", (cid,)).fetchone()[0],
                    'ready_positions': None, 'last_received_at': max((v['received_at'] for v in versions if v['received_at']), default=None), 'mapping': (lambda row: json.loads(row[0]) if row else None)(db.execute('SELECT data FROM mappings WHERE chat_id=?',(cid,)).fetchone())})
        global_problems=[p['code'] for p in archive.problems() if p.get('source_chat_id') is None]
        return {'schema_version':2, 'source':'whatsapp', 'items':items, 'next_cursor':None, 'archive_problems':global_problems}

    @app.get('/local/v2/chats/{chat_id}/messages')
    def messages_v2(chat_id: str, request: Request):
        if source_kind != 'whatsapp': fault('not_found',404)
        params = request.query_params
        limit = params.get('limit', '50')
        if not re.fullmatch(r'[1-9][0-9]{0,2}', limit) or int(limit) > 100: fault('invalid_input')
        dates = {}
        for name in ('from', 'to'):
            if params.get(name):
                try:
                    dates[name] = dt.date.fromisoformat(params[name])
                    if dates[name].isoformat() != params[name]: raise ValueError()
                except ValueError: fault('invalid_input')
        if dates.get('from') and dates.get('to') and dates['from'] > dates['to']: fault('invalid_input')
        versions = [v for v in archive.index().values() if v['chat_id']==chat_id]
        # Unknown dates are retained in the feed rather than substituted.
        if dates:
            versions = [v for v in versions if v['sent_at'] is None or
                (not dates.get('from') or dt.datetime.fromisoformat(v['sent_at']).date() >= dates['from']) and
                (not dates.get('to') or dt.datetime.fromisoformat(v['sent_at']).date() <= dates['to'])]
        digest = hashlib.sha256(store.encode([[v['id'],v['sha256'],v['current'],v['file']['version_id'] if v['file'] else None] for v in versions]).encode()).hexdigest()
        scope = [chat_id, int(limit), params.get('from'), params.get('to'), digest]
        offset = 0
        if params.get('cursor'):
            try:
                raw = base64.urlsafe_b64decode(params['cursor']); encoded, signature = raw.rsplit(b'.',1)
                if not hmac.compare_digest(signature, hmac.new(message_cursor_secret,encoded,hashlib.sha256).hexdigest().encode()): raise ValueError()
                saved = json.loads(encoded)
                if saved['scope'] != scope: fault('snapshot_changed',409)
                offset = saved['offset']
                if type(offset) is not int or not 0 < offset < len(versions): raise ValueError()
            except (ValueError, KeyError, TypeError): fault('invalid_input')
        page = versions[offset:offset+int(limit)]
        next_cursor = None
        if offset + len(page) < len(versions):
            encoded = store.encode({'scope':scope,'offset':offset+len(page)}).encode()
            next_cursor = base64.urlsafe_b64encode(encoded+b'.'+hmac.new(message_cursor_secret,encoded,hashlib.sha256).hexdigest().encode()).decode()
        with store.connect() as db:
            items = []
            for v in page:
                file = v['file']; attachments = [file] if file else []
                items.append({'id':v['message_id'], 'source_version_id':v['id'], 'chat_id':chat_id,
                    'source_message_id':v['source_message_id'], 'sent_at':v['sent_at'], 'author':v['author_name'] or v['author_id'],
                    'direction':v['direction'], 'text':v['text'], 'attachments':attachments, 'relations':v['relations'],
                    'problems':v['problems'] + (['source_order_ambiguous'] if v['order_ambiguous'] else []),
                    'received_at':v['received_at'], 'version_state':version_state(db,v), 'is_edited':v['kind']=='edit',
                    'edited_at':v['edited_at'], 'is_current':v['current']})
        return {'schema_version':2,'source':'whatsapp','items':items,'next_cursor':next_cursor}

    @app.get('/local/v1/chats')
    def chats(request: Request):
        # Optional counting window: only the unseen and unprocessed counters follow it.
        lower=upper=None
        if 'from' in request.query_params or 'to' in request.query_params:
            lower,upper=instant(request.query_params.get('from')),instant(request.query_params.get('to'))
            if not lower<upper or upper-lower>3*86400: fault('invalid_input')
        index=archive.index(); groups={}; ambiguous_chats=set()
        for v in index.values():
            groups.setdefault(v['chat_id'], []).append(v)
            if v['order_ambiguous']: ambiguous_chats.add(v['chat_id'])
        items=[]
        with store.connect() as db:
            for cid, versions in sorted(groups.items()):
                current = [v for v in versions if v['current']]
                first=(current or versions)[0]
                msg=first['message']; states=[version_state(db,v) for v in current if lower is None or lower<=v['message']['date']<upper]
                ready = set()
                ready_known = cid not in ambiguous_chats
                if cid not in ambiguous_chats:
                    for row in db.execute("SELECT data FROM tasks WHERE chat_id=? AND state NOT IN ('deferred','completed')", (cid,)):
                        task_ready = ready_positions(db, json.loads(row[0]), index)
                        if task_ready is None:
                            ready_known = False
                            break
                        ready.update(task_ready)
                items.append({'id':cid,'telegram_chat_id':first['telegram_chat_id'],'name':msg['chat'].get('title') or msg['chat'].get('username') or '', 'unseen':sum(s['view']=='unviewed' for s in states),'unanalysed':sum(s['disposition']=='unprocessed' for s in states),'questions':db.execute("SELECT COUNT(*) FROM questions q JOIN tasks t ON t.id=q.task_id WHERE t.chat_id=? AND json_extract(q.data,'$.state')='open'",(cid,)).fetchone()[0], 'ready_positions':len(ready) if ready_known else None,'last_received_at':max((v['received_at'] for v in versions if v['received_at']),default=None),'mapping':(lambda row: json.loads(row[0]) if row else None)(db.execute('SELECT data FROM mappings WHERE chat_id=?',(cid,)).fetchone())})
        for item in items:
            if item['id'] in ambiguous_chats:
                item.update(unseen=None, unanalysed=None, ready_positions=None)
        if len(items)>100: fault('result_too_large',422)
        return ok(items=items,next_cursor=None)

    @app.get('/local/v1/chats/{chat_id}/messages')
    def messages(chat_id: str, request: Request):
        params = request.query_params
        limit_value = params.get('limit', '50')
        if not re.fullmatch(r'[1-9][0-9]{0,2}', limit_value) or int(limit_value) > 100:
            fault('invalid_input')
        limit = int(limit_value)
        dates = {}
        for name in ('from', 'to'):
            value = params.get(name)
            if value is not None:
                try:
                    parsed_date = dt.date.fromisoformat(value)
                    if parsed_date.isoformat() != value:
                        raise ValueError()
                except ValueError:
                    fault('invalid_input')
                dates[name] = parsed_date
        if dates.get('from') and dates.get('to') and dates['from'] > dates['to']:
            fault('invalid_input')
        index = archive.index()
        versions = [v for v in index.values() if v['chat_id'] == chat_id]
        if dates:
            versions = [v for v in versions if
                (not dates.get('from') or dt.datetime.fromtimestamp(v['message']['date'], dt.timezone.utc).date() >= dates['from']) and
                (not dates.get('to') or dt.datetime.fromtimestamp(v['message']['date'], dt.timezone.utc).date() <= dates['to'])]
        # A cursor applies only to the complete immutable archive snapshot and
        # the selected chat/filter/page size. A new message or file state forces
        # a fresh first page instead of silently combining different snapshots.
        descriptor = [[v['id'], v['sha256'], v['current'], v['file']['version_id'] if v['file'] else None]
                      for v in versions]
        digest = hashlib.sha256(store.encode(descriptor).encode('utf-8')).hexdigest()
        scope = {'chat': chat_id, 'limit': limit, 'from': params.get('from'), 'to': params.get('to'), 'digest': digest}
        offset = 0
        if 'cursor' in params:
            try:
                raw = base64.urlsafe_b64decode(params['cursor'].encode('ascii'))
                encoded, signature = raw.rsplit(b'.', 1)
                expected = hmac.new(message_cursor_secret, encoded, hashlib.sha256).hexdigest().encode()
                if not hmac.compare_digest(signature, expected):
                    raise ValueError()
                parsed = json.loads(encoded)
                if not isinstance(parsed, dict) or set(parsed) != {'scope', 'offset'}:
                    raise ValueError()
                if parsed['scope'] != scope:
                    fault('snapshot_changed', 409)
                offset = parsed['offset']
                if type(offset) is not int or offset < 1 or offset >= len(versions):
                    raise ValueError()
            except (ValueError, TypeError, UnicodeError, json.JSONDecodeError):
                fault('invalid_input')
        page = versions[offset:offset + limit]
        next_cursor = None
        if offset + len(page) < len(versions):
            encoded = store.encode({'scope': scope, 'offset': offset + len(page)}).encode('utf-8')
            signature = hmac.new(message_cursor_secret, encoded, hashlib.sha256).hexdigest().encode()
            next_cursor = base64.urlsafe_b64encode(encoded + b'.' + signature).decode('ascii')
        result=[]
        with store.connect() as db:
            for v in page:
                m=v['message']; sender=m.get('sender_chat') or m.get('from') or {}; author=sender.get('title') or ' '.join(filter(None,[sender.get('first_name'),sender.get('last_name')])) or None
                file=v['file']; attachment=[{k:x for k,x in file.items() if k!='_path'}] if file else []
                if file:
                    uses=[]
                    for row in db.execute('SELECT * FROM file_uses WHERE file_version_id=?',(file['version_id'],)):
                        links=[json.loads(r[0]) for r in db.execute('SELECT data FROM links WHERE task_id=?',(row['task_id'],))]
                        matching=[link for link in links if link['position_id']==row['position_id'] and link['attachment_version_id']==file['version_id'] and link['decision']=='confirm']
                        link=matching[0] if len(matching)==1 else None
                        uses.append({'position_id':row['position_id'],'link_id':link['link_id'] if link else None,'link_revision':link['revision'] if link else None,'human_review':row['human_review'],'attachment':row['attachment'] if link else 'not_selected'})
                    attachment[0]['uses']=uses
                replies=[]; local_relations=[]
                for field,kind in (('reply_to_message','reply'),('external_reply','external_reply')):
                    ref=m.get(field)
                    if not isinstance(ref,dict): continue
                    target_chat=(ref.get('chat') or {}).get('id', int(v['telegram_chat_id']) if kind=='reply' else None); target_message=ref.get('message_id')
                    replies.append({'kind':kind,'telegram_chat_id':str(target_chat) if target_chat is not None else None,'message_id':str(target_message) if target_message is not None else None})
                    targets=[x for x in index.values() if x['current'] and x['telegram_chat_id']==str(target_chat) and x['telegram_message_id']==target_message]
                    local_relations.append({'kind':kind,'local_chat_id':targets[0]['chat_id'] if targets else None,'local_message_id':targets[0]['message_id'] if targets else None,'state':'resolved' if targets else 'unavailable'})
                origin=m.get('forward_origin'); forward=None
                if isinstance(origin,dict):
                    forward={'origin_type':origin.get('type') if origin.get('type') in ('user','hidden_user','chat','channel') else 'unknown','telegram_chat_id':str((origin.get('chat') or {}).get('id')) if (origin.get('chat') or {}).get('id') is not None else None,'message_id':str(origin['message_id']) if origin.get('message_id') is not None else None,'automatic':bool(m.get('is_automatic_forward'))}
                relations={'replies':replies,'album_id':m.get('media_group_id'),'forward':forward,'channel_post':v['kind'] in ('channel_post','edited_channel_post')}
                problems = ['source_order_ambiguous'] if v['order_ambiguous'] else []
                result.append({'id':v['message_id'],'source_version_id':v['id'],'chat_id':chat_id,'sent_at':dt.datetime.fromtimestamp(m['date'],dt.timezone.utc).isoformat(),'author':author,'text':m.get('text',m.get('caption')),'attachments':attachment,'relations':relations,'problems':problems,'local_relations':local_relations,'received_at':v['received_at'],'version_state':version_state(db,v),'is_edited':v['kind'].startswith('edited_'),'edited_at':edited_at(v),'is_current':v['current'], 'order_fingerprint':v['order_fingerprint'] if v['order_ambiguous'] else None, 'order_candidate':v['order_candidate'] if v['order_ambiguous'] else False})
        return ok(items=result,next_cursor=next_cursor)

    @app.post('/local/v1/chats/{chat_id}/messages/{message_id}/source-order')
    async def source_order(chat_id: str, message_id: str, request: Request):
        def action(db, b):
            keys(b, ['expected_fingerprint', 'source_version_id', 'reason'])
            if not isinstance(b['reason'], str) or not b['reason'].strip() or len(b['reason']) > 500:
                fault('invalid_input')
            index = archive.index()
            versions = [v for v in index.values() if v['chat_id'] == chat_id and v['message_id'] == message_id]
            if not versions: fault('not_found', 404)
            if not versions[0]['order_ambiguous'] or versions[0]['order_fingerprint'] != b['expected_fingerprint']:
                fault('snapshot_changed', 409)
            selected = next((v for v in versions if v['id'] == b['source_version_id'] and v['order_candidate']), None)
            if not selected: fault('invalid_input')
            # Re-read immediately before recording; subsequent reads also compare the complete fingerprint.
            check = archive.index().get(selected['id'])
            if not check or check['order_fingerprint'] != b['expected_fingerprint'] or not check['order_ambiguous']:
                fault('snapshot_changed', 409)
            db.execute('INSERT INTO source_order_events(chat_id,message_id,fingerprint,version_id,reason,at) VALUES (?,?,?,?,?,?)',
                       (chat_id, message_id, b['expected_fingerprint'], selected['id'], b['reason'].strip(), now()))
            return 200, ok(source_version_id=selected['id'])
        return await mutation(request, action)

    @app.post('/local/v1/tasks')
    async def create_task(request:Request):
        def action(db,b):
            keys(b,['chat_id','title','message_versions','file_versions','instruction_scope','kind','source_rate','final_rate','markup_pp','instruction'])
            if not isinstance(b['message_versions'],list) or not isinstance(b['file_versions'],list): fault('invalid_input')
            validate_task_values(b)
            scope=b['instruction_scope']; validate_scope(db,None,scope,b['message_versions'])
            selected=store.validate_selection(db,b['chat_id'],b['message_versions'],b['file_versions'])
            if b['kind'] not in (None,'company','invoice'): fault('invalid_input')
            task={'id':uid(),'chat_id':b['chat_id'],'revision':store.revision(),'title':b['title'] or '', 'created_at':now(),'kind':b['kind'],'source_rate':b['source_rate'],'final_rate':b['final_rate'],'markup_pp':b['markup_pp'],'instruction':b['instruction'],'instruction_scope':scope,'state':'draft','message_versions':b['message_versions'],'file_versions':b['file_versions'],'run_id':None}
            db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)',(task['id'],task['chat_id'],task['revision'],task['state'],store.encode(task)))
            db.executemany('INSERT INTO membership VALUES (?,?,?,?)',[(task['id'],v['message_id'],v['id'],v['sha256']) for v in selected])
            return 200,ok(task=task)
        return await mutation(request,action)

    @app.get('/local/v1/tasks/{task_id}')
    def get_task(task_id:str):
        with store.connect() as db:
            task=store.task(db,task_id)
            index=archive.index()
            changed=sources_changed(db,task,index)
            links=[json.loads(r[0]) for r in db.execute('SELECT data FROM links WHERE task_id=? ORDER BY rowid',(task_id,))]
            check=db.execute('SELECT state,data FROM claim_checks WHERE task_id=?',(task_id,)).fetchone()
            if check and check['state']=='stale': changed=True
            from .prior_cards import project
            drafts=[project(json.loads(r[0]),db,task['chat_id']) for r in db.execute('SELECT data FROM drafts WHERE task_id=? ORDER BY rowid',(task_id,))]
            ready = ready_positions(db, task, index, changed) or set()
            for draft in drafts:
                if draft['position_id'] in ready:
                    draft['status'] = 'ready'
                elif draft['status'] == 'ready':
                    draft['status'] = 'needs_review'
            from .question_checks import project_question
            questions=[project_question(db,task_id,json.loads(r[0])) for r in db.execute('SELECT data FROM questions WHERE task_id=? ORDER BY rowid',(task_id,))]
            if len(links)>100 or len(drafts)>100 or len(questions)>100: fault('result_too_large',422)
            run=db.execute('SELECT data,ocr_documents FROM runs WHERE task_id=? AND id=?',(task_id,task['run_id'])).fetchone() if task['run_id'] else None
            if task['run_id'] and not run: fault('blocked')
            ocr=json.loads(run['ocr_documents']) if run else []
            ocr_revision=json.loads(run['data'])['ocr_result_revision'] if run else None
            hints=[]; hints_truncated=False
            position_ids={d['position_id'] for d in drafts}
            selected_sources=set(task['message_versions']); selected_files=set(task['file_versions'])
            for row in db.execute('SELECT position_id,data FROM position_candidates WHERE task_id=? ORDER BY position_id', (task_id,)):
                if row['position_id'] not in position_ids: continue
                candidate=json.loads(row['data']); origins=candidate.get('model_origins', {})
                subjects=[(sid, None) for sid in candidate.get('sources', [])
                          if sid in selected_sources and (sid not in index or index[sid]['chat_id'] == task['chat_id'])]
                subjects += [(sid, fid) for fid, sid in candidate.get('files', {}).items()
                             if sid in selected_sources and fid in selected_files
                             and index.get(sid, {}).get('chat_id') == task['chat_id']
                             and (index[sid].get('file') or {}).get('version_id') == fid]
                for sid, fid in subjects:
                    if len(hints)==10000:
                        hints_truncated=True
                        break
                    kind='sources' if fid is None else 'files'
                    hints.append({'position_id':row['position_id'], 'source_version_id':sid,
                                  'attachment_version_id':fid,
                                  'origin':'model' if (fid or sid) in origins.get(kind, []) else 'unknown',
                                  'reason':None})
                if hints_truncated: break
            return ok(task=task,links=links,positions=drafts,questions=questions,source_changed=changed,source_edits=source_edits(index,task['message_versions']) if source_kind == 'telegram' else [],link_candidates=hints,link_candidates_truncated=hints_truncated,links_next_cursor=None,positions_next_cursor=None,questions_next_cursor=None,ocr_documents=ocr,ocr_result_revision=ocr_revision)

    @app.patch('/local/v1/tasks/{task_id}/selection')
    async def selection(request:Request,task_id:str):
        def action(db,b):
            keys(b,['expected_revision','message_versions','file_versions','instruction','title','instruction_scope','kind','source_rate','final_rate','markup_pp'])
            task=store.task(db,task_id,b['expected_revision'])
            if task['state']=='completed': fault('blocked')
            if not isinstance(b['message_versions'],list) or not isinstance(b['file_versions'],list): fault('invalid_input')
            selected=store.validate_selection(db,task['chat_id'],b['message_versions'],b['file_versions'],task_id)
            for row in db.execute('SELECT data FROM links WHERE task_id=?',(task_id,)):
                link=json.loads(row[0])
                if link['source_version_id'] not in b['message_versions'] or (link['attachment_version_id'] is not None and link['attachment_version_id'] not in b['file_versions']): fault('blocked')
            validate_task_values(b)
            scope=b['instruction_scope']; validate_scope(db,task_id,scope,b['message_versions'])
            if set(task['message_versions'])!=set(b['message_versions']) or set(task['file_versions'])!=set(b['file_versions']):
                from .prior_cards import invalidate_separate
                for row in db.execute('SELECT id,data FROM drafts WHERE task_id=?',(task_id,)).fetchall():
                    draft=json.loads(row['data'])
                    if invalidate_separate(draft):
                        draft['revision']=store.revision();db.execute('UPDATE drafts SET data=? WHERE task_id=? AND id=?',(store.encode(draft),task_id,row['id']))
            for k in ('message_versions','file_versions','instruction','instruction_scope','kind','source_rate','final_rate','markup_pp'): task[k]=b[k]
            task['title']=b['title'] or ''; task['revision']=store.revision()
            if task['state']!='deferred': task['state']='needs_review'
            store.save_task(db,task)
            db.execute('DELETE FROM membership WHERE task_id=?',(task_id,))
            db.executemany('INSERT INTO membership VALUES (?,?,?,?)',[(task_id,v['message_id'],v['id'],v['sha256']) for v in selected])
            return 200,ok(task=task,overlaps=[])
        return await mutation(request,action)

    @app.post('/local/v1/tasks/{task_id}/disposition')
    async def task_disposition(request:Request,task_id:str):
        def action(db,b):
            keys(b,['expected_revision','position_ids','messages','action','reason'])
            task=store.task(db,task_id,b['expected_revision'])
            if b['action'] not in ('defer','resume') or not isinstance(b['position_ids'],list) or not isinstance(b['messages'],list): fault('invalid_input')
            if b['reason'] is not None and (not isinstance(b['reason'],str) or len(b['reason'])>4096): fault('invalid_input')
            # These transitions affect the whole task; partial scopes are not accepted.
            if b['position_ids'] or b['messages']: fault('invalid_input')
            if (b['action']=='defer' and task['state'] in ('deferred','completed')) or (b['action']=='resume' and task['state']!='deferred'): fault('blocked')
            if task['state'] in ('queued','analyzing'): fault('blocked')
            runs=[json.loads(row[0]) for row in db.execute('SELECT data FROM runs WHERE task_id=?',(task_id,))]
            if task['run_id'] and not any(run['run_id']==task['run_id'] for run in runs): fault('blocked')
            if any(run['state'] in ('queued','running','cancel_requested') for run in runs): fault('blocked')
            if db.execute("SELECT 1 FROM claim_checks WHERE task_id=? AND state IN ('pending','unknown','release_unknown')", (task_id,)).fetchone(): fault('blocked')
            if db.execute("SELECT 1 FROM drafts WHERE task_id=? AND json_extract(data,'$.status') IN ('submitting','partial','unknown') LIMIT 1",(task_id,)).fetchone(): fault('blocked')
            if b['action']=='resume':
                if sources_changed(db,task,archive.index()): fault('snapshot_changed',409)
                store.validate_selection(db,task['chat_id'],task['message_versions'],task['file_versions'],task_id)
                task['state']='needs_review'
            else: task['state']='deferred'
            task['revision']=store.revision(); store.save_task(db,task)
            task_event(db,store,task,b['action'],[],b['reason'],[])
            return 200,ok(task_revision=task['revision'])
        return await mutation(request,action)

    @app.post('/local/v1/chats/{chat_id}/messages/{message_id}/view')
    async def view(request:Request,chat_id:str,message_id:str):
        def action(db,b):
            keys(b,['expected_source_version_id']); index=archive.index(); v=index.get(b['expected_source_version_id'])
            if not v or v['chat_id']!=chat_id or v['message_id']!=message_id or not v['current']: fault('snapshot_changed',409)
            db.execute('INSERT INTO marks(version_id,viewed) VALUES (?,1) ON CONFLICT(version_id) DO UPDATE SET viewed=1',(v['id'],))
            return 200,ok()
        return await mutation(request,action)

    @app.post('/local/v1/chats/{chat_id}/messages/disposition')
    async def marks(request:Request,chat_id:str):
        def action(db,b):
            keys(b,['action','messages','reason'])
            if b['action'] not in ('mark_processed','not_offer','reopen') or not isinstance(b['messages'],list) or not b['messages']: fault('invalid_input')
            index=archive.index(); selected=[]; seen=set()
            for item in b['messages']:
                keys(item,['message_id','expected_source_version_id'])
                if item['message_id'] in seen: fault('invalid_input')
                seen.add(item['message_id']); v=index.get(item['expected_source_version_id'])
                if not v or v['chat_id']!=chat_id or v['message_id']!=item['message_id'] or not v['current']: fault('snapshot_changed',409)
                selected.append(v)
            for v in selected:
                row=db.execute('SELECT mark FROM marks WHERE version_id=?',(v['id'],)).fetchone()
                if b['action']=='reopen':
                    if not row or not row['mark']: fault('blocked')
                elif version_state(db, v)['work_state'] != 'idle': fault('blocked')
            result=[]
            for v in selected:
                mark={'mark_processed':'manual','not_offer':'not_offer','reopen':None}[b['action']]
                db.execute('INSERT INTO marks(version_id,viewed,mark) VALUES (?,1,?) ON CONFLICT(version_id) DO UPDATE SET viewed=1,mark=excluded.mark',(v['id'],mark))
                db.execute('INSERT INTO events(task_id,kind,data) VALUES (NULL,?,?)',('message_disposition',store.encode({'version_id':v['id'],'action':b['action'],'reason':b['reason'],'at':now()})))
                result.append({'message_id':v['message_id'],'source_version_id':v['id'],'version_state':version_state(db,v)})
            return 200,ok(items=result)
        return await mutation(request,action)

    @app.post('/local/v1/tasks/{task_id}/questions/{question_id}/transition')
    async def transition(request:Request,task_id:str,question_id:str):
        def action(db,b):
            keys(b,['expected_revision','position_ids','action','reason']); task=store.task(db,task_id,b['expected_revision'])
            row=db.execute('SELECT data FROM questions WHERE task_id=? AND id=?',(task_id,question_id)).fetchone()
            if not row: fault('not_found',404)
            question=json.loads(row[0]); previous=question['state']
            if not isinstance(b['position_ids'],list) or sorted(b['position_ids'])!=sorted(question['position_ids']) or (b['action'],previous) not in (('answer','open'),('reopen','answered')): fault('invalid_input')
            question['state']='answered' if b['action']=='answer' else 'open'
            question['blocking']=False
            task['revision']=store.revision(); store.save_task(db,task)
            db.execute('UPDATE questions SET data=? WHERE task_id=? AND id=?',(store.encode(question),task_id,question_id))
            task_event(db,store,task,'question_transition',b['position_ids'],b['reason'],[],{'question_transition':{'question_id':question_id,'from_state':previous,'to_state':question['state'],'reason':b['reason'],'position_ids':b['position_ids']}})
            from .question_checks import project_question
            return 200,ok(task_revision=task['revision'],question=project_question(db,task_id,question))
        return await mutation(request,action)

    @app.post('/local/v1/tasks/{task_id}/drafts')
    async def manual_draft(request:Request,task_id:str):
        def action(db,b):
            keys(b,['expected_revision','source_version_id','reason']); task=store.task(db,task_id,b['expected_revision'])
            if task['state'] in ('deferred','completed'): fault('blocked')
            if b['source_version_id'] not in task['message_versions']: fault('invalid_input')
            index=archive.index(); source=index.get(b['source_version_id'])
            saved=db.execute('SELECT source_hash FROM membership WHERE task_id=? AND version_id=?',(task_id,b['source_version_id'])).fetchone()
            if not source or not source['current'] or not saved or source['sha256'] != saved['source_hash']: fault('snapshot_changed',409)
            company={k:None for k in ('existing_id','expected_version','name','inn','confirmation_kind','confirmation_source','kpp','ogrn')}; company['inn_status']='missing'
            terms={k:None for k in ('source_rate','source_rate_original','markup_pp','final_rate','subject','payment_purpose','delivery_original','delivery_days_min','delivery_days_max','delivery_day_type','vat_condition','company_vat','restrictions','amount','minimum','currency','color','conditions')}; terms['groups']=[]
            card={'kind':None,'company':company,'bank':{'bik':None,'account':None,'check':'unchecked','decision':None},'terms':terms,'invoice':None,'provenance':[],'issues':[],'group_items':[]}
            draft={'position_id':uid(),'revision':store.revision(),'card':card,'client_text':None,'status':'draft','company_identity':{'kind':'company_identity','name':None,'inn':None,'kpp':None,'ogrn':None},'dadata_assessment':None,'raw_claims':[],'prior_card_decision':None,'prior_card_review_required':False,'prior_card_scope':None,'prior_card_review_reason':None,'dadata_assessment_freshness':'not_applicable'}
            from .prior_cards import current_scope
            draft['prior_card_scope']=current_scope(db,task['chat_id'])
            from .recovery import record_origin
            record_origin(db, task_id, draft['position_id'], card['kind'], draft['prior_card_scope'], {'sources':[source['id']],'files':{}})
            db.execute('INSERT INTO drafts VALUES (?,?,?)',(task_id,draft['position_id'],store.encode(draft)))
            db.execute('INSERT INTO position_candidates VALUES (?,?,?)',(task_id,draft['position_id'],store.encode({'sources':[source['id']],'files':{}})))
            from .question_checks import ensure_bank_question
            ensure_bank_question(db,store,task_id,draft)
            task['revision']=store.revision(); store.save_task(db,task)
            task_event(db,store,task,'manual_draft',[draft['position_id']],b['reason'],[])
            db.execute('INSERT INTO events(task_id,kind,data) VALUES (?,?,?)',(task_id,'manual_draft_source',store.encode({'position_id':draft['position_id'],'source_version_id':source['id'],'reason':b['reason'],'at':now()})))
            return 200,ok(task_revision=task['revision'],draft=draft)
        return await mutation(request,action)

    @app.get('/local/v1/files/{file_id}/preview')
    def preview(file_id:str,version_id:str):
        matches=[v['file'] for v in archive.index().values() if v.get('file') and v['file']['id']==file_id and v['file']['version_id']==version_id]
        if not matches or matches[0]['received']!='saved': fault('not_found',404)
        if source_kind == 'whatsapp':
            try: data = archive.open_file(version_id, matches[0]['sha256']).read()
            except (ValueError, OSError): fault('snapshot_changed', 409)
        else:
            with open(matches[0]['_path'], 'rb') as original:
                data = original.read(20 * 1024 * 1024 + 1)
        if len(data) != matches[0]['size'] or hashlib.sha256(data).hexdigest() != matches[0]['sha256']:
            fault('snapshot_changed', 409)
        formats = ((b'%PDF-', 'application/pdf', 'pdf'), (b'\x89PNG\r\n\x1a\n', 'image/png', 'png'),
                   (b'\xff\xd8\xff', 'image/jpeg', 'jpg'))
        mime, suffix = next(((media, ext) for signature, media, ext in formats
                             if data.startswith(signature) and matches[0]['mime'] in (None, media)),
                            ('application/octet-stream', None))
        disposition = f'inline; filename="preview.{suffix}"' if suffix else 'attachment; filename="attachment"'
        return Response(data, media_type=mime, headers={'Content-Disposition': disposition,
            'Cross-Origin-Resource-Policy': 'same-origin'})

    if target_client is not None:
        if submission_target is not None or target_chats_hook is not None:
            raise ValueError('target client cannot be combined with target hooks')
        submission_target = target_client.agent
        target_chats_hook = target_client.chat

        @app.get('/local/v1/target-chats')
        def target_chats(request: Request):
            from .submission import DefiniteRejection, UnknownReply
            params = request.query_params
            try:
                limit = int(params.get('limit', '50'))
                return target_client.chats(params.get('query', ''), params.get('cursor'), limit)
            except ValueError:
                fault('invalid_input')
            except (DefiniteRejection, UnknownReply, OSError):
                fault('server_unavailable', 503)

    if target_client is None:
        @app.get('/local/v1/target-chats')
        def unavailable_target_chats():
            fault('server_unavailable', 503)

    if submission_target is not None:
        if company_dadata_hook is None:
            def company_dadata_hook(instance, payload):
                return submission_target.checked_query(instance, 'company-dadata-lookup', payload)
        if company_search_hook is None:
            def company_search_hook(instance, inn, name, cursor, limit):
                result = submission_target.checked_query(instance, 'company-find', {
                    'schema_version': 3, 'inn': inn, 'name': name, 'cursor': cursor, 'limit': limit,
                })
                # The server answers with its schema version besides the page; the local route takes the page only.
                if isinstance(result, dict) and result.get('schema_version') == 3:
                    result = {key: value for key, value in result.items() if key != 'schema_version'}
                return result
        if prior_card_hook is None:
            def prior_card_hook(scope, filters):
                instance = scope['target_instance_ref']
                chat = scope['chat_id']
                result = submission_target.checked_query(instance, 'prior-card-find', {
                    'schema_version': 3, 'chat_id': chat, 'filter': filters,
                })
                return {'instance_ref': instance, 'chat_id': chat, 'result': result}

    from .manual_routes import register_manual
    if manual is not None: register_manual(app,archive,manual,mutation)
    from .routes import register
    register(app,store,archive,mutation,target_chats_hook,company_lookup_hook,company_search_hook,body,target_client)
    from .dadata import register_dadata
    if company_suggest_hook is None and submission_target is not None:
        def company_suggest_hook(instance, payload):
            return submission_target.checked_query(instance, 'company-dadata-suggest', payload)
    if company_details_hook is None and submission_target is not None:
        def company_details_hook(instance, payload):
            return submission_target.checked_query(instance, 'company-dadata-details', payload)
    register_dadata(app,store,body,company_dadata_hook,company_suggest_hook,company_details_hook)
    from .run_routes import register_runs
    register_runs(app,store,archive,mutation,analysis_hook,ledger_path)
    if source_kind == 'whatsapp':
        from .whatsapp_preparation import register as register_whatsapp_preparation
        register_whatsapp_preparation(app,store,archive,mutation,body,target_client,ledger_path)
    from .submission_routes import register_submissions
    if submission_target is not None and source_kind == 'telegram':
        if submission_hook is not None or ledger_path is None:
            raise ValueError('submission target requires a ledger and no injected submission service')
        from .submission_service import SubmissionService
        submission_hook = SubmissionService(store, submission_target, ledger_path=ledger_path)
        app.router.add_event_handler('startup', submission_hook.resume_queue)
    register_submissions(app,store,archive,mutation,submission_hook,body=body,ledger_path=ledger_path)
    from .prior_cards import register_prior
    register_prior(app,store,mutation,body,prior_card_hook)
    return app
