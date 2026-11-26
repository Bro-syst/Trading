"""Read-only reconciliation of WhatsApp source evidence in a restored copy."""
import json
from .mapping_ops import whatsapp_mapping_lock
from .archive import ArchiveUnavailable
from .store import Fault
from .submission import DefiniteRejection, UnknownReply
from .whatsapp_wire import WhatsAppWire


def reconcile_source(store,source,target,step_id):
    """Prove an event and its current state; never dispatch a write on restore."""
    with whatsapp_mapping_lock(store):
        wire=WhatsAppWire(store,target)
        with store.connect() as db:
            if not db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone(): raise Fault(409,'snapshot_changed')
            row=db.execute('SELECT * FROM wa_wire_steps WHERE step_id=?',(step_id,)).fetchone()
            if not row or row['command']!='wa-source-event-register-v2': raise Fault(404,'not_found')
            request=json.loads(row['body'])['payload']
        observation=request['observation']; event=request['event']
        try: projected=source.versions()
        except ArchiveUnavailable: raise Fault(503,'archive_unavailable') from None
        versions=[v for v in projected if v['current'] and v['source_hash']==event['event_key'] and
                  v['archive_namespace']==observation['archive_namespace'] and v['session_id']==observation['session_id'] and
                  v['source_chat_id']==observation['source_chat_id'] and v['source_message_id']==observation['source_message_id']]
        if len(versions)!=1: raise Fault(409,'snapshot_changed')
        try:
            step=wire.reconcile(step_id)
            if step['state'] not in ('operation_confirmed','verified'): raise Fault(409,'snapshot_changed')
            condition=wire.current_source_precondition(step_id,versions[0]['version_id'],source,allow_restore=True)
        except Fault: raise
        except (DefiniteRejection,UnknownReply,OSError,ValueError): raise Fault(409,'snapshot_changed') from None
        return {'local_source_version_id':versions[0]['version_id'],'precondition':condition}


def reconcile_position(store,source,target,step_id):
    """Reconcile a v4 confirmation after proving all of its source states."""
    from .submission import StepJournal
    from .whatsapp_position import PositionV4Recovery, position_candidate
    from .prepare_snapshot import snapshot_hash
    with store.connect() as db:
        if not db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone(): raise Fault(409,'snapshot_changed')
    journal=StepJournal(store)
    step=journal.load(step_id)
    if not step or step.protocol!='position-v4': raise Fault(404,'not_found')
    request=json.loads(step.body)
    with store.connect() as db:
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'submissions','approved_snapshots'} <= tables: raise Fault(409,'snapshot_changed')
        row=db.execute('''SELECT s.approval_key,s.plan,a.data FROM submissions s
                         JOIN approved_snapshots a ON a.id=s.snapshot_id WHERE s.id=?''',(step.submission_id,)).fetchone()
        if not row or not row['approval_key']: raise Fault(409,'snapshot_changed')
        try:
            approved=json.loads(row['data']); snapshot=approved['snapshot']; plan=json.loads(row['plan'])
            confirmation=request['payload']['confirmation']
            if (approved['blocking'] or snapshot_hash(snapshot)!=snapshot['hash'] or
                confirmation['snapshot_id']!=snapshot['id'] or confirmation['snapshot_hash']!=snapshot['hash'] or
                snapshot['target']['instance_ref']!=target.instance_ref or snapshot['source_identity'] != {
                    'platform':'whatsapp','archive_namespace':str(source.namespace),'session_id':source.session,
                    'source_chat_id':snapshot['source_identity']['source_chat_id']}):
                raise ValueError()
            matches=[item for item in plan if item.get('template',{}).get('position_id')==step.position_id and
                     item['template'].get('confirmation')==confirmation]
            if len(matches)!=1: raise ValueError()
        except (KeyError,TypeError,ValueError): raise Fault(409,'snapshot_changed') from None
    if request['command']!='position-confirm':
        # Updates need a separately frozen complete expected postcondition.
        raise Fault(409,'snapshot_changed')
    def verify(conditions):
        if not conditions: return False
        local_conditions={}
        for condition in conditions:
            if condition.get('attachments'): return False
            with store.connect() as db:
                row=db.execute('''SELECT local_version_id FROM wa_verified_sources
                    WHERE instance_ref=? AND archive_namespace=? AND server_version_id=?''',
                    (target.instance_ref,str(source.namespace),condition['source_version_id'])).fetchone()
                if not row: return False
                rows=db.execute("SELECT step_id,body FROM wa_wire_steps WHERE command='wa-source-event-register-v2'").fetchall()
            local=row['local_version_id']; candidates=[]
            for event_step in rows:
                payload=json.loads(event_step['body'])['payload']
                versions=[v for v in source.versions() if v['version_id']==local and v['source_hash']==payload['event']['event_key'] and
                          v['source_chat_id']==payload['observation']['source_chat_id'] and v['source_message_id']==payload['observation']['source_message_id']]
                if versions: candidates.append(event_step['step_id'])
            if len(candidates)!=1: return False
            if reconcile_source(store,source,target,candidates[0])['precondition'] != condition: return False
            local_conditions[local]=condition
        try:
            candidate=position_candidate(snapshot,step.position_id,source.namespace,request['payload']['confirmation']['confirmed_at'],target.instance_ref,local_conditions)
            return candidate == request
        except (DefiniteRejection,KeyError,ValueError,TypeError): return False
    try:
        result=PositionV4Recovery(journal,target,verify).reconcile(step_id,allow_restore=True)
    except (DefiniteRejection,UnknownReply,OSError,ValueError): raise Fault(409,'snapshot_changed') from None
    if result.state!='confirmed': raise Fault(409,'snapshot_changed')
    return {'step_id':step_id,'status':'verified'}
