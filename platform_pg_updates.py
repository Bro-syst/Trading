"""Agent operations for legacy document and offer classifications."""
import json

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

import platform_pg_documents
import platform_pg_invoices
import trading as t
import web_core as core


async def classify_document(session, payload):
    document_id = payload.get('document_id')
    company_id, doc = await platform_pg_documents.lock_document(session, document_id)
    t.require(doc['classification'] is None, 'document already classified')
    classification, reason, source = (payload.get(key) for key in ('classification', 'reason', 'source'))
    t.require(classification in ('company', 'invoice') and isinstance(reason, str) and reason.strip()
              and isinstance(source, str) and source.strip(), 'classification, reason and source required')
    invoice_id = payload.get('invoice_id')
    if classification == 'invoice':
        t.require(await platform_pg_invoices._target_invoice_company(session, invoice_id) == company_id,
                  'invoice belongs to another company')
        sent = await session.scalar(text('SELECT EXISTS (SELECT 1 FROM sends WHERE document_id=:id)'),
                                    {'id': document_id})
        t.require(not sent, 'cannot reclassify a document with recorded sends')
        await session.execute(text("UPDATE documents SET status='unverified' WHERE id=:id"), {'id': document_id})
    else:
        t.require(invoice_id is None, 'company document cannot have invoice_id')
    await session.execute(text("""
        INSERT INTO document_classification(document_id,classification,invoice_id)
        VALUES (:id,:classification,:invoice)
    """), {'id': document_id, 'classification': classification, 'invoice': invoice_id})
    await platform_pg_invoices._history(session, 'document', document_id, 'classification', {
        'classification': classification, 'invoice_id': invoice_id,
        'reason': reason, 'source': source, 'previous_status': doc['status'],
    })
    return {'document_id': document_id, 'classification': classification, 'invoice_id': invoice_id,
            'status': 'unverified' if classification == 'invoice' else doc['status']}


async def update(session, root, payload, *, check_version=True):
    action = payload.get('action')
    if not check_version and action == 'batch':
        decisions = payload.get('decisions')
        t.require(isinstance(decisions, list) and decisions, 'decisions must be a nonempty array')
        allowed = ('company_identity', 'document_review', 'risk_decision', 'request_classification', 'withdraw', 'replace')
        for decision in decisions:
            t.require(isinstance(decision, dict) and decision.get('action') in allowed, 'invalid batch decision')
            t.require(decision.get('decision_confirmed') is True, 'each decision must be explicitly confirmed')
            t.require(isinstance(decision.get('reason'), str) and decision['reason'].strip(),
                      'each decision requires a reason')
        return {'decisions': [
            await update(session, root, decision, check_version=False) for decision in decisions
        ]}
    if not check_version and action == 'risk_decision':
        from platform_pg_risk_decisions import approve

        return await approve(session, root, payload)
    if action == 'company_identity':
        return await _company_identity(session, payload, check_version=check_version)
    if action == 'document_review':
        return await _document_review(session, root, payload, check_version=check_version)
    if action == 'request_classification':
        return await _request_classification(session, payload, check_version=check_version)
    if check_version:
        t.require(action in ('withdraw', 'replace', 'reopen'), 'update action not available')
    return await _lifecycle(session, root, payload, check_version=check_version)


async def _lifecycle(session, root, payload, *, check_version=True):
    from platform_pg_card_edit import _lock_card
    from platform_pg_import import _validate_provenance

    action, term_id = payload.get('action'), payload.get('term_id')
    t.require(type(term_id) is int, 'terms id required')
    t.require(-(2**63) <= term_id < 2**63, f'terms {term_id} not found')
    t.require(await _lock_card(session, term_id, active=None) is not None, f'terms {term_id} not found')
    if check_version:
        await platform_pg_invoices._require_version(session, 'term', term_id, payload.get('expected_version'))
    term = (await session.execute(text('SELECT offer_id,active FROM terms WHERE id=:id'),
                                  {'id': term_id})).mappings().one()
    reason = payload.get('reason')
    if action == 'reopen':
        source = payload.get('source')
        t.require(not term['active'], 'term already active')
        t.require(isinstance(reason, str) and reason.strip() and isinstance(source, str) and source.strip(),
                  'reason and confirmation source required')
        replaced = await session.scalar(text('SELECT EXISTS(SELECT 1 FROM terms WHERE previous_id=:id)'),
                                        {'id': term_id})
        t.require(not replaced, 'replaced term cannot be reopened')
        await session.execute(text('UPDATE terms SET active=1 WHERE id=:id'), {'id': term_id})
        await platform_pg_invoices._history(session, 'term', term_id, action, {'reason': reason, 'source': source})
        return {'term_id': term_id, 'active': True}

    t.require(bool(term['active']), 'term already inactive')
    t.require(action in ('withdraw', 'replace'), 'action must be withdraw or replace')
    t.require(isinstance(reason, str) and reason.strip(), 'decision reason required')
    new_term_id = None
    data = t.normalize_term(payload.get('terms')) if action == 'replace' else None
    if data is not None:
        await _validate_provenance(session, root, data, {})
    await session.execute(text('UPDATE terms SET active=0 WHERE id=:id'), {'id': term_id})
    if data is not None:
        new_term_id = await session.scalar(text("""
            INSERT INTO terms(offer_id,data,previous_id) VALUES (:offer,:data,:previous) RETURNING id
        """), {'offer': term['offer_id'], 'data': t.canonical(data), 'previous': term_id})
    await platform_pg_invoices._history(session, 'term', term_id, action, {'reason': reason, 'new_term_id': new_term_id})
    return {'term_id': term_id, 'new_term_id': new_term_id}


def _require_confirmation(payload):
    t.require(payload.get('confirmation_kind') in ('user', 'document_or_external')
              and isinstance(payload.get('confirmation_source'), str) and payload['confirmation_source'].strip(),
              'confirmation kind and source required')


async def _company_identity(session, payload, *, check_version=True):
    company_id, inn, status = (payload.get(field) for field in ('company_id', 'inn', 'inn_status'))
    if status == 'verified' and not check_version:
        _require_confirmation(payload)
    t.require(type(company_id) is int, 'companies id required')
    t.require(-(2**63) <= company_id < 2**63, f'companies {company_id} not found')
    company = (await session.execute(text('SELECT * FROM companies WHERE id=:id FOR NO KEY UPDATE'),
                                     {'id': company_id})).mappings().one_or_none()
    t.require(company is not None, f'companies {company_id} not found')
    if check_version:
        await platform_pg_invoices._require_version(session, 'company', company_id, payload.get('expected_version'))
    t.require(status in ('verified', 'missing', 'unverified', 'conflict'), 'invalid inn_status')
    t.require(inn is None or isinstance(inn, str), 'INN must be string')
    if status == 'verified':
        if check_version:
            _require_confirmation(payload)
        t.require(t.valid_inn(inn), 'invalid verified INN')
    if status == 'missing':
        t.require(not inn, 'missing INN must be empty')
    reason = payload.get('reason')
    t.require(isinstance(reason, str) and reason.strip(), 'decision reason required')
    try:
        await session.execute(text('UPDATE companies SET inn=:inn,inn_status=:status WHERE id=:id'),
                              {'id': company_id, 'inn': inn, 'status': status})
    except IntegrityError as error:
        if getattr(error.orig, 'sqlstate', None) == '23505':
            raise ValueError('verified INN already belongs to another company') from error
        raise
    if company['inn'] != inn or company['inn_status'] != status:
        documents = (await session.execute(text("""
            SELECT id FROM documents WHERE company_id=:company AND status='verified' ORDER BY id
        """), {'company': company_id})).scalars().all()
        if documents:
            await session.execute(text("UPDATE documents SET status='unverified' WHERE id=ANY(:ids)"), {'ids': documents})
            for document_id in documents:
                await platform_pg_invoices._history(session, 'document', document_id, 'identity_changed', {
                    'previous_status': 'verified', 'company_id': company_id,
                })
    await platform_pg_invoices._history(session, 'company', company_id, 'identity_decision', {
        'before': dict(company), 'inn': inn, 'inn_status': status, 'reason': reason,
        'confirmation_kind': payload.get('confirmation_kind', 'unspecified'),
        'confirmation_source': payload.get('confirmation_source'),
    })
    return {'company_id': company_id, 'inn': inn, 'inn_status': status}


async def _document_review(session, root, payload, *, check_version=True):
    document_id, status = payload.get('document_id'), payload.get('status')
    if status == 'verified' and not check_version:
        _require_confirmation(payload)
    company_id, document = await platform_pg_documents.lock_document(session, document_id)
    if check_version:
        await platform_pg_invoices._require_version(session, 'document', document_id, payload.get('expected_version'))
    t.require(status in ('verified', 'unverified', 'conflict'), 'invalid document status')
    reason = payload.get('reason')
    t.require(isinstance(reason, str) and reason.strip(), 'decision reason required')
    if status == 'verified':
        if check_version:
            _require_confirmation(payload)
        company = (await session.execute(text('SELECT inn,inn_status FROM companies WHERE id=:id'),
                                         {'id': company_id})).mappings().one()
        t.require(company['inn_status'] == 'verified' and payload.get('document_inn') == company['inn'],
                  'verified document requires matching verified company INN')
        t.require(await run_in_threadpool(core.document_file_intact, root, document), 'document missing or changed')
    await session.execute(text('UPDATE documents SET status=:status WHERE id=:id'),
                          {'id': document_id, 'status': status})
    await platform_pg_invoices._history(session, 'document', document_id, 'review', {
        'before': document['status'], 'status': status, 'document_inn': payload.get('document_inn'),
        'reason': reason, 'confirmation_kind': payload.get('confirmation_kind', 'unspecified'),
        'confirmation_source': payload.get('confirmation_source'),
    })
    return {'document_id': document_id, 'status': status}


async def _request_classification(session, payload, *, check_version=True):
    from platform_pg_import import _validate_request
    from platform_pg_messages import _message

    request_id = payload.get('request_id')
    t.require(type(request_id) is int, 'requests id required')
    t.require(-(2**63) <= request_id < 2**63, f'requests {request_id} not found')
    request = (await session.execute(text('SELECT message_id,data FROM requests WHERE id=:id FOR UPDATE'),
                                     {'id': request_id})).mappings().one_or_none()
    t.require(request is not None, f'requests {request_id} not found')
    if check_version:
        await platform_pg_invoices._require_version(session, 'request', request_id, payload.get('expected_version'))
    message = await _message(session, request['message_id'])
    before = json.loads(request['data'])
    kind, reason = payload.get('kind'), payload.get('reason')
    t.require(kind in t.REQUEST_KINDS, 'invalid request kind')
    t.require(isinstance(reason, str) and reason.strip(), 'decision reason required')
    after = {**before, 'kind': kind}
    for key in ('term_id', 'block_id'):
        if key in payload:
            if payload[key] is None:
                after.pop(key, None)
            else:
                after[key] = payload[key]
    await _validate_request(session, message, after)
    await session.execute(text('UPDATE requests SET data=:data WHERE id=:id'),
                          {'id': request_id, 'data': t.canonical(after)})
    await platform_pg_invoices._history(session, 'request', request_id, 'request_classification', {
        'before': before, 'after': after, 'reason': reason,
    })
    return {'request_id': request_id, 'kind': kind, 'data': after}


async def resolve_document_issue(session, root, payload, saved):
    from pathlib import Path
    import platform_pg_legacy_visibility as visibility
    import platform_pg_messages

    identifier = payload.get('issue_id')
    t.require(type(identifier) is int, 'history id required')
    t.require(-(2**63) <= identifier < 2**63, f'history {identifier} not found')
    issue = (await session.execute(text('SELECT entity,action,data FROM history WHERE id=:id'),
                                   {'id': identifier})).mappings().one_or_none()
    t.require(issue is not None, f'history {identifier} not found')
    t.require(issue['entity'] == 'document_issue' and issue['action'] == 'open', 'document issue not found')
    hidden = await visibility.excluded(session)
    t.require(hidden is None or identifier not in hidden['marked_history'], 'document issue not found')
    resolved_filter = await platform_pg_messages.legacy_history_filter(session, 'h.id')
    resolved_query = text("""
        SELECT EXISTS(SELECT 1 FROM history h WHERE h.entity='document_issue' AND h.entity_id=:id AND h.action='resolve' {predicate})
    """.replace('{predicate}', resolved_filter))
    t.require(not await session.scalar(resolved_query, {'id': identifier}), 'issue already resolved')
    reason = payload.get('reason')
    t.require(isinstance(reason, str) and reason.strip(), 'resolution reason required')
    data = json.loads(issue['data'])
    await platform_pg_messages._require_legacy_message(session, data['message_id'])
    company_id = payload.get('company_id', data.get('company_id'))
    t.require(type(company_id) is int, 'companies id required')
    t.require(-(2**63) <= company_id < 2**63, f'companies {company_id} not found')
    company = (await session.execute(text('SELECT * FROM companies WHERE id=:id FOR NO KEY UPDATE'),
                                     {'id': company_id})).mappings().one_or_none()
    t.require(company is not None, f'companies {company_id} not found')
    await session.execute(text('SELECT id FROM history WHERE id=:id FOR UPDATE'), {'id': identifier})
    t.require(not await session.scalar(resolved_query, {'id': identifier}), 'issue already resolved')
    classification = payload.get('classification', data.get('classification'))
    invoice_id = payload.get('invoice_id', data.get('invoice_id'))
    t.require(classification in ('company', 'invoice'), 'document classification required')
    if classification == 'invoice':
        t.require(await platform_pg_invoices._target_invoice_company(session, invoice_id) == company_id,
                  'invoice belongs to another company')
    else:
        t.require(invoice_id is None, 'company document cannot have invoice_id')

    document_id = payload.get('document_id')
    if document_id is not None:
        t.require(type(document_id) is int, 'documents id required')
        t.require(-(2**63) <= document_id < 2**63, f'documents {document_id} not found')
        doc = (await session.execute(text("""
            SELECT d.*,dc.classification,dc.invoice_id
            FROM documents d LEFT JOIN document_classification dc ON dc.document_id=d.id WHERE d.id=:id
        """), {'id': document_id})).mappings().one_or_none()
        t.require(doc is not None, f'documents {document_id} not found')
        t.require(doc['message_id'] == data['message_id'] and doc['company_id'] == company_id,
                  'document does not match issue')
        t.require(doc['classification'] == classification and doc['invoice_id'] == invoice_id,
                  'document classification mismatch')
    else:
        stored = t.safe(root, data['path']) if data.get('path') else None
        path = payload.get('path') or (str(stored) if stored is not None else None)
        t.require(isinstance(path, str) and path, 'available file or document_id required')
        source = Path(path).expanduser().resolve()
        use_stored = source == stored

        def read_file():
            if use_stored:
                t.require(source.is_file(), 'saved attachment missing or changed')
                content = source.read_bytes()
                t.require(t.sha(content) == data['sha256'], 'saved attachment missing or changed')
                return content
            t.require(source.is_file(), 'file is still unavailable')
            return source.read_bytes()

        content = await run_in_threadpool(read_file)
        document_id, doc = await _new_document(
            session, root, data['message_id'], company, data['name'], source.name, content,
            classification, invoice_id, saved,
        )

    t.require(await run_in_threadpool(core.document_file_intact, root, doc), 'document missing or changed')
    await platform_pg_invoices._history(session, 'document_issue', identifier, 'resolve', {
        'document_id': document_id, 'company_id': company_id, 'reason': reason,
    })
    return {'issue_id': identifier, 'document_id': document_id, 'status': 'resolved',
            'document_status': doc['status']}


async def _new_document(session, root, message_id, company, name, source_name, content, classification, invoice_id, saved):
    from platform_pg_document_upload import _save_tracked

    company_id = company['id']
    key = company['inn'] if company['inn_status'] == 'verified' else f'id-{company_id}'
    relative, sha = await _save_tracked(root, f'компании/{key}/документы', source_name, content, saved)
    document_id = await session.scalar(text("""
        INSERT INTO documents(message_id,company_id,name,path,sha256)
        VALUES (:message,:company,:name,:path,:sha) RETURNING id
    """), {'message': message_id, 'company': company_id, 'name': name, 'path': relative, 'sha': sha})
    await session.execute(text("""
        INSERT INTO document_classification(document_id,classification,invoice_id)
        VALUES (:id,:classification,:invoice)
    """), {'id': document_id, 'classification': classification, 'invoice': invoice_id})
    await platform_pg_invoices._history(session, 'document', document_id, 'classification', {
        'classification': classification, 'invoice_id': invoice_id,
    })
    return document_id, {'path': relative, 'sha256': sha, 'status': 'unverified'}


async def register_document(session, root, payload, saved):
    from pathlib import Path

    from platform_pg_document_upload import _save_tracked
    from platform_pg_messages import _message

    message = await _message(session, payload.get('message_id'))
    company_id, raw_path, name = (payload.get(key) for key in ('company_id', 'path', 'name'))
    classification, invoice_id = payload.get('classification'), payload.get('invoice_id')
    t.require(classification in ('company', 'invoice'), 'document classification required')
    if classification == 'invoice':
        invoice_company = await platform_pg_invoices._target_invoice_company(session, invoice_id)
        t.require(type(company_id) is int and invoice_company == company_id, 'invoice belongs to another company')
    else:
        t.require(invoice_id is None, 'company document cannot have invoice_id')
    t.require(raw_path is None or isinstance(raw_path, str) and raw_path.strip(), 'invalid document path')
    t.require(name is None or isinstance(name, str) and name.strip(), 'invalid document name')
    company = None
    if company_id is not None:
        t.require(type(company_id) is int, 'companies id required')
        t.require(-(2**63) <= company_id < 2**63, f'companies {company_id} not found')
        company = (await session.execute(text('SELECT * FROM companies WHERE id=:id FOR NO KEY UPDATE'),
                                         {'id': company_id})).mappings().one_or_none()
        t.require(company is not None, f'companies {company_id} not found')
    source = Path(raw_path).expanduser().resolve() if raw_path else None

    def read_available():
        try:
            return source.read_bytes() if source is not None and source.is_file() else None
        except OSError:
            return None

    content = await run_in_threadpool(read_available)
    if content is not None and company is not None:
        identifier, document = await _new_document(
            session, root, message['id'], company, source.name, source.name, content, classification,
            invoice_id, saved,
        )
        return {'document_id': identifier, 'path': document['path'], 'status': document['status']}

    title = name or (source.name if source else None)
    t.require(title, 'document name required')
    relative = digest = None
    available = content is not None
    if available:
        relative, digest = await _save_tracked(root, f"дни/{message['date']}/реквизиты", source.name, content, saved)
    issue = {
        'message_id': message['id'], 'company_id': company_id, 'name': title, 'original_path': raw_path,
        'path': relative, 'sha256': digest, 'file_available': available, 'classification': classification,
        'invoice_id': invoice_id, 'reason': 'company_unresolved' if available else 'file_unavailable',
        'reasons': (['file_unavailable'] if not available else []) + (['company_unresolved'] if company is None else []),
    }
    issue_id = await session.scalar(text("""
        INSERT INTO history(entity,entity_id,action,data,at)
        VALUES ('document_issue',NULL,'open',:data,:at) RETURNING id
    """), {'data': t.canonical(issue), 'at': t.now()})
    return {'document_issue_id': issue_id, 'status': 'review', 'file_saved': available, 'reason': issue['reason']}
