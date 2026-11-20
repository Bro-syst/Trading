"""Recipient decisions use the same registry snapshot as the SQLite planner."""
from sqlalchemy import text

import trading as t


async def apply_decisions(session, chat_id, day, reasons, exclude_block=None):
    decisions = (await session.execute(text("""
        SELECT term_id,risk,state_hash FROM risk_decisions WHERE chat_id=:chat AND date=:day
    """), {'chat': chat_id, 'day': day})).mappings().all()
    if not decisions:
        return reasons
    fingerprint = await context_hash(session, exclude_block)
    approved = {(row['term_id'], row['risk']) for row in decisions
                if row['state_hash'] == fingerprint}
    return {
        term_id: [risk for risk in risks if
                  (term_id, risk) not in approved or not t.plan_risk_overridable(risk)]
        for term_id, risks in reasons.items()
    }


async def context_hash(session, exclude_block=None):
    tables = {
        'messages': 'id',
        'companies': 'id',
        'offers': 'id',
        'terms': 'id',
        'requests': 'id',
        'documents': 'id',
        'pricing': 'id',
        'company_vat': 'id',
        'corrections': 'id',
        'invoices': 'id',
        'invoice_offers': 'offer_id',
        'document_classification': 'document_id',
    }
    state = {}
    for table, order in tables.items():
        state[table] = [list(row) for row in
                        await session.execute(text(f'SELECT * FROM {table} ORDER BY {order}'))]
    state['sends'] = [list(row) for row in await session.execute(text(
        'SELECT * FROM sends WHERE block_id IS DISTINCT FROM :excluded ORDER BY id'
    ), {'excluded': exclude_block})]
    state['document_issues'] = [list(row) for row in await session.execute(text(
        "SELECT * FROM history WHERE entity='document_issue' ORDER BY id"
    ))]
    return t.sha(t.canonical(state).encode())


async def approve(session, root, payload):
    from platform_pg_chats import _chat
    from platform_pg_risks import reasons

    chat, day, term, reason = (payload.get(key) for key in ('chat_id', 'date', 'term_id', 'reason'))
    t.require(isinstance(reason, str) and reason.strip(), 'decision reason required')
    await _chat(session, chat, lock=True)
    fingerprint = await context_hash(session)
    projected = await apply_decisions(session, chat, day, await reasons(session, root, chat, day))
    t.require(isinstance(term, (int, float)) and term in projected, 'term not in plan')
    risk = next(iter(projected[term]), 'ok')
    t.require(risk.endswith('_review') and risk not in (
        'identity_review', 'terms_review', 'message_versions_review', 'unrendered_fields_review',
        'invalid_field_provenance_review',
    ), 'this reason cannot be overridden')
    t.require(await context_hash(session) == fingerprint, 'plan changed; review again')
    data = {'chat_id': chat, 'date': day, 'term_id': int(term), 'risk': risk,
            'state_hash': fingerprint, 'reason': reason}
    identifier = await session.scalar(text("""
        INSERT INTO risk_decisions(chat_id,date,term_id,risk,state_hash,reason,at)
        VALUES (:chat_id,:date,:term_id,:risk,:state_hash,:reason,:at) RETURNING id
    """), {**data, 'at': t.now()})
    await session.execute(text("""
        INSERT INTO history(entity,entity_id,action,data,at)
        VALUES ('risk_decision',:id,'approve',:data,:at)
    """), {'id': identifier, 'data': t.canonical({**data, 'term_id': term}), 'at': t.now()})
    return {'decision_id': identifier, 'risk': risk, 'state_hash': fingerprint}
