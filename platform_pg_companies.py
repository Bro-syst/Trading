"""Operations for the PostgreSQL company registry."""
from sqlalchemy import text

import trading


async def directory(session, query):
    """Return the first 100 matching companies in SQLite name/ID order."""
    query = query.strip().casefold()
    statement = 'SELECT id, name, inn, inn_status FROM companies ORDER BY name COLLATE "C", id'
    if not query:
        rows = (await session.execute(text(statement + ' LIMIT 100'))).mappings()
        return [dict(company) for company in rows]

    # PostgreSQL lower() cannot replace Python's Unicode casefold() for this contract.
    result = await session.stream(text(statement))
    matched = []
    try:
        async for company in result.mappings():
            if query in company['name'].casefold() or query in (company['inn'] or '').casefold():
                matched.append(dict(company))
                if len(matched) == 100:
                    break
    finally:
        await result.close()
    return matched


async def lock_verified_identities(session, inns):
    # Different source messages may import the same set in different orders.
    # Lock every identity before inserting any offers, without reordering the payload.
    for inn in sorted(set(inns)):
        await session.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))'),
                              {'key': 'company-verified:' + inn})


async def create(session, payload, *, record_create=True):
    """Create a company or reuse its confirmed identity in the current transaction."""
    company, inn, status = trading.company_create_identity(payload)
    values = {'name': company['name'], 'inn': inn, 'inn_status': status}
    statement = 'INSERT INTO companies(name, inn, inn_status) VALUES (:name,:inn,:inn_status)'
    if status == 'verified':
        statement += " ON CONFLICT (inn) WHERE inn_status='verified' DO NOTHING"
    while True:
        company_id = (await session.execute(text(statement + ' RETURNING id'), values)).scalar_one_or_none()
        existing = company_id is None
        if not existing:
            break
        # Card edits lock and may demote this company. Recheck the verified
        # predicate after waiting, and retry the insert if the identity was freed.
        company_id = (await session.execute(text("""
            SELECT id FROM companies WHERE inn=:inn AND inn_status='verified' FOR SHARE
        """), {'inn': inn})).scalar_one_or_none()
        if company_id is not None:
            break
    if record_create and not existing:
        await _history(session, company_id, 'create', {**values, 'source': payload.get('source')})
    if status == 'verified':
        source = company['confirmation_source']
        await _history(session, company_id, 'identity_decision', {
            'inn': inn, 'inn_status': status, 'confirmation_kind': company['confirmation_kind'],
            'confirmation_source': source, 'reason': source,
        })
    return {'company_id': company_id, 'existing': existing}


async def _history(session, company_id, action, data):
    await session.execute(text("""
        INSERT INTO history(entity,entity_id,action,data,at) VALUES ('company',:id,:action,:data,:at)
    """), {'id': company_id, 'action': action, 'data': trading.canonical(data), 'at': trading.now()})
