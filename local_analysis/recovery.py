"""Private origin evidence and conservative offline recovery of a lost position ID."""
import datetime as dt
import hashlib
import json
import re
import uuid

_UUID = re.compile(r'(?i)(?<![0-9a-f])[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?![0-9a-f])')


def identity_digest(value):
    return hashlib.sha256(('position-identity-v1:' + str(uuid.UUID(value))).encode()).hexdigest()


def record_origin(db, task_id, position_id, kind, scope, candidates):
    if scope is None:
        return
    evidence = {'version': 1, 'identity_digest': identity_digest(position_id), 'kind': kind, 'scope': scope, 'candidates': candidates}
    db.execute("INSERT INTO events(task_id,kind,data) VALUES (?,'position_origin',?)",
               (task_id, json.dumps(evidence, sort_keys=True, separators=(',', ':'))))


def position_journal_digest(db, submission_id, position_id, origin, instance):
    """Fingerprint the exact confirmed journal after the writer's successful comparison."""
    records = []
    query = ("SELECT id,name,key,target_origin,target_instance,body,body_sha256,state,response "
             "FROM submission_steps WHERE submission_id=? AND position_id=? ORDER BY name,id")
    for row in db.execute(query, (submission_id, position_id)):
        step_id, name, key, step_origin, step_instance, body, body_hash, state, response = row
        if (state != 'confirmed' or step_origin != origin or step_instance != instance
                or not isinstance(body, bytes) or hashlib.sha256(body).hexdigest() != body_hash
                or not all(isinstance(v, str) and v for v in (step_id, name, key, response))):
            raise ValueError('unverified position journal')
        records.append({'id': step_id, 'name': name, 'key': key, 'target_origin': step_origin,
                        'target_instance': step_instance, 'body_sha256': body_hash,
                        'state': state, 'response': json.loads(response)})
    if not records or sum(record['name'] == 'position' for record in records) != 1:
        raise ValueError('incomplete position journal')
    raw = json.dumps(records, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()


def record_l4_receipt(db, task_id, submission_id, result):
    """Called only by L4 in the transaction storing its successful result."""
    rec = result['reconciliation']
    if result['state'] != 'saved' or rec['comparison']['status'] != 'match':
        raise ValueError('reconciliation is not complete')
    row = db.execute('SELECT s.snapshot_id,a.data FROM submissions s JOIN approved_snapshots a ON a.id=s.snapshot_id WHERE s.id=? AND a.task_id=?',
                     (submission_id, task_id)).fetchone()
    if not row:
        raise ValueError('submission not found')
    snapshot = json.loads(row[1])['snapshot']
    from .prepare_snapshot import snapshot_hash
    if (snapshot_hash(snapshot) != snapshot['hash'] or row[0] != rec['snapshot_id'] or snapshot['id'] != row[0]
            or snapshot['hash'] != rec['snapshot_hash']
            or snapshot['target']['instance_ref'] != rec['target_instance_ref']):
        raise ValueError('reconciliation context changed')
    pid = result['position_id']
    digest = position_journal_digest(db, submission_id, pid, snapshot['target']['origin'], rec['target_instance_ref'])
    receipt = {'submission_id': submission_id, 'snapshot_id': row[0], 'position_id': pid,
               'target_origin': snapshot['target']['origin'], 'target_instance': rec['target_instance_ref'],
               'journal_sha256': digest, 'occurred_at': dt.datetime.now(dt.timezone.utc).isoformat()}
    db.execute("INSERT INTO events(task_id,kind,data) VALUES (?,'l4_journal_receipt',?)",
               (task_id, json.dumps(receipt, ensure_ascii=False, sort_keys=True, separators=(',', ':'))))


def _contains_identity(value, digest, depth=0):
    if depth > 12:
        raise ValueError('unverifiable nested journal')
    if isinstance(value, dict):
        return any(_contains_identity(k, digest, depth + 1) or _contains_identity(v, digest, depth + 1) for k, v in value.items())
    if isinstance(value, list):
        return any(_contains_identity(v, digest, depth + 1) for v in value)
    if not isinstance(value, str):
        return False
    if any(identity_digest(m.group()) == digest for m in _UUID.finditer(value)):
        return True
    # Decode escaped or nested JSON strings without treating raw text as an error.
    try: decoded = json.loads(value)
    except (ValueError, TypeError, RecursionError): return False
    if decoded == value: return False
    return _contains_identity(decoded, digest, depth + 1)


def recover(db, task_id, event_id):
    """Called only inside an offline BEGIN IMMEDIATE transaction with restore barrier."""
    from .prior_cards import current_scope
    from .run_routes import empty_draft
    from .question_checks import ensure_bank_question
    from .store import LocalStore

    if not db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone():
        raise ValueError('restore barrier required')
    row = db.execute("SELECT task_id,data FROM events WHERE id=? AND kind='position_origin'", (event_id,)).fetchone()
    if not row or row[0] != task_id:
        raise ValueError('origin evidence unavailable')
    try:
        evidence = json.loads(row[1]); digest = evidence['identity_digest']; scope = evidence['scope']
        if set(evidence) != {'version', 'identity_digest', 'kind', 'scope', 'candidates'} or evidence['version'] != 1 or evidence['kind'] not in (None, 'company', 'invoice') or not re.fullmatch('[0-9a-f]{64}', digest):
            raise ValueError
        if not isinstance(scope, dict) or set(scope) != {'target_instance_ref','chat_id','mapping_revision'} or type(scope['chat_id']) is not int or scope['chat_id'] <= 0 or not isinstance(scope['mapping_revision'], str) or not scope['mapping_revision']:
            raise ValueError
        uuid.UUID(scope['target_instance_ref'])
        task_row = db.execute('SELECT chat_id,revision,state,data FROM tasks WHERE id=?', (task_id,)).fetchone()
        if not task_row or task_row[2] in ('deferred','completed','analyzing'):
            raise ValueError
        task = json.loads(task_row[3])
        if task.get('id') != task_id or task.get('chat_id') != task_row[0] or task.get('revision') != task_row[1] or task.get('state') != task_row[2] or current_scope(db, task_row[0]) != scope:
            raise ValueError
        candidates = evidence['candidates']
        if (not isinstance(candidates, dict) or not set(candidates) <= {'sources','files','unknown'}
                or not isinstance(candidates.get('sources'), list) or not isinstance(candidates.get('files'), dict)
                or any(not isinstance(x, str) for x in candidates['sources'])
                or len(candidates['sources']) != len(set(candidates['sources']))
                or ('unknown' in candidates and type(candidates['unknown']) is not bool)
                or not set(candidates['sources']) <= set(task['message_versions'])
                or any(not isinstance(k, str) or not isinstance(v, str) or k not in task['file_versions'] or v not in task['message_versions'] for k,v in candidates['files'].items())):
            raise ValueError
        for source in set(candidates['sources']) | set(candidates['files'].values()):
            if not db.execute('SELECT 1 FROM membership WHERE task_id=? AND version_id=?', (task_id, source)).fetchone():
                raise ValueError
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        raise ValueError('unverifiable origin or scope') from None
    # Refuse a repeated origin or ambiguous identity; events are append-only.
    origins = 0
    for kind, raw in db.execute("SELECT kind,data FROM events WHERE kind IN ('position_origin','position_recovered')"):
        try: value = json.loads(raw)
        except (ValueError, TypeError): raise ValueError('invalid recovery history') from None
        if not isinstance(value, dict): raise ValueError('invalid recovery history')
        if kind == 'position_recovered' and value.get('origin_event_id') == event_id:
            raise ValueError('origin already recovered')
        if kind == 'position_origin' and value.get('identity_digest') == digest:
            origins += 1
    if origins != 1:
        raise ValueError('ambiguous origin')
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    verified_positions = set()
    if 'submission_steps' in tables:
        if 'submissions' not in tables or db.execute('SELECT 1 FROM submission_steps x LEFT JOIN submissions s ON s.id=x.submission_id WHERE s.id IS NULL LIMIT 1').fetchone():
            raise ValueError('unverifiable submission journal')
    if {'approved_snapshots','submissions'} <= tables:
        if db.execute('SELECT 1 FROM submissions s LEFT JOIN approved_snapshots a ON a.id=s.snapshot_id WHERE a.id IS NULL LIMIT 1').fetchone():
            raise ValueError('unverifiable submission')
        from .prepare_snapshot import snapshot_hash
        from .submission_service import validate_v3
        for sub_id, state, raw_result, snapshot_id, raw_snapshot in db.execute('SELECT s.id,s.state,s.result,a.id,a.data FROM submissions s JOIN approved_snapshots a ON a.id=s.snapshot_id WHERE a.task_id=?', (task_id,)):
            try:
                snapshot = json.loads(raw_snapshot)['snapshot']; results = json.loads(raw_result)
                if state != 'completed' or not results or snapshot['id'] != snapshot_id or snapshot_hash(snapshot) != snapshot['hash']:
                    raise ValueError
                target = snapshot['target']
                if (target['instance_ref'] != scope['target_instance_ref']
                        or target['archive_chat_id'] != task['chat_id']
                        or target['target_chat_id'] != scope['chat_id']
                        or target['mapping_revision'] != scope['mapping_revision']
                        or len(results) != len(snapshot['positions'])
                        or {x['position_id'] for x in results} != {x['position_id'] for x in snapshot['positions']}):
                    raise ValueError
                for item in results:
                    rec = item['reconciliation']; readback = item['readback']
                    if (item['state'] != 'saved' or rec['comparison']['status'] != 'match'
                            or rec['snapshot_id'] != snapshot_id or rec['snapshot_hash'] != snapshot['hash']
                            or rec['target_instance_ref'] != scope['target_instance_ref']
                            or not validate_v3('server','PositionSnapshotV3',readback)
                            or readback['summary']['position_id'] != item['position_id']
                            or readback['chat_id'] != scope['chat_id']
                            or readback['mapping_revision'] != scope['mapping_revision']):
                        raise ValueError
                    verified_positions.add(item['position_id'])
                if 'submission_steps' not in tables:
                    raise ValueError
                for item in results:
                    pid = item['position_id']
                    receipt_row = db.execute("SELECT data FROM events WHERE task_id=? AND kind='l4_journal_receipt' "
                                             "AND json_extract(data,'$.submission_id')=? "
                                             "AND json_extract(data,'$.snapshot_id')=? "
                                             "AND json_extract(data,'$.position_id')=? ORDER BY id DESC LIMIT 1",
                                             (task_id, sub_id, snapshot_id, pid)).fetchone()
                    if not receipt_row:
                        raise ValueError
                    receipt = json.loads(receipt_row[0])
                    current = position_journal_digest(db, sub_id, pid, target['origin'], target['instance_ref'])
                    if (receipt['target_origin'] != target['origin'] or receipt['target_instance'] != target['instance_ref']
                            or receipt['journal_sha256'] != current):
                        raise ValueError
                if db.execute('SELECT 1 FROM submission_steps WHERE submission_id=? AND position_id NOT IN (' + ','.join('?' for _ in results) + ') LIMIT 1',
                              (sub_id, *(item['position_id'] for item in results))).fetchone():
                    raise ValueError
            except (AttributeError, KeyError, TypeError, ValueError):
                raise ValueError('submission requires exact reconciliation') from None
    elif 'submissions' in tables or 'approved_snapshots' in tables:
        raise ValueError('incomplete submission journal')
    for position_id, raw in db.execute('SELECT id,data FROM drafts WHERE task_id=?', (task_id,)):
        try: other = json.loads(raw)
        except (ValueError, TypeError): raise ValueError('unverifiable draft state') from None
        if (not isinstance(other, dict) or other.get('status') in ('submitting','partial','unknown')
                or 'status' not in other or (other['status'] == 'saved' and position_id not in verified_positions)):
            raise ValueError('draft requires exact reconciliation')
    # Scan every preserved value, including task history, snapshots, request bytes,
    # and idempotency responses. UUID digest comparison is identity-only.
    for table in sorted(tables - {'sqlite_sequence'}):
        if not re.fullmatch('[A-Za-z_][A-Za-z_0-9]*', table):
            raise ValueError('unverifiable table')
        for row_values in db.execute('SELECT * FROM "' + table + '"'):
            for value in row_values:
                if isinstance(value, bytes):
                    try: value = value.decode('utf-8')
                    except UnicodeDecodeError: raise ValueError('unverifiable journal bytes') from None
                if _contains_identity(value, digest):
                    raise ValueError(f'original position UUID survives in {table}')
    pid = str(uuid.uuid4()); draft = empty_draft(pid, LocalStore.revision(), evidence['kind'])
    draft.update(prior_card_scope=scope, prior_card_review_required=True, prior_card_review_reason='lost_position_id')
    db.execute('INSERT INTO drafts VALUES (?,?,?)', (task_id, pid, LocalStore.encode(draft)))
    db.execute('INSERT INTO position_candidates VALUES (?,?,?)', (task_id, pid, LocalStore.encode(candidates)))
    ensure_bank_question(db, LocalStore, task_id, draft)
    task['revision'] = LocalStore.revision()
    db.execute('UPDATE tasks SET revision=?,data=? WHERE id=?', (task['revision'], LocalStore.encode(task), task_id))
    proof = {'origin_event_id': event_id, 'scope': scope, 'position_id': pid, 'incomplete': True, 'occurred_at': dt.datetime.now(dt.timezone.utc).isoformat()}
    db.execute("INSERT INTO events(task_id,kind,data) VALUES (?,'position_recovered',?)", (task_id, LocalStore.encode(proof)))
    return {'task_id': task_id, 'position_id': pid, 'origin_event_id': event_id, 'task_revision': task['revision']}
