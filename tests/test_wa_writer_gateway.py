"""Synthetic checks that supported write entrypoints hold the gateway."""
from unittest.mock import AsyncMock, patch

from sqlalchemy import event, text

from tests.test_platform_pg_http import PostgreSQLHTTPParity, KEY


# Technical statements allowed before the gateway: schema pinning and the WA check.
TECHNICAL = ("select current_schema()", "set_config('search_path'", "from pg_attribute")


class WriterGatewayCoverage(PostgreSQLHTTPParity):
    async def test_browser_agent_and_cli_write_entrypoints_hold_gateway(self):
        import platform_pg_write_gateway
        with patch.object(platform_pg_write_gateway, 'wa_schema', AsyncMock(return_value=True)):
            await self._entrypoints(wa=True)

    async def test_without_wa_schema_entrypoints_take_no_lock_and_keep_isolation(self):
        isolation = await self._entrypoints(wa=False)
        self.assertIn('set transaction isolation level repeatable read', isolation)

    async def _entrypoints(self, wa):
        import platform_pg_blocks
        import platform_pg_card_edit
        import platform_pg_chats
        import platform_pg_cli
        import platform_pg_queue
        import platform_pg_api
        import platform_database

        day, browser, _ = await self._configure_card_edit()
        reached = []
        observed_business = []
        isolation = []

        def begin(connection):
            connection.info['wa_test_gateway'] = False

        def before_cursor(connection, cursor, statement, parameters, context, executemany):
            normalized = ' '.join(statement.lower().split())
            if 'pg_advisory_xact_lock(1463897171, 1)' in normalized and 'pg_try_' not in normalized:
                self.assertTrue(wa, 'gateway lock without the WA schema')
                connection.info['wa_test_gateway'] = True
                return
            if normalized.startswith('set transaction isolation level'):
                isolation.append(normalized)
                return
            if ("current_setting('lock_timeout')" in normalized
                    or "set_config('lock_timeout'" in normalized
                    or 'pg_try_advisory_xact_lock(1463897171, 1)' in normalized
                    or any(item in normalized for item in TECHNICAL)):
                return
            observed_business.append(normalized)
            if wa:
                self.assertTrue(connection.info.get('wa_test_gateway'), 'SQL before gateway: ' + normalized[:120])

        event.listen(self.engine.sync_engine, 'begin', begin)
        event.listen(self.engine.sync_engine, 'before_cursor_execute', before_cursor)
        self.addCleanup(event.remove, self.engine.sync_engine, 'begin', begin)
        self.addCleanup(event.remove, self.engine.sync_engine, 'before_cursor_execute', before_cursor)

        async def guarded(name, *args, **kwargs):
            async with self.sessions() as other:
                available = await other.scalar(text('SELECT pg_try_advisory_xact_lock(1463897171, 1)'))
                self.assertEqual(available, not wa, name + (' did not hold the gateway' if wa else ' held the gateway'))
            reached.append(name)
            raise ValueError('synthetic guard')

        async def chat(*args, **kwargs): return await guarded('catalog', *args, **kwargs)
        async def card(*args, **kwargs): return await guarded('card', *args, **kwargs)
        async def block(*args, **kwargs): return await guarded('block', *args, **kwargs)
        async def task(*args, **kwargs): return await guarded('queue', *args, **kwargs)
        with patch.object(platform_pg_chats, 'create_chat', side_effect=chat):
            status, _ = await self.asgi('/api/chat', {'name': 'synthetic'}, browser)
            self.assertEqual(status, 409)
        with patch.object(platform_pg_card_edit, 'save_card', side_effect=card):
            status, _ = await self.asgi('/api/terms/1/card', {}, browser)
            self.assertEqual(status, 409)
        with patch.object(platform_pg_blocks, 'prepare', side_effect=block):
            status, _ = await self.asgi('/api/blocks', {}, browser)
            self.assertEqual(status, 409)
        with patch.object(platform_pg_queue, 'sync_tasks', side_effect=task):
            status, _ = await self.asgi('/api/tasks?date='+day+'&chat_id=1', {}, browser, method='GET')
            self.assertEqual(status, 409)
        self.app = platform_pg_api.create_app(self.sessions, source_root=self.root)
        async def agent_chat(*args, **kwargs): return await guarded('agent', *args, **kwargs)
        with patch.object(platform_pg_chats, 'create_chat', side_effect=agent_chat):
            status, _ = await self.asgi('/agent/v1/execute', {'command': 'chat', 'payload': {'name': 'synthetic'}},
                {'Authorization': 'Bearer '+KEY, 'Idempotency-Key': 'synthetic-agent01'})
            self.assertEqual(status, 422)
        class NoDispose:
            async def dispose(self): pass
        async def cli_write(*args, **kwargs): return await guarded('cli', *args, **kwargs)
        async def cli_export(*args, **kwargs): return await guarded('export', *args, **kwargs)
        with patch.object(platform_database, 'database_url', return_value=object()), \
             patch.object(platform_database, 'create_database', return_value=(NoDispose(), self.sessions)), \
             patch.dict(platform_pg_cli._WRITES, {'chat': cli_write}), \
             patch.dict(platform_pg_cli._READ, {'export': cli_export}):
            with self.assertRaisesRegex(ValueError, 'synthetic guard'):
                await platform_pg_cli.execute(self.root, 'chat', {'name': 'synthetic'})
            with self.assertRaisesRegex(ValueError, 'synthetic guard'):
                await platform_pg_cli.execute(self.root, 'export', {})
        self.assertEqual(reached, ['catalog', 'card', 'block', 'queue', 'agent', 'cli', 'export'])
        self.assertTrue(observed_business)
        return isolation


from tests.test_pg_deals_service import DealService


class DealWriterGateway(DealService):
    async def test_deal_http_writer_takes_gateway_before_sql(self):
        import json
        from pathlib import Path
        from fastapi import FastAPI, Request
        from starlette.responses import JSONResponse
        import platform_pg_deals as deals
        from fastapi_pg_deals import pg_deals

        async def access(request: Request): request.state.trading_actor = self.actor
        async def body(request, limit): return await request.json()
        async def guarded(*args, **kwargs):
            async with self.sessions() as other:
                self.assertFalse(await other.scalar(text('SELECT pg_try_advisory_xact_lock(1463897171, 1)')))
            raise ValueError('synthetic guard')
        import platform_pg_write_gateway
        wa_on = patch.object(platform_pg_write_gateway, 'wa_schema', AsyncMock(return_value=True))
        wa_on.start(); self.addCleanup(wa_on.stop)
        app = FastAPI()
        app.include_router(pg_deals(80, self.sessions, Path(self.tmp.name).resolve(), session=None,
            response=lambda code, data: JSONResponse(data, status_code=code), read_body=body, client_access=access))
        statements = []
        def begin(connection): connection.info['wa_test_gateway'] = False
        def before_cursor(connection, cursor, statement, parameters, context, executemany):
            normalized = ' '.join(statement.lower().split())
            if 'pg_advisory_xact_lock(1463897171, 1)' in normalized:
                connection.info['wa_test_gateway'] = True; return
            if (normalized.startswith('set transaction isolation level') or "current_setting('lock_timeout')" in normalized
                    or "set_config('lock_timeout'" in normalized or 'pg_try_advisory_xact_lock(1463897171, 1)' in normalized
                    or any(item in normalized for item in TECHNICAL)):
                return
            statements.append(normalized)
            self.assertTrue(connection.info.get('wa_test_gateway'), 'SQL before gateway: '+normalized[:120])
        event.listen(self.engine.sync_engine, 'begin', begin)
        event.listen(self.engine.sync_engine, 'before_cursor_execute', before_cursor)
        self.addCleanup(event.remove, self.engine.sync_engine, 'begin', begin)
        self.addCleanup(event.remove, self.engine.sync_engine, 'before_cursor_execute', before_cursor)
        raw = b'{}'; messages = []
        async def receive(): return {'type': 'http.request', 'body': raw, 'more_body': False}
        async def send(message): messages.append(message)
        path = '/api/client/v1/trading/deals'
        with patch.object(deals, 'create', side_effect=guarded):
            await app({'type': 'http', 'method': 'POST', 'path': path, 'raw_path': path.encode(),
                       'query_string': b'', 'scheme': 'http', 'headers': [(b'host', b'test'),
                       (b'content-type', b'application/json'), (b'content-length', b'2')]}, receive, send)
        self.assertEqual(messages[0]['status'], 400)
        self.assertTrue(statements)
