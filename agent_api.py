"""Opt-in local agent API. Expose only behind a separately protected TLS proxy."""
import base64
import binascii
from pathlib import Path
import hashlib
import hmac
import json
import os
import re
import sqlite3

import trading as t
import web_core as core

class Conflict(Exception): pass

KEY_FORMAT=re.compile(r'[A-Za-z0-9_-]{43,128}\Z')
ID_FORMAT=re.compile(r'[A-Za-z0-9_-]{16,128}\Z')
PROXY_HOST_FORMAT=re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.invalid\Z')
READ={'search','card-search','operation-status','status','list','review','invoice-show','import-preview','sources','message-show','source-read','document-read','entity-version','history','common-preview'}
WRITE={'chat','chat-platform','recipient','ingest','import','pricing','company-vat',
       'company-create','invoice-create','invoice-update','invoice-link-offer',
       'invoice-link-document','invoice-offer-to-company','document-classify','update','card-save','document-upload','ingest-attachment','queue','prepare'}
UPDATE_ACTIONS={'company_identity','document_review','request_classification','withdraw','replace','reopen'}
ENTITY_TABLES={'company':'companies','document':'documents','request':'requests','term':'terms','invoice':'invoices','offer':'offers','chat':'chats'}


def authorize(handler):
    key=os.environ.get('AGENT_API_KEY','')
    proxy_host=os.environ.get('AGENT_API_PROXY_HOST','')
    hosts=handler.headers.get_all('Host',[])
    # The dedicated proxy must overwrite Host with this fixed, non-public marker.
    if not PROXY_HOST_FORMAT.fullmatch(proxy_host) or len(hosts)!=1 or hosts[0]!=proxy_host: return False
    if not KEY_FORMAT.fullmatch(key): return False
    headers=handler.headers.get_all('Authorization',[])
    if len(headers)!=1 or not headers[0].startswith('Bearer '): return False
    candidate=headers[0][7:]
    return bool(KEY_FORMAT.fullmatch(candidate)) and hmac.compare_digest(candidate,key)


def entity_version_hash(entity, row, extra):
    return t.sha(t.canonical({'entity':entity,'row':row,'extra':extra}).encode())


def entity_version(db,entity,identifier):
    table=ENTITY_TABLES.get(entity)
    t.require(table is not None,'unknown entity')
    row=dict(t.row(db,table,identifier)); extra=None
    version=db.execute('PRAGMA user_version').fetchone()[0]
    if entity=='chat':
        value=db.execute("SELECT id,data FROM history WHERE entity='chat' AND entity_id=? AND action='platform' ORDER BY id DESC LIMIT 1",(identifier,)).fetchone()
        extra=dict(value) if value else None
    if entity=='company':
        extra=[dict(r) for r in db.execute('SELECT id,status FROM documents WHERE company_id=? ORDER BY id',(identifier,))]
    if entity=='term':
        value=db.execute('SELECT * FROM pricing WHERE term_id=? ORDER BY id DESC LIMIT 1',(identifier,)).fetchone()
        extra=dict(value) if value else None
    if entity=='document' and version>=3:
        value=db.execute('SELECT * FROM document_classification WHERE document_id=?',(identifier,)).fetchone()
        extra=dict(value) if value else None
    if entity=='offer' and version>=3:
        value=db.execute('SELECT * FROM invoice_offers WHERE offer_id=?',(identifier,)).fetchone()
        linked_invoice=db.execute('SELECT * FROM invoices WHERE id=?',(value['invoice_id'],)).fetchone() if value else None
        extra={'invoice_link':dict(value) if value else None,'invoice':dict(linked_invoice) if linked_invoice else None,'terms':[dict(r) for r in db.execute('SELECT id,data,active,previous_id FROM terms WHERE offer_id=? ORDER BY id',(identifier,))]}
    return entity_version_hash(entity,row,extra)


def document_read(root, record, valid_invoice):
    t.require(valid_invoice, 'document unavailable')
    file = t.safe(root, record['path'])
    limit = 10 * 1024 * 1024
    t.require(file.is_file() and file.stat().st_size <= limit, 'document too large')
    with file.open('rb') as stream:
        data = stream.read(limit + 1)
    t.require(len(data) <= limit and t.sha(data) == record['sha256'], 'document unavailable')
    return {'document_id': record['id'], 'name': record['name'], 'sha256': record['sha256'],
            'data': base64.b64encode(data).decode()}


def merge_invoice_patch(old, changes):
    t.require(isinstance(changes,dict),'invoice data required')
    provenance=old.get('field_provenance',{})
    t.require(isinstance(provenance,dict),'invalid existing provenance')
    provenance_patch=changes.get('field_provenance',{})
    t.require(isinstance(provenance_patch,dict),'provenance patch must be object')
    changed_evidence=[k for k in provenance if k in changes and changes[k]!=old.get(k)]
    t.require(all(k in provenance_patch for k in changed_evidence),'explicit provenance decision required for each changed field')
    t.require(all(changes[k] is not None or provenance_patch[k] is None for k in changed_evidence),'cleared fields cannot retain provenance')
    merged_provenance=dict(provenance)
    for key,value in provenance_patch.items():
        if value is None: merged_provenance.pop(key,None)
        else: merged_provenance[key]=value
    merged={**old,**changes}
    t.require(all(value is None or merged.get(key) is not None for key,value in provenance_patch.items()),'provenance requires a value')
    if 'field_provenance' in changes: merged['field_provenance']=merged_provenance
    return merged


def dispatch(db,root,command,payload,saved):
    if command=='entity-version':
        t.require(set(payload)=={'entity','id'},'entity and id required')
        return {'entity':payload['entity'],'id':payload['id'],'version':entity_version(db,payload['entity'],payload['id'])}
    if command=='document-read':
        t.require(set(payload)=={'document_id'},'document id required')
        record=t.row(db,'documents',payload['document_id'])
        classification=db.execute('SELECT invoice_id FROM document_classification WHERE document_id=?',(record['id'],)).fetchone() if db.execute('PRAGMA user_version').fetchone()[0]>=3 else None
        invoice_id=classification['invoice_id'] if classification else None
        valid_invoice = not invoice_id or bool(db.execute(
            'SELECT 1 FROM invoices WHERE id=? AND company_id=?', (invoice_id, record['company_id'])).fetchone())
        return document_read(root, record, valid_invoice)
    if command=='source-read':
        t.require(set(payload)=={'message_id'},'message id required')
        return source_read(root, t.row(db, 'messages', payload['message_id']))
    if command=='ingest-attachment':
        t.require(set(payload)=={'message_id','name','data'},'invalid attachment')
        m=t.row(db,'messages',payload['message_id'])
        name, data = decode_source_attachment(m, payload)
        rel=t.save_file(root,f"дни/{m['date']}/входящие/chat-{m['chat_id']}",Path(name).suffix,data); digest=t.sha(data)
        db.execute('UPDATE messages SET source_file=?,source_copy_path=?,source_copy_sha256=? WHERE id=?',(name,rel,digest,m['id']))
        t.hist(db,'message',m['id'],'source_attachment',{'name':name,'path':rel,'sha256':digest,'source':'API агента'})
        return {'message_id':m['id'],'name':name,'sha256':digest}
    if command=='common-preview':
        return core.common_preview(db,root,payload)
    if command=='queue':
        t.require(set(payload)=={'chat_id','date'},'chat and date required')
        return {'items':core.queue(db,root,payload['chat_id'],payload['date'])}
    if command=='prepare':
        return core.prepare(db,root,payload)
    if command=='card-search':
        return core.search(db,root,payload)
    if command=='operation-status':
        t.require(set(payload)=={'idempotency_key'} and isinstance(payload['idempotency_key'],str) and ID_FORMAT.fullmatch(payload['idempotency_key']),'invalid operation key')
        row=db.execute('SELECT payload_hash,result FROM operations WHERE key=?',('agent:'+payload['idempotency_key'],)).fetchone()
        return {'found':bool(row),**({'payload_hash':row['payload_hash'],'result':json.loads(row['result'])} if row else {})}
    if command=='import-preview':
        t.require('preview' not in payload or payload['preview'] is True,'preview must be true')
        return t.execute(db,root,'import',{**payload,'preview':True})
    if command=='sources':
        t.require(set(payload)=={'date'},'date required')
        return {'sources':core.sources(db,payload['date'])}
    if command=='message-show':
        t.require(set(payload)=={'message_id'},'message id required')
        return message_show(root, t.row(db,'messages',payload['message_id']))
    if command=='card-save':
        t.require(set(payload)=={'term_id','card'},'term_id and card required')
        return core.save_card(db,root,payload['term_id'],payload['card'])
    if command=='document-upload':
        t.require(set(payload)=={'term_id','date','version','files'},'invalid document upload')
        return core.upload_documents(db,root,payload['term_id'],{k:payload[k] for k in ('date','version','files')},saved,upload_source='Загрузка через API агента')
    if command=='ingest':
        t.require('source_file' not in payload,'source_file is not accepted by the agent API')
    if command=='import':
        t.require('preview' not in payload or payload['preview'] is False,'use import-preview for preview')
    if command=='invoice-show':
        result=t.execute(db,root,command,payload)
        result['version']=entity_version(db,'invoice',payload.get('invoice_id'))
        return result
    if command=='pricing':
        ids=payload.get('term_ids',[payload.get('term_id')]); expected=payload.get('expected_versions')
        t.require(isinstance(ids,list) and ids and all(type(i) is int and i>0 for i in ids) and len(ids)==len(set(ids)) and isinstance(expected,dict) and set(expected)=={str(i) for i in ids},'expected versions required')
        for identifier in ids:
            t.require(bool(t.row(db,'terms',identifier)['active']),'inactive term')
            version=expected[str(identifier)];t.require(isinstance(version,str) and re.fullmatch(r'[0-9a-f]{64}',version),'expected version required')
            if not hmac.compare_digest(version,entity_version(db,'term',identifier)): raise Conflict('stale entity')
        payload={k:v for k,v in payload.items() if k!='expected_versions'}
    targets={'chat-platform':('chat','chat_id'),'recipient':('chat','chat_id'),'invoice-update':('invoice','invoice_id'),'invoice-link-offer':('offer','term_id'),'invoice-offer-to-company':('offer','term_id'),'invoice-link-document':('document','document_id')}
    if command=='update':
        action=payload.get('action'); t.require(action in UPDATE_ACTIONS,'update action not available')
        targets['update']={'company_identity':('company','company_id'),'document_review':('document','document_id'),'request_classification':('request','request_id'),'withdraw':('term','term_id'),'replace':('term','term_id'),'reopen':('term','term_id')}[action]
    if command in targets:
        entity,field=targets[command]; expected=payload.get('expected_version')
        t.require(isinstance(expected,str) and re.fullmatch(r'[0-9a-f]{64}',expected),'expected version required')
        identifier=payload.get(field)
        if entity=='offer': identifier=t.row(db,'terms',identifier)['offer_id']
        if not hmac.compare_digest(expected,entity_version(db,entity,identifier)): raise Conflict('stale entity')
        payload={k:v for k,v in payload.items() if k!='expected_version'}
        if command=='invoice-update':
            old=json.loads(t.row(db,'invoices',payload.get('invoice_id'))['data'])
            merged=merge_invoice_patch(old,payload.get('data'))
            payload={**payload,'data':merged}
    return t.execute(db,root,command,payload)


def redact_shares(value):
    """Prevent capability tokens leaking in general lists and history."""
    if isinstance(value,dict):
        result={}
        for k,v in value.items():
            if k=='token': result[k]='[скрыто]'; continue
            if k=='share_url': result[k]=None; continue
            if k in ('data','items','documents','plan_data') and isinstance(v,str) and v.lstrip().startswith(('{','[')):
                try: result[k]=t.canonical(redact_shares(json.loads(v))); continue
                except (ValueError,TypeError): pass
            result[k]=redact_shares(v)
        return result
    if isinstance(value,list): return [redact_shares(v) for v in value]
    if isinstance(value,str): return re.sub(r'(/public/documents/)[A-Za-z0-9_-]{20,}',r'\1[скрыто]',value)
    return value


MAX_SOURCE_ATTACHMENT = 10 * 1024 * 1024


def source_read(root, message):
    relative = message['source_copy_path']
    digest = message['source_copy_sha256']
    t.require(relative and digest, 'source attachment unavailable')
    path = t.safe(root, relative)
    t.require(path.is_file() and path.stat().st_size <= MAX_SOURCE_ATTACHMENT, 'source attachment unavailable')
    with path.open('rb') as stream:
        data = stream.read(MAX_SOURCE_ATTACHMENT + 1)
    t.require(len(data) <= MAX_SOURCE_ATTACHMENT and t.sha(data) == digest, 'source attachment unavailable')
    return {
        'message_id': message['id'],
        'name': Path(message['source_file']).name if message['source_file'] else None,
        'sha256': digest,
        'data': base64.b64encode(data).decode(),
    }


def decode_source_attachment(message, payload):
    t.require(message['source_copy_path'] is None and message['source_file'] is None,
              'message already has a source attachment')
    name, encoded = payload['name'], payload['data']
    t.require(isinstance(name, str) and 0 < len(name) <= 200 and name not in ('.', '..')
              and '/' not in name and '\\' not in name
              and not any(ord(char) < 32 or ord(char) == 127 for char in name), 'invalid filename')
    t.require(len(Path(name).suffix) <= 32 and isinstance(encoded, str)
              and len(encoded) <= ((MAX_SOURCE_ATTACHMENT + 2) // 3) * 4, 'invalid attachment')
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        raise ValueError('invalid attachment') from None
    t.require(0 < len(data) <= MAX_SOURCE_ATTACHMENT, 'invalid attachment size')
    return name, data


def message_source_intact(root, message):
    path = t.safe(root, message['path'])
    digest = message['sha256']
    return (path.is_file() and t.sha(path.read_bytes()) == digest
            and t.sha(message['text'].encode()) == digest)


def message_show(root, message):
    t.require(message_source_intact(root, message), 'source unavailable')
    result = {key: message[key] for key in ('id', 'text', 'date', 'time', 'author', 'chat_id', 'version')}
    result['attachment'] = None
    if message['source_copy_path']:
        result['attachment'] = {
            'name': Path(message['source_file']).name if message['source_file'] else None,
            'sha256': message['source_copy_sha256'],
        }
    return result


def handle_post(handler):
    # Do not reveal whether the endpoint is enabled or a credential is valid.
    if not authorize(handler): return handler.reply(401,{'error':'Доступ к API агента не разрешён'})
    path=handler.path
    if path not in ('/agent/v1/query','/agent/v1/execute'): return handler.reply(404,{'error':'Не найдено'})
    query=path.endswith('/query')
    try:
        p=handler.body(28*1024*1024)
        t.require(set(p)=={'command','payload'} and isinstance(p['command'],str) and isinstance(p['payload'],dict),'invalid request')
        command=p['command']; t.require(command in (READ if query else WRITE),'unsupported command')
        if command not in ('document-upload','ingest-attachment'):
            t.require(int(handler.headers.get('Content-Length','0'))<=1000000,'request too large')
        identifier=None
        if not query:
            ids=handler.headers.get_all('Idempotency-Key',[])
            t.require(len(ids)==1 and ID_FORMAT.fullmatch(ids[0]) is not None,'idempotency key required')
            identifier='agent:'+ids[0]
        digest=hashlib.sha256(t.canonical(p).encode()).hexdigest()
        db=core.connect(handler.server.root); saved=[]; tracker_token=t.AGENT_FILE_TRACKER.set(saved)
        try:
            db.execute('BEGIN IMMEDIATE' if not query else 'BEGIN')
            if identifier:
                old=db.execute('SELECT payload_hash,result FROM operations WHERE key=?',(identifier,)).fetchone()
                if old:
                    if not hmac.compare_digest(old['payload_hash'],digest):
                        db.rollback(); return handler.reply(409,{'error':'Ключ операции уже использован для других данных'})
                    db.rollback(); return handler.reply(200,json.loads(old['result']))
            result=dispatch(db,handler.server.root,command,p['payload'],saved)
            if command not in ('common-preview','prepare','operation-status','message-show','source-read','document-read'):
                result=redact_shares(result)
            if identifier:
                db.execute('INSERT INTO operations(key,payload_hash,result) VALUES(?,?,?)',(identifier,digest,t.canonical(result)))
            db.commit(); saved.clear()
            return handler.reply(200,result)
        except Exception:
            db.rollback()
            for rel in set(saved):
                try:t.safe(handler.server.root,rel).unlink(missing_ok=True)
                except OSError:pass
            raise
        finally:
            t.AGENT_FILE_TRACKER.reset(tracker_token); db.close()
    except Conflict:
        return handler.reply(409,{'error':'Данные изменились; прочитайте текущую версию и повторите'})
    except (ValueError,TypeError,KeyError,sqlite3.Error,OSError,OverflowError,json.JSONDecodeError):
        return handler.reply(422,{'error':'Запрос не прошёл проверку или не может быть выполнен'})
    except Exception:
        return handler.reply(500,{'error':'Внутренняя ошибка API'})
