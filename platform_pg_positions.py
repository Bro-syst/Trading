"""Transactional v3 positions, evidence, links and history on PostgreSQL."""
from uuid import UUID


def _uuid(value):
    return str(UUID(value))


def _subject(subject):
    kind = subject['type']
    if kind == 'field':
        return kind, subject['field'], _uuid(subject['item_id']) if subject['item_id'] else None
    if kind == 'source_link':
        return kind, _uuid(subject['source_version_id'])
    if kind == 'document_link':
        return kind, _uuid(subject['source_version_id']), _uuid(subject['attachment_version_id'])
    raise ValueError('invalid decision subject')


def validate_decision_graph(position_id, decisions):
    """Validate an entirely supplied initial decision graph; return its heads.

    UUID comparisons are case-insensitive. A position creation cannot refer to
    an unknown predecessor or contain branches, cycles or two roots for a
    subject. Updates require a separate lookup of persisted history.
    """
    position_id = _uuid(position_id)
    by_id = {}
    for decision in decisions:
        identifier = _uuid(decision['decision_id'])
        if identifier in by_id or _uuid(decision['position_id']) != position_id:
            raise ValueError('duplicate or foreign decision')
        by_id[identifier] = decision
    successors, roots = {}, {}
    for identifier, decision in by_id.items():
        subject = _subject(decision['subject'])
        previous = decision['supersedes']
        if previous is None:
            if subject in roots:
                raise ValueError('multiple decision roots')
            roots[subject] = identifier
            continue
        previous = _uuid(previous)
        if previous not in by_id or _subject(by_id[previous]['subject']) != subject or previous in successors:
            raise ValueError('invalid decision predecessor')
        successors[previous] = identifier
    heads = {}
    visited = set()
    for subject, root in roots.items():
        node = root
        while node in successors:
            if node in visited:
                raise ValueError('decision cycle')
            visited.add(node)
            node = successors[node]
        visited.add(node)
        heads[subject] = by_id[node]
    if len(visited) != len(by_id):
        raise ValueError('unreachable decision cycle')
    return heads


def validate_user_links(source_links, documents, heads):
    """Ensure every user-based positive link is backed by its current decision."""
    seen_sources, seen_documents = set(), set()
    for link in source_links:
        source = _uuid(link['source_version_id'])
        if source in seen_sources:
            raise ValueError('duplicate source link')
        seen_sources.add(source)
        subject = ('source_link', source)
        _validate_link_decision(link, subject, heads)
    for link in documents:
        source, attachment = _uuid(link['source_version_id']), _uuid(link['attachment_version_id'])
        if source not in seen_sources or attachment in seen_documents:
            raise ValueError('foreign or duplicate document link')
        seen_documents.add(attachment)
        subject = ('document_link', source, attachment)
        _validate_link_decision(link, subject, heads)


def _validate_link_decision(link, subject, heads):
    if link['basis'] == 'telegram':
        if link['decision_id'] is not None:
            raise ValueError('unexpected link decision')
        return
    if link['basis'] != 'user' or link['decision_id'] is None:
        raise ValueError('missing link decision')
    decision = heads.get(subject)
    if not decision or _uuid(decision['decision_id']) != _uuid(link['decision_id']):
        raise ValueError('link decision is not current')
    chosen = decision['subject']
    if chosen['outcome'] != 'confirm' or chosen['role'] != link['role']:
        raise ValueError('link decision does not confirm role')
    if subject[0] == 'document_link' and chosen['sha256'] != link['sha256']:
        raise ValueError('link decision does not confirm hash')


# Schema and creation fingerprint helpers; transaction code uses the same
# frozen contract files that the local executor validates.
import copy
import hashlib
import json
import re
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from sqlalchemy import text

import platform_pg_position_validation
import platform_pg_sources_v1
import agent_api
import trading
import web_core

_SCHEMA_ROOT = Path(__file__).resolve().parent / 'Проект-локального-разбора' / 'схемы'
_SERVER_SCHEMA = json.loads((_SCHEMA_ROOT / 'серверный-api-v3.schema.json').read_text())
_ENRICHMENT_SCHEMA = json.loads((_SCHEMA_ROOT / 'ocr-dadata-v3.schema.json').read_text())
_REGISTRY = Registry().with_resources([(x['$id'], Resource.from_contents(x)) for x in (_SERVER_SCHEMA, _ENRICHMENT_SCHEMA)])
_DEC = {'source_rate', 'markup_pp', 'final_rate', 'delivery_days_min', 'delivery_days_max', 'amount', 'minimum'}
_DEC_FIELDS = {'terms.' + x for x in _DEC} | {'invoice.amount'}
_DECIMAL = re.compile(r'-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?\Z')


def validate_dto(command, payload, *, version=3):
    schema = {'$ref': _SERVER_SCHEMA['$id'] + '#/$defs/request_' + command + '-v' + str(version)}
    validator = Draft202012Validator(schema, registry=_REGISTRY, format_checker=FormatChecker())
    checked = copy.deepcopy(payload)
    if version == 2:
        checked['schema_version'] = 2
        checked.pop('enrichment', None)
    if not validator.is_valid({'command': command, 'payload': checked}):
        raise ValueError('invalid position DTO')


def _decimal(value):
    if value is None: return None
    if not isinstance(value, str) or not _DECIMAL.fullmatch(value): raise ValueError('invalid decimal')
    result = value.rstrip('0').rstrip('.') if '.' in value else value
    return '0' if result == '-0' else result


def _sort_unique(values, key):
    keys = [key(value) for value in values]
    if len(keys) != len(set(keys)): raise ValueError('duplicate set member')
    values.sort(key=key)


def creation_fingerprint(payload):
    p = copy.deepcopy(payload)
    del p['confirmation']
    card = p['card']
    for field in _DEC: card['terms'][field] = _decimal(card['terms'][field])
    if card['invoice'] is not None: card['invoice']['amount'] = _decimal(card['invoice']['amount'])
    groups, items = card['terms']['groups'], card['group_items']
    _sort_unique(groups, lambda x: x); _sort_unique(items, lambda x: x['item_id'])
    values = [x['value'] for x in items]
    if len(values) != len(set(values)) or set(values) != set(groups): raise ValueError('group mismatch')
    _sort_unique(p['decisions'], lambda x: x['decision_id'])
    for d in p['decisions']:
        subject = d['subject']
        if subject['type'] == 'field' and subject['field'] in _DEC_FIELDS: subject['value'] = _decimal(subject['value'])
    for assertion in card['provenance']:
        if assertion['field'] in _DEC_FIELDS: assertion['value'] = _decimal(assertion['value'])
        _sort_unique(assertion['source']['scope'], lambda x: x)
    return hashlib.sha256(platform_pg_sources_v1.canonical({'command': 'position-confirm', 'payload': p}).encode('utf-8')).hexdigest()


def _assert_contract(session, actual):
    if actual == 4 and session.info.get('position_contract_version', 3) != 4:
        raise LookupError('position not found')
    if actual != session.info.get('position_contract_version', 3):
        from platform_pg_positions_v2 import UnsupportedPositionVersion
        raise UnsupportedPositionVersion('unsupported_position_version')


async def position_show(session, data, *, root=None):
    validate_dto('position-show', data, version=session.info.get('position_contract_version', 3))
    row = (await session.execute(text('''SELECT p.snapshot,p.creation_fingerprint,p.revision,p.company_revision,p.contract_version,c.revision AS current_company_revision
        FROM s1_position p JOIN companies c ON c.id=p.company_id
        WHERE p.installation_namespace=:namespace AND p.position_id=:position'''),
        {'namespace': UUID(data['installation_namespace']), 'position': UUID(data['position_id'])})).mappings().one_or_none()
    if row is None: raise LookupError('position not found')
    _assert_contract(session, row['contract_version'])
    snapshot = json.loads(row['snapshot'])
    for record in snapshot['documents']:
        document = (await session.execute(text('SELECT path,sha256,status FROM documents WHERE id=:id'), {'id': record['document_id']})).mappings().one_or_none()
        if document is None or root is None:
            record['availability'] = 'missing'
            continue
        record['status'] = document['status']
        try:
            path = trading.safe(root, document['path'])
            if not path.is_file(): record['availability'] = 'missing'
            elif path.stat().st_size > 20 * 1024 * 1024 or hashlib.sha256(path.read_bytes()).hexdigest() != document['sha256']:
                record['availability'] = 'corrupt'
            else: record['availability'] = 'available'
        except (OSError, ValueError):
            record['availability'] = 'missing'
    enrichment = snapshot['enrichment']
    if enrichment['dadata_assessment'] is None: enrichment['assessment_freshness'] = 'not_applicable'
    elif row['company_revision'] is None or row['current_company_revision'] is None: enrichment['assessment_freshness'] = 'unknown'
    else: enrichment['assessment_freshness'] = 'current' if row['company_revision'] == row['current_company_revision'] else 'stale'
    return {'schema_version': 3, 'position': snapshot, 'creation_fingerprint': row['creation_fingerprint'], 'revision': str(row['revision'])}


def _selected(card, field, item_id):
    parts = field.split('.')
    if len(parts) == 1:
        # The original v2 schema also accepts legacy short field names.
        matches = [(group, value[parts[0]]) for group, value in card.items()
                   if group in ('company', 'bank', 'terms', 'invoice') and isinstance(value, dict) and parts[0] in value]
        if len(matches) != 1: raise ValueError('ambiguous evidence field')
        group, result = matches[0]
        field = group + '.' + parts[0]
    elif len(parts) == 2 and parts[0] in ('company', 'bank', 'terms', 'invoice'):
        group, name = parts
        value = card[group]
        if not isinstance(value, dict) or name not in value: raise ValueError('unknown evidence field')
        result = value[name]
    else: raise ValueError('unknown evidence field')
    if field == 'terms.groups':
        matches = [item['value'] for item in card['group_items'] if item['item_id'].lower() == (item_id or '').lower()]
        result = matches[0] if len(matches) == 1 else None
    elif item_id is not None: raise ValueError('unexpected item id')
    return field, result


def _equal_field(field, a, b):
    if field in _DEC_FIELDS: return _decimal(a) == _decimal(b)
    return a == b


def _telegram_related(left, right):
    """Only explicit Telegram relations establish a supporting-source link."""
    a = json.loads(left['original_request'])['payload']
    b = json.loads(right['original_request'])['payload']
    if a['observation'] == b['observation']: return True
    ar, br = a['event']['relations'], b['event']['relations']
    if (ar['album_id'] is not None and ar['album_id'] == br['album_id']
            and a['observation']['telegram_chat_id'] == b['observation']['telegram_chat_id']): return True
    def references(relation, observation):
        target = (observation['telegram_chat_id'], observation['message_id'])
        candidates = [(r['telegram_chat_id'], r['message_id']) for r in relation['replies']]
        if relation['forward'] is not None:
            candidates.append((relation['forward']['telegram_chat_id'], relation['forward']['message_id']))
        return target in candidates
    return references(ar, b['observation']) or references(br, a['observation'])


def validate_position_content(payload, source_texts, attachment_ids, instance_ref, *, version=3):
    """Validate selected values, decision heads and references against locked sources."""
    validate_dto('position-confirm', payload, version=version)
    if len(payload['source_links']) + len(payload['documents']) > 100: raise ValueError('too many links')
    fingerprint = creation_fingerprint(payload)
    card, enrichment = payload['card'], payload['enrichment']
    if card['terms']['groups'] and not set(card['terms']['groups']).issubset(web_core.product_groups()):
        raise ValueError('unknown product group')
    if version == 2:
        from decimal import Decimal, InvalidOperation
        try:
            source, markup, final = (card['terms'].get(key) for key in ('source_rate','markup_pp','final_rate'))
            if source is not None and Decimal(source) < 0 or final is not None and Decimal(final) < 0:
                raise ValueError('invalid rate')
            if source is not None and markup is not None and final is not None and Decimal(source) + Decimal(markup) != Decimal(final):
                raise ValueError('inconsistent final_rate')
        except InvalidOperation as error:
            raise ValueError('invalid rate') from error
    else:
        platform_pg_position_validation.validate_rates(card['terms'])
    platform_pg_position_validation.validate_bank(card['bank'])
    trading.company_create_identity({'company': card['company']})
    if enrichment['position_id'].lower() != payload['position_id'].lower(): raise ValueError('position mismatch')
    identity = enrichment['company']
    if identity['name'] != card['company']['name'] or identity['inn'] != card['company']['inn']:
        raise ValueError('identity mismatch')
    assessment = enrichment['dadata_assessment']
    if assessment is not None:
        if (assessment['position_id'].lower() != payload['position_id'].lower()
                or assessment['position_revision'] != enrichment['position_revision']
                or assessment['target_instance_ref'].lower() != str(instance_ref).lower()
                or assessment['identity_snapshot'] != identity):
            raise ValueError('assessment mismatch')
        index = assessment['selected_candidate_index']
        if index is not None and index >= len(assessment['candidates']): raise ValueError('invalid candidate index')
    heads = validate_decision_graph(payload['position_id'], payload['decisions'])
    validate_user_links(payload['source_links'], payload['documents'], heads)
    for key, decision in heads.items():
        if key[0] != 'field': continue
        subject = decision['subject']
        field, selected = _selected(card, subject['field'], subject['item_id'])
        if not _equal_field(field, selected, subject['value']): raise ValueError('decision does not match card')
    assertions, coverage = set(), set()
    for evidence in card['provenance']:
        assertion_id = _uuid(evidence['assertion_id'])
        if assertion_id in assertions: raise ValueError('duplicate assertion')
        assertions.add(assertion_id)
        field, selected = _selected(card, evidence['field'], evidence['item_id'])
        if not _equal_field(field, selected, evidence['value']): raise ValueError('evidence does not match card')
        origin, ref = evidence['source'], _uuid(evidence['source']['reference_id'])
        if origin['type'] == 'message':
            if ref not in source_texts: raise ValueError('foreign source')
            raw = source_texts[ref]
            if raw is None or origin['end'] < origin['start'] or raw[origin['start']:origin['end']] != origin['quote']:
                raise ValueError('invalid source quote')
        elif origin['type'] == 'file':
            if ref not in attachment_ids: raise ValueError('foreign file')
        else:
            key = ('field', field, _uuid(evidence['item_id']) if evidence['item_id'] else None)
            decision = heads.get(key)
            if (not decision or _uuid(decision['decision_id']) != ref or origin['decision_id'] is None
                    or _uuid(origin['decision_id']) != ref or origin['decided_at'] != decision['decided_at']
                    or [_uuid(x) for x in origin['scope']] != [_uuid(payload['position_id'])]):
                raise ValueError('unconfirmed user evidence')
        coverage.add((field, _uuid(evidence['item_id']) if evidence['item_id'] else None))
    for issue in card['issues']:
        if issue['blocking'] or any(_uuid(ref) not in assertions for ref in issue['source_refs']):
            raise ValueError('blocking or foreign issue')
    required = {('company.name', None), ('bank.bik', None), ('bank.account', None)}
    for group in ('company', 'terms', 'invoice'):
        value = card[group]
        if value is None: continue
        keys = ('inn',) if group == 'company' else (('number','date','due_date','amount','currency','subject','vat','description') if group == 'invoice' else
            ('source_rate','source_rate_original','markup_pp','final_rate','subject','payment_purpose','delivery_original','delivery_days_min','delivery_days_max','delivery_day_type','vat_condition','company_vat','restrictions','amount','minimum','currency','color','conditions'))
        for key in keys:
            if value.get(key) is not None: required.add((group + '.' + key, None))
    for item in card['group_items']: required.add(('terms.groups', _uuid(item['item_id'])))
    if not required.issubset(coverage): raise ValueError('incomplete provenance')
    for item in enrichment['provenance']:
        if item['source_version_id'] is not None and _uuid(item['source_version_id']) not in source_texts: raise ValueError('foreign enrichment source')
        if item['file_version_id'] is not None and _uuid(item['file_version_id']) not in attachment_ids: raise ValueError('foreign enrichment file')
    return fingerprint, heads


class PositionConflict(agent_api.Conflict):
    pass


async def _lock_existing_invoice(session, invoice, company_id):
    """Use only a versioned, matching invoice that has no pre-existing offer.

    Link the same invoice to multiple offers while preserving its version.
    """
    import hmac
    import platform_pg_entity_versions

    identifier, expected = invoice['existing_id'], invoice['expected_version']
    if type(identifier) is not int or not 0 < identifier < 2**63:
        raise ValueError('invalid invoice id')
    if not isinstance(expected, str) or not re.fullmatch(r'[0-9a-f]{64}', expected):
        raise ValueError('invoice expected version required')
    await platform_pg_sources_v1._lock(session, 's1:invoice:' + str(identifier))
    row = (await session.execute(text('SELECT * FROM invoices WHERE id=:id FOR UPDATE'),
        {'id': identifier})).mappings().one_or_none()
    if row is None: raise ValueError('invoice not found')
    if row['company_id'] != company_id: raise ValueError('invoice belongs to another company')
    actual = await platform_pg_entity_versions.entity_version(session, 'invoice', identifier)
    if not hmac.compare_digest(expected, actual): raise PositionConflict('invoice stale')
    existing = json.loads(row['data'])
    fields = ('number', 'date', 'due_date', 'amount', 'currency', 'subject', 'vat', 'description')
    if any(existing.get(field) != invoice[field] for field in fields):
        raise ValueError('invoice fields do not match')
    if not invoice['link_reason'].strip(): raise ValueError('invoice link reason required')
    return identifier


async def position_confirm(session, root, payload, saved):
    """Create a v3 position in the caller's transaction; not yet exposed by the router."""
    import platform_pg_companies
    import platform_pg_invoices
    import platform_pg_card_edit

    validate_dto('position-confirm', payload, version=session.info.get('position_contract_version', 3))
    namespace, position = UUID(payload['installation_namespace']), UUID(payload['position_id'])
    fingerprint = creation_fingerprint(payload)
    await platform_pg_sources_v1._lock(session, 's1:position:' + str(namespace) + ':' + str(position))
    existing = (await session.execute(text('SELECT creation_fingerprint,creation_result,contract_version FROM s1_position WHERE installation_namespace=:ns AND position_id=:id FOR UPDATE'),
        {'ns': namespace, 'id': position})).mappings().one_or_none()
    if existing:
        _assert_contract(session, existing['contract_version'])
        if existing['creation_fingerprint'] != fingerprint: raise PositionConflict('position conflict')
        return {'schema_version': 3, 'outcome': 'existing', 'creation_result': json.loads(existing['creation_result']),
            'current_position_show': {'installation_namespace': str(namespace), 'position_id': str(position)}}
    # Registration locks the mapping before it updates source rows. Discover its
    # keys read-only, then take those same locks in stable order to avoid cycles.
    source_ids = [UUID(link['source_version_id']) for link in payload['source_links']]
    await platform_pg_sources_v1.require_telegram_sources(session, source_ids)
    mapping_rows = (await session.execute(text('''SELECT DISTINCT o.archive_namespace,o.telegram_chat_id
        FROM s1_source_event e JOIN s1_source_observation o ON o.id=e.observation_id
        WHERE e.source_version_id=ANY(:ids)'''), {'ids': source_ids})).mappings().all()
    mapping_keys = sorted(platform_pg_sources_v1._mapping_key(str(row['archive_namespace']), row['telegram_chat_id']) for row in mapping_rows)
    for key in mapping_keys:
        await platform_pg_sources_v1._lock(session, key)
    # One deterministic lock order for sources/files, before company selection.
    source_rows = {}
    for link in sorted(payload['source_links'], key=lambda item: str(UUID(item['source_version_id']))):
        identifier = UUID(link['source_version_id'])
        row = (await session.execute(text('''SELECT e.*,o.telegram_chat_id,o.archive_namespace AS observation_namespace,
                m.chat_id,m.date,m.text FROM s1_source_event e JOIN s1_source_observation o ON o.id=e.observation_id
                JOIN messages m ON m.id=e.message_id WHERE e.source_version_id=:id FOR UPDATE OF e'''), {'id': identifier})).mappings().one_or_none()
        if row is None: raise ValueError('source missing')
        if str(row['revision']) != link['expected_revision']: raise PositionConflict('source stale')
        if row['current_state'] != 'yes': raise PositionConflict('source stale')
        mapping = (await session.execute(text('''SELECT chat_id,revision FROM s1_source_mapping WHERE archive_namespace=:ns
            AND telegram_chat_id=:chat FOR SHARE'''), {'ns': row['observation_namespace'], 'chat': row['telegram_chat_id']})).mappings().one_or_none()
        if (mapping is None or mapping['chat_id'] != payload['target']['chat_id'] or row['chat_id'] != mapping['chat_id']
                or str(mapping['revision']) != payload['target']['mapping_revision']): raise PositionConflict('mapping stale')
        source_rows[str(identifier)] = row
    file_rows = {}
    for link in sorted(payload['documents'], key=lambda item: str(UUID(item['attachment_version_id']))):
        source, attachment = UUID(link['source_version_id']), UUID(link['attachment_version_id'])
        row = await platform_pg_sources_v1._attachment(session, source, attachment, lock=True)
        if (row is None or row['state'] != 'published' or row['blob_id'] != UUID(link['blob_id'])
                or row['sha256'] != link['sha256'] or str(row['revision']) != link['attachment_revision']):
            raise platform_pg_sources_v1.FileNotReady('file not ready')
        try: platform_pg_sources_v1._bytes(root, row)
        except (ValueError, OSError): raise platform_pg_sources_v1.FileNotReady('file not ready') from None
        file_rows[str(attachment)] = row
    primary_link = next(link for link in payload['source_links'] if link['role'] == 'primary')
    primary_row = source_rows[str(UUID(primary_link['source_version_id']))]
    for link in payload['source_links']:
        if link['role'] == 'supporting' and link['basis'] == 'telegram':
            if not _telegram_related(primary_row, source_rows[str(UUID(link['source_version_id']))]):
                raise platform_pg_sources_v1.AmbiguousLink('ambiguous source link')
    source_texts = {identifier: json.loads(row['original_request'])['payload']['event']['text'] for identifier, row in source_rows.items()}
    instance = await session.scalar(text('SELECT instance_ref FROM platform_instance'))
    verified_fingerprint, heads = validate_position_content(payload, source_texts, set(file_rows), instance, version=session.info.get('position_contract_version', 3))
    if verified_fingerprint != fingerprint: raise ValueError('fingerprint mismatch')
    card, enrichment = payload['card'], payload['enrichment']
    company, resolution = card['company'], enrichment['company_resolution']
    identity = enrichment['company']
    if resolution['action'] == 'use_existing':
        identifier = resolution['existing_company_id']
        if company['existing_id'] != identifier: raise ValueError('company mismatch')
        current = (await session.execute(text('SELECT * FROM companies WHERE id=:id FOR UPDATE'), {'id': identifier})).mappings().one_or_none()
        if current is None or str(current['revision']) != resolution['existing_company_revision']: raise PositionConflict('company stale')
        if company['expected_version'] is not None and company['expected_version'] != str(current['revision']):
            raise PositionConflict('company stale')
        if any(current[k] != identity[k] for k in ('name', 'inn', 'kpp', 'ogrn')) or current['inn_status'] != company['inn_status']:
            raise ValueError('company identity mismatch')
        company_id, company_revision = identifier, current['revision']
    elif resolution['action'] == 'create':
        if company['existing_id'] is not None or company['expected_version'] is not None: raise ValueError('company mismatch')
        _, inn, status = trading.company_create_identity({'company': company})
        if status == 'verified':
            await platform_pg_companies.lock_verified_identities(session, [inn])
            if await session.scalar(text("SELECT 1 FROM companies WHERE inn=:inn AND inn_status='verified'"), {'inn': inn}):
                raise PositionConflict('company already exists')
        company_id = await session.scalar(text('INSERT INTO companies(name,inn,inn_status,kpp,ogrn) VALUES (:name,:inn,:status,:kpp,:ogrn) RETURNING id'),
            {'name': company['name'], 'inn': inn, 'status': status, 'kpp': identity['kpp'], 'ogrn': identity['ogrn']})
        company_revision = 1
    else: raise ValueError('company unresolved')
    primary = next(link for link in payload['source_links'] if link['role'] == 'primary')
    source = source_rows[str(UUID(primary['source_version_id']))]
    message_id, source_date = source['message_id'], source['date']
    invoice_id = None
    invoice = card['invoice']
    if invoice is not None:
        if invoice['existing_id'] is not None:
            invoice_id = await _lock_existing_invoice(session, invoice, company_id)
        else:
            if invoice['expected_version'] is not None: raise ValueError('unexpected invoice version')
            invoice_data = {key: invoice[key] for key in ('number','date','due_date','amount','currency','subject','vat','description')}
            created = await platform_pg_invoices.create(session, {'company_id': company_id, 'message_id': message_id,
                'data': invoice_data, 'reason': invoice['link_reason']})
            invoice_id = created['invoice_id']
    offer_id = await session.scalar(text('INSERT INTO offers(company_id,message_id) VALUES (:company,:message) RETURNING id'), {'company': company_id, 'message': message_id})
    if invoice_id is not None:
        await session.execute(text("SELECT set_config('trading.position_v3_write','on',true)"))
        await session.execute(text('INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (:offer,:invoice,:reason)'),
            {'offer': offer_id, 'invoice': invoice_id, 'reason': invoice['link_reason']})
        await platform_pg_card_edit._history(session, 'invoice', invoice_id, 'link_offer', {'offer_id': offer_id, 'reason': invoice['link_reason']})
    terms = card['terms']
    legacy_terms = {'category': 'не указан', 'rate': terms['source_rate'], 'color': terms['color'],
                    'conditions': terms['conditions'], 'review': bool(card['issues'])}
    if terms['groups']: legacy_terms['groups'] = terms['groups']
    if terms['color'] is not None:
        legacy_terms.update(color_source='пользователь', color_date=source_date)
    if terms['vat_condition'] in web_core.VAT_VALUES:
        legacy_terms, _ = web_core.vat_classification_update(legacy_terms, terms['vat_condition'])
    term_id = await session.scalar(text('INSERT INTO terms(offer_id,data) VALUES (:offer,:data) RETURNING id'),
        {'offer': offer_id, 'data': trading.canonical(legacy_terms)})
    await platform_pg_card_edit._history(session, 'term', term_id, 'import', legacy_terms)
    fields = {'subject': terms['subject'], 'final_rate': terms['final_rate'], 'delivery': terms['delivery_original'],
              'bik': card['bank']['bik'], 'account': card['bank']['account']}
    await platform_pg_card_edit._history(session, 'client_fields', term_id, 'edit', {'date': source_date,
        'before': {key: None for key in fields}, 'after': fields, 'changes': fields, 'source': 'подтверждение v3'})
    if terms['markup_pp'] is not None:
        await session.execute(text("INSERT INTO pricing(term_id,markup,reason,recorded_at) VALUES (:id,:markup,'подтверждение v3',:at)"),
            {'id': term_id, 'markup': terms['markup_pp'], 'at': trading.now()})
    source_links = [{'link_id': str(__import__('uuid').uuid4()), 'revision': '1', 'link': link} for link in payload['source_links']]
    document_records = []
    for link in payload['documents']:
        row = file_rows[str(UUID(link['attachment_version_id']))]
        try: raw = platform_pg_sources_v1._bytes(root, row)
        except (ValueError, OSError): raise platform_pg_sources_v1.FileNotReady('file not ready') from None
        path = trading.save_file(root, 'source-v1/documents', '.bin', raw); saved.append(path)
        document_id = await session.scalar(text('''INSERT INTO documents(message_id,company_id,name,path,sha256,status)
            VALUES (:message,:company,:name,:path,:sha,'unverified') RETURNING id'''),
            {'message': source_rows[str(UUID(link['source_version_id']))]['message_id'], 'company': company_id,
             'name': row['name'], 'path': path, 'sha': row['sha256']})
        classification = link['role'] if link['role'] in ('company', 'invoice') else None
        if classification == 'invoice' and invoice_id is None: raise ValueError('invoice document without invoice')
        if classification is not None:
            await session.execute(text('INSERT INTO document_classification(document_id,classification,invoice_id) VALUES (:id,:class,:invoice)'),
                {'id': document_id, 'class': classification, 'invoice': invoice_id if classification == 'invoice' else None})
        document_records.append({'link_id': str(__import__('uuid').uuid4()), 'revision': '1', 'link': link,
                                 'document_id': document_id, 'status': 'unverified', 'availability': 'available'})
    if payload['client_text'] is not None:
        item = await platform_pg_card_edit._current_card(session, root, source_date, term_id)
        await platform_pg_card_edit._history(session, 'public_text', term_id, 'save', {'version': item['version'], 'text': payload['client_text']['text']})
    read_enrichment = {**enrichment, 'kind': 'position_enrichment_readback', 'server_revision': '1',
        'recorded_at': datetime_now(), 'verification_origin': 'client_reported',
        'assessment_freshness': 'not_applicable' if enrichment['dadata_assessment'] is None else 'current'}
    snapshot = {'summary': {'position_id': str(position), 'offer_id': offer_id, 'term_ids': [term_id], 'revision': '1',
                  'primary_source_version_id': primary['source_version_id']}, 'chat_id': payload['target']['chat_id'],
        'mapping_revision': payload['target']['mapping_revision'], 'kind': card['kind'], 'card': card,
        'source_links': source_links, 'documents': document_records,
        'client_text': None if payload['client_text'] is None else {'text': payload['client_text']['text'], 'revision': '1',
            'stale': False, 'card_version': '1', 'origin': 'manual'}, 'issues': card['issues'],
        'current_decisions': list(heads.values()), 'enrichment': read_enrichment}
    result = {'schema_version': 3, 'outcome': 'created', 'position_id': str(position), 'offer_id': offer_id,
        'term_ids': [term_id], 'company_id': company_id, 'invoice_id': invoice_id, 'revision': '1',
        'creation_fingerprint': fingerprint, 'readback': snapshot}
    await session.execute(text('''INSERT INTO s1_position(installation_namespace,position_id,creation_fingerprint,snapshot,creation_result,confirmation_request,
        offer_id,term_id,company_id,invoice_id,company_revision) VALUES (:ns,:position,:fingerprint,:snapshot,:result,:request,:offer,:term,:company,:invoice,:revision)'''),
        {'ns': namespace, 'position': position, 'fingerprint': fingerprint, 'snapshot': trading.canonical(snapshot),
         'result': trading.canonical(result), 'request': trading.canonical(payload), 'offer': offer_id, 'term': term_id, 'company': company_id,
         'invoice': invoice_id, 'revision': company_revision})
    await session.execute(text("""INSERT INTO s1_position_history
        (installation_namespace,position_id,sequence,command,request,snapshot,recorded_at)
        VALUES (:ns,:position,1,'position-confirm',:request,:snapshot,:recorded_at)"""),
        {'ns': namespace, 'position': position, 'request': trading.canonical(payload),
         'snapshot': trading.canonical(snapshot), 'recorded_at': read_enrichment['recorded_at']})
    for record in document_records:
        await session.execute(text('''INSERT INTO s1_position_document(installation_namespace,position_id,link_id,document_id,attachment_version_id)
            VALUES (:ns,:position,:link,:document,:attachment)'''), {'ns': namespace, 'position': position,
            'link': UUID(record['link_id']), 'document': record['document_id'], 'attachment': UUID(record['link']['attachment_version_id'])})
    return result


def datetime_now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


async def _locked_position(session, data):
    namespace, position = UUID(data['installation_namespace']), UUID(data['position_id'])
    # All mutations of the same shared invoice take this lock before position
    # locks, so two operators cannot deadlock while synchronizing snapshots.
    company_id, invoice_id = (await session.execute(text("""SELECT company_id,invoice_id FROM s1_position
        WHERE installation_namespace=:ns AND position_id=:id"""), {'ns': namespace, 'id': position})).one_or_none() or (None, None)
    company_ids = {company_id} if company_id is not None else set()
    changes = data.get('changes')
    company = changes.get('company') if isinstance(changes, dict) else None
    target_id = company.get('existing_id') if isinstance(company, dict) else None
    if type(target_id) is int:
        company_ids.add(target_id)
    if company_ids:
        # All company swaps take both company rows in deterministic order.
        await session.execute(text('SELECT id FROM companies WHERE id=ANY(:ids) ORDER BY id FOR NO KEY UPDATE'),
                              {'ids': sorted(company_ids)})
    if invoice_id is not None:
        await platform_pg_sources_v1._lock(session, 's1:invoice:' + str(invoice_id))
    await platform_pg_sources_v1._lock(session, 's1:position:' + str(namespace) + ':' + str(position))
    row = (await session.execute(text("""SELECT p.*, m.date AS source_date FROM s1_position p
        JOIN offers o ON o.id=p.offer_id JOIN messages m ON m.id=o.message_id
        WHERE p.installation_namespace=:ns AND p.position_id=:id FOR UPDATE OF p"""),
        {'ns': namespace, 'id': position})).mappings().one_or_none()
    if row is None:
        raise LookupError('position not found')
    _assert_contract(session, row['contract_version'])
    if (row['company_id'] != company_id or row['invoice_id'] != invoice_id
            or str(row['revision']) != data['expected_revision']):
        raise PositionConflict('stale revision')
    return row, json.loads(row['snapshot'])


async def _store_update(session, data, command, row, snapshot):
    revision = str(row['revision'] + 1)
    snapshot['summary']['revision'] = revision
    snapshot['enrichment']['server_revision'] = revision
    await session.execute(text("""UPDATE s1_position SET snapshot=:snapshot,revision=:revision
        WHERE installation_namespace=:ns AND position_id=:id"""),
        {'snapshot': trading.canonical(snapshot), 'revision': int(revision),
         'ns': row['installation_namespace'], 'id': row['position_id']})
    await session.execute(text("""INSERT INTO s1_position_history
        (installation_namespace,position_id,sequence,command,request,snapshot,recorded_at)
        VALUES (:ns,:id,:revision,:command,:request,:snapshot,:at)"""),
        {'ns': row['installation_namespace'], 'id': row['position_id'], 'revision': int(revision),
         'command': command, 'request': trading.canonical(data),
         'snapshot': trading.canonical(snapshot), 'at': datetime_now()})
    return revision


INVOICE_FIELDS = ('number', 'date', 'due_date', 'amount', 'currency', 'subject', 'vat', 'description')


async def propagate_shared_invoice(session, invoice_id, before, after, reason, *, exclude=None):
    """Record the changed shared invoice in every other v3 position.

    Related positions must explicitly review changed fields. Earlier decisions,
    provenance, client text and sent copies stay available in history.
    Callers hold the invoice advisory lock and update its row in this transaction.
    """
    changed = {name for name in INVOICE_FIELDS if before.get(name) != after.get(name)}
    if not changed:
        return
    import platform_pg_entity_versions
    version = await platform_pg_entity_versions.entity_version(session, 'invoice', invoice_id)
    rows = (await session.execute(text("""SELECT * FROM s1_position WHERE invoice_id=:invoice
        ORDER BY installation_namespace, position_id FOR UPDATE"""), {'invoice': invoice_id})).mappings().all()
    for row in rows:
        identity = (row['installation_namespace'], row['position_id'])
        if identity == exclude:
            continue
        snapshot = json.loads(row['snapshot'])
        invoice = snapshot['card']['invoice']
        if invoice is None:
            raise PositionConflict('shared invoice snapshot mismatch')
        fields = {'invoice.' + name for name in changed}
        for name in changed:
            invoice[name] = after.get(name)
        if invoice['existing_id'] is not None:
            invoice['expected_version'] = version
        snapshot['card']['provenance'] = [
            item for item in snapshot['card']['provenance'] if item['field'] not in fields
        ]
        retained = {item['assertion_id'] for item in snapshot['card']['provenance']}
        for previous_issue in snapshot['card']['issues']:
            previous_issue['source_refs'] = [ref for ref in previous_issue['source_refs'] if ref in retained]
        snapshot['current_decisions'] = [
            item for item in snapshot['current_decisions']
            if item['subject']['type'] != 'field' or item['subject']['field'] not in fields
        ]
        issue = {'code': 'shared_invoice_changed', 'description': 'Общий счёт изменён в другой карточке. Проверьте изменённые поля.',
                 'blocking': True, 'source_refs': []}
        snapshot['card']['issues'] = [item for item in snapshot['card']['issues']
                                     if item['code'] != issue['code']] + [issue]
        snapshot['issues'] = copy.deepcopy(snapshot['card']['issues'])
        if snapshot['client_text'] is not None:
            snapshot['client_text']['stale'] = True
        audit = {'installation_namespace': str(row['installation_namespace']), 'position_id': str(row['position_id']),
                 'shared_invoice_id': invoice_id, 'changed_fields': sorted(changed), 'reason': reason}
        await _store_update(session, audit, 'shared-invoice-update', row, snapshot)


async def position_text_save(session, root, data):
    import platform_pg_card_edit

    validate_dto('position-text-save', data, version=session.info.get('position_contract_version', 3))
    row, snapshot = await _locked_position(session, data)
    current = snapshot['client_text']
    actual = current['revision'] if current else None
    if actual != data['expected_text_revision']:
        raise PositionConflict('stale text revision')
    text_revision = str(int(actual) + 1) if actual else '1'
    await session.execute(text("SELECT set_config('trading.position_v3_write','on',true)"))
    item = await platform_pg_card_edit._current_card(session, root, row['source_date'], row['term_id'])
    await platform_pg_card_edit._history(session, 'public_text', row['term_id'], 'save',
        {'version': item['version'], 'text': data['text']})
    snapshot['client_text'] = {'text': data['text'], 'revision': text_revision,
                               'stale': False, 'card_version': str(row['revision']), 'origin': 'manual'}
    revision = await _store_update(session, data, 'position-text-save', row, snapshot)
    current = await position_show(session, {'schema_version': 3, 'installation_namespace': data['installation_namespace'],
                                            'position_id': data['position_id']}, root=root)
    return {'schema_version': 3, 'revision': revision, 'readback': current['position']}


async def position_enrichment_history(session, data):
    import base64
    import hmac
    import os

    validate_dto('position-enrichment-history', data)
    namespace, position = UUID(data['installation_namespace']), UUID(data['position_id'])
    contract = await session.scalar(text("SELECT contract_version FROM s1_position WHERE installation_namespace=:ns AND position_id=:id"),
                                    {'ns': namespace, 'id': position})
    if contract is None or contract == 4:
        raise LookupError('position not found')
    key = os.environ.get('AGENT_API_KEY', '').encode()
    scope = (str(namespace) + ':' + str(position) + ':' + str(data['limit'])).encode()
    cursor = data['cursor']
    if cursor is None:
        watermark = await session.scalar(text("""SELECT max(sequence) FROM s1_position_history
            WHERE installation_namespace=:ns AND position_id=:id"""), {'ns': namespace, 'id': position})
        after = 0
    else:
        try:
            decoded = base64.urlsafe_b64decode(cursor.encode())
            value, signature = decoded.split(b'.', 1)
            if not hmac.compare_digest(signature, hmac.digest(key, scope + b':' + value, 'sha256')):
                raise ValueError('invalid cursor')
            after, watermark = map(int, value.split(b':'))
            if after < 1 or watermark < after: raise ValueError('invalid cursor')
        except (ValueError, TypeError):
            raise ValueError('invalid cursor') from None
    rows = (await session.execute(text("""SELECT sequence,snapshot,recorded_at FROM s1_position_history
        WHERE installation_namespace=:ns AND position_id=:id AND sequence>:after AND sequence<=:watermark
        ORDER BY sequence LIMIT :count"""),
        {'ns': namespace, 'id': position, 'after': after, 'watermark': watermark,
         'count': data['limit'] + 1})).mappings().all()
    more = len(rows) > data['limit']
    rows = rows[:data['limit']]
    items = []
    for row in rows:
        snapshot = json.loads(row['snapshot'])
        items.append({'sequence': str(row['sequence']), 'position_revision': str(row['sequence']),
                      'enrichment': snapshot['enrichment'], 'recorded_at': row['recorded_at']})
    next_cursor = None
    if more:
        value = (str(rows[-1]['sequence']) + ':' + str(watermark)).encode()
        signature = hmac.digest(key, scope + b':' + value, 'sha256')
        next_cursor = base64.urlsafe_b64encode(value + b'.' + signature).decode()
    return {'schema_version': 3, 'items': items, 'next_cursor': next_cursor}


async def _decision_history(session, row, incoming):
    history = (await session.execute(text("""SELECT request FROM s1_position_history
        WHERE installation_namespace=:ns AND position_id=:id ORDER BY sequence"""),
        {'ns': row['installation_namespace'], 'id': row['position_id']})).scalars().all()
    saved = {}
    for record in history:
        for decision in json.loads(record).get('decisions', []):
            identifier = _uuid(decision['decision_id'])
            if identifier in saved and saved[identifier] != decision:
                raise ValueError('conflicting historical decision')
            saved[identifier] = decision
    for decision in incoming:
        identifier = _uuid(decision['decision_id'])
        if identifier in saved and saved[identifier] != decision:
            raise ValueError('decision identity conflict')
        saved[identifier] = decision
    decisions = list(saved.values())
    return decisions, validate_decision_graph(str(row['position_id']), decisions)


async def _validate_current(session, root, row, snapshot, decisions, enrichment):
    payload = json.loads(row['confirmation_request'])
    payload.update(card=snapshot['card'], source_links=[r['link'] for r in snapshot['source_links']],
                   documents=[r['link'] for r in snapshot['documents']], decisions=decisions, enrichment=enrichment)
    await platform_pg_sources_v1.require_telegram_sources(
        session, [UUID(link['source_version_id']) for link in payload['source_links']])
    source_rows = {}
    for link in sorted(payload['source_links'], key=lambda item: _uuid(item['source_version_id'])):
        identifier = UUID(link['source_version_id'])
        source = (await session.execute(text("""SELECT e.*,o.archive_namespace AS observation_namespace,o.telegram_chat_id,
                m.chat_id,m.text FROM s1_source_event e JOIN s1_source_observation o ON o.id=e.observation_id
                JOIN messages m ON m.id=e.message_id WHERE e.source_version_id=:id FOR UPDATE OF e"""),
                {'id': identifier})).mappings().one_or_none()
        if source is None or source['chat_id'] != snapshot['chat_id']:
            raise ValueError('foreign source')
        if str(source['revision']) != link['expected_revision'] or source['current_state'] != 'yes':
            raise PositionConflict('source stale')
        mapping = (await session.execute(text("""SELECT chat_id,revision FROM s1_source_mapping
            WHERE archive_namespace=:ns AND telegram_chat_id=:chat FOR SHARE"""),
            {'ns': source['observation_namespace'], 'chat': source['telegram_chat_id']})).mappings().one_or_none()
        if (mapping is None or mapping['chat_id'] != snapshot['chat_id']
                or str(mapping['revision']) != snapshot['mapping_revision']):
            raise PositionConflict('mapping stale')
        source_rows[str(identifier)] = source
    primary = [link for link in payload['source_links'] if link['role'] == 'primary']
    if len(primary) != 1 or _uuid(primary[0]['source_version_id']) != _uuid(snapshot['summary']['primary_source_version_id']):
        raise ValueError('primary source cannot be changed')
    primary_row = source_rows[_uuid(primary[0]['source_version_id'])]
    for link in payload['source_links']:
        source = source_rows[_uuid(link['source_version_id'])]
        if link['role'] == 'supporting' and link['basis'] == 'telegram' and not _telegram_related(primary_row, source):
            raise platform_pg_sources_v1.AmbiguousLink('ambiguous link')
    attachment_ids = set()
    for link in payload['documents']:
        source_id, aid = UUID(link['source_version_id']), UUID(link['attachment_version_id'])
        attachment = await platform_pg_sources_v1._attachment(session, source_id, aid, lock=True)
        if (attachment is None or attachment['state'] != 'published'
                or attachment['blob_id'] != UUID(link['blob_id'])
                or attachment['sha256'] != link['sha256']
                or str(attachment['revision']) != link['attachment_revision']):
            raise platform_pg_sources_v1.FileNotReady('file not ready')
        try: platform_pg_sources_v1._bytes(root, attachment)
        except (ValueError, OSError): raise platform_pg_sources_v1.FileNotReady('file not ready') from None
        attachment_ids.add(str(aid))
    source_texts = {identifier: json.loads(source['original_request'])['payload']['event']['text']
                    for identifier, source in source_rows.items()}
    instance = await session.scalar(text('SELECT instance_ref FROM platform_instance'))
    _, heads = validate_position_content(payload, source_texts, attachment_ids, instance, version=session.info.get('position_contract_version', 3))
    return heads, source_rows


async def position_update(session, root, data, saved):
    import platform_pg_card_edit

    validate_dto('position-update', data, version=session.info.get('position_contract_version', 3))
    row, snapshot = await _locked_position(session, data)
    before = copy.deepcopy(snapshot['card'])
    changes = data['changes']
    if changes is not None and any(changes.get(key) == {} for key in ('company', 'bank', 'terms', 'invoice')):
        raise ValueError('empty card section')
    card = copy.deepcopy(before)
    if changes is not None:
        for name, value in changes.items():
            if name in ('company', 'bank', 'terms') and isinstance(value, dict):
                card[name].update(value)
            elif name == 'invoice' and isinstance(value, dict) and isinstance(card[name], dict):
                card[name].update(value)
            else:
                card[name] = value
    if (card['kind'] == 'company') != (card['invoice'] is None):
        raise ValueError('position type and invoice do not match')
    if card['terms']['source_rate'] != before['terms']['source_rate']:
        sent = await session.scalar(text('SELECT 1 FROM sends WHERE term_id=:id LIMIT 1'), {'id': row['term_id']})
        if sent:
            raise ValueError('rate of sent offer cannot be changed')
    decisions, _ = await _decision_history(session, row, data['decisions'])
    previous_enrichment = copy.deepcopy(snapshot['enrichment'])
    for key in ('server_revision', 'recorded_at', 'verification_origin', 'assessment_freshness'):
        previous_enrichment.pop(key)
    previous_enrichment['kind'] = 'position_enrichment'
    previous_heads = validate_decision_graph(str(row['position_id']), decisions)
    if (card == before and data['enrichment'] == previous_enrichment
            and list(previous_heads.values()) == snapshot['current_decisions']):
        raise ValueError('unchanged card')
    snapshot['card'] = card
    snapshot['kind'] = card['kind']
    snapshot['issues'] = card['issues']
    heads, _ = await _validate_current(session, root, row, snapshot, decisions, data['enrichment'])
    snapshot['current_decisions'] = list(heads.values())
    revision = str(row['revision'] + 1)
    current_company = (await session.execute(text('SELECT * FROM companies WHERE id=:id FOR UPDATE'),
                              {'id': row['company_id']})).mappings().one()
    if current_company['revision'] != row['company_revision']:
        raise PositionConflict('company stale')
    company_revision = current_company['revision']
    snapshot['enrichment'] = {**data['enrichment'], 'kind': 'position_enrichment_readback',
        'server_revision': revision, 'recorded_at': datetime_now(), 'verification_origin': 'client_reported',
        'assessment_freshness': 'not_applicable' if data['enrichment']['dadata_assessment'] is None else 'current'}
    await session.execute(text("SELECT set_config('trading.position_v3_write','on',true)"))
    identity = data['enrichment']['company']
    import platform_pg_invoices
    company_id = row['company_id']
    new_company_id = card['company']['existing_id']
    previous_company_id = before['company']['existing_id']
    if new_company_id != previous_company_id:
        resolution = data['enrichment']['company_resolution']
        if (new_company_id is None or resolution['action'] != 'use_existing'
                or resolution['existing_company_id'] != new_company_id
                or resolution['existing_company_revision'] != card['company']['expected_version']
                or not resolution['reason']):
            raise ValueError('explicit company choice and revision required')
        await platform_pg_invoices._require_single_unsent_term(session, row['offer_id'],
            'cannot reclassify an offer with recorded sends', 'reclassification requires exactly one term')
        if before['invoice'] is not None and (card['invoice'] is None or
                card['invoice']['existing_id'] is None or
                card['invoice']['existing_id'] == before['invoice']['existing_id']):
            raise PositionConflict('company transition requires a replacement invoice')
        target_company = (await session.execute(text('SELECT * FROM companies WHERE id=:id FOR UPDATE'),
                                                {'id': new_company_id})).mappings().one_or_none()
        if target_company is None or str(target_company['revision']) != card['company']['expected_version']:
            raise PositionConflict('company stale')
        if (any(target_company[field] != identity[field] for field in ('name','inn','kpp','ogrn'))
                or target_company['inn_status'] != card['company']['inn_status']):
            raise ValueError('company identity mismatch')
        company_id = new_company_id
        company_revision = target_company['revision']
        current_company = target_company
        await session.execute(text('UPDATE offers SET company_id=:company WHERE id=:offer'),
                              {'company': company_id, 'offer': row['offer_id']})
        await session.execute(text('UPDATE s1_position SET company_id=:company WHERE installation_namespace=:ns AND position_id=:id'),
            {'company': company_id, 'ns': row['installation_namespace'], 'id': row['position_id']})
        await platform_pg_card_edit._history(session, 'offer', row['offer_id'], 'company_relink',
            {'before_company_id': row['company_id'], 'after_company_id': company_id, 'reason': data['reason']})
    _, inn, status = trading.company_create_identity({'company': card['company']})
    if any(current_company[field] != identity[field] for field in ('name', 'inn', 'kpp', 'ogrn')) or current_company['inn_status'] != status:
        if status == 'verified':
            import platform_pg_companies
            await platform_pg_companies.lock_verified_identities(session, [inn])
            collision = await session.scalar(text("SELECT 1 FROM companies WHERE inn=:inn AND inn_status='verified' AND id<>:id"),
                                              {'inn': inn, 'id': company_id})
            if collision:
                raise PositionConflict('company already exists')
        company_revision = await session.scalar(text("""UPDATE companies
            SET name=:name,inn=:inn,inn_status=:status,kpp=:kpp,ogrn=:ogrn
            WHERE id=:id RETURNING revision"""),
            {'name': identity['name'], 'inn': inn, 'status': status, 'kpp': identity['kpp'],
             'ogrn': identity['ogrn'], 'id': company_id})
        await platform_pg_card_edit._invalidate_company_documents(session, company_id)
        await platform_pg_card_edit._history(session, 'company', company_id, 'edit',
            {'before': {field: current_company[field] for field in ('name','inn','inn_status','kpp','ogrn')},
             'after': {'name': identity['name'], 'inn': inn, 'inn_status': status,
                       'kpp': identity['kpp'], 'ogrn': identity['ogrn']}, 'reason': data['reason']})
    invoice_id = row['invoice_id']
    type_changed = card['kind'] != before['kind']
    new_invoice = card['invoice']
    old_invoice = before['invoice']
    invoice_replaced = (new_invoice is not None and old_invoice is not None
                        and new_invoice['existing_id'] != old_invoice['existing_id'])
    if type_changed or invoice_replaced:
        await platform_pg_invoices._require_single_unsent_term(session, row['offer_id'],
            'cannot reclassify an offer with recorded sends', 'reclassification requires exactly one term')
        if company_id == row['company_id'] and any(record['link']['role'] == 'invoice' for record in snapshot['documents']):
            raise PositionConflict('invoice transition has dependent documents')
        offer = (await session.execute(text('SELECT * FROM offers WHERE id=:id FOR UPDATE'),
                                       {'id': row['offer_id']})).mappings().one()
        if old_invoice is not None:
            await platform_pg_invoices._invoice_to_company(session, offer, row['term_id'], root=root,
                                                            reason=data['reason'], source='агент v3')
            invoice_id = None
        if new_invoice is not None:
            if new_invoice['existing_id'] is not None:
                invoice_id = await _lock_existing_invoice(session, new_invoice, company_id)
            else:
                if new_invoice['expected_version'] is not None:
                    raise ValueError('unexpected invoice version')
                fields = {field: new_invoice[field] for field in
                          ('number','date','due_date','amount','currency','subject','vat','description')}
                created = await platform_pg_invoices.create(session, {'company_id': company_id,
                    'message_id': offer['message_id'], 'data': fields, 'reason': new_invoice['link_reason']})
                invoice_id = created['invoice_id']
            await session.execute(text('INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (:offer,:invoice,:reason)'),
                {'offer': row['offer_id'], 'invoice': invoice_id, 'reason': new_invoice['link_reason']})
            await platform_pg_card_edit._history(session, 'offer', row['offer_id'], 'company_to_invoice',
                {'invoice_id': invoice_id, 'reason': data['reason'], 'term_id': row['term_id'], 'source': 'агент v3'})
        await session.execute(text('UPDATE s1_position SET invoice_id=:invoice WHERE installation_namespace=:ns AND position_id=:id'),
            {'invoice': invoice_id, 'ns': row['installation_namespace'], 'id': row['position_id']})
    elif new_invoice != old_invoice:
        invoice_row = (await session.execute(text('SELECT * FROM invoices WHERE id=:id FOR UPDATE'),
                                            {'id': invoice_id})).mappings().one()
        before_invoice = json.loads(invoice_row['data'])
        new_invoice = copy.deepcopy(before_invoice)
        for field in ('number','date','due_date','amount','currency','subject','vat','description'):
            new_invoice[field] = card['invoice'][field]
        new_invoice = trading.normalize_invoice_data(new_invoice)
        import platform_pg_invoices
        await platform_pg_invoices._validate_invoice_data(session, invoice_row, new_invoice)
        await session.execute(text('UPDATE invoices SET data=:data WHERE id=:id'),
                              {'data': trading.canonical(new_invoice), 'id': invoice_id})
        if card['invoice']['existing_id'] is not None:
            import platform_pg_entity_versions
            card['invoice']['expected_version'] = await platform_pg_entity_versions.entity_version(session, 'invoice', invoice_id)
        await platform_pg_card_edit._history(session, 'invoice', invoice_id, 'edit',
            {'before': before_invoice, 'after': new_invoice, 'reason': data['reason']})
        await propagate_shared_invoice(session, invoice_id, before_invoice, new_invoice,
                                       data['reason'], exclude=(row['installation_namespace'], row['position_id']))
    if company_id != row['company_id']:
        from platform_pg_company_documents import move_position_documents
        await move_position_documents(session, root, row, snapshot, company_id, invoice_id, data['reason'], saved)
    term = json.loads(await session.scalar(text('SELECT data FROM terms WHERE id=:id FOR UPDATE'), {'id': row['term_id']}))
    values = card['terms']
    term.update(rate=values['source_rate'], color=values['color'], conditions=values['conditions'], groups=values['groups'])
    await session.execute(text('UPDATE terms SET data=:data WHERE id=:id'), {'data': trading.canonical(term), 'id': row['term_id']})
    await platform_pg_card_edit._history(session, 'term', row['term_id'], 'edit', {'before': before['terms'], 'after': values, 'reason': data['reason']})
    oldfields = {'subject': before['terms']['subject'], 'final_rate': before['terms']['final_rate'], 'delivery': before['terms']['delivery_original'],
                 'bik': before['bank']['bik'], 'account': before['bank']['account']}
    newfields = {'subject': values['subject'], 'final_rate': values['final_rate'], 'delivery': values['delivery_original'],
                 'bik': card['bank']['bik'], 'account': card['bank']['account']}
    if oldfields != newfields:
        await platform_pg_card_edit._history(session, 'client_fields', row['term_id'], 'edit',
            {'date': row['source_date'], 'before': oldfields, 'after': newfields, 'changes': newfields, 'source': 'подтверждение v3'})
    if values['markup_pp'] != before['terms']['markup_pp']:
        if values['markup_pp'] is not None:
            await session.execute(text('INSERT INTO pricing(term_id,markup,reason,recorded_at) VALUES (:id,:markup,:reason,:at)'),
                {'id': row['term_id'], 'markup': values['markup_pp'], 'reason': data['reason'], 'at': trading.now()})
    if snapshot['client_text'] is not None and card != before:
        snapshot['client_text']['stale'] = True
    await session.execute(text('UPDATE s1_position SET company_revision=:revision WHERE installation_namespace=:ns AND position_id=:id'),
        {'revision': company_revision, 'ns': row['installation_namespace'], 'id': row['position_id']})
    revision = await _store_update(session, data, 'position-update', row, snapshot)
    current = await position_show(session, {'schema_version': 3, 'installation_namespace': data['installation_namespace'],
                                            'position_id': data['position_id']}, root=root)
    return {'schema_version': 3, 'position_id': str(row['position_id']), 'revision': revision, 'readback': current['position']}


async def position_links_update(session, root, data, saved):
    from uuid import uuid4

    validate_dto('position-links-update', data, version=session.info.get('position_contract_version', 3))
    row, snapshot = await _locked_position(session, data)
    decisions, heads = await _decision_history(session, row, data['decisions'])
    for kind, remove in (('source_links', data['remove_sources']), ('documents', data['remove_documents'])):
        records = {record['link_id']: record for record in snapshot[kind]}
        if len({item['link_id'] for item in remove}) != len(remove):
            raise ValueError('duplicate link removal')
        for item in remove:
            record = records.get(item['link_id'])
            if record is None or record['revision'] != item['expected_revision']:
                raise PositionConflict('link stale')
            link = record['link']
            subject = ('source_link', _uuid(link['source_version_id'])) if kind == 'source_links' else (
                'document_link', _uuid(link['source_version_id']), _uuid(link['attachment_version_id']))
            decision = heads.get(subject)
            if (not decision or _uuid(decision['decision_id']) != _uuid(item['decision_id'])
                    or decision['subject']['outcome'] != 'unlink' or decision['subject']['role'] != link['role']
                    or kind == 'documents' and decision['subject']['sha256'] != link['sha256']):
                raise ValueError('link removal lacks current decision')
            if kind == 'source_links' and link['role'] == 'primary':
                raise ValueError('primary source cannot be removed')
            if kind == 'documents':
                if await session.scalar(text('SELECT 1 FROM sends WHERE document_id=:id LIMIT 1'), {'id': record['document_id']}):
                    raise ValueError('sent document cannot be removed')
                await session.execute(text("""UPDATE s1_position_document SET active=FALSE,revision=revision+1
                    WHERE installation_namespace=:ns AND position_id=:id AND link_id=:link AND active"""),
                    {'ns': row['installation_namespace'], 'id': row['position_id'], 'link': UUID(item['link_id'])})
            snapshot[kind].remove(record)
    for link in data['add_sources']:
        snapshot['source_links'].append({'link_id': str(uuid4()), 'revision': '1', 'link': link})
    for link in data['add_documents']:
        attachment = await platform_pg_sources_v1._attachment(session, UUID(link['source_version_id']),
                                                               UUID(link['attachment_version_id']), lock=True)
        if (attachment is None or attachment['state'] != 'published'
                or attachment['blob_id'] != UUID(link['blob_id'])
                or attachment['sha256'] != link['sha256']
                or str(attachment['revision']) != link['attachment_revision']):
            raise platform_pg_sources_v1.FileNotReady('file not ready')
        try: raw = platform_pg_sources_v1._bytes(root, attachment)
        except (ValueError, OSError): raise platform_pg_sources_v1.FileNotReady('file not ready') from None
        message_id = await session.scalar(text('SELECT message_id FROM s1_source_event WHERE source_version_id=:id'),
                                          {'id': UUID(link['source_version_id'])})
        if message_id is None: raise ValueError('foreign source')
        path = trading.save_file(root, 'source-v1/documents', '.bin', raw)
        saved.append(path)
        document_id = await session.scalar(text("""INSERT INTO documents(message_id,company_id,name,path,sha256,status)
            VALUES (:message,:company,:name,:path,:sha,'unverified') RETURNING id"""),
            {'message': message_id, 'company': row['company_id'], 'name': attachment['name'],
             'path': path, 'sha': attachment['sha256']})
        classification = link['role'] if link['role'] in ('company', 'invoice') else None
        if classification == 'invoice' and row['invoice_id'] is None:
            raise ValueError('invoice document without invoice')
        if classification:
            await session.execute(text("""INSERT INTO document_classification(document_id,classification,invoice_id)
                VALUES (:id,:classification,:invoice)"""), {'id': document_id, 'classification': classification,
                    'invoice': row['invoice_id'] if classification == 'invoice' else None})
        link_id = uuid4()
        await session.execute(text("""INSERT INTO s1_position_document
            (installation_namespace,position_id,link_id,document_id,attachment_version_id)
            VALUES (:ns,:id,:link,:document,:attachment)"""),
            {'ns': row['installation_namespace'], 'id': row['position_id'], 'link': link_id,
             'document': document_id, 'attachment': UUID(link['attachment_version_id'])})
        snapshot['documents'].append({'link_id': str(link_id), 'revision': '1', 'link': link,
                                      'document_id': document_id, 'status': 'unverified', 'availability': 'available'})
    enrichment = copy.deepcopy(snapshot['enrichment'])
    for key in ('server_revision', 'recorded_at', 'verification_origin', 'assessment_freshness'):
        del enrichment[key]
    enrichment['kind'] = 'position_enrichment'
    heads, _ = await _validate_current(session, root, row, snapshot, decisions, enrichment)
    snapshot['current_decisions'] = list(heads.values())
    if snapshot['client_text'] is not None:
        snapshot['client_text']['stale'] = True
    revision = await _store_update(session, data, 'position-links-update', row, snapshot)
    current = await position_show(session, {'schema_version': 3, 'installation_namespace': data['installation_namespace'],
                                            'position_id': data['position_id']}, root=root)
    return {'schema_version': 3, 'revision': revision, 'readback': current['position']}


async def position_audit_history(session, command, data):
    """Return a stable page of the immutable decisions or provenance of a v3 card."""
    import base64
    import hmac
    import os

    definition = {'$ref': _SERVER_SCHEMA['$id'] + '#/$defs/request_' + command + '-v2'}
    validator = Draft202012Validator(definition, registry=_REGISTRY, format_checker=FormatChecker())
    if not validator.is_valid({'command': command, 'payload': data}):
        raise ValueError('invalid history request')
    namespace, position = UUID(data['installation_namespace']), UUID(data['position_id'])
    params = {'ns': namespace, 'id': position}
    contract = await session.scalar(text('SELECT contract_version FROM s1_position WHERE installation_namespace=:ns AND position_id=:id'), params)
    if contract is None or contract == 4:
        raise LookupError('position not found')
    key = os.environ.get('AGENT_API_KEY', '').encode()
    scope = (command + ':' + str(namespace) + ':' + str(position) + ':' + str(data['limit'])).encode()
    if data['cursor'] is None:
        watermark = await session.scalar(text("""SELECT max(sequence) FROM s1_position_history
            WHERE installation_namespace=:ns AND position_id=:id"""), params)
        after, ordinal = 0, 0
    else:
        try:
            token = base64.urlsafe_b64decode(data['cursor'])
            content, signature = token.split(b'.', 1)
            if not hmac.compare_digest(signature, hmac.digest(key, scope + b':' + content, 'sha256')):
                raise ValueError()
            after, ordinal, watermark = map(int, content.split(b':'))
            if after < 1 or ordinal < 0 or watermark < after:
                raise ValueError()
        except (ValueError, TypeError):
            raise ValueError('invalid cursor') from None
    params.update(after=after, ordinal=ordinal, watermark=watermark, limit=data['limit'] + 1)
    if command == 'position-decisions-list':
        sql = """WITH all_decisions AS (
            SELECT h.sequence,h.recorded_at,d.value AS decision,d.ordinality AS ordinal,
                   row_number() OVER (PARTITION BY d.value->>'decision_id' ORDER BY h.sequence,d.ordinality) AS occurrence
            FROM s1_position_history h
            CROSS JOIN LATERAL jsonb_array_elements(COALESCE(h.request::jsonb->'decisions','[]'::jsonb))
                WITH ORDINALITY AS d(value,ordinality)
            WHERE h.installation_namespace=:ns AND h.position_id=:id AND h.sequence<=:watermark
        ) SELECT * FROM all_decisions WHERE occurrence=1 AND (sequence,ordinal)>(:after,:ordinal)
          ORDER BY sequence,ordinal LIMIT :limit"""
    else:
        sql = """SELECT sequence,0::bigint AS ordinal,recorded_at,snapshot,request
            FROM s1_position_history WHERE installation_namespace=:ns AND position_id=:id
              AND command IN ('position-confirm','position-update') AND sequence<=:watermark
              AND (sequence,0::bigint)>(:after,:ordinal) ORDER BY sequence LIMIT :limit"""
    rows = (await session.execute(text(sql), params)).mappings().all()
    more = len(rows) > data['limit']
    rows = rows[:data['limit']]
    items = []
    for row in rows:
        if command == 'position-decisions-list':
            items.append({'decision': row['decision'], 'server_actor_ref': 'agent', 'received_at': row['recorded_at']})
        else:
            snapshot, request = json.loads(row['snapshot']), json.loads(row['request'])
            items.append({'sequence': str(row['sequence']), 'position_revision': str(row['sequence']),
                          'provenance': snapshot['card']['provenance'], 'issues': snapshot['issues'],
                          'reason': request.get('reason'), 'server_actor_ref': 'agent', 'recorded_at': row['recorded_at']})
    next_cursor = None
    if more:
        content = (str(rows[-1]['sequence']) + ':' + str(rows[-1]['ordinal']) + ':' + str(watermark)).encode()
        signature = hmac.digest(key, scope + b':' + content, 'sha256')
        next_cursor = base64.urlsafe_b64encode(content + b'.' + signature).decode()
    result = {'schema_version': 2, 'items': items, 'next_cursor': next_cursor}
    import web_http
    if len(web_http.encode_json_response(result)) > 1000000:
        raise platform_pg_sources_v1.ResultTooLarge('result too large')
    return result
