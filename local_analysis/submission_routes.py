"""HTTP binding for an explicitly injected, locally transactional L4 service.

No service is enabled by default. The service must reserve durable work in the
supplied transaction and must never do network I/O there. after_commit is a
wake-up only; workers must be restartable and idempotent.
"""
import asyncio
import json
from .claims import ClaimCoordinator
from fastapi import Request
from .routes import exact, require, verify_source
from .store import Fault


def register_submissions(app,store,archive,mutation,service,*,body,ledger_path):
    def method(name):
        f=getattr(service,name,None) if service is not None else None
        if not callable(f): raise Fault(503,'server_unavailable')
        return f
    def wake(action,response):
        f=getattr(service,'after_commit',None) if service is not None else None
        if callable(f):
            try: f(action,json.loads(response.body))
            except Exception: pass  # The durable queue remains available for recovery.

    def refresh(task_id, revision, key):
        with store.connect() as db:
            if db.execute("SELECT 1 FROM operations WHERE key=?", (key,)).fetchone():
                return
            task = store.task(db, task_id, revision)
            require(task['state'] not in ('deferred','completed'), 'blocked')
        coordinator = ClaimCoordinator(store, ledger_path)
        capture = coordinator.capture(task_id, revision)
        _, verified = coordinator.apply(task_id, revision, capture, lambda db, task: None)
        if verified != "current":
            raise Fault(409, "snapshot_changed")

    @app.post('/local/v1/tasks/{task_id}/prepare')
    async def prepare(request:Request,task_id:str):
        if service is not None and ledger_path is not None:
            supplied = await body(request)
            exact(supplied, ['expected_revision', 'position_ids'])
            key = request.headers.get('idempotency-key')
            require(bool(key) and len(key) <= 200, 'invalid_input', 400)
            await asyncio.to_thread(refresh, task_id, supplied['expected_revision'], key)
        def action(db,b):
            exact(b,['expected_revision','position_ids']);task=store.task(db,task_id,b['expected_revision'])
            require(task['state'] not in ('deferred','completed'),'blocked')
            ids=b['position_ids'];require(isinstance(ids,list) and ids and all(isinstance(p,str) for p in ids) and len(ids)==len(set(ids)))
            check=db.execute('SELECT state,data FROM claim_checks WHERE task_id=?',(task_id,)).fetchone()
            if not check or check['state']!='current' or json.loads(check['data'])['task_revision']!=task['revision']: raise Fault(409,'snapshot_changed')
            for source in task['message_versions']: verify_source(db,archive,task,source)
            for pid in ids:
                row=db.execute('SELECT data FROM drafts WHERE task_id=? AND id=?',(task_id,pid)).fetchone()
                if not row: raise Fault(404,'not_found')
                draft=json.loads(row[0])
                require(draft['status'] not in ('already_accounted','submitting','saved','partial','unknown'),'blocked')
                if draft['prior_card_review_required']: raise Fault(422,'prior_card_review_required')
            return 200,method('prepare')(db,store,task,b)
        return await mutation(request,action)

    @app.get('/local/v1/tasks/{task_id}/snapshots/{snapshot_id}/sources/{source_version_id}/raw-preview')
    def raw_preview(task_id: str, snapshot_id: str, source_version_id: str):
        with store.connect() as db:
            return method('raw_preview')(db, store, task_id, snapshot_id, source_version_id)

    @app.post('/local/v1/submissions')
    async def submit(request:Request):
        key = request.headers.get('idempotency-key')
        require(bool(key) and len(key) <= 200, 'invalid_input', 400)
        verify = getattr(service, 'verify_new_approval', None)
        if callable(verify):
            await asyncio.to_thread(verify, key)
        def action(db,b):
            exact(b,['submission_id','snapshot_id','snapshot_hash','position_ids'])
            require(isinstance(b['submission_id'],str) and isinstance(b['snapshot_id'],str) and isinstance(b['snapshot_hash'],str) and isinstance(b['position_ids'],list) and bool(b['position_ids']) and all(isinstance(x,str) for x in b['position_ids']) and len(set(b['position_ids']))==len(b['position_ids']))
            return 200,method('queue')(db,store,b,key=key)
        response=await mutation(request,action)
        if response.status_code==200: wake('queue',response)
        return response

    @app.get('/local/v1/submissions')
    def list_submissions(request: Request):
        with store.connect() as db:
            return method('list_for_task')(db, store, dict(request.query_params))

    @app.get('/local/v1/submissions/by-key/{key}')
    def submission_by_key(key: str):
        with store.connect() as db:
            return method('by_key')(db, store, key)

    @app.get('/local/v1/submissions/{submission_id}')
    def show(submission_id:str):
        with store.connect() as db: return method('show')(db,store,submission_id)

    @app.post('/local/v1/submissions/{submission_id}/reconcile')
    async def reconcile(request:Request,submission_id:str):
        def action(db,b):
            exact(b,[]); return 200,method('reconcile')(db,store,submission_id,b)
        response=await mutation(request,action)
        if response.status_code==200: wake('reconcile',response)
        return response

    @app.post('/local/v1/submissions/{submission_id}/markdown-status')
    async def markdown_status(request: Request, submission_id: str):
        def action(db, b):
            exact(b, ['action', 'source_ref', 'reason'])
            return 200, method('markdown_status')(db, store, submission_id, b)
        return await mutation(request, action)
