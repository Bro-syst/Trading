"""Historical lossless comparisons using a disposable PostgreSQL schema."""
import json
import unittest
from unittest.mock import patch
from sqlalchemy import text
from tests.test_pg_sources_v1 import SourcePostgresTests
import platform_pg_prior_card as prior
import platform_pg_sources_v1 as sources
import platform_pg_api
from tests.test_pg_v3_route import request


class PriorCardTests(SourcePostgresTests):
    async def test_old_rows_lossless_and_cursor(self):
        async with self.sessions.begin() as session:
            chat = await session.scalar(text("INSERT INTO chats(name) VALUES ('prior synthetic') RETURNING id"))
            other = await session.scalar(text("INSERT INTO chats(name) VALUES ('other synthetic') RETURNING id"))
            ids = []
            for index, owner in enumerate((chat, chat, other)):
                company = await session.scalar(text("INSERT INTO companies(name,inn,inn_status) VALUES (:name,:inn,'unverified') RETURNING id"),
                    {'name': 'Поиск ' + 'Ж'*10000, 'inn': ' malformed '})
                message = await session.scalar(text('''INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                    VALUES (:chat,'2026-11-20',1,'',:path,:hash,'test') RETURNING id'''),
                    {'chat': owner, 'path': f'synthetic-{index}', 'hash': '0'*64})
                offer = await session.scalar(text('INSERT INTO offers(company_id,message_id) VALUES (:company,:message) RETURNING id'),
                    {'company': company, 'message': message})
                term = await session.scalar(text('INSERT INTO terms(offer_id,data,active) VALUES (:offer,:data,:active) RETURNING id'),
                    {'offer': offer, 'data': json.dumps({'category': '', 'rate': '1E+3'}), 'active': 0 if index == 0 else 1})
                ids.append(term)
                if index == 0:
                    invoice = await session.scalar(text('''INSERT INTO invoices(company_id,message_id,data,created_at)
                        VALUES (:company,:message,:data,'test') RETURNING id'''), {'company': company, 'message': message,
                            'data': json.dumps({'number': 'N' * 12000, 'subject': ''})})
                    await session.execute(text("INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (:offer,:invoice,'test')"),
                        {'offer': offer, 'invoice': invoice})
        async with self.sessions() as session:
            result = await prior.find(session, {'schema_version': 3, 'chat_id': chat, 'filter': {'kind': 'by_term', 'term_id': ids[0]}})
            item = result['items'][0]
            self.assertEqual((item['state'], item['inn'], item['inn_status'], item['source_rate'], item['source_rate_status']),
                             ('inactive', ' malformed ', 'invalid_format', '1E+3', 'valid'))
            self.assertEqual(item['invoice_number'], 'N' * 12000)
            self.assertEqual(item['subject'], '')
            self.assertEqual(item['company_name'], 'Поиск ' + 'Ж'*10000)
            self.assertEqual((await prior.find(session, {'schema_version': 3, 'chat_id': other, 'filter': {'kind': 'by_term', 'term_id': ids[0]}}))['items'], [])
            query = {'schema_version': 3, 'chat_id': chat, 'filter': {'kind': 'by_text', 'from': '2026-11-01',
                     'to': '2026-11-30', 'q': 'ПОИСК', 'cursor': None, 'limit': 1}}
            page = await prior.find(session, query)
            self.assertEqual(page['items'][0]['ref']['term_id'], ids[1])
            query['filter']['cursor'] = page['next_cursor']
            page2 = await prior.find(session, query)
            self.assertEqual(page2['items'][0]['ref']['term_id'], ids[0])
            query['filter']['q'] = 'other'
            with self.assertRaises(ValueError): await prior.find(session, query)
        async with self.sessions.begin() as session:
            await session.execute(text('UPDATE terms SET active=1 WHERE id=:id'), {'id': ids[0]})
        async with self.sessions() as session:
            changed = await prior.find(session, {'schema_version': 3, 'chat_id': chat, 'filter': {'kind': 'by_term', 'term_id': ids[0]}})
            self.assertNotEqual(changed['items'][0]['revision'], item['revision'])

    async def test_single_large_result_is_explicit_error(self):
        async with self.sessions.begin() as session:
            chat = await session.scalar(text("INSERT INTO chats(name) VALUES ('huge synthetic') RETURNING id"))
            company = await session.scalar(text("INSERT INTO companies(name,inn_status) VALUES (:name,'missing') RETURNING id"), {'name': 'x' * 1000001})
            message = await session.scalar(text("INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at) VALUES (:chat,'2026-11-20',1,'','huge',:sha,'test') RETURNING id"), {'chat': chat, 'sha':'0'*64})
            offer = await session.scalar(text('INSERT INTO offers(company_id,message_id) VALUES (:company,:message) RETURNING id'), {'company': company, 'message': message})
            term = await session.scalar(text("INSERT INTO terms(offer_id,data) VALUES (:offer,'{}') RETURNING id"), {'offer': offer})
        async with self.sessions() as session:
            with self.assertRaises(sources.ResultTooLarge):
                await prior.find(session, {'schema_version': 3, 'chat_id': chat, 'filter': {'kind': 'by_term', 'term_id': term}})
        with patch('agent_api.authorize', return_value=True):
            app = platform_pg_api.create_app(self.sessions, source_root=self.root)
            status, response = await request(app, 'prior-card-find', {'schema_version': 3, 'chat_id': chat, 'filter': {'kind': 'by_term', 'term_id': term}})
            self.assertEqual((status, response['schema_version'], response['error']['code']), (422, 3, 'result_too_large'))
