"""Read-only pricing and company VAT projections on PostgreSQL."""
import json

from sqlalchemy import text

import web_core


async def price_info(session, term_id, term):
    row = (await session.execute(text("""
        SELECT price.id, price.markup, price.reason, event.data AS event_data, fields.data AS fields_data
        FROM (SELECT CAST(:term_id AS BIGINT) AS term_id) target
        LEFT JOIN LATERAL (
            SELECT id, markup, reason FROM pricing WHERE term_id=target.term_id
              AND NOT EXISTS (SELECT 1 FROM s1_position p WHERE p.term_id=target.term_id
                              AND p.snapshot::jsonb -> 'card' -> 'terms' -> 'markup_pp' = 'null'::jsonb)
            ORDER BY id DESC LIMIT 1
        ) price ON true
        LEFT JOIN LATERAL (
            SELECT data FROM history
            WHERE entity='pricing' AND entity_id=price.id AND action='set'
            ORDER BY id DESC LIMIT 1
        ) event ON true
        LEFT JOIN LATERAL (
            SELECT data FROM history
            WHERE entity='client_fields' AND entity_id=target.term_id AND action='edit'
            ORDER BY id DESC LIMIT 1
        ) fields ON true
    """), {'term_id': term_id})).mappings().one()
    fields = json.loads(row['fields_data'])['after'] if row['fields_data'] is not None else {}
    return web_core.price_projection(row if row['id'] is not None else None, row['event_data'], term, fields)


async def company_vat(session, company_id):
    rows = (await session.execute(text("""
        SELECT recorded.id, recorded.value, recorded.source, recorded.date, recorded.status,
               manual.data AS override_data,
               EXISTS (
                   SELECT 1 FROM history h JOIN company_vat v ON v.id=h.entity_id
                   WHERE h.entity='company_vat' AND h.action='record' AND v.company_id=target.company_id
                     AND h.id>COALESCE(manual.id, 0)
               ) AS later
        FROM (SELECT CAST(:company_id AS BIGINT) AS company_id) target
        LEFT JOIN LATERAL (
            SELECT id, data FROM history
            WHERE entity='company' AND entity_id=target.company_id AND action='manual_vat'
            ORDER BY id DESC LIMIT 1
        ) manual ON true
        LEFT JOIN company_vat recorded ON recorded.company_id=target.company_id
        ORDER BY recorded.id
    """), {'company_id': company_id})).mappings().all()
    values = [{key: row[key] for key in ('value', 'source', 'date', 'status')}
              for row in rows if row['id'] is not None]
    return web_core.company_vat_projection(values, rows[0]['override_data'], rows[0]['later'])
