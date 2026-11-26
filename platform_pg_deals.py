"""Transactional deal operations. Caller supplies an authenticated actor and transaction."""
import hashlib
import json
import re
import uuid
from datetime import date, datetime, timezone

from sqlalchemy import text

import platform_pg_deal_source as source
from platform_pg_deal_state import InvalidTransition, transition


class DealError(Exception):
    def __init__(self, code, status):
        self.code, self.status = code, status
        super().__init__(code)


def fail(code='deal_validation', status=400):
    raise DealError(code, status)


def exact(obj, keys):
    if not isinstance(obj, dict) or set(obj) != set(keys):
        fail()


def ident(value):
    if type(value) is not int or not 0 < value <= 9007199254740991:
        fail()
    return value


def string(value, maximum):
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > maximum:
        fail()
    return value if value.strip() else None


def decimal(value, *, amount=False):
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r'-?[0-9]{1,12}(?:\.[0-9]{1,6})?', value):
        fail()
    if amount and value.startswith('-') and any(c in '123456789' for c in value):
        fail()
    return value[1:] if amount and value.startswith('-') else value


def action(value):
    if value is None:
        return {'text': None, 'due_date': None, 'party': None}
    exact(value, ('text', 'due_date', 'party'))
    due = value['due_date']
    if due is not None:
        try:
            if not isinstance(due, str) or date.fromisoformat(due).isoformat() != due:
                fail()
        except ValueError:
            fail()
    party = value['party']
    if party not in (None, 'source', 'executor'):
        fail()
    return {'text': string(value['text'], 1000), 'due_date': due, 'party': party}


FIELD_KEYS = ('executor_chat_id', 'payer', 'amount', 'currency', 'source_percent', 'sale_percent', 'comment', 'next_action')


def fields(value, *, partial=False):
    if not isinstance(value, dict) or not value or set(value) - set(FIELD_KEYS) or (not partial and set(value) != set(FIELD_KEYS)):
        fail()
    result = {}
    for key, val in value.items():
        if key == 'executor_chat_id': result[key] = ident(val)
        elif key in ('payer', 'currency', 'comment'): result[key] = string(val, {'payer': 500, 'currency': 32, 'comment': 5000}[key])
        elif key in ('amount', 'source_percent', 'sale_percent'): result[key] = decimal(val, amount=key == 'amount')
        else:
            if val is None and not partial:
                fail()
            result[key] = action(val)
    return result


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def now():
    return datetime.now(timezone.utc)


def timestamp(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def version(value):
    if not isinstance(value, str) or not value:
        fail()
    return value


async def executor(db, chat_id):
    # Visibility changes lock the chat before appending history. Read history in a
    # separate statement after acquiring that same lock, so READ COMMITTED sees
    # any visibility change that committed while this transaction was waiting.
    exists = (await db.execute(text('SELECT id FROM chats WHERE id=:id FOR NO KEY UPDATE'), {'id': chat_id})).scalar_one_or_none()
    if exists is None: fail('deal_not_found', 404)
    row = (await db.execute(text('''SELECT c.id,c.name,p.data AS platform,v.data AS visibility FROM chats c
       LEFT JOIN LATERAL (SELECT data FROM history WHERE entity='chat' AND entity_id=c.id AND action='platform' ORDER BY id DESC LIMIT 1) p ON true
       LEFT JOIN LATERAL (SELECT data FROM history WHERE entity='chat' AND entity_id=c.id AND action='visibility' ORDER BY id DESC LIMIT 1) v ON true
       WHERE c.id=:id'''), {'id': chat_id})).mappings().one_or_none()
    if row is None: fail('deal_not_found', 404)
    if json.loads(row['visibility'] or '{}').get('hidden'): fail('deal_executor_hidden', 409)
    return {'type': 'chat', 'id': row['id'], 'name': row['name'], 'platform': json.loads(row['platform'] or '{}').get('platform')}


def item(row):
    state = row['state']
    return {'id': row['id'], 'version': str(row['version']), 'term_id': row['term_id'], 'offer': row['offer'],
            **state, 'created_at': timestamp(row['created_at']), 'updated_at': timestamp(row['updated_at'])}


async def locked(db, deal_id):
    row = (await db.execute(text('SELECT * FROM deals WHERE id=:id FOR UPDATE'), {'id': ident(deal_id)})).mappings().one_or_none()
    if row is None: fail('deal_not_found', 404)
    if not await source.visible(db, row['term_id']): fail('deal_not_found', 404)
    return row


async def event(db, row_id, actor, kind, before, after, at, reason=None, corrected=None, documents=()):
    await db.execute(text('''INSERT INTO deal_events(deal_id,at,actor,kind,before_state,after_state,reason,corrected_event_id,document_ids)
        VALUES (:id,:at,CAST(:actor AS jsonb),:kind,CAST(:before AS jsonb),CAST(:after AS jsonb),:reason,:corrected,CAST(:documents AS jsonb))'''),
        {'id': row_id, 'at': at, 'actor': canonical(actor), 'kind': kind, 'before': canonical(before) if before is not None else None,
         'after': canonical(after), 'reason': reason, 'corrected': corrected, 'documents': canonical(list(documents))})


async def operation(db, actor, operation_id, payload, kind):
    try:
        parsed = uuid.UUID(operation_id)
        if parsed.version != 4 or str(parsed) != operation_id: fail()
    except (TypeError, ValueError, AttributeError): fail()
    key = 'deal:' + actor['id'] + ':' + operation_id
    digest = hashlib.sha256(canonical({'kind': kind, 'payload': payload}).encode()).hexdigest()
    await db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key,0))'), {'key': key})
    old = (await db.execute(text('SELECT payload_hash,result FROM operations WHERE key=:key'), {'key': key})).mappings().one_or_none()
    if old and old['payload_hash'] != digest: fail('deal_operation_conflict', 409)
    return key, digest, json.loads(old['result']) if old else None


async def save_operation(db, key, digest, result):
    await db.execute(text('INSERT INTO operations(key,payload_hash,result) VALUES (:key,:hash,:result)'),
                     {'key': key, 'hash': digest, 'result': canonical(result)})


async def create(db, payload, actor):
    exact(payload, ('operation_id', 'term_id', 'source_version', 'accept_inactive', 'snapshot_amount_from_source', 'fields'))
    ident(payload['term_id']); version(payload['source_version'])
    if type(payload['accept_inactive']) is not bool or type(payload['snapshot_amount_from_source']) is not bool: fail()
    values = fields(payload['fields'])
    if not await source.visible(db, payload['term_id']): fail('deal_not_found', 404)
    key, digest, previous = await operation(db, actor, payload['operation_id'], payload, 'create')
    if previous is not None: return {**previous, 'duplicate': True}
    src = await source.read(db, payload['term_id'])
    if src is None: fail('deal_not_found', 404)
    if src['version'] != payload['source_version']: fail('deal_stale', 409)
    if (not src['active'] or src['replaced_by'] is not None) and not payload['accept_inactive']: fail('deal_inactive_confirmation', 409)
    if payload['snapshot_amount_from_source']:
        from decimal import Decimal
        snap = src['snapshot']
        if (snap['amount'] is None or snap['currency'] is None or values['amount'] is None or values['currency'] is None
                or Decimal(values['amount']) != Decimal(snap['amount'])
                or values['currency'].strip().casefold() != snap['currency'].strip().casefold()):
            fail()

    offer = dict(src['snapshot'])
    if not payload['snapshot_amount_from_source']: offer.update(amount=None, currency=None)
    person = await executor(db, values.pop('executor_chat_id'))
    state = {'executor': person, **values, 'status': 'created', 'archived': False, 'paid_at': None, 'closed_at': None}
    at = now()
    row = (await db.execute(text('''INSERT INTO deals(term_id,executor_chat_id,offer,state,status,archived,created_at,updated_at)
        VALUES (:term,:executor,CAST(:offer AS jsonb),CAST(:state AS jsonb),'created',false,:at,:at) RETURNING *'''),
        {'term': payload['term_id'], 'executor': person['id'], 'offer': canonical(offer), 'state': canonical(state), 'at': at})).mappings().one()
    await event(db, row['id'], actor, 'created', None, state, at)
    result = {'item': item(row), 'duplicate': False}
    await save_operation(db, key, digest, result)
    return result


async def update_state(db, row, state, actor, kind, reason=None, corrected=None):
    if state == row['state']:
        return item(row)
    at = now()
    saved = (await db.execute(text('''UPDATE deals SET state=CAST(:state AS jsonb),executor_chat_id=:executor,status=:status,
        archived=:archived,paid_at=CAST(:paid_at AS timestamptz),closed_at=CAST(:closed_at AS timestamptz),
        version=version+1,updated_at=:at WHERE id=:id RETURNING *'''),
        {'state': canonical(state), 'executor': state['executor']['id'], 'status': state['status'], 'archived': state['archived'],
         'paid_at': datetime.fromisoformat(state['paid_at']) if state['paid_at'] else None,
         'closed_at': datetime.fromisoformat(state['closed_at']) if state['closed_at'] else None, 'at': at, 'id': row['id']})).mappings().one()
    await event(db, row['id'], actor, kind, row['state'], state, at, reason, corrected)
    return item(saved)


async def edit(db, deal_id, payload, actor):
    exact(payload, ('version', 'fields')); expected = version(payload['version']); changes = fields(payload['fields'], partial=True)
    row = await locked(db, deal_id)
    if str(row['version']) != expected: fail('deal_stale', 409)
    state = dict(row['state'])
    if state['archived']: fail('deal_transition_invalid', 409)
    if 'executor_chat_id' in changes:
        new = changes.pop('executor_chat_id')
        if new != state['executor']['id']:
            if state['status'] in ('completed', 'cancelled'): fail('deal_transition_invalid', 409)
            state['executor'] = await executor(db, new)
    if 'next_action' in changes and state['status'] in ('completed', 'cancelled') and changes['next_action'] != {'text': None, 'due_date': None, 'party': None}:
        fail('deal_transition_invalid', 409)
    state.update(changes)
    return {'item': await update_state(db, row, state, actor, 'edited')}


async def change_status(db, deal_id, payload, actor):
    exact(payload, ('version', 'command', 'reason', 'confirmed'))
    expected = version(payload['version']); reason = string(payload['reason'], 2000)
    if not isinstance(payload['command'], str) or type(payload['confirmed']) is not bool: fail()
    row = await locked(db, deal_id)
    if str(row['version']) != expected: fail('deal_stale', 409)
    command = payload['command']; prior = None; corrected = None
    if command == 'restore_cancelled':
        prior = await db.scalar(text("SELECT before_state->>'status' FROM deal_events WHERE deal_id=:id AND kind='cancelled' ORDER BY id DESC LIMIT 1"), {'id': deal_id})
    if command in ('correct_completed', 'correct_paid'):
        target = 'completed' if command == 'correct_completed' else 'paid'
        corrected = await db.scalar(text("""SELECT id FROM deal_events e WHERE deal_id=:id AND kind='transitioned'
           AND after_state->>'status'=:status AND NOT EXISTS (SELECT FROM deal_events c WHERE c.corrected_event_id=e.id)
           ORDER BY id DESC LIMIT 1"""), {'id': deal_id, 'status': target})
    try:
        state, kind, reference = transition(row['state'], command, reason, payload['confirmed'], timestamp(now()),
                                            previous_cancel_status=prior, corrected_event_id=corrected)
    except InvalidTransition: fail('deal_transition_invalid', 409)
    return {'item': await update_state(db, row, state, actor, kind, reason, reference)}


async def detail(db, deal_id):
    row = (await db.execute(text("""SELECT d.*,
       COALESCE((SELECT jsonb_agg(to_jsonb(e) ORDER BY e.id) FROM deal_events e WHERE e.deal_id=d.id), '[]'::jsonb) AS events,
       COALESCE((SELECT jsonb_agg(to_jsonb(f) ORDER BY f.id) FROM deal_documents f WHERE f.deal_id=d.id), '[]'::jsonb) AS docs
       FROM deals d WHERE d.id=:id"""), {'id': ident(deal_id)})).mappings().one_or_none()
    if row is None: fail('deal_not_found', 404)
    if not await source.visible(db, row['term_id']): fail('deal_not_found', 404)
    return {'item': item(row), 'history': [{'id': e['id'], 'at': timestamp(e['at']), 'actor': e['actor'], 'kind': e['kind'],
        'before': e['before_state'], 'after': e['after_state'], 'reason': e['reason'], 'corrected_event_id': e['corrected_event_id'],
        'document_ids': e['document_ids']} for e in row['events']], 'documents': [document(d) for d in row['docs']]}


def document(row):
    return {'id': row['id'], 'name': row['name'], 'kind': row['kind'], 'created_at': timestamp(row['created_at']),
            'actor': row['actor'], 'availability': 'unchecked'}


async def list_deals(db, query):
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    allowed = {'view','local_date','time_zone','limit','offset','term_id','deal_id','status','source_chat_id','executor_chat_id','payer','company','opened_from','opened_to','closed_from','closed_to'}
    if set(query) - allowed: fail()
    view = query.get('view', 'work')
    if view not in ('work', 'closed', 'archive'): fail()
    if ('local_date' in query) != ('time_zone' in query): fail()
    try:
        zone = ZoneInfo(query.get('time_zone', 'UTC'))
        today = date.fromisoformat(query['local_date']) if 'local_date' in query else datetime.now(zone).date()
        if 'local_date' in query and today.isoformat() != query['local_date']: fail()
        limit = int(query.get('limit', '50')); offset = int(query.get('offset', '0'))
        if not 1 <= limit <= 100 or offset < 0: fail()
        # PostgreSQL LIMIT/OFFSET accepts signed bigint; larger offsets are
        # equivalent to an empty page while totals must still be computed.
        offset = min(offset, 9223372036854775807)
        ids = {k: ident(int(query[k])) for k in ('term_id','deal_id','source_chat_id','executor_chat_id') if k in query}
        dates = {k: date.fromisoformat(query[k]) for k in ('opened_from','opened_to','closed_from','closed_to') if k in query}
        if any(dates[k].isoformat() != query[k] for k in dates): fail()
    except (ValueError, ZoneInfoNotFoundError): fail()
    for prefix in ('opened','closed'):
        if prefix+'_from' in dates and prefix+'_to' in dates and dates[prefix+'_from'] > dates[prefix+'_to']: fail()
    for key in ('payer','company'):
        if key in query and (not isinstance(query[key], str) or len(query[key]) > 500): fail()
    statuses = ('created','under_review','in_progress','paid','completed','cancelled')
    if 'status' in query and query['status'] not in statuses: fail()
    predicates = []
    schema_version = await db.scalar(text('SELECT version FROM platform_schema_version'))
    if schema_version >= 20:
        predicates.append("""NOT EXISTS (SELECT 1 FROM terms t JOIN offers o ON o.id=t.offer_id
            JOIN s1_source_event e ON e.message_id=o.message_id WHERE t.id=deals.term_id AND e.platform='whatsapp')""")
        predicates.append("NOT EXISTS (SELECT 1 FROM s1_position p WHERE p.term_id=deals.term_id AND p.contract_version=4)")
    params = {'today': today.isoformat(), 'limit': limit, 'offset': offset}
    if view == 'archive': predicates.append('archived')
    else:
        predicates.append('NOT archived')
        predicates.append("status IN ('created','under_review','in_progress','paid')" if view == 'work'
                          else "status IN ('completed','cancelled')")
    for key, column in (('term_id','term_id'), ('deal_id','id'), ('executor_chat_id','executor_chat_id')):
        if key in ids:
            predicates.append(column + '=:' + key); params[key] = ids[key]
    if 'source_chat_id' in ids:
        predicates.append("offer->'source_chat'->>'id'=CAST(:source_chat_id AS text)"); params['source_chat_id'] = str(ids['source_chat_id'])
    if 'status' in query: predicates.append('status=:status'); params['status'] = query['status']
    from datetime import time, timedelta
    for prefix, column in (('opened','created_at'), ('closed','closed_at')):
        for suffix in ('from','to'):
            key = prefix + '_' + suffix
            if key in dates:
                if suffix == 'to' and dates[key] == date.max:
                    predicates.append(column + f" < ((CAST(:{key} AS date) + 1)::timestamp AT TIME ZONE :period_zone)")
                    params[key] = dates[key]
                    params['period_zone'] = zone.key
                else:
                    day = dates[key] + (timedelta(days=1) if suffix == 'to' else timedelta())
                    local_midnight = datetime.combine(day, time.min, tzinfo=zone)
                    # Keep ZoneInfo's midnight offset, but let PostgreSQL apply it:
                    # the resulting UTC instant may be outside datetime's range.
                    seconds = int(local_midnight.utcoffset().total_seconds())
                    predicates.append(column + (' >= ' if suffix == 'from' else ' < ') +
                                      f"((CAST(:{key} AS date)::timestamp AT TIME ZONE 'UTC')"
                                      f" - make_interval(secs => :{key}_offset))")
                    params[key] = day
                    params[key + '_offset'] = seconds
    order = ("CASE grp WHEN 'overdue' THEN 0 WHEN 'today' THEN 1 WHEN 'future' THEN 2 ELSE 3 END, "
             "due NULLS FIRST, CASE WHEN grp IN ('today','undated') THEN updated_at END, id"
             if view == 'work' else 'updated_at DESC, id DESC')
    filtered = """SELECT *, state->'next_action'->>'due_date' AS due,
        CASE WHEN state->'next_action'->>'due_date' IS NULL THEN 'undated'
             WHEN state->'next_action'->>'due_date' < :today THEN 'overdue'
             WHEN state->'next_action'->>'due_date' = :today THEN 'today' ELSE 'future' END AS grp
        FROM deals WHERE """ + ' AND '.join(predicates)
    if 'payer' in query or 'company' in query:
        # Casefold in Python, as in company search; stream one ordered snapshot
        # and retain only the requested page.
        stream = await db.stream(text('SELECT * FROM (' + filtered + ') filtered ORDER BY ' + order), params)
        items = []; total = unfinished = 0
        groups = dict.fromkeys(('overdue','today','future','undated'), 0)
        try:
            async for row in stream.mappings():
                if 'payer' in query and query['payer'].casefold() not in (row['state'].get('payer') or '').casefold(): continue
                if 'company' in query and query['company'].casefold() not in (row['offer']['company_name'] + ' ' + (row['offer']['inn'] or '')).casefold(): continue
                if offset <= total < offset + limit: items.append(item(row))
                total += 1
                if view == 'work': groups[row['grp']] += 1
                if view == 'archive' and row['status'] in statuses[:4]: unfinished += 1
        finally:
            await stream.close()
        return {'items': items, 'total': total, 'groups': groups, 'archived_unfinished': unfinished}
    sql = """WITH filtered AS (""" + filtered + """),
        summary AS (SELECT count(*) AS total,
          count(*) FILTER (WHERE grp='overdue') AS overdue,
          count(*) FILTER (WHERE grp='today') AS today_count,
          count(*) FILTER (WHERE grp='future') AS future,
          count(*) FILTER (WHERE grp='undated') AS undated,
          count(*) FILTER (WHERE status IN ('created','under_review','in_progress','paid')) AS unfinished
          FROM filtered)
        SELECT page.*, summary.* FROM summary LEFT JOIN LATERAL
        (SELECT * FROM filtered ORDER BY """ + order + """ LIMIT :limit OFFSET :offset) page ON true
        ORDER BY """ + order
    rows = (await db.execute(text(sql), params)).mappings().all()
    summary = rows[0]
    groups = {key: (summary['today_count' if key == 'today' else key] if view == 'work' else 0)
              for key in ('overdue','today','future','undated')}
    return {'items': [item(r) for r in rows if r['id'] is not None], 'total': summary['total'], 'groups': groups,
            'archived_unfinished': summary['unfinished'] if view == 'archive' else 0}


async def upload(db, root, deal_id, payload, actor, published=None):
    import base64
    import binascii
    import os
    import trading
    exact(payload, ('operation_id','version','files')); expected = version(payload['version']); ident(deal_id)
    term_id = await db.scalar(text('SELECT term_id FROM deals WHERE id=:id'), {'id': deal_id})
    if term_id is None or not await source.visible(db, term_id): fail('deal_not_found', 404)
    if not isinstance(payload['files'], list) or not 1 <= len(payload['files']) <= 10: fail()
    files = []
    for f in payload['files']:
        exact(f, ('name','data','kind'))
        name = f['name']
        if not isinstance(name,str) or not 1 <= len(name) <= 200 or '/' in name or '\\' in name or any(ord(x)<32 or ord(x)==127 for x in name) or name in ('.','..'): fail()
        if f['kind'] not in (None,'invoice','contract','payment_confirmation','other'): fail()
        try:
            if not isinstance(f['data'], str): fail()
            raw = base64.b64decode(f['data'], validate=True)
        except (ValueError, binascii.Error): fail()
        if len(raw) > 10 * 1024 * 1024: fail('deal_file_too_large',413)
        if not raw: fail()
        files.append((f,raw))
    if sum(len(raw) for _,raw in files) > 20 * 1024 * 1024: fail('deal_file_too_large',413)
    operation_payload = {**payload, 'deal_id': deal_id, 'files': [{**meta, 'data': base64.b64encode(raw).decode('ascii')} for meta, raw in files]}
    key, digest, previous = await operation(db, actor, payload['operation_id'], operation_payload, 'documents')
    if previous is not None: return {**previous, 'duplicate': True}
    row = await locked(db, deal_id)
    if str(row['version']) != expected: fail('deal_stale',409)
    if row['state']['archived']: fail('deal_transition_invalid',409)
    at = now(); docs = []
    for meta, raw in files:
        relative = 'deal-documents/' + uuid.uuid4().hex
        path = trading.safe(root, relative)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        staged = path.with_name('.' + path.name + '.tmp')
        try:
            with staged.open('xb') as stream:
                stream.write(raw); stream.flush(); os.fsync(stream.fileno())
            os.replace(staged, path)
            if published is not None: published.append(path)
            dir_fd = os.open(path.parent, os.O_RDONLY)
            try: os.fsync(dir_fd)
            finally: os.close(dir_fd)
        finally:
            staged.unlink(missing_ok=True)
        doc = (await db.execute(text('''INSERT INTO deal_documents(deal_id,name,kind,path,sha256,created_at,actor)
           VALUES (:id,:name,:kind,:path,:hash,:at,CAST(:actor AS jsonb)) RETURNING *'''),
           {'id':deal_id,'name':meta['name'],'kind':meta['kind'],'path':relative,'hash':hashlib.sha256(raw).hexdigest(),'at':at,'actor':canonical(actor)})).mappings().one()
        docs.append(document(doc))
    new_version = await db.scalar(text('UPDATE deals SET version=version+1,updated_at=:at WHERE id=:id RETURNING version'), {'at':at,'id':deal_id})
    await event(db, deal_id, actor, 'document_uploaded', row['state'], row['state'], at, documents=[d['id'] for d in docs])
    result = {'documents': docs, 'version': str(new_version), 'duplicate': False}
    await save_operation(db,key,digest,result)
    return result


async def download(db, root, deal_id, doc_id):
    import trading
    ident(deal_id); ident(doc_id)
    term_id = await db.scalar(text('SELECT term_id FROM deals WHERE id=:id'), {'id': deal_id})
    if term_id is None or not await source.visible(db, term_id): fail('deal_not_found', 404)
    row = (await db.execute(text('SELECT * FROM deal_documents WHERE deal_id=:deal AND id=:id'), {'deal':deal_id,'id':doc_id})).mappings().one_or_none()
    if row is None: fail('deal_not_found',404)
    try:
        data = trading.safe(root, row['path']).read_bytes()
    except OSError:
        fail('deal_file_unavailable',410)
    if hashlib.sha256(data).hexdigest() != row['sha256']: fail('deal_file_unavailable',410)
    return row['name'], data
