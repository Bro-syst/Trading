"""Offline regression checks for the versioned agent boundary and company search."""
import json
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.error import HTTPError, URLError
from uuid import UUID, uuid4

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import SQLAlchemyError

import agent_api
import platform_pg_api as api
import platform_pg_company_queries as companies
import platform_pg_migrate as migrate
import platform_pg_sources_v1 as sources


class FakeStream:
    def __init__(self, rows):
        self.rows, self.closed = rows, False
    def mappings(self):
        async def generate():
            for row in self.rows:
                yield row
        return generate()
    async def close(self):
        self.closed = True


class CompanyBoundaries(unittest.IsolatedAsyncioTestCase):
    async def test_provider_requests_never_use_proxy_or_follow_redirect(self):
        from unittest.mock import MagicMock
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value.read.return_value = b'{}'
        requests = [(companies._read_provider, ('7707083893', 'fake'), companies.DADATA_URL, 100),
                    (companies._read_suggestions, ('Test', 'fake'), companies.DADATA_SUGGEST_URL, 20),
                    (companies._read_details, ({'inn': '7707083893', 'kpp': '770701001', 'ogrn': None}, 'fake'), companies.DADATA_URL, 100)]
        with patch.object(companies, 'build_opener', return_value=opener) as build:
            for operation, args, url, count in requests:
                self.assertEqual(operation(*args), b'{}')
                request = opener.open.call_args.args[0]
                self.assertEqual(request.full_url, url)
                self.assertEqual(json.loads(request.data)['count'], count)
                self.assertEqual(request.get_header('Authorization'), 'Token fake')
                self.assertEqual(opener.open.call_args.kwargs['timeout'], 8)
                self.assertIsNone(build.call_args.args[1].redirect_request(None, None, None, None, None, 'https://evil.example'))
                self.assertEqual(build.call_args.args[0].proxies, {})

    async def test_lookup_provider_failures_are_bounded_and_do_not_leak(self):
        req = {'kind': 'dadata_lookup_request', 'schema_version': 3, 'request_id': str(uuid4()),
               'identifiers': {'inn': '7707083893', 'kpp': None, 'ogrn': None}}
        for body in (b'[]', b'{"suggestions":null}', b'not json', b'x' * (companies.MAX_RESPONSE_BYTES + 1)):
            result = companies.lookup(req, 'fake', read_provider=lambda *args: body)
            self.assertEqual((result['state'], result['error_code']), ('error', 'invalid_response'))
        for error, code in [(TimeoutError('secret'), 'timeout'), (URLError('secret'), 'network'),
                            (OSError('secret'), 'network')]:
            def fail(*args, exception=error):
                raise exception
            result = companies.lookup(req, 'fake', read_provider=fail)
            self.assertEqual((result['state'], result['error_code']), ('unavailable', code))
            self.assertNotIn('secret', str(result))
        with self.assertRaises(ValueError):
            companies.lookup({**req, 'request_id': 'invalid'}, 'fake')
        with self.assertRaises(ValueError):
            companies.lookup({**req, 'identifiers': {'inn': '123', 'kpp': None, 'ogrn': None}}, 'fake')

    async def test_keyset_cursor_is_scoped_and_stream_closed(self):
        rows = [{'id': n, 'revision': n, 'name': name, 'inn': None, 'inn_status': 'missing',
                 'kpp': None, 'ogrn': None} for n, name in [(1, 'Straße'), (2, 'STRASSE'), (3, 'other')]]
        stream = FakeStream(rows)
        session = AsyncMock()
        instance = str(uuid4())
        session.execute.return_value = SimpleNamespace(scalar_one=lambda: instance)
        session.stream.return_value = stream
        query = {'schema_version': 3, 'inn': None, 'name': 'strasse', 'cursor': None, 'limit': 1}
        found = await companies.find(session, query, cursor_key=b'synthetic-key')
        self.assertEqual([row['company_id'] for row in found['items']], [1])
        self.assertTrue(stream.closed)
        cursor = found['next_cursor']
        self.assertIsNotNone(cursor)
        self.assertEqual(companies._decode_cursor(cursor, companies._cursor_scope(query, instance), b'synthetic-key'), 1)
        with self.assertRaises(ValueError):
            companies._decode_cursor(cursor, companies._cursor_scope({**query, 'name': 'other'}, instance), b'synthetic-key')
        with self.assertRaises(ValueError):
            companies._decode_cursor(cursor, companies._cursor_scope(query, instance), b'different-key')

    async def test_invalid_filters_fail_before_database(self):
        session = AsyncMock()
        valid = {'schema_version': 3, 'inn': None, 'name': 'A', 'cursor': None, 'limit': 1}
        for change in ({'limit': True}, {'limit': 101}, {'name': ''}, {'inn': 'x'}, {'cursor': ''}, {'schema_version': 2}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                await companies.find(session, {**valid, **change}, cursor_key=b'key')
        session.execute.assert_not_awaited()

    async def test_oversized_row_fails_and_closes_stream(self):
        stream = FakeStream([{'id': 1, 'revision': 1, 'name': 'A' * 1000, 'inn': None,
                              'inn_status': 'missing', 'kpp': None, 'ogrn': None}])
        session = AsyncMock()
        session.execute.return_value = SimpleNamespace(scalar_one=lambda: uuid4())
        session.stream.return_value = stream
        with patch.object(companies, 'MAX_RESPONSE_BYTES', 300), self.assertRaises(companies.ResultTooLarge):
            await companies.find(session, {'schema_version': 3, 'inn': None, 'name': 'A', 'cursor': None, 'limit': 1}, cursor_key=b'key')
        self.assertTrue(stream.closed)

    async def test_provider_details_filters_identifiers_and_safe_errors(self):
        request = {'kind': 'dadata_details_request', 'schema_version': 3, 'request_id': str(uuid4()),
                   'identifiers': {'inn': '7707083893', 'kpp': '770701001', 'ogrn': None}}
        candidates = [{'data': {'inn': '7707083893', 'kpp': '770701001', 'ogrn': None, 'name': {'full_with_opf': 'Test'}}, 'value': 'visible'},
                      {'data': {'inn': '7707083893', 'kpp': '123456789', 'ogrn': None}}]
        calls = []
        def provider(ids, token):
            calls.append((ids, token))
            return json.dumps({'suggestions': candidates}).encode()
        result = companies.details(request, 'fake', read_provider=provider)
        self.assertEqual(result['state'], 'ok')
        self.assertEqual(len(result['candidates']), 1)
        self.assertEqual(result['candidates'][0]['name'], 'Test')
        self.assertEqual(calls, [(request['identifiers'], 'fake')])
        for exc, code in [(TimeoutError('secret'), 'timeout'), (URLError('secret'), 'network'),
                          (HTTPError('https://fake', 429, 'secret', {}, None), 'rate_limited')]:
            def fail(*args, error=exc):
                raise error
            result = companies.details(request, 'fake', read_provider=fail)
            self.assertEqual((result['state'], result['error_code']), ('unavailable', code))
            self.assertNotIn('secret', str(result))
        self.assertEqual(companies.details(request, '', read_provider=provider)['error_code'], 'authentication')
        self.assertEqual(len(calls), 1)


class AgentHTTPBoundaries(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.session = AsyncMock()
        @asynccontextmanager
        async def sessions():
            yield self.session
        app = FastAPI()
        with patch.dict('os.environ', {'TRADING_S1_EXPERIMENTAL': '1'}):
            api.register_agent_routes(app, sessions, source_root='/private/tmp')
        self.client = AsyncClient(transport=ASGITransport(app=app), base_url='http://test')
        self.addAsyncCleanup(self.client.aclose)

    async def test_unauthorized_requests_never_open_session(self):
        with patch.object(agent_api, 'authorize', return_value=False), \
             patch.object(migrate, 'check_schema', new_callable=AsyncMock) as schema:
            response = await self.client.post('/agent/v1/query', json={'command': 'company-find', 'payload': {'schema_version': 3}})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        schema.assert_not_awaited()
        self.session.execute.assert_not_awaited()

    async def test_query_dispatch_uses_read_only_snapshot(self):
        import platform_pg_positions
        import platform_pg_positions_v2
        import platform_pg_prior_card
        cases = [(1, 'source-event-find', sources, 'event_find'),
                 (1, 'source-file-find', sources, 'file_find'),
                 (1, 'source-file-read', sources, 'file_read'),
                 (2, 'position-show', platform_pg_positions_v2, 'position_show'),
                 (3, 'position-show', platform_pg_positions, 'position_show'),
                 (3, 'position-enrichment-history', platform_pg_positions, 'position_enrichment_history'),
                 (3, 'prior-card-find', platform_pg_prior_card, 'find'),
                 (3, 'company-find', companies, 'dispatch')]
        for version, command, module, function in cases:
            expected = {'schema_version': version, 'synthetic': command}
            self.session.execute.reset_mock()
            with self.subTest(command=command, version=version), patch.object(agent_api, 'authorize', return_value=True), \
                 patch.object(migrate, 'check_schema', new_callable=AsyncMock), \
                 patch.object(module, function, new_callable=AsyncMock, return_value=expected) as called:
                response = await self.client.post('/agent/v1/query', json={'command': command, 'payload': {'schema_version': version}})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), expected)
            called.assert_awaited_once()
            statement = str(self.session.execute.await_args.args[0])
            self.assertIn('REPEATABLE READ, READ ONLY', statement)

    async def test_legacy_queries_hide_share_tokens_and_preserve_dispatch(self):
        cases = [('sources', api.platform_pg_chats, 'sources', {'date': '2026-11-23'},
                  [{'token': 'secret', 'share_url': 'https://secret'}], 'sources'),
                 ('search', api.platform_pg_card_search, 'search', {}, {'token': 'secret', 'share_url': 'https://secret'}, None),
                 ('history', api.platform_pg_history, 'agent_history', {}, {'token': 'secret', 'share_url': 'https://secret'}, None),
                 ('status', api.platform_pg_review, 'status', {}, {'token': 'secret', 'share_url': 'https://secret'}, None),
                 ('review', api.platform_pg_review, 'review', {}, {'token': 'secret', 'share_url': 'https://secret'}, None)]
        for command, module, method, payload, result, wrapper in cases:
            with self.subTest(command=command), patch.object(agent_api, 'authorize', return_value=True), \
                 patch.object(migrate, 'check_schema', new_callable=AsyncMock), \
                 patch.object(module, method, new_callable=AsyncMock, return_value=result) as target:
                response = await self.client.post('/agent/v1/query', json={'command': command, 'payload': payload})
            self.assertEqual(response.status_code, 200)
            item = response.json()[wrapper][0] if wrapper else response.json()
            self.assertEqual(item['token'], '[скрыто]')
            self.assertIsNone(item['share_url'])
            self.assertNotIn('secret', response.text)
            target.assert_awaited_once()

    async def test_legacy_file_and_invoice_reads_retain_scope_and_revision(self):
        cases = [('message-show', api.platform_pg_messages, 'message_show'),
                 ('source-read', api.platform_pg_messages, 'source_read'),
                 ('import-preview', api.platform_pg_import, 'preview'),
                 ('common-preview', api.platform_pg_preview, 'common_preview'),
                 ('document-read', api.platform_pg_documents, 'agent_document_read')]
        for command, module, method in cases:
            with self.subTest(command=command), patch.object(agent_api, 'authorize', return_value=True), \
                 patch.object(migrate, 'check_schema', new_callable=AsyncMock), \
                 patch.object(module, method, new_callable=AsyncMock, return_value={'command': command}) as target:
                response = await self.client.post('/agent/v1/query', json={'command': command, 'payload': {'id': 1}})
            self.assertEqual(response.json(), {'command': command})
            self.assertEqual(str(target.await_args.args[1]), '/private/tmp')
        with patch.object(agent_api, 'authorize', return_value=True), \
             patch.object(migrate, 'check_schema', new_callable=AsyncMock), \
             patch.object(api.platform_pg_invoices, 'invoice_show', new_callable=AsyncMock, return_value={'token': 'secret'}), \
             patch.object(api.platform_pg_entity_versions, 'entity_version', new_callable=AsyncMock, return_value='version') as version:
            response = await self.client.post('/agent/v1/query', json={'command': 'invoice-show', 'payload': {'invoice_id': 7}})
        self.assertEqual(response.json(), {'token': '[скрыто]', 'version': 'version'})
        self.assertEqual(version.await_args.args[1:], ('invoice', 7))

    async def test_versioned_error_envelopes_are_safe(self):
        cases = [(1, 'source-mapping-list', sources.FileNotReady('secret'), 422, 'file_not_ready'),
                 (1, 'source-mapping-list', sources.ResultTooLarge('secret'), 422, 'result_too_large'),
                 (2, 'position-decisions-list', sources.AmbiguousLink('secret'), 422, 'ambiguous_link'),
                 (2, 'position-decisions-list', LookupError('secret'), 404, 'not_found'),
                 (3, 'company-find', KeyError('secret'), 422, 'invalid_input'),
                 (3, 'company-find', LookupError('secret'), 404, 'not_found'),
                 (3, 'company-find', companies.ResultTooLarge('secret'), 422, 'result_too_large'),
                 (3, 'company-find', agent_api.Conflict('idempotency key reused'), 409, 'idempotency_conflict'),
                 (3, 'company-find', RuntimeError('secret'), 500, 'internal_error')]
        import platform_pg_positions
        for version, command, error, status, code in cases:
            target = sources if version == 1 else platform_pg_positions if version == 2 else companies
            method = 'mapping_list' if version == 1 else 'position_audit_history' if version == 2 else 'dispatch'
            with self.subTest(version=version, code=code), patch.object(agent_api, 'authorize', return_value=True), \
                 patch.object(migrate, 'check_schema', new_callable=AsyncMock), \
                 patch.object(target, method, new_callable=AsyncMock, side_effect=error):
                response = await self.client.post('/agent/v1/query', json={'command': command, 'payload': {'schema_version': version}})
            self.assertEqual(response.status_code, status)
            body = response.json()
            self.assertEqual((body['schema_version'], body['error']['code']), (version, code))
            self.assertEqual(UUID(body['error']['request_id']).version, 4)
            self.assertNotIn('secret', response.text)
            self.assertEqual(response.headers['cache-control'], 'no-store')

    async def test_schema_and_sql_errors_do_not_leak(self):
        for version, command in [(1, 'source-mapping-list'), (2, 'position-decisions-list'), (3, 'company-find')]:
            for error, status, code in [(migrate.SchemaError('secret'), 503, 'unavailable'),
                                        (SQLAlchemyError('secret'), 503, 'unavailable')]:
                with self.subTest(version=version, error=type(error).__name__), patch.object(agent_api, 'authorize', return_value=True), \
                     patch.object(migrate, 'check_schema', new_callable=AsyncMock, side_effect=error):
                    response = await self.client.post('/agent/v1/query', json={'command': command, 'payload': {'schema_version': version}})
                self.assertEqual((response.status_code, response.json()['error']['code']), (status, code))
                self.assertNotIn('secret', response.text)
