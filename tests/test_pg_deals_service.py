import asyncio
from datetime import datetime
import os
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

import platform_pg_chats as chats
import platform_pg_deal_source as source
import platform_pg_deals as deals
import platform_pg_migrate as migrate


@unittest.skipUnless(os.getenv('PG_SLICE_TEST_URL'), 'requires isolated PostgreSQL')
class DealService(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.schema = 'deal_test_' + uuid4().hex
        url = make_url(os.environ['PG_SLICE_TEST_URL'])
        self.admin = create_async_engine(url)
        async with self.admin.begin() as db:
            await db.execute(text(f'CREATE SCHEMA {self.schema}'))
        self.engine = create_async_engine(url, connect_args={'server_settings': {'search_path': self.schema}})
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        await migrate.migrate(self.engine)
        async with self.sessions.begin() as db:
            await db.execute(text("INSERT INTO chats(name) VALUES ('source'),('executor')"))
            await db.execute(text("INSERT INTO companies(name,inn_status) VALUES ('company','missing')"))
            await db.execute(text("INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at) VALUES (1,'2026-11-20',1,'text','x','hash','2026-11-20')"))
            await db.execute(text("INSERT INTO offers(company_id,message_id) VALUES (1,1)"))
            await db.execute(text("INSERT INTO terms(offer_id,data) VALUES (1,'{\"rate\":\"2\",\"rate_unit\":\"%\"}')"))
        self.tmp = tempfile.TemporaryDirectory()
        self.actor = {'id': str(uuid4()), 'name': 'tester'}

    async def asyncTearDown(self):
        self.tmp.cleanup()
        await self.engine.dispose()
        async with self.admin.begin() as db:
            await db.execute(text(f'DROP SCHEMA {self.schema} CASCADE'))
        await self.admin.dispose()

    async def test_concurrent_create_and_conflicts(self):
        import asyncio
        async with self.sessions() as db:
            src = await source.read(db, 1)
        payload = {'operation_id': str(uuid4()), 'term_id': 1, 'source_version': src['version'], 'accept_inactive': False,
                   'snapshot_amount_from_source': False, 'fields': {'executor_chat_id': 2, 'payer': None, 'amount': None,
                   'currency': None, 'source_percent': None, 'sale_percent': None, 'comment': None,
                   'next_action': {'text': None, 'due_date': None, 'party': None}}}
        async def create():
            async with self.sessions.begin() as db:
                return await deals.create(db, payload, self.actor)
        first, second = await asyncio.gather(create(), create())
        self.assertEqual(first['item']['id'], second['item']['id'])
        self.assertEqual(sorted((first['duplicate'], second['duplicate'])), [False, True])
        changed = {**payload, 'accept_inactive': True}
        with self.assertRaises(deals.DealError) as error:
            async with self.sessions.begin() as db: await deals.create(db, changed, self.actor)
        self.assertEqual(error.exception.code, 'deal_operation_conflict')
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE terms SET data='{\"rate\":\"4\",\"rate_unit\":\"%\"}' WHERE id=1"))
        with self.assertRaises(deals.DealError) as error:
            async with self.sessions.begin() as db:
                await deals.create(db, {**payload, 'operation_id': str(uuid4())}, self.actor)
        self.assertEqual(error.exception.code, 'deal_stale')
        async with self.sessions.begin() as db:
            repeat = await deals.create(db, payload, self.actor)
        self.assertTrue(repeat['duplicate'])
        self.assertEqual(repeat['item']['offer']['source_rate']['value'], '2')

    async def test_executor_visibility_serializes_create_and_edit(self):
        async with self.sessions() as db:
            src = await source.read(db, 1)
        fields = {'executor_chat_id': 2, 'payer': None, 'amount': None,
                  'currency': None, 'source_percent': None, 'sale_percent': None, 'comment': None,
                  'next_action': {'text': None, 'due_date': None, 'party': None}}
        payload = {'operation_id': str(uuid4()), 'term_id': 1, 'source_version': src['version'],
                   'accept_inactive': False, 'snapshot_amount_from_source': False, 'fields': fields}

        async def wait_blocked(pid):
            async with self.sessions() as observer:
                for _ in range(200):
                    blocked = (await observer.execute(text('SELECT cardinality(pg_blocking_pids(:pid)) > 0'), {'pid': pid})).scalar_one()
                    if blocked:
                        return
                    await asyncio.sleep(.01)
            self.fail('transaction did not wait for the chat lock')

        for action in ('create', 'edit'):
            for first in ('hide', 'deal'):
                with self.subTest(action=action, first=first):
                    async with self.sessions.begin() as db:
                        await chats.set_visibility(db, {'chat_id': 2, 'hidden': False})
                        initial = await deals.create(db, {**payload, 'operation_id': str(uuid4()),
                                                           'fields': {**fields, 'executor_chat_id': 1}}, self.actor)
                    async def write_deal(db):
                        if action == 'create':
                            return await deals.create(db, {**payload, 'operation_id': str(uuid4())}, self.actor)
                        item = initial['item']
                        return await deals.edit(db, item['id'], {'version': item['version'],
                                                 'fields': {'executor_chat_id': 2}}, self.actor)
                    async def hide(db):
                        return await chats.set_visibility(db, {'chat_id': 2, 'hidden': True})
                    async with self.sessions() as holder, self.sessions() as waiter:
                        async with holder.begin():
                            await (hide(holder) if first == 'hide' else write_deal(holder))
                            pid = (await waiter.execute(text('SELECT pg_backend_pid()'))).scalar_one()
                            async def waiting_write():
                                try:
                                    result = await (write_deal(waiter) if first == 'hide' else hide(waiter))
                                    await waiter.commit()
                                    return result
                                except BaseException:
                                    await waiter.rollback()
                                    raise
                            task = asyncio.create_task(waiting_write())
                            try:
                                await wait_blocked(pid)
                            except BaseException:
                                task.cancel()
                                await asyncio.gather(task, return_exceptions=True)
                                raise
                        if first == 'hide':
                            with self.assertRaises(deals.DealError) as error:
                                await task
                            self.assertEqual(error.exception.code, 'deal_executor_hidden')
                        else:
                            await task
                    if action == 'edit' and first == 'deal':
                        # Keeping the now-hidden executor is still permitted.
                        async with self.sessions.begin() as db:
                            current = (await deals.detail(db, initial['item']['id']))['item']
                            unchanged = await deals.edit(db, initial['item']['id'],
                                {'version': current['version'], 'fields': {'executor_chat_id': 2, 'payer': 'updated'}}, self.actor)
                            self.assertEqual(unchanged['item']['executor']['id'], 2)

    async def test_archive_restore_and_list_filters(self):
        async with self.sessions() as db: src = await source.read(db, 1)
        payload = {'operation_id': str(uuid4()), 'term_id': 1, 'source_version': src['version'], 'accept_inactive': False,
                   'snapshot_amount_from_source': False, 'fields': {'executor_chat_id': 2, 'payer': 'Example payer', 'amount': None,
                   'currency': None, 'source_percent': None, 'sale_percent': None, 'comment': None,
                   'next_action': {'text': None, 'due_date': '2026-11-20', 'party': None}}}
        async with self.sessions.begin() as db: item = (await deals.create(db, payload, self.actor))['item']
        async with self.sessions() as db:
            rows = await deals.list_deals(db, {'view':'work', 'local_date':'2026-11-21', 'time_zone':'Europe/Podgorica',
                        'payer':'payer', 'company':'COMP', 'term_id':'1', 'source_chat_id':'1', 'executor_chat_id':'2',
                        'opened_from':'2020-01-01', 'opened_to':'2099-12-31'})
            self.assertEqual(rows['groups']['overdue'], 1)
        async with self.sessions.begin() as db:
            item = (await deals.change_status(db, item['id'], {'version':item['version'], 'command':'archive','reason':None,'confirmed':True}, self.actor))['item']
        async with self.sessions() as db:
            archive = await deals.list_deals(db, {'view':'archive'})
            self.assertEqual(archive['archived_unfinished'], 1)
            self.assertEqual((await deals.list_deals(db, {}))['total'], 0)
        with self.assertRaises(deals.DealError) as error:
            async with self.sessions.begin() as db:
                await deals.edit(db, item['id'], {'version':item['version'], 'fields':{'payer':'changed'}}, self.actor)
        self.assertEqual(error.exception.code, 'deal_transition_invalid')
        async with self.sessions.begin() as db:
            item = (await deals.change_status(db, item['id'], {'version':item['version'], 'command':'unarchive','reason':None,'confirmed':False}, self.actor))['item']
        async with self.sessions.begin() as db:
            unchanged = (await deals.edit(db, item['id'], {'version':item['version'], 'fields':{'executor_chat_id':2}}, self.actor))['item']
        self.assertEqual(unchanged['version'], item['version'])
        async with self.sessions.begin() as db:
            item = (await deals.change_status(db, item['id'], {'version':item['version'], 'command':'cancel','reason':None,'confirmed':True}, self.actor))['item']
        for fields in ({'executor_chat_id':1}, {'next_action':{'text':'call','due_date':None,'party':None}}):
            with self.subTest(fields=fields), self.assertRaises(deals.DealError) as error:
                async with self.sessions.begin() as db:
                    await deals.edit(db, item['id'], {'version':item['version'], 'fields':fields}, self.actor)
            self.assertEqual(error.exception.code, 'deal_transition_invalid')
        async with self.sessions.begin() as db:
            item = (await deals.change_status(db, item['id'], {'version':item['version'], 'command':'restore_cancelled','reason':'error','confirmed':False}, self.actor))['item']
        self.assertEqual(item['status'], 'created'); self.assertIsNone(item['next_action']['due_date'])

    async def test_decimal_dto_ascii_and_negative_zero(self):
        for value in ('١٢', '１２', '1.٢'):
            with self.subTest(value=value), self.assertRaises(deals.DealError) as error:
                deals.decimal(value)
            self.assertEqual(error.exception.code, 'deal_validation')
            self.assertIsNone(source._decimal(value))
        self.assertEqual(deals.decimal('-0.000', amount=True), '0.000')
        self.assertEqual(source._decimal('-0.000', nonnegative=True), '0.000')
        self.assertEqual(deals.decimal('-0.000'), '-0.000')
        with self.assertRaises(deals.DealError):
            deals.decimal('-0.001', amount=True)
        self.assertIsNone(source._decimal('-0.001', nonnegative=True))

    async def test_period_boundaries_across_dst_and_validation(self):
        async with self.sessions() as db:
            src = await source.read(db, 1)
        payload = {'operation_id': str(uuid4()), 'term_id': 1, 'source_version': src['version'],
                   'accept_inactive': False, 'snapshot_amount_from_source': False,
                   'fields': {'executor_chat_id': 2, 'payer': None, 'amount': None, 'currency': None,
                              'source_percent': None, 'sale_percent': None, 'comment': None,
                              'next_action': {'text': None, 'due_date': None, 'party': None}}}
        ids = []
        for _ in range(4):
            async with self.sessions.begin() as db:
                item = (await deals.create(db, {**payload, 'operation_id': str(uuid4())}, self.actor))['item']
                item = (await deals.change_status(db, item['id'], {'version': item['version'],
                        'command': 'cancel', 'reason': None, 'confirmed': True}, self.actor))['item']
                ids.append(item['id'])
        # The local day has 23 hours in spring and 25 in autumn. Exercise both
        # sides of midnight for both timestamp filters, including exact bounds.
        for day, instants in (
            ('2026-03-08', ('2026-03-08T04:59:59.999999+00:00', '2026-03-08T05:00:00+00:00',
                            '2026-03-09T03:59:59.999999+00:00', '2026-03-09T04:00:00+00:00')),
            ('2026-11-01', ('2026-11-01T03:59:59.999999+00:00', '2026-11-01T04:00:00+00:00',
                            '2026-11-02T04:59:59.999999+00:00', '2026-11-02T05:00:00+00:00')),
        ):
            async with self.sessions.begin() as db:
                for deal_id, instant in zip(ids, instants):
                    await db.execute(text('UPDATE deals SET created_at=CAST(:at AS timestamptz), '
                                          'closed_at=CAST(:at AS timestamptz) WHERE id=:id'),
                                     {'id': deal_id, 'at': datetime.fromisoformat(instant)})
            for prefix in ('opened', 'closed'):
                with self.subTest(day=day, prefix=prefix):
                    async with self.sessions() as db:
                        result = await deals.list_deals(db, {'view': 'closed', 'local_date': day,
                            'time_zone': 'America/New_York', prefix + '_from': day, prefix + '_to': day})
                    self.assertEqual({row['id'] for row in result['items']}, set(ids[1:3]))
                    self.assertEqual(result['total'], 2)
        async with self.sessions() as db:
            page = await deals.list_deals(db, {'view': 'closed', 'offset': '99999999999999999999'})
        self.assertEqual(page['items'], [])
        self.assertEqual(page['total'], 4)
        invalid = ({'local_date': '2026-03-08'}, {'time_zone': 'UTC'},
                   {'local_date': '2026-03-08', 'time_zone': 'Not/AZone'},
                   {'local_date': '20260308', 'time_zone': 'UTC'},
                   {'opened_from': '2026-03-09', 'opened_to': '2026-03-08'},
                   {'closed_from': '2026-02-30'}, {'status': 'unknown'},
                   {'limit': '0'}, {'offset': '-1'}, {'deal_id': '9007199254740992'},
                   {'payer': 'x' * 501}, {'unexpected': 'x'})
        for query in invalid:
            with self.subTest(query=query), self.assertRaises(deals.DealError) as error:
                async with self.sessions() as db:
                    await deals.list_deals(db, query)
            self.assertEqual((error.exception.status, error.exception.code), (400, 'deal_validation'))

    async def test_cyrillic_casefold_for_payer_and_company(self):
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE companies SET name='МОСКОВСКАЯ КОМПАНИЯ' WHERE id=1"))
        async with self.sessions() as db: src = await source.read(db, 1)
        payload = {'operation_id': str(uuid4()), 'term_id': 1, 'source_version': src['version'], 'accept_inactive': False,
                   'snapshot_amount_from_source': False, 'fields': {'executor_chat_id': 2, 'payer': 'ПЛАТЕЛЬЩИК', 'amount': None,
                   'currency': None, 'source_percent': None, 'sale_percent': None, 'comment': None,
                   'next_action': {'text': None, 'due_date': None, 'party': None}}}
        async with self.sessions.begin() as db: await deals.create(db, payload, self.actor)
        async with self.sessions() as db:
            result = await deals.list_deals(db, {'payer':'плательщик', 'company':'московская'})
        self.assertEqual(result['total'], 1)
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE deals SET state=jsonb_set(state, '{payer}', '\"Straße\"')"))
        async with self.sessions() as db:
            page = await deals.list_deals(db, {'payer':'STRASSE', 'limit':'1', 'offset':'1'})
        self.assertEqual(page['total'], 1)
        self.assertEqual(page['items'], [])
        self.assertEqual(page['groups']['undated'], 1)

    async def test_http_routes_validation_and_actor(self):
        import json
        from fastapi import FastAPI, Request
        from starlette.responses import JSONResponse
        from fastapi_pg_deals import pg_deals
        with self.assertRaises(ValueError):
            pg_deals(80, self.sessions, None, session=None, response=None, read_body=None, client_access=None)
        async def access(request: Request): request.state.trading_actor = self.actor
        async def body(request, limit): return await request.json()
        app = FastAPI()
        app.include_router(pg_deals(80, self.sessions, Path(self.tmp.name).resolve(), session=None,
            response=lambda code, data: JSONResponse(data, status_code=code), read_body=body, client_access=access))
        async def call(method, path, data=None, *, body_bytes=None, length=None):
            raw = body_bytes if body_bytes is not None else json.dumps(data).encode() if data is not None else b''
            path, _, query = path.partition('?'); messages = []
            async def receive(): return {'type':'http.request','body':raw,'more_body':False}
            async def send(msg): messages.append(msg)
            await app({'type':'http','method':method,'path':path,'raw_path':path.encode(),'query_string':query.encode(),
                       'scheme':'http','headers':[(b'host',b'test'),(b'content-type',b'application/json'),
                       (b'content-length',str(len(raw) if length is None else length).encode())]}, receive, send)
            payload = messages[1]['body']
            return messages[0]['status'], payload if payload == b'abc' else json.loads(payload)
        prefix = '/api/client/v1/trading'
        status, result = await call('GET', prefix + '/terms/1/deal-source')
        self.assertEqual(status, 200)
        payload = {'operation_id': str(uuid4()), 'term_id': 1, 'source_version': result['item']['version'], 'accept_inactive': False,
                   'snapshot_amount_from_source': False, 'fields': {'executor_chat_id': 2, 'payer': None, 'amount': None,
                   'currency': None, 'source_percent': None, 'sale_percent': None, 'comment': None,
                   'next_action': {'text': None, 'due_date': None, 'party': None}}}
        malformed = {**payload, 'fields': {**payload['fields'], 'next_action': None}}
        self.assertEqual((await call('POST', prefix + '/deals', malformed))[0], 400)
        status, result = await call('POST', prefix + '/deals', payload)
        self.assertEqual(status, 200); item = result['item']
        path = prefix + '/deals/' + str(item['id'])
        status, detail = await call('GET', path)
        self.assertEqual(detail['history'][0]['actor'], self.actor)
        self.assertEqual((await call('GET', prefix + '/deals?view=work&source_chat_id=1'))[1]['total'], 1)
        for zone, day in (('Asia%2FTokyo', '0001-01-01'), ('America%2FNew_York', '9999-12-31')):
            for bound, expected in (('from', day.startswith('0001')), ('to', day.startswith('9999'))):
                with self.subTest(zone=zone, day=day, bound=bound):
                    status, page = await call('GET', prefix + '/deals?local_date=' + day +
                                              '&time_zone=' + zone + '&opened_' + bound + '=' + day)
                    self.assertEqual(status, 200)
                    self.assertEqual(page['total'], int(expected))
        self.assertEqual((await call('GET', prefix + '/terms/999/deal-source'))[0], 404)
        self.assertEqual((await call('GET', prefix + '/terms/non-numeric/deal-source'))[0], 400)
        self.assertEqual((await call('GET', prefix + '/deals?view=wrong'))[0], 400)
        self.assertEqual((await call('GET', path + '/documents/999'))[0], 404)
        status, result = await call('POST', path + '/edit', {'version':item['version'], 'fields':{'payer':'payer'}})
        self.assertEqual(status, 200)
        self.assertEqual((await call('POST', path + '/edit', {'version':item['version'], 'fields':{'payer':'x'}}))[1]['code'], 'deal_stale')
        status, result = await call('POST', path + '/transition', {'version':result['item']['version'], 'command':'review', 'reason':None, 'confirmed':False})
        self.assertEqual(status, 200); self.assertEqual(result['item']['status'], 'under_review')
        upload = {'operation_id':str(uuid4()), 'version':result['item']['version'], 'files':[{'name':'a.txt','data':'YWJj','kind':None}]}
        status, uploaded = await call('POST', path + '/documents', upload)
        self.assertEqual(status, 200)
        self.assertEqual(await call('GET', path + '/documents/' + str(uploaded['documents'][0]['id'])), (200, b'abc'))
        self.assertEqual((await call('POST', path + '/edit', body_bytes=b'{'))[0], 400)
        self.assertEqual((await call('POST', path + '/edit', body_bytes=b'{', length='invalid'))[0], 400)
        self.assertEqual((await call('POST', path + '/documents', {}, length=29*1024*1024))[0], 413)
        from unittest.mock import patch
        from platform_pg_migrate import SchemaError
        with patch('fastapi_pg_deals.check_schema', side_effect=SchemaError()):
            self.assertEqual((await call('GET', path))[0], 503)
        with patch('fastapi_pg_deals.check_schema', side_effect=ConnectionRefusedError('private host')):
            for method, route, body in (('GET', prefix + '/deals', None), ('POST', prefix + '/deals', payload)):
                self.assertEqual(await call(method, route, body),
                                 (503, {'code': 'deal_unavailable', 'message': 'Deal service unavailable'}))

    async def test_file_rollback_and_unknown_commit(self):
        from unittest.mock import patch
        import json
        from fastapi import FastAPI, Request
        from starlette.responses import JSONResponse
        from sqlalchemy.ext.asyncio import AsyncSession
        from fastapi_pg_deals import pg_deals
        async with self.sessions() as db: src = await source.read(db, 1)
        payload = {'operation_id': str(uuid4()), 'term_id': 1, 'source_version': src['version'], 'accept_inactive': False,
                   'snapshot_amount_from_source': False, 'fields': {'executor_chat_id': 2, 'payer': None, 'amount': None,
                   'currency': None, 'source_percent': None, 'sale_percent': None, 'comment': None,
                   'next_action': {'text': None, 'due_date': None, 'party': None}}}
        async with self.sessions.begin() as db: item = (await deals.create(db, payload, self.actor))['item']
        async def access(request: Request): request.state.trading_actor = self.actor
        async def body(request, limit): return await request.json()
        app = FastAPI()
        app.include_router(pg_deals(80, self.sessions, Path(self.tmp.name).resolve(), session=None,
                                    response=lambda code, data: JSONResponse(data, status_code=code), read_body=body, client_access=access))
        upload = {'operation_id': str(uuid4()), 'version': item['version'], 'files': [{'name': 'a', 'data': 'YWJj', 'kind': None}]}
        async def post():
            raw = json.dumps(upload).encode()
            messages = []
            async def receive(): return {'type': 'http.request', 'body': raw, 'more_body': False}
            async def send(message): messages.append(message)
            path = f"/api/client/v1/trading/deals/{item['id']}/documents"
            await app({'type':'http','method':'POST','path':path,'raw_path':path.encode(),'query_string':b'',
                       'scheme':'http','headers':[(b'host',b'test'),(b'content-type',b'application/json'),
                       (b'content-length',str(len(raw)).encode())]}, receive, send)
            return messages[0]['status'], json.loads(messages[1]['body'])
        with patch.object(deals, 'event', side_effect=RuntimeError('fault')):
            status, _ = await post()
        self.assertEqual(status, 500)
        directory = Path(self.tmp.name) / 'deal-documents'
        self.assertEqual(list(directory.iterdir()), [])
        import asyncio
        before_commit = asyncio.Event()

        async def wait_for_cancellation(*args, **kwargs):
            before_commit.set()
            await asyncio.Event().wait()

        with patch.object(deals, 'event', side_effect=wait_for_cancellation):
            request = asyncio.create_task(post())
            await asyncio.wait_for(before_commit.wait(), 5)
            self.assertEqual(len(list(directory.iterdir())), 1)
            request.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await request
        self.assertEqual(list(directory.iterdir()), [])
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM deal_documents')), 0)
        original_commit = AsyncSession.commit
        async def unknown_commit(session):
            await original_commit(session)
            raise RuntimeError('lost commit response')
        with patch.object(AsyncSession, 'commit', unknown_commit):
            status, _ = await post()
        self.assertEqual(status, 500)
        self.assertEqual(len(list(directory.iterdir())), 1)
        status, response = await post()
        self.assertEqual(status, 200)
        self.assertTrue(response['duplicate'])

    async def test_snapshot_read_before_concurrent_source_commit(self):
        import asyncio
        from unittest.mock import patch
        async with self.sessions() as db: src = await source.read(db, 1)
        payload = {'operation_id': str(uuid4()), 'term_id': 1, 'source_version': src['version'], 'accept_inactive': False,
                   'snapshot_amount_from_source': False, 'fields': {'executor_chat_id': 2, 'payer': None, 'amount': None,
                   'currency': None, 'source_percent': None, 'sale_percent': None, 'comment': None,
                   'next_action': {'text': None, 'due_date': None, 'party': None}}}
        read_done, resume = asyncio.Event(), asyncio.Event()
        original = source.read
        async def paused(db, term_id):
            result = await original(db, term_id)
            read_done.set()
            await resume.wait()
            return result
        async def create():
            async with self.sessions.begin() as db: return await deals.create(db, payload, self.actor)
        with patch.object(source, 'read', paused):
            task = asyncio.create_task(create())
            await asyncio.wait_for(read_done.wait(), 5)
            async with self.sessions.begin() as db:
                await db.execute(text("UPDATE terms SET data='{\"rate\":\"4\",\"rate_unit\":\"%\"}' WHERE id=1"))
            resume.set()
            created = await asyncio.wait_for(task, 5)
        self.assertEqual(created['item']['offer']['source_rate']['value'], '2')
        async with self.sessions() as db: self.assertEqual((await original(db, 1))['snapshot']['source_rate']['value'], '4')

    async def test_projection_sees_committed_rate_and_agent_price_together(self):
        from platform_pg_pricing import pricing

        async with self.sessions() as reader, self.sessions() as writer:
            original = await source.read(reader, 1)
            await writer.execute(text("UPDATE terms SET data=:data WHERE id=1"),
                                 {'data': '{"rate":"4","rate_unit":"%"}'})
            await pricing(writer, {'term_id': 1, 'markup': '2', 'reason': 'agreed', 'source': 'agent'},
                          check_versions=False)
            during = await source.read(reader, 1)
            self.assertEqual(during, original)
            await writer.commit()
            committed = await source.read(reader, 1)
            self.assertEqual(committed['suggested_source_percent'], '4')
            self.assertEqual(committed['suggested_sale_percent'], '6')
            self.assertNotEqual(committed['version'], original['version'])
            await writer.execute(text("UPDATE messages SET path='new-path' WHERE id=1"))
            await writer.commit()
            self.assertEqual(await source.read(reader, 1), committed)

    async def test_paid_complete_and_corrections(self):
        async with self.sessions() as db: src = await source.read(db, 1)
        payload = {'operation_id': str(uuid4()), 'term_id': 1, 'source_version': src['version'], 'accept_inactive': False,
                   'snapshot_amount_from_source': False, 'fields': {'executor_chat_id': 2, 'payer': None, 'amount': None,
                   'currency': None, 'source_percent': None, 'sale_percent': None, 'comment': None,
                   'next_action': {'text': 'call', 'due_date': None, 'party': 'source'}}}
        async with self.sessions.begin() as db: item = (await deals.create(db, payload, self.actor))['item']
        for command in ('review', 'execute', 'mark_paid', 'complete', 'correct_completed', 'correct_paid'):
            async with self.sessions.begin() as db:
                item = (await deals.change_status(db, item['id'], {'version': item['version'], 'command': command,
                         'reason': 'mistake' if command.startswith('correct') else None, 'confirmed': True}, self.actor))['item']
            if command == 'mark_paid': self.assertIsNotNone(item['paid_at'])
            if command == 'complete': self.assertIsNotNone(item['closed_at'])
            if command == 'correct_completed':
                self.assertIsNone(item['closed_at']); self.assertIsNotNone(item['paid_at'])
            if command == 'correct_paid': self.assertIsNone(item['paid_at'])
        async with self.sessions() as db:
            history = (await deals.detail(db, item['id']))['history']
            self.assertTrue(all(event['corrected_event_id'] for event in history if event['kind'] == 'corrected'))

    async def test_snapshot_amount_requires_matching_fields(self):
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE terms SET data='{\"amount\":\"100.00\",\"currency\":\"RUB\"}' WHERE id=1"))
        async with self.sessions() as db: src = await source.read(db, 1)
        payload = {'operation_id': str(uuid4()), 'term_id': 1, 'source_version': src['version'], 'accept_inactive': False,
                   'snapshot_amount_from_source': True, 'fields': {'executor_chat_id': 2, 'payer': None, 'amount': '101',
                   'currency': 'rub', 'source_percent': None, 'sale_percent': None, 'comment': None,
                   'next_action': {'text': None, 'due_date': None, 'party': None}}}
        with self.assertRaises(deals.DealError) as error:
            async with self.sessions.begin() as db: await deals.create(db, payload, self.actor)
        self.assertEqual(error.exception.code, 'deal_validation')
        payload['fields']['amount'] = '100'
        async with self.sessions.begin() as db: created = await deals.create(db, payload, self.actor)
        self.assertEqual(created['item']['offer']['amount'], '100.00')

    async def test_create_transitions_and_file_repeat(self):
        async with self.sessions() as db:
            src = await source.read(db, 1)
        payload = {'operation_id': str(uuid4()), 'term_id': 1, 'source_version': src['version'], 'accept_inactive': False,
                   'snapshot_amount_from_source': False, 'fields': {'executor_chat_id': 2, 'payer': None, 'amount': None,
                   'currency': None, 'source_percent': None, 'sale_percent': None, 'comment': None,
                   'next_action': {'text': 'call', 'due_date': '2026-11-20', 'party': 'source'}}}
        async with self.sessions.begin() as db: created = await deals.create(db, payload, self.actor)
        async with self.sessions.begin() as db: duplicate = await deals.create(db, payload, self.actor)
        self.assertTrue(duplicate['duplicate']); self.assertEqual(created['item'], duplicate['item'])
        deal = created['item']
        async with self.sessions.begin() as db:
            result = await deals.change_status(db, deal['id'], {'version': deal['version'], 'command': 'review', 'reason': None, 'confirmed': False}, self.actor)
        deal = result['item']
        upload = {'operation_id': str(uuid4()), 'version': deal['version'], 'files': [{'name': 'x.txt', 'data': 'YWJj', 'kind': None}]}
        async with self.sessions.begin() as db: added = await deals.upload(db, Path(self.tmp.name).resolve(), deal['id'], upload, self.actor)
        async with self.sessions.begin() as db: repeated = await deals.upload(db, Path(self.tmp.name).resolve(), deal['id'], upload, self.actor)
        self.assertTrue(repeated['duplicate']); self.assertEqual(added['documents'], repeated['documents'])
        async with self.sessions() as db:
            self.assertEqual(await deals.download(db, Path(self.tmp.name).resolve(), deal['id'], added['documents'][0]['id']), ('x.txt', b'abc'))
            result = await deals.detail(db, deal['id'])
            self.assertEqual(len(result['history']), 3)
            self.assertEqual((await deals.list_deals(db, {}))['total'], 1)
            with self.assertRaises(deals.DealError) as error:
                await deals.download(db, Path(self.tmp.name).resolve(), deal['id'] + 1, added['documents'][0]['id'])
            self.assertEqual(error.exception.code, 'deal_not_found')
        (Path(self.tmp.name) / 'deal-documents' / next((Path(self.tmp.name) / 'deal-documents').iterdir()).name).write_bytes(b'corrupt')
        async with self.sessions() as db:
            with self.assertRaises(deals.DealError) as error:
                await deals.download(db, Path(self.tmp.name).resolve(), deal['id'], added['documents'][0]['id'])
            self.assertEqual(error.exception.code, 'deal_file_unavailable')
