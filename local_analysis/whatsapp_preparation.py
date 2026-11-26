"""Read-only review preparation for WhatsApp; publication remains blocked."""
import asyncio
import hashlib
import json
from fastapi import Request
from .prepare_snapshot import build_snapshot, snapshot_hash
from .routes import exact, require
from .store import Fault
from .submission import DefiniteRejection, UnknownReply
from .whatsapp_claims import WhatsAppClaimCoordinator, ledger_factory
from .whatsapp_local_schema import valid
from .whatsapp_source import _canonical
from .whatsapp_wire import WhatsAppWire


def register(app,store,source,mutation,body_parser,target_client,ledger_path):
    if target_client is None or ledger_path is None: return
    coordinator=WhatsAppClaimCoordinator(store,source,ledger_path,ledger_factory)
    wire=WhatsAppWire(store,target_client.agent)
    with store.transaction() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS wa_review_snapshots(id TEXT PRIMARY KEY, task_id TEXT NOT NULL, data TEXT NOT NULL)''')

    @app.post('/local/v2/tasks/{task_id}/prepare')
    async def prepare(request:Request,task_id:str):
        body=await body_parser(request); exact(body,['expected_revision','position_ids'])
        require(isinstance(body['expected_revision'],str) and bool(body['expected_revision']) and isinstance(body['position_ids'],list) and bool(body['position_ids']) and all(isinstance(x,str) for x in body['position_ids']) and len(set(body['position_ids']))==len(body['position_ids']))
        with store.connect() as db:
            task=store.task(db,task_id,body['expected_revision'])
            row=db.execute('SELECT data,scope FROM mappings WHERE chat_id=?',(task['chat_id'],)).fetchone()
            require(bool(row),'blocked')
            mapping=json.loads(row['data']); scope=json.loads(row['scope'])
            require(scope['target_platform']=='whatsapp' and scope['target_instance_ref']==target_client.agent.instance_ref,'snapshot_changed',409)
        index=source.index(); versions=[v for v in index.values() if v['chat_id']==task['chat_id']]
        require(bool(versions),'snapshot_changed',409)
        source_key={'platform':'whatsapp','archive_namespace':str(source.namespace),'session_id':source.session,'source_chat_id':versions[0]['source_chat_id']}
        try:
            target=await asyncio.to_thread(target_client.chat,mapping['target_chat_id'])
            remote=await asyncio.to_thread(wire.lookup_mapping,source_key)
            require(target['platform']=='whatsapp' and target['instance_ref']==target_client.agent.instance_ref and remote=={'chat_id':mapping['target_chat_id'],'revision':mapping['revision']},'snapshot_changed',409)
            captured=await asyncio.to_thread(coordinator.capture,task_id,body['expected_revision'])
            _,state=await asyncio.to_thread(coordinator.apply,task_id,body['expected_revision'],captured,lambda db, task:None)
            require(state=='current','snapshot_changed',409)
            target_after=await asyncio.to_thread(target_client.chat,mapping['target_chat_id'])
            mapping_after=await asyncio.to_thread(wire.lookup_mapping,source_key)
            require(target_after==target and mapping_after==remote,'snapshot_changed',409)
        except Fault: raise
        except (DefiniteRejection,UnknownReply,OSError,ValueError): raise Fault(503,'server_unavailable') from None
        def action(db,value):
            task=store.task(db,task_id,value['expected_revision'])
            target_info={'instance_ref':target_client.agent.instance_ref,'archive_chat_id':task['chat_id'],
                'target_chat_id':mapping['target_chat_id'],'mapping_revision':mapping['revision'],
                'label':mapping['target_name'],'origin':target_client.agent.origin}
            result=build_snapshot(db,store,task,value['position_ids'],target_info)
            # Until the v4 sender, files and position readback are integrated,
            # a review must not become an implied authorization to publish.
            result['blocking'].append({'code':'write_not_available','description':'Запись WhatsApp в Trading ещё не подключена.','blocking':True,'source_refs':[]})
            response={'schema_version':2,'source':'whatsapp',**result}
            require(valid('PrepareResponse',response),'blocked')
            db.execute('INSERT INTO wa_review_snapshots VALUES (?,?,?)',(result['snapshot']['id'],task_id,store.encode(response)))
            return 200,response
        return await mutation(request,action)

    @app.get('/local/v2/tasks/{task_id}/snapshots/{snapshot_id}/sources/{source_id}/raw-preview')
    def raw_preview(task_id:str,snapshot_id:str,source_id:str):
        with store.connect() as db:
            row=db.execute('SELECT data FROM wa_review_snapshots WHERE id=? AND task_id=?',(snapshot_id,task_id)).fetchone()
            require(bool(row),'not_found',404)
            snapshot=json.loads(row['data'])['snapshot']
            task=store.task(db,task_id,snapshot['task_revision'])
            require(snapshot_hash(snapshot)==snapshot['hash'],'snapshot_changed',409)
            require(any(item['local_source_version_id']==source_id for pos in snapshot['positions'] for item in pos['sources']),'not_found',404)
            membership=db.execute('SELECT source_hash FROM membership WHERE task_id=? AND version_id=?',(task_id,source_id)).fetchone()
            require(bool(membership),'snapshot_changed',409)
        try: original=source.read_original(source_id,membership['source_hash'],'waha-event-v1')
        except ValueError: raise Fault(409,'snapshot_changed') from None
        canonical=_canonical.canonical(original['raw_bytes'],webhook=True)
        require(hashlib.sha256(canonical).hexdigest()==membership['source_hash'],'snapshot_changed',409)
        with store.connect() as db:
            store.task(db,task_id,snapshot['task_revision'])
            current=db.execute('SELECT source_hash FROM membership WHERE task_id=? AND version_id=?',(task_id,source_id)).fetchone()
            require(current and current['source_hash']==membership['source_hash'],'snapshot_changed',409)
        response={'schema_version':2,'source':'whatsapp','snapshot_id':snapshot_id,'snapshot_hash':snapshot['hash'],
                'source_version_id':source_id,'raw_event_json':canonical.decode('utf-8'),
                'source_hash':membership['source_hash'],'source_hash_profile':'waha-event-v1'}
        require(valid('RawPreviewResponse',response),'snapshot_changed',409)
        return response
