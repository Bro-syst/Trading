"""Read inactive PostgreSQL offer versions without preparing transmission tasks."""
from sqlalchemy import text

import platform_pg_invoices
import platform_pg_offer_fields
import trading as t
import web_core as core


async def withdrawn_offers(session, day):
    t.valid_date(day)
    rows = (await session.execute(text("""
        SELECT t.id AS term_id,t.data,t.active,t.previous_id,c.id AS company_id,c.name,c.inn,c.inn_status,
               m.id AS message_id,m.date,m.chat_id,ch.name AS source_chat
        FROM terms t JOIN offers o ON o.id=t.offer_id
        JOIN companies c ON c.id=o.company_id JOIN messages m ON m.id=o.message_id
        JOIN chats ch ON ch.id=m.chat_id
        WHERE t.active=0 AND m.date=:day ORDER BY c.name COLLATE "C",t.id
    """), {'day': day})).mappings().all()
    result = []
    for row in rows:
        value = dict(row)
        term_id, company_id = value['term_id'], value['company_id']
        value['invoice'] = await platform_pg_invoices.invoice_for_term(session, term_id)
        revision = (await session.execute(text("""
            SELECT NOT EXISTS (SELECT 1 FROM terms WHERE previous_id=:id) AS reopenable,
                   (SELECT MAX(id) FROM history WHERE entity='term' AND entity_id=:id) AS term_revision
        """), {'id': term_id})).mappings().one()
        value.update(revision)
        value['card_revisions'] = [list(item) for item in (await session.execute(text("""
            SELECT entity,MAX(id) FROM history WHERE entity_id=:id
              AND entity IN ('client_fields','public_text','client_comment','offer_review')
            GROUP BY entity ORDER BY entity COLLATE "C"
        """), {'id': term_id})).all()]
        value['pricing'] = [dict(item) for item in (await session.execute(text("""
            SELECT id,term_id,markup,reason,recorded_at FROM pricing WHERE term_id=:id ORDER BY id
        """), {'id': term_id})).mappings()]
        value['company_vat'] = await platform_pg_offer_fields.company_vat(session, company_id)
        value['documents'] = [dict(item) for item in (await session.execute(text("""
            SELECT id,message_id,company_id,name,path,sha256,status
            FROM documents WHERE company_id=:id ORDER BY id
        """), {'id': company_id})).mappings()]
        value['document_classifications'] = [dict(item) for item in (await session.execute(text("""
            SELECT dc.document_id,dc.classification,dc.invoice_id FROM document_classification dc
            JOIN documents d ON d.id=dc.document_id WHERE d.company_id=:id ORDER BY dc.document_id
        """), {'id': company_id})).mappings()]
        result.append(core.withdrawn_card_projection(value, day))
    return {'items': result}
