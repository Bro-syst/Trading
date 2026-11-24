"""Build frozen source/stage requests from an independently approved snapshot.

This is not an approval gate and does not dispatch writes. The caller must
validate the complete snapshot and its local-snapshot-v3 hash, persist the exact
results and enforce target capability/readback before executing any operation.
"""
import base64
import datetime as dt
import hashlib
import json
from .store import Fault
from .archive import edited_at


def require(condition,code='snapshot_changed',status=409):
    if not condition: raise Fault(status,code)

def instant(value):
    try:
        parsed=dt.datetime.fromisoformat(value.replace('Z','+00:00'))
        require(parsed.utcoffset() is not None)
        return value
    except (ValueError,TypeError,AttributeError): raise Fault(409,'snapshot_changed')

def telegram_relations(message, kind, chat_id):
    replies=[]
    for key,typ in (('reply_to_message','reply'),('external_reply','external_reply')):
        value=message.get(key)
        if not isinstance(value,dict): continue
        chat=(value.get('chat') or {}).get('id',chat_id if typ=='reply' else None)
        msg=value.get('message_id')
        replies.append({'kind':typ,'telegram_chat_id':str(chat) if chat is not None else None,'message_id':str(msg) if msg is not None else None})
    raw=message.get('forward_origin'); forward=None
    if isinstance(raw,dict):
        chat=(raw.get('chat') or {}).get('id');mid=raw.get('message_id')
        forward={'origin_type':raw.get('type') if raw.get('type') in ('user','hidden_user','chat','channel') else 'unknown','telegram_chat_id':str(chat) if chat is not None else None,'message_id':str(mid) if mid is not None else None,'automatic':bool(message.get('is_automatic_forward'))}
    return {'replies':replies,'album_id':message.get('media_group_id'),'forward':forward,'channel_post':kind in ('channel_post','edited_channel_post')}

def compile_sources(db, store, snapshot, position_id):
    """Return registration and stage payload pairs; no I/O outside the archive.

    `snapshot` must already have been checked against the user-approved hash.
    File bytes are copied into the returned stage body; persist them atomically
    before any network call, without writing the original archive.
    """
    target=snapshot['target']; task_input=snapshot['task_input']; chat_id=task_input['chat_id']
    task=store.task(db, next_task_id(db,chat_id,snapshot['task_revision']),snapshot['task_revision'])
    require(task['message_versions']==task_input['message_versions'] and task['file_versions']==task_input['file_versions'])
    mapping=db.execute('SELECT data,scope FROM mappings WHERE chat_id=?',(chat_id,)).fetchone(); require(bool(mapping))
    mapped=json.loads(mapping['data']);scope=json.loads(mapping['scope'])
    require(mapped['target_chat_id']==target['target_chat_id'] and mapped['revision']==target['mapping_revision'] and scope['target_instance_ref']==target['instance_ref'] and target['archive_chat_id']==chat_id)
    check=db.execute('SELECT state,data FROM claim_checks WHERE task_id=?',(task['id'],)).fetchone()
    require(bool(check) and check['state']=='current' and json.loads(check['data'])['task_revision']==task['revision'])
    positions=[p for p in snapshot['positions'] if p['position_id']==position_id];require(len(positions)==1)
    position=positions[0];row=db.execute('SELECT data FROM drafts WHERE task_id=? AND id=?',(task['id'],position_id)).fetchone();require(bool(row))
    draft=json.loads(row[0]);require(draft['revision']==position['draft_revision'] and draft['card']==position['card'] and draft['client_text']==position['client_text'])
    links=position['sources'];source_ids=[x['local_source_version_id'] for x in links]; require(source_ids and len(set(source_ids))==len(source_ids))
    selected_files=position['files']; file_ids=[x['local_attachment_version_id'] for x in selected_files];require(len(set(file_ids))==len(file_ids))
    current_links=[json.loads(r[0]) for r in db.execute('SELECT data FROM links WHERE task_id=?',(task['id'],))]
    current_links=[x for x in current_links if x['position_id']==position_id and x['decision']=='confirm']
    for link in links:
        matches=[x for x in current_links if x['attachment_version_id'] is None and x['source_version_id']==link['local_source_version_id'] and all(x[k]==link[k] for k in ('role','basis','decision_id'))]
        require(len(matches)==1)
    for link in selected_files:
        matches=[x for x in current_links if x['attachment_version_id']==link['local_attachment_version_id'] and x['source_version_id']==link['source_version_id'] and all(x[k]==link[k] for k in ('role','basis','decision_id'))]
        require(len(matches)==1)
    decisions=position['decisions']; require(len({d['decision_id'] for d in decisions})==len(decisions))
    for decision in decisions:
        saved=db.execute('SELECT data FROM decisions WHERE id=? AND task_id=? AND position_id=?',(decision['decision_id'],task['id'],position_id)).fetchone()
        require(bool(saved) and json.loads(saved[0])==decision)
    require(all(link['decision_id'] is None or any(d['decision_id']==link['decision_id'] for d in decisions) for link in links+selected_files))
    require(all(x['source_version_id'] in source_ids for x in selected_files))
    index=store.archive.index(); sources=[]; files=[]
    for source_id in source_ids:
        version=index.get(source_id); saved=db.execute('SELECT source_hash FROM membership WHERE task_id=? AND version_id=?',(task['id'],source_id)).fetchone()
        require(version and version['current'] and version['chat_id']==chat_id and saved and saved[0]==version['sha256'])
        message=version['message']; received=instant(version['received_at']);raw=json.loads(version['raw']); attachments=[]
        for link in selected_files:
            if link['source_version_id']!=source_id: continue
            f=version.get('file');require(f and f['version_id']==link['local_attachment_version_id'] and f['received']=='saved' and f['sha256']==link['sha256'] and f['version_id'] in task['file_versions'])
            with open(f['_path'],'rb') as fh: data=fh.read(20*1024*1024+1)
            require(0<len(data)<=20*1024*1024 and len(data)==f['size'] and hashlib.sha256(data).hexdigest()==f['sha256'])
            attachments.append({'attachment_id':f['id'],'attachment_version_id':f['version_id'],'name':f['name'],'mime':f['mime'],'size':len(data),'sha256':f['sha256']})
            if link['attach']:
                use=db.execute('SELECT human_review,attachment FROM file_uses WHERE task_id=? AND position_id=? AND file_version_id=?',(task['id'],position_id,f['version_id'])).fetchone()
                # Only a file chosen for the card is frozen; the operator's send is its confirmation (no separate "viewed" mark).
                require(bool(use) and use['attachment']=='selected')
                files.append((source_id,{'schema_version':1,'attachment_version_id':f['version_id'],'source_version_id':source_id,'name':f['name'],'size':len(data),'sha256':f['sha256'],'data':base64.b64encode(data).decode('ascii')}))
        sender=message.get('sender_chat') or message.get('from') or {};author=sender.get('title') or ' '.join(filter(None,(sender.get('first_name'),sender.get('last_name')))) or None
        sent=dt.datetime.fromtimestamp(message['date'],dt.timezone.utc).isoformat()
        event={'update_id':str(version['update_id']),'raw_event':raw,'raw_sha256':version['sha256'],'relations':telegram_relations(message,version['kind'],int(version['telegram_chat_id'])),'kind':'edit' if version['kind'].startswith('edited_') else 'message','sent_at':sent,'edited_at':edited_at(version),'received_at':received,'author':author,'text':message.get('text',message.get('caption')),'attachments':attachments}
        payload={'schema_version':1,'observation':{'archive_namespace':str(store.archive.namespace),'telegram_chat_id':version['telegram_chat_id'],'message_id':str(version['telegram_message_id'])},'mapping':{'chat_id':target['target_chat_id'],'revision':target['mapping_revision']},'event':event}
        sources.append((source_id,payload))
    return sources,files

def freeze_source_orders(db, store, source_ids):
    """Keep the operator's existing choice and hashes of the observed edits."""
    rows = db.execute("SELECT chat_id,message_id,fingerprint,version_id,reason FROM source_order_events")
    choices = {(r['chat_id'], r['message_id'], r['fingerprint'], r['version_id']): r['reason'] for r in rows}
    if not choices:
        return {}
    index = store.archive.index()
    orders = {}
    for vid in source_ids:
        source = index.get(vid)
        require(source and source['current'])
        if not source['order_was_ambiguous']:
            continue
        reason = choices.get((source['chat_id'], source['message_id'], source['order_fingerprint'], vid))
        require(bool(reason))
        events = {str(v['update_id']): v['sha256'] for v in index.values()
                  if v['message_id'] == source['message_id']}
        orders[vid] = {'reason': reason, 'chosen_update_id': str(source['update_id']), 'events': events}
    return orders


def next_task_id(db,chat_id,revision):
    rows=db.execute('SELECT id FROM tasks WHERE chat_id=? AND revision=?',(chat_id,revision)).fetchall()
    require(len(rows)==1)
    return rows[0][0]
