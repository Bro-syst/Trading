"""Project v2 wire primitives. No operation is initiated by importing this module.

A caller must independently validate and approve a snapshot before preparing a
step. Uncertain outcomes retain the original key and exact request bytes.
"""
import hashlib
import json
from pathlib import Path
from uuid import uuid4

from jsonschema import Draft202012Validator, FormatChecker
from .submission import DefiniteRejection, UnknownReply, canonical

_SCHEMA = json.loads((Path(__file__).resolve().parent.parent / 'Проект-WhatsApp-контракта' / 'source-v2.schema.json').read_text())


def valid(definition, value):
    schema = {'$schema': _SCHEMA['$schema'], '$defs': _SCHEMA['$defs'], '$ref': '#/$defs/' + definition}
    return Draft202012Validator(schema, format_checker=FormatChecker()).is_valid(value)


class WhatsAppWire:
    def __init__(self, store, target):
        self.store, self.target = store, target
        with store.transaction() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS wa_wire_steps(
                step_id TEXT PRIMARY KEY, key TEXT NOT NULL UNIQUE, instance_ref TEXT NOT NULL,
                origin TEXT NOT NULL, command TEXT NOT NULL, body BLOB NOT NULL, sha256 TEXT NOT NULL,
                state TEXT NOT NULL, response TEXT)''')
            db.execute('''CREATE TABLE IF NOT EXISTS wa_wire_evidence(
                id INTEGER PRIMARY KEY AUTOINCREMENT, step_id TEXT NOT NULL, stage TEXT NOT NULL, data TEXT NOT NULL)''')
            db.execute('''CREATE TABLE IF NOT EXISTS wa_verified_sources(
                instance_ref TEXT NOT NULL, archive_namespace TEXT NOT NULL, local_version_id TEXT NOT NULL,
                event_id TEXT NOT NULL, server_version_id TEXT NOT NULL, event_revision TEXT NOT NULL,
                observation_id TEXT NOT NULL, observation_state_revision TEXT NOT NULL,
                PRIMARY KEY(instance_ref,archive_namespace,local_version_id),
                UNIQUE(instance_ref,archive_namespace,server_version_id))''')

    def _call(self, mode, body, key=None, *, response_limit=1_000_000):
        try:
            if getattr(self.target, '_default_transport', False):
                status, raw = self.target._request(mode, body, key, max_response_bytes=response_limit)
            else:
                status, raw = self.target._transport(mode, body, key)
            if not raw or len(raw) > response_limit: raise ValueError()
            def unique(pairs):
                result = {}
                for k, v in pairs:
                    if k in result: raise ValueError()
                    result[k] = v
                return result
            result = json.loads(raw.decode('utf-8'), object_pairs_hook=unique,
                                parse_constant=lambda x: (_ for _ in ()).throw(ValueError()))
            if status < 200 or status >= 300 or not isinstance(result, dict): raise ValueError()
            return result
        except (OSError, ValueError, TypeError, RecursionError) as exc:
            raise UnknownReply() from exc

    def capabilities(self, *, files=False, position=True):
        result = self._call('query', canonical({'command':'capabilities','payload':{'schema_version':4}}))
        if not valid('capabilities_response', result): raise DefiniteRejection('unsupported_capability')
        if result['instance_ref'] != self.target.instance_ref: raise DefiniteRejection('target_changed')
        names = [item['command'] for item in result['commands']]
        if len(names) != len(set(names)): raise DefiniteRejection('unsupported_capability')
        features = {'wa-source-v2','waha-event-v1'} | ({'wa-position-v4'} if position else set()) | ({'wa-file-v2'} if files else set())
        if not features <= set(result['features']): raise DefiniteRejection('unsupported_capability')
        return result

    def prepare(self, step_id, command, payload):
        if not isinstance(step_id, str) or not step_id: raise ValueError('step id required')
        if command not in ('wa-source-mapping-set-v2', 'wa-source-event-register-v2'):
            raise DefiniteRejection('unsupported_capability')
        key = str(uuid4())
        body = canonical({'command':command,'payload':{**payload,'schema_version':2,
                            'instance_ref':self.target.instance_ref,'idempotency_key':key}})
        if not valid('request_' + command, json.loads(body)): raise ValueError('invalid v2 request')
        with self.store.transaction() as db:
            row = db.execute('SELECT * FROM wa_wire_steps WHERE step_id=?', (step_id,)).fetchone()
            if row:
                old = json.loads(row['body']); proposed = json.loads(body)
                proposed['payload']['idempotency_key'] = old['payload']['idempotency_key']
                if canonical(proposed) != row['body'] or row['instance_ref'] != self.target.instance_ref or row['origin'] != self.target.origin:
                    raise DefiniteRejection('idempotency_conflict')
                return dict(row)
            db.execute('INSERT INTO wa_wire_steps VALUES (?,?,?,?,?,?,?,?,?)',
                (step_id,key,self.target.instance_ref,self.target.origin,command,body,hashlib.sha256(body).hexdigest(),'prepared',None))
            return dict(db.execute('SELECT * FROM wa_wire_steps WHERE step_id=?',(step_id,)).fetchone())

    def send(self, step_id, *, files=False, retry_unknown=False):
        with self.store.connect() as db:
            existing = db.execute('SELECT command FROM wa_wire_steps WHERE step_id=?',(step_id,)).fetchone()
        if not existing: raise ValueError('unknown step')
        limits = self.capabilities(files=files, position=existing['command'] != 'wa-source-mapping-set-v2')
        with self.store.transaction() as db:
            row = db.execute('SELECT * FROM wa_wire_steps WHERE step_id=?',(step_id,)).fetchone()
            if not row: raise ValueError('unknown step')
            row = dict(row)
            if row['state'] != 'prepared' and not (retry_unknown and row['state'] == 'unknown'): return row
            if row['instance_ref'] != self.target.instance_ref or row['origin'] != self.target.origin:
                raise DefiniteRejection('target_changed')
            if hashlib.sha256(row['body']).hexdigest() != row['sha256'] or len(row['body']) > limits['max_json_bytes']:
                raise DefiniteRejection('snapshot_changed')
            db.execute("UPDATE wa_wire_steps SET state='sending' WHERE step_id=? AND state=?",(step_id,row['state']))
        try:
            response = self._call('execute', row['body'], row['key'])
            if not valid('response_'+row['command'],response) or response['payload']['instance_ref'] != row['instance_ref']:
                raise UnknownReply()
            request = json.loads(row['body'])['payload']; result = response['payload']['result']
            if row['command'] == 'wa-source-mapping-set-v2' and (result['source'] != request['source'] or result['mapping']['chat_id'] != request['chat_id']): raise UnknownReply()
            if row['command'] == 'wa-source-event-register-v2' and (result['event_key'] != request['event']['event_key'] or result['mapping'] != request['mapping']): raise UnknownReply()
        except UnknownReply:
            state, encoded = 'unknown', None
        else:
            # A response alone is not a readback or confirmation of a position.
            state, encoded = 'received', canonical(response).decode()
        with self.store.transaction() as db:
            db.execute("UPDATE wa_wire_steps SET state=?,response=? WHERE step_id=? AND state='sending'",(state,encoded,step_id))
            return dict(db.execute('SELECT * FROM wa_wire_steps WHERE step_id=?',(step_id,)).fetchone())

    def interrupted(self):
        with self.store.transaction() as db:
            db.execute("UPDATE wa_wire_steps SET state='unknown' WHERE state='sending'")

    def interrupted_mapping(self):
        # Call only while holding the cross-process mapping lock.
        with self.store.transaction() as db:
            db.execute("UPDATE wa_wire_steps SET state='unknown' WHERE state='sending' AND command='wa-source-mapping-set-v2'")

    def reconcile(self, step_id):
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM wa_wire_steps WHERE step_id=?',(step_id,)).fetchone()
        if not row: raise ValueError('unknown step')
        row = dict(row)
        if row['state'] not in ('unknown','received'): return row
        if row['instance_ref'] != self.target.instance_ref or row['origin'] != self.target.origin or hashlib.sha256(row['body']).hexdigest() != row['sha256']:
            raise DefiniteRejection('target_changed')
        self.capabilities(position=row['command'] != 'wa-source-mapping-set-v2')
        request = {'command':'wa-source-operation-get-v2','payload':{'schema_version':2,'instance_ref':row['instance_ref'],'idempotency_key':row['key']}}
        try: response = self._call('query',canonical(request))
        except UnknownReply: return row
        if not valid('response_wa-source-operation-get-v2',response) or response['payload']['instance_ref'] != row['instance_ref'] or response['payload']['idempotency_key'] != row['key']: return row
        result = response['payload']['result']
        if result.get('status') != 'committed' or result.get('command') != row['command'] or result.get('operation_sha256') != row['sha256'] or result.get('operation_hash_profile') != 'frozen-request-bytes-sha256-v1': return row
        original = json.loads(row['body'])
        if row['command'] == 'wa-source-event-register-v2':
            if result.get('event_identity') != {'observation':original['payload']['observation'],'event_key':original['payload']['event']['event_key']}: return row
            if result['result']['event_key'] != original['payload']['event']['event_key'] or result['result']['mapping'] != original['payload']['mapping'] or result['result']['kind'] != original['payload']['event']['kind']: return row
        elif row['command'] == 'wa-source-mapping-set-v2':
            if result.get('event_identity') is not None or result['result']['source'] != original['payload']['source'] or result['result']['mapping']['chat_id'] != original['payload']['chat_id']: return row
        if row['response'] is not None:
            previous = json.loads(row['response'])
            if previous.get('command') == 'wa-source-operation-get-v2':
                if previous['payload'].get('result') != result: return row
            elif previous['payload'].get('result') != result['result']: return row
        with self.store.transaction() as db:
            db.execute("UPDATE wa_wire_steps SET state='operation_confirmed',response=? WHERE step_id=? AND state IN ('unknown','received')",(canonical(response).decode(),step_id))
            return dict(db.execute('SELECT * FROM wa_wire_steps WHERE step_id=?',(step_id,)).fetchone())

    def retry_unknown(self, step_id):
        """After a verified unknown lookup, resend only the identical frozen body."""
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM wa_wire_steps WHERE step_id=?',(step_id,)).fetchone()
        if not row: raise ValueError('unknown step')
        row = dict(row)
        if row['state'] != 'unknown': return row
        if row['instance_ref'] != self.target.instance_ref or row['origin'] != self.target.origin or hashlib.sha256(row['body']).hexdigest() != row['sha256']:
            raise DefiniteRejection('target_changed')
        self.capabilities(position=row['command'] != 'wa-source-mapping-set-v2')
        query = {'command':'wa-source-operation-get-v2','payload':{'schema_version':2,'instance_ref':row['instance_ref'],'idempotency_key':row['key']}}
        try: response = self._call('query',canonical(query))
        except UnknownReply: return row
        if not valid('response_wa-source-operation-get-v2',response) or response['payload']['instance_ref'] != row['instance_ref'] or response['payload']['idempotency_key'] != row['key']:
            return row
        if response['payload']['result']['status'] != 'unknown':
            return self.reconcile(step_id)
        return self.send(step_id,retry_unknown=True)

    def lookup_mapping(self, source):
        self.capabilities(position=True)
        query={'command':'wa-source-mapping-get-v2','payload':{'schema_version':2,'instance_ref':self.target.instance_ref,'source':source}}
        if not valid('request_wa-source-mapping-get-v2',query): raise DefiniteRejection('snapshot_changed')
        try: response=self._call('query',canonical(query))
        except UnknownReply: raise DefiniteRejection('snapshot_changed') from None
        if not valid('response_wa-source-mapping-get-v2',response) or response['payload']['instance_ref'] != self.target.instance_ref or response['payload']['result']['source'] != source:
            raise DefiniteRejection('snapshot_changed')
        return response['payload']['result']['mapping']

    def verify_historical_mapping(self, step_id):
        """Record a verified historical operation without asserting it is current."""
        with self.store.transaction() as db:
            row=db.execute('SELECT * FROM wa_wire_steps WHERE step_id=?',(step_id,)).fetchone()
            if not row or row['state'] not in ('operation_confirmed','verified') or row['command']!='wa-source-mapping-set-v2':
                raise DefiniteRejection('snapshot_changed')
            if row['instance_ref'] != self.target.instance_ref or row['origin'] != self.target.origin or hashlib.sha256(row['body']).hexdigest()!=row['sha256']:
                raise DefiniteRejection('target_changed')
            lookup=json.loads(row['response'])
            if not valid('response_wa-source-operation-get-v2',lookup): raise DefiniteRejection('snapshot_changed')
            result=lookup['payload']['result']; original=json.loads(row['body'])['payload']
            if (lookup['payload']['instance_ref']!=row['instance_ref'] or lookup['payload']['idempotency_key']!=row['key'] or
                result.get('status')!='committed' or result.get('command')!=row['command'] or
                result.get('operation_sha256')!=row['sha256'] or result.get('operation_hash_profile')!='frozen-request-bytes-sha256-v1' or
                result.get('event_identity') is not None or result['result']['source']!=original['source'] or
                result['result']['mapping']['chat_id']!=original['chat_id']): raise DefiniteRejection('snapshot_changed')
            db.execute("INSERT INTO wa_wire_evidence(step_id,stage,data) VALUES (?,?,?)",(step_id,'mapping-operation-history',canonical(lookup).decode()))
            db.execute("UPDATE wa_wire_steps SET state='verified' WHERE step_id=? AND state='operation_confirmed'",(step_id,))
            return result['result']

    def read_mapping(self, step_id):
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM wa_wire_steps WHERE step_id=?',(step_id,)).fetchone()
        if not row or row['state'] not in ('operation_confirmed','verified') or row['command'] != 'wa-source-mapping-set-v2':
            raise DefiniteRejection('snapshot_changed')
        if row['instance_ref'] != self.target.instance_ref or row['origin'] != self.target.origin or hashlib.sha256(row['body']).hexdigest() != row['sha256']:
            raise DefiniteRejection('target_changed')
        self.capabilities(position=False)
        request = json.loads(row['body'])['payload']
        committed = json.loads(row['response'])['payload']['result']['result']
        query = {'command':'wa-source-mapping-get-v2','payload':{'schema_version':2,'instance_ref':row['instance_ref'],'source':request['source']}}
        try: response = self._call('query',canonical(query))
        except UnknownReply: raise DefiniteRejection('snapshot_changed') from None
        if not valid('response_wa-source-mapping-get-v2',response) or response['payload']['instance_ref'] != row['instance_ref'] or response['payload']['result'] != committed:
            raise DefiniteRejection('snapshot_changed')
        with self.store.transaction() as db:
            db.execute("INSERT INTO wa_wire_evidence(step_id,stage,data) VALUES (?,?,?)",(step_id,'mapping-get',canonical(response).decode()))
            db.execute("UPDATE wa_wire_steps SET state='verified' WHERE step_id=? AND state='operation_confirmed'",(step_id,))
        return response['payload']['result']

    def read_event(self, step_id, local_version_id, source, *, allow_restore=False):
        """Verify the committed event; do not infer current observation state."""
        with self.store.connect() as db:
            if not allow_restore and db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone():
                raise DefiniteRejection('snapshot_changed')
            row = db.execute('SELECT * FROM wa_wire_steps WHERE step_id=?',(step_id,)).fetchone()
        if not row or row['state'] not in ('operation_confirmed','verified') or row['command'] != 'wa-source-event-register-v2':
            raise DefiniteRejection('snapshot_changed')
        row = dict(row)
        if row['instance_ref'] != self.target.instance_ref or row['origin'] != self.target.origin or hashlib.sha256(row['body']).hexdigest() != row['sha256']:
            raise DefiniteRejection('target_changed')
        self.capabilities()
        request = json.loads(row['body'])['payload']; committed = json.loads(row['response'])['payload']['result']['result']
        candidate = registration_payload(source, local_version_id, request['event']['event_key'], request['mapping'])
        if any(candidate[key] != request[key] for key in ('observation','mapping','event')):
            raise DefiniteRejection('snapshot_changed')
        query = {'command':'wa-source-event-get-v2','payload':{'schema_version':2,'instance_ref':row['instance_ref'],'event_id':committed['event_id']}}
        try: response = self._call('query',canonical(query))
        except UnknownReply: raise DefiniteRejection('snapshot_changed') from None
        if not valid('response_wa-source-event-get-v2',response) or response['payload']['instance_ref'] != row['instance_ref']:
            raise DefiniteRejection('snapshot_changed')
        result = response['payload']['result']
        expected = {key:committed[key] for key in ('observation_id','event_id','source_version_id','event_revision','observation_state_revision')}
        if any(result.get(key) != value for key,value in expected.items()) or any(result.get(key) != request[key] for key in ('observation','mapping','event')):
            raise DefiniteRejection('snapshot_changed')
        import uuid
        try: uuid.UUID(local_version_id)
        except (ValueError,TypeError,AttributeError): raise DefiniteRejection('snapshot_changed') from None
        values = (row['instance_ref'],request['observation']['archive_namespace'],local_version_id,
                  result['event_id'],result['source_version_id'],result['event_revision'],result['observation_id'],result['observation_state_revision'])
        with self.store.transaction() as db:
            if not allow_restore and db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone(): raise DefiniteRejection('snapshot_changed')
            if registration_payload(source, local_version_id, request['event']['event_key'], request['mapping']) != candidate:
                raise DefiniteRejection('snapshot_changed')
            existing = db.execute('SELECT * FROM wa_verified_sources WHERE instance_ref=? AND archive_namespace=? AND local_version_id=?',values[:3]).fetchone()
            if existing and tuple(existing) != values: raise DefiniteRejection('idempotency_conflict')
            if not existing:
                try:
                    db.execute('INSERT INTO wa_verified_sources VALUES (?,?,?,?,?,?,?,?)',values)
                except Exception as exc:
                    raise DefiniteRejection('idempotency_conflict') from exc
            db.execute("INSERT INTO wa_wire_evidence(step_id,stage,data) VALUES (?,?,?)",(step_id,'event-get',canonical(response).decode()))
        return dict(result)

    def read_file(self, source, file_version_id, sha256, event_id, blob_id):
        """Verify a published server file against the selected local bytes."""
        import base64
        capabilities=self.capabilities(files=True)
        with source.open_file(file_version_id,sha256) as stream:
            local=stream.read()
        if len(local) > capabilities['max_download_bytes'] or len(local) > 20 * 1024 * 1024:
            raise DefiniteRejection('unsupported_capability')
        query={'command':'wa-source-file-read-v2','payload':{'schema_version':2,'instance_ref':self.target.instance_ref,
               'event_id':event_id,'version_id':file_version_id,'blob_id':blob_id}}
        if not valid('request_wa-source-file-read-v2',query): raise DefiniteRejection('snapshot_changed')
        limit=min(capabilities['max_file_json_bytes'],30 * 1024 * 1024)
        if limit <= 0: raise DefiniteRejection('unsupported_capability')
        try: response=self._call('query',canonical(query),response_limit=limit)
        except UnknownReply: raise DefiniteRejection('snapshot_changed') from None
        if not valid('response_wa-source-file-read-v2',response) or response['payload']['instance_ref'] != self.target.instance_ref:
            raise DefiniteRejection('snapshot_changed')
        result=response['payload']['result']
        if (result['event_id'],result['version_id'],result['blob_id'],result['sha256'],result['size']) != (event_id,file_version_id,blob_id,sha256,len(local)):
            raise DefiniteRejection('snapshot_changed')
        try: remote=base64.b64decode(result['data_base64'],validate=True)
        except ValueError: raise DefiniteRejection('snapshot_changed') from None
        if remote != local or hashlib.sha256(remote).hexdigest() != sha256:
            raise DefiniteRejection('snapshot_changed')
        with source.open_file(file_version_id,sha256) as stream:
            if stream.read() != local: raise DefiniteRejection('snapshot_changed')
        return {'event_id':event_id,'version_id':file_version_id,'blob_id':blob_id,'sha256':sha256,'size':len(local)}

    def current_source_precondition(self, step_id, local_version_id, source, *, allow_restore=False):
        """Read current observation and recheck its event before building v4 CAS."""
        event = self.read_event(step_id, local_version_id, source, allow_restore=allow_restore)
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM wa_wire_steps WHERE step_id=?',(step_id,)).fetchone()
        request = json.loads(row['body'])['payload']
        query = {'command':'wa-source-observation-get-v2','payload':{'schema_version':2,
                 'instance_ref':row['instance_ref'],'observation':request['observation']}}
        try: response = self._call('query',canonical(query))
        except UnknownReply: raise DefiniteRejection('snapshot_changed') from None
        if not valid('response_wa-source-observation-get-v2',response) or response['payload']['instance_ref'] != row['instance_ref']:
            raise DefiniteRejection('snapshot_changed')
        state = response['payload']['result']
        # The project observation DTO does not identify a current event among
        # multiple events. Refuse to infer one from order or timestamps.
        if state['observation'] != request['observation'] or state['observation_id'] != event['observation_id'] or state['current_state'] != 'current' or state['event_ids'] != [event['event_id']]:
            raise DefiniteRejection('source_uncertain')
        if event['event']['attachments']:
            raise DefiniteRejection('unsupported_capability')
        if self.read_event(step_id, local_version_id, source, allow_restore=allow_restore) != event:
            raise DefiniteRejection('snapshot_changed')
        with self.store.transaction() as db:
            if not allow_restore and db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone(): raise DefiniteRejection('snapshot_changed')
            db.execute("INSERT INTO wa_wire_evidence(step_id,stage,data) VALUES (?,?,?)",(step_id,'observation-get',canonical(response).decode()))
            changed=db.execute("UPDATE wa_wire_steps SET state='verified' WHERE step_id=? AND state IN ('operation_confirmed','verified')",(step_id,))
            if changed.rowcount != 1: raise DefiniteRejection('snapshot_changed')
        obs = request['observation']
        return {'source_version_id':event['source_version_id'],'observation_id':event['observation_id'],
                'observation_state_revision':event['observation_state_revision'],'event_revision':event['event_revision'],
                'mapping':{'key':{k:obs[k] for k in ('platform','archive_namespace','session_id','source_chat_id')},
                           'chat_id':request['mapping']['chat_id'],'revision':request['mapping']['revision']},'attachments':[]}


def registration_payload(source, version_id, source_hash, mapping):
    """Build candidate registration only; this is not an approval or a send."""
    versions = source.versions()
    version = next((v for v in versions if v['version_id'] == version_id), None)
    if not version or not version['current'] or version['source_hash'] != source_hash or not version['sent_at']:
        raise DefiniteRejection('snapshot_changed')
    context = source.context(version_id)
    if context['problems']:
        raise DefiniteRejection('source_uncertain')
    if not isinstance(mapping, dict) or set(mapping) != {'chat_id','revision'} or type(mapping['chat_id']) is not int or mapping['chat_id'] <= 0 or not isinstance(mapping['revision'], str) or not mapping['revision']:
        raise ValueError('invalid mapping')
    original = source.read_original(version_id, source_hash, 'waha-event-v1')
    # The server hashes the JSON value. Refuse payloads whose Python round-trip
    # cannot reproduce the source profile, notably lossy JSON number values.
    from .whatsapp_source import _canonical
    encoded = json.dumps(original['raw_event'], ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
    if hashlib.sha256(_canonical.canonical(encoded, webhook=True)).hexdigest() != source_hash:
        raise DefiniteRejection('snapshot_changed')
    relations = []
    for relation in version['relations']:
        if relation['type'] in ('reply','forward') and relation['source_chat_id'] and relation['source_message_id']:
            relations.append({'type':relation['type'],'source_chat_id':relation['source_chat_id'],'source_message_id':relation['source_message_id']})
        else:
            relations.append({'type':'unknown'})
    attachments = []
    for a in version['attachments']:
        if a['state'] != 'saved' or not a['name'] or not a['mime']:
            raise DefiniteRejection('source_uncertain')
        with source.open_file(a['file_version_id'], a['sha256']) as stream:
            content = stream.read()
        if len(content) != a['size'] or hashlib.sha256(content).hexdigest() != a['sha256']:
            raise DefiniteRejection('snapshot_changed')
        attachments.append({'file_id':a['file_id'],'version_id':a['file_version_id'],'filename':a['name'],
                            'mime_type':a['mime'],'size':a['size'],'sha256':a['sha256']})
    result = {'observation':{'platform':'whatsapp','archive_namespace':str(source.namespace),'session_id':source.session,
                'source_chat_id':version['source_chat_id'],'source_message_id':version['source_message_id']},
              'mapping':mapping,'event':{'event_key':source_hash,'hash_profile':'waha-event-v1',
                'raw_event':original['raw_event'],'raw_sha256':source_hash,'kind':version['kind'],
                'sent_at':version['sent_at'],'edited_at':version['edited_at'],'received_at':version['received_at'],
                'author':version['author_id'],'text':version['text'],'relations':relations,'attachments':attachments}}
    if source.context(version_id) != context: raise DefiniteRejection('snapshot_changed')
    return result
