"""CAS and ownership for the conservative existing-invoice adapter."""
import json
from sqlalchemy import text
import platform_pg_entity_versions
import platform_pg_positions as positions
from tests.test_pg_sources_v1 import SourcePostgresTests


class ExistingInvoiceTests(SourcePostgresTests):
    async def test_existing_invoice_cas_ownership_and_legacy_safety(self):
        async with self.sessions.begin() as session:
            chat = await session.scalar(text("INSERT INTO chats(name) VALUES ('invoice adapter') RETURNING id"))
            company = await session.scalar(text("INSERT INTO companies(name,inn_status) VALUES ('synthetic','missing') RETURNING id"))
            other = await session.scalar(text("INSERT INTO companies(name,inn_status) VALUES ('other','missing') RETURNING id"))
            message = await session.scalar(text("INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at) VALUES (:chat,'2026-11-20',1,'','invoice-test',:sha,'test') RETURNING id"), {'chat': chat, 'sha': '0'*64})
            data = {'number': 'SYN-1', 'amount': '100.00', 'subject': 'Тест'}
            invoice = await session.scalar(text("INSERT INTO invoices(company_id,message_id,data,created_at) VALUES (:company,:message,:data,'test') RETURNING id"),
                {'company': company, 'message': message, 'data': json.dumps(data)})
            revision = await platform_pg_entity_versions.entity_version(session, 'invoice', invoice)
        dto = {'existing_id': invoice, 'expected_version': revision, 'number': 'SYN-1', 'date': None, 'due_date': None,
               'amount': '100.00', 'currency': None, 'subject': 'Тест', 'vat': None, 'description': None, 'link_reason': 'сверено'}
        async with self.sessions.begin() as session:
            self.assertEqual(await positions._lock_existing_invoice(session, dto, company), invoice)
        for variant, selected_company, error in (
            ({**dto, 'existing_id': invoice + 100}, company, ValueError),
            (dto, other, ValueError),
            ({**dto, 'expected_version': None}, company, ValueError),
            ({**dto, 'expected_version': '0'*64}, company, positions.PositionConflict),
            ({**dto, 'number': 'SYN-2'}, company, ValueError),
            ({**dto, 'amount': '100.0'}, company, ValueError),
        ):
            with self.subTest(variant=variant, company=selected_company), self.assertRaises(error):
                async with self.sessions.begin() as session:
                    await positions._lock_existing_invoice(session, variant, selected_company)
        async with self.sessions.begin() as session:
            offer = await session.scalar(text('INSERT INTO offers(company_id,message_id) VALUES (:company,:message) RETURNING id'), {'company': company, 'message': message})
            await session.execute(text("INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (:offer,:invoice,'legacy')"), {'offer': offer, 'invoice': invoice})
        async with self.sessions.begin() as session:
            self.assertEqual(await positions._lock_existing_invoice(session, dto, company), invoice)
