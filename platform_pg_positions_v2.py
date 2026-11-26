"""Version 2 position boundary with explicit version isolation."""
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
import json
from uuid import UUID

from jsonschema import Draft202012Validator, FormatChecker
from sqlalchemy import text

import agent_api
import platform_pg_entity_versions
import platform_pg_positions as core
import platform_pg_sources_v1 as sources
import trading


class UnsupportedPositionVersion(agent_api.Conflict):
    pass


@contextmanager
def _using_v2(session):
    previous = session.info.get('position_contract_version')
    session.info['position_contract_version'] = 2
    try:
        yield
    finally:
        if previous is None:
            session.info.pop('position_contract_version', None)
        else:
            session.info['position_contract_version'] = previous


def validate_dto(command, payload):
    ref = core._SERVER_SCHEMA['$id'] + '#/$defs/request_' + command + '-v2'
    validator = Draft202012Validator({'$ref': ref}, registry=core._REGISTRY, format_checker=FormatChecker())
    if not validator.is_valid({'command': command, 'payload': payload}):
        raise ValueError('invalid v2 position DTO')


def creation_fingerprint(payload):
    """Use the original position-create-v2 profile, independently of v3."""
    copy = deepcopy(payload)
    del copy['confirmation']
    card = copy['card']
    for field in core._DEC:
        if field in card['terms']:
            card['terms'][field] = core._decimal(card['terms'][field])
    if card.get('invoice') is not None:
        card['invoice']['amount'] = core._decimal(card['invoice']['amount'])
    groups, items = card['terms']['groups'], card['group_items']
    core._sort_unique(groups, lambda x: x)
    core._sort_unique(items, lambda x: x['item_id'])
    values = [item['value'] for item in items]
    if len(values) != len(set(values)) or set(values) != set(groups):
        raise ValueError('group mismatch')
    core._sort_unique(copy['decisions'], lambda item: item['decision_id'])
    for decision in copy['decisions']:
        subject = decision['subject']
        if subject['type'] == 'field' and subject['field'] == 'terms.final_rate':
            subject['value'] = core._decimal(subject['value'])
    for item in card['provenance']:
        if item['field'] == 'terms.final_rate':
            item['value'] = core._decimal(item['value'])
    value = {'command': 'position-confirm', 'payload': copy}
    return sha256(sources.canonical(value).encode('utf-8')).hexdigest()


def project_snapshot(snapshot, expected_version=None):
    result = deepcopy(snapshot)
    result.pop('enrichment', None)
    if result['card']['company']['existing_id'] is not None:
        result['card']['company']['expected_version'] = expected_version
    return result


def project_creation(result, expected_version=None):
    projected = deepcopy(result)
    projected['schema_version'] = 2
    if projected['outcome'] == 'created':
        projected['readback'] = project_snapshot(projected['readback'], expected_version)
    else:
        projected['creation_result'] = project_creation(projected['creation_result'], expected_version)
    return projected


async def ensure_version(session, payload, version):
    row = (await session.execute(text("""SELECT contract_version FROM s1_position
        WHERE installation_namespace=:ns AND position_id=:id"""),
        {'ns': UUID(payload['installation_namespace']), 'id': UUID(payload['position_id'])})).first()
    if row is not None and row[0] == 4 and version != 4:
        raise LookupError('position not found')
    if row is not None and row[0] != version:
        raise UnsupportedPositionVersion('unsupported_position_version')


async def _enrichment(session, payload, card, *, expected_legacy=None):
    company = card['company']
    identifier = company['existing_id']
    if identifier is None:
        kpp = ogrn = revision = None
        resolution = {'action': 'create', 'existing_company_id': None, 'existing_company_revision': None, 'reason': None}
    else:
        row = (await session.execute(text('SELECT revision,kpp,ogrn FROM companies WHERE id=:id FOR UPDATE'),
                                     {'id': identifier})).mappings().one_or_none()
        if row is None:
            raise ValueError('company not found')
        revision, kpp, ogrn = str(row['revision']), row['kpp'], row['ogrn']
        if expected_legacy is not None:
            legacy = await platform_pg_entity_versions.entity_version(session, 'company', identifier)
            if expected_legacy != legacy:
                raise core.PositionConflict('company stale')
        elif company['expected_version'] != revision:
            raise core.PositionConflict('company stale')
        company['expected_version'] = revision
        resolution = {'action': 'use_existing', 'existing_company_id': identifier,
                      'existing_company_revision': revision, 'reason': 'v2 company choice'}
    return {'kind': 'position_enrichment', 'schema_version': 3, 'position_id': payload['position_id'],
            'position_revision': payload.get('expected_revision', '1'),
            'company': {'kind': 'company_identity', 'name': company['name'], 'inn': company['inn'],
                        'kpp': kpp, 'ogrn': ogrn},
            'provenance': [], 'company_resolution': resolution, 'dadata_assessment': None}


async def position_confirm(session, root, payload, saved):
    validate_dto('position-confirm', payload)
    namespace, identifier = UUID(payload['installation_namespace']), UUID(payload['position_id'])
    await sources._lock(session, 's1:position:' + str(namespace) + ':' + str(identifier))
    row = (await session.execute(text("""SELECT contract_version,creation_fingerprint,creation_result
        FROM s1_position WHERE installation_namespace=:ns AND position_id=:id FOR UPDATE"""),
        {'ns': namespace, 'id': identifier})).mappings().one_or_none()
    fingerprint = creation_fingerprint(payload)
    if row:
        if row['contract_version'] == 4:
            raise LookupError('position not found')
        if row['contract_version'] != 2:
            raise UnsupportedPositionVersion('unsupported_position_version')
        if row['creation_fingerprint'] != fingerprint:
            raise core.PositionConflict('position conflict')
        return {'schema_version': 2, 'outcome': 'existing',
                'creation_result': json.loads(row['creation_result']),
                'current_position_show': {'installation_namespace': str(namespace), 'position_id': str(identifier)}}
    # Match the source registration lock order before locking a company.
    source_ids = [UUID(link['source_version_id']) for link in payload['source_links']]
    await sources.require_telegram_sources(session, source_ids)
    mappings = (await session.execute(text('''SELECT DISTINCT o.archive_namespace,o.telegram_chat_id
        FROM s1_source_event e JOIN s1_source_observation o ON o.id=e.observation_id
        WHERE e.source_version_id=ANY(:ids)'''), {'ids': source_ids})).mappings().all()
    keys = sorted(sources._mapping_key(str(row['archive_namespace']), row['telegram_chat_id']) for row in mappings)
    for key in keys:
        await sources._lock(session, key)
    for source_id in sorted(source_ids, key=str):
        await session.execute(text('SELECT source_version_id FROM s1_source_event WHERE source_version_id=:id FOR UPDATE'),
                              {'id': source_id})
    adapted = deepcopy(payload)
    adapted['schema_version'] = 3
    legacy_version = adapted['card']['company']['expected_version']
    if adapted['card']['company']['existing_id'] is not None and legacy_version is None:
        raise ValueError('company expected version required')
    adapted['enrichment'] = await _enrichment(session, payload, adapted['card'], expected_legacy=legacy_version)
    with _using_v2(session):
        result = await core.position_confirm(session, root, adapted, saved)
    projected = project_creation(result, legacy_version)
    projected['creation_fingerprint'] = fingerprint
    await session.execute(text("""UPDATE s1_position SET contract_version=2,creation_fingerprint=:fingerprint,
        creation_result=:result,v2_company_expected_version=:legacy
        WHERE installation_namespace=:ns AND position_id=:id"""),
        {'ns': namespace, 'id': identifier, 'fingerprint': fingerprint, 'result': trading.canonical(projected),
         'legacy': legacy_version})
    await session.execute(text("""UPDATE s1_position_history SET request=:request
        WHERE installation_namespace=:ns AND position_id=:id AND sequence=1"""),
        {'ns': namespace, 'id': identifier, 'request': trading.canonical(payload)})
    return projected


async def _stored_company_version(session, payload):
    return await session.scalar(text("""SELECT v2_company_expected_version FROM s1_position
        WHERE installation_namespace=:ns AND position_id=:id"""),
        {'ns': UUID(payload['installation_namespace']), 'id': UUID(payload['position_id'])})


async def position_show(session, payload, *, root=None):
    validate_dto('position-show', payload)
    await ensure_version(session, payload, 2)
    adapted = {**payload, 'schema_version': 3}
    with _using_v2(session):
        response = await core.position_show(session, adapted, root=root)
    return {**response, 'schema_version': 2, 'position': project_snapshot(response['position'], await _stored_company_version(session, payload))}


async def _record_exact_request(session, payload, revision):
    await session.execute(text("""UPDATE s1_position_history SET request=:request
        WHERE installation_namespace=:ns AND position_id=:id AND sequence=:revision"""),
        {'ns': UUID(payload['installation_namespace']), 'id': UUID(payload['position_id']),
         'revision': int(revision), 'request': trading.canonical(payload)})


async def position_text_save(session, root, payload):
    validate_dto('position-text-save', payload)
    await ensure_version(session, payload, 2)
    with _using_v2(session):
        response = await core.position_text_save(session, root, {**payload, 'schema_version': 3})
    await _record_exact_request(session, payload, response['revision'])
    return {**response, 'schema_version': 2, 'readback': project_snapshot(response['readback'], await _stored_company_version(session, payload))}


async def position_links_update(session, root, payload, saved):
    validate_dto('position-links-update', payload)
    await ensure_version(session, payload, 2)
    with _using_v2(session):
        response = await core.position_links_update(session, root, {**payload, 'schema_version': 3}, saved)
    await _record_exact_request(session, payload, response['revision'])
    return {**response, 'schema_version': 2, 'readback': project_snapshot(response['readback'], await _stored_company_version(session, payload))}


async def position_update(session, root, payload, saved):
    validate_dto('position-update', payload)
    await ensure_version(session, payload, 2)
    with _using_v2(session):
        await core._locked_position(session, payload)
        current = await core.position_show(session, {key: value for key, value in payload.items()
            if key in ('installation_namespace', 'position_id')} | {'schema_version': 3}, root=root)
    card = deepcopy(current['position']['card'])
    changes = payload['changes']
    if changes is not None:
        for key, value in changes.items():
            if key in ('company', 'bank', 'terms', 'invoice') and isinstance(value, dict) and isinstance(card[key], dict):
                card[key].update(value)
            else:
                card[key] = value
    legacy_version = await _stored_company_version(session, payload)
    adapted_changes = deepcopy(payload['changes'])
    company_patch = (adapted_changes or {}).get('company')
    if company_patch and ('existing_id' in company_patch or 'expected_version' in company_patch):
        if 'existing_id' not in company_patch or 'expected_version' not in company_patch:
            raise ValueError('company choice requires ID and expected version')
        legacy_version = company_patch['expected_version']
        if card['company']['existing_id'] is not None and legacy_version is None:
            raise ValueError('company expected version required')
        enrichment = await _enrichment(session, payload, card, expected_legacy=legacy_version)
        company_patch['expected_version'] = card['company']['expected_version']
    else:
        enrichment = await _enrichment(session, payload, card)
    adapted = {**payload, 'schema_version': 3, 'changes': adapted_changes, 'enrichment': enrichment}
    with _using_v2(session):
        response = await core.position_update(session, root, adapted, saved)
    await _record_exact_request(session, payload, response['revision'])
    await session.execute(text("""UPDATE s1_position SET v2_company_expected_version=:legacy
        WHERE installation_namespace=:ns AND position_id=:id"""),
        {'ns': UUID(payload['installation_namespace']), 'id': UUID(payload['position_id']), 'legacy': legacy_version})
    return {**response, 'schema_version': 2, 'readback': project_snapshot(response['readback'], legacy_version)}
