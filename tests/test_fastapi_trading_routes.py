"""Route-level parity across the legacy and employee trading namespaces."""
from contextlib import ExitStack, asynccontextmanager
from importlib import util
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch


PRIVATE_ROUTES = (
    ('GET', '/chat-directory', 'platform_pg_chats.directory'),
    ('GET', '/companies', 'platform_pg_companies.directory'),
    ('GET', '/sources?date=2026-11-20', 'platform_pg_chats.sources'),
    ('GET', '/product-groups', 'web_core.product_groups'),
    ('GET', '/vat-options', None),
    ('GET', '/messages/7/file', 'platform_pg_messages.browser_message_show'),
    ('POST', '/recipient', 'platform_pg_chats.set_recipient'),
    ('POST', '/chat-platform', 'platform_pg_chats.set_platform'),
    ('POST', '/chat', 'platform_pg_chats.create_chat'),
    ('POST', '/chat-visibility', 'platform_pg_chats.set_visibility'),
    ('GET', '/search', 'platform_pg_card_search.search'),
    ('GET', '/withdrawn', 'platform_pg_lifecycle.withdrawn_offers'),
    ('POST', '/terms/3/review', 'platform_pg_card_routes.review'),
    ('POST', '/terms/3/vat-classification', 'platform_pg_card_routes.vat'),
    ('POST', '/terms/3/client-fields', 'platform_pg_card_routes.client_fields'),
    ('POST', '/terms/3/classification', 'platform_pg_card_routes.classification'),
    ('POST', '/terms/3/client-comment', 'platform_pg_card_routes.comment'),
    ('POST', '/terms/3/offer-type', 'platform_pg_card_routes.offer_type'),
    ('POST', '/terms/3/invoice', 'platform_pg_card_routes.invoice'),
    ('POST', '/terms/3/card', 'platform_pg_card_edit.save_card'),
    ('POST', '/terms/3/public-text', 'platform_pg_card_edit.save_public_text'),
    ('POST', '/terms/3/lifecycle', 'platform_pg_card_edit.offer_lifecycle'),
    ('POST', '/terms/3/documents', 'platform_pg_document_upload.upload'),
    ('POST', '/terms/3/documents/5/share', 'platform_pg_documents.set_document_share'),
    ('POST', '/offers/create', 'platform_pg_manual_offer.create'),
    ('GET', '/chats', 'platform_pg_queue.browser_queue'),
    ('GET', '/tasks?chat_id=8', 'platform_pg_queue.browser_queue'),
    ('GET', '/history', 'platform_pg_history.history'),
    ('GET', '/review', 'platform_pg_review.review'),
    ('GET', '/blocks/7', 'platform_pg_blocks.block'),
    ('POST', '/blocks', 'platform_pg_blocks.prepare'),
    ('POST', '/blocks/7/send', 'platform_pg_confirm.confirm'),
    ('POST', '/correction', 'platform_pg_confirm.correction'),
    ('POST', '/common-preview', 'platform_pg_preview.common_preview'),
    ('GET', '/documents/5/file', 'platform_pg_documents.private_download'),
)


class Transaction:
    def __await__(self):
        return iter(())

    async def __aenter__(self):
        pass

    async def __aexit__(self, *_):
        pass


class Sessions:
    def __init__(self):
        self.db = AsyncMock()
        self.db.begin = Transaction

    @asynccontextmanager
    async def __call__(self):
        yield self.db

    begin = __call__


@unittest.skipUnless(all(util.find_spec(module) for module in ('fastapi', 'sqlalchemy')),
                     'requires platform test dependencies')
class TradingRouteParity(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from fastapi import FastAPI, HTTPException, Request
        from fastapi.responses import JSONResponse, Response
        from fastapi_pg_cards import pg_cards
        from fastapi_pg_catalog import pg_catalog
        from fastapi_pg_downloads import pg_downloads
        from fastapi_pg_transfers import pg_transfers

        # Mock only the portal access guard; its real database-backed checks
        # are exercised in the IAM integration tests.
        async def client_access(request: Request):
            if request.headers.get('x-test-staff') != 'yes':
                raise HTTPException(401)
            if request.method == 'POST' and request.headers.get('x-csrf-token') != 'staff':
                raise HTTPException(403)

        def legacy_session(request):
            value = {'csrf': 'legacy'} if request.headers.get('x-test-legacy') == 'yes' else None
            return value, ''

        async def read_body(request, limit=1000000):
            self.last_limit = limit
            return await request.json()

        def response(status, data):
            return JSONResponse(data, status_code=status)

        def document_response(name, data, *, public):
            return Response(data, headers={'x-document-name': name, 'x-document-public': str(public)})

        self.sessions = Sessions()
        self.app = FastAPI()
        for access in (None, client_access):
            common = {'session': legacy_session, 'response': response, 'client_access': access}
            for factory in (pg_catalog, pg_cards, pg_transfers):
                self.app.include_router(factory(18766, self.sessions, '/unused', read_body=read_body, **common))
            self.app.include_router(
                pg_downloads(18766, self.sessions, '/unused', document_response=document_response, **common)
            )

    async def request(self, method, target, *, headers):
        body = b'{}'
        path, _, query = target.partition('?')
        headers = {'host': '127.0.0.1:18766', 'content-type': 'application/json',
                   'content-length': str(len(body)), **headers}
        messages = []

        async def receive():
            return {'type': 'http.request', 'body': body, 'more_body': False}

        async def send(message):
            messages.append(message)

        await self.app({'type': 'http', 'method': method, 'path': path, 'scheme': 'http',
                        'query_string': query.encode(), 'raw_path': path.encode(),
                        'headers': [(key.encode(), value.encode()) for key, value in headers.items()]},
                       receive, send)
        return SimpleNamespace(status_code=messages[0]['status'],
                               headers={key.decode(): value.decode() for key, value in messages[0]['headers']},
                               content=b''.join(message.get('body', b'') for message in messages[1:]))

    async def test_all_35_routes_require_their_own_access(self):
        self.assertEqual(len(PRIVATE_ROUTES), 35)
        paths = self.app.openapi()['paths']
        legacy = {(method, path.removeprefix('/api')) for path, methods in paths.items()
                  if path.startswith('/api/') and not path.startswith('/api/client/v1/trading/')
                  for method in methods}
        staff = {(method, path.removeprefix('/api/client/v1/trading')) for path, methods in paths.items()
                 if path.startswith('/api/client/v1/trading/') for method in methods}
        self.assertEqual(len(legacy), 35)
        self.assertEqual(legacy, staff)
        for method, path, _ in PRIVATE_ROUTES:
            with self.subTest(method=method, path=path):
                old = await self.request(method, '/api' + path,
                                              headers={'origin': 'http://127.0.0.1:18766', 'x-test-staff': 'yes'})
                new = await self.request(method, '/api/client/v1/trading' + path,
                                              headers={'x-test-legacy': 'yes'})
                self.assertEqual((old.status_code, new.status_code), (401, 401))

    async def test_all_35_routes_dispatch_one_operation_with_identical_inputs(self):
        import platform_pg_card_routes

        with ExitStack() as patches:
            for module in ('catalog', 'cards', 'transfers', 'downloads'):
                patches.enter_context(patch('fastapi_pg_' + module + '.check_schema', new_callable=AsyncMock))
            patches.enter_context(patch('platform_pg_documents.decorate_shares', new_callable=AsyncMock))
            operations = {}
            for method, path, target in PRIVATE_ROUTES:
                if not target or target in operations:
                    continue
                operations[target] = patches.enter_context(patch(target))
                operation = operations[target]
                if target == 'platform_pg_card_search.search':
                    operation.return_value = {'items': [], 'coverage_warning': None}
                elif target == 'platform_pg_documents.private_download':
                    operation.return_value = ('test.pdf', b'test')
                elif target == 'platform_pg_blocks.block':
                    operation.return_value = {'items': []}
                else:
                    operation.return_value = {'operation': target}
            patches.enter_context(patch.dict(platform_pg_card_routes.ROUTES, {
                key: operations['platform_pg_card_routes.' + func.__name__]
                for key, func in platform_pg_card_routes.ROUTES.items()
            }))
            for method, path, target in PRIVATE_ROUTES:
                with self.subTest(method=method, path=path):
                    operation = operations.get(target)
                    if operation:
                        operation.reset_mock()
                    old = await self.request(method, '/api' + path,
                                                  headers={'origin': 'http://127.0.0.1:18766',
                                                           'x-test-legacy': 'yes', 'x-csrf-token': 'legacy'})
                    new = await self.request(method, '/api/client/v1/trading' + path,
                                                  headers={'x-test-staff': 'yes', 'x-csrf-token': 'staff'})
                    self.assertEqual((old.status_code, new.status_code), (200, 200))
                    self.assertEqual(old.content, new.content)
                    self.assertEqual(old.headers.get('x-document-name'), new.headers.get('x-document-name'))
                    if operation:
                        self.assertEqual(operation.call_count, 2)
                        self.assertEqual(*operation.call_args_list)
                    if path == '/terms/3/documents':
                        self.assertEqual(self.last_limit, 28 * 1024 * 1024)

    async def test_unknown_action_cannot_fall_through_to_write_operation(self):
        from fastapi import FastAPI
        from fastapi.responses import JSONResponse

        from fastapi_pg_cards import pg_cards
        from fastapi_pg_catalog import pg_catalog
        from fastapi_trading_routes import TradingRoutes

        register = TradingRoutes.add

        def register_misconfigured(routes, method, path, handler, action=None):
            if action in {'create', 'card', 'recipient'}:
                action = 'typo'
            register(routes, method, path, handler, action)

        async def read_body(request, limit=1000000):
            return {}

        def response(status, data):
            return JSONResponse(data, status_code=status)

        self.app = FastAPI()
        common = {'session': lambda request: ({'csrf': 'legacy'}, ''), 'response': response,
                  'read_body': read_body}
        with patch.object(TradingRoutes, 'add', register_misconfigured):
            for factory in (pg_cards, pg_catalog):
                self.app.include_router(factory(18766, self.sessions, '/unused', **common))
        with patch('fastapi_pg_catalog.check_schema', new_callable=AsyncMock), ExitStack() as patches:
            writes = [patches.enter_context(patch(target)) for target in (
                'platform_pg_manual_offer.create', 'platform_pg_card_edit.save_card',
                'platform_pg_chats.set_recipient',
            )]
            for path in ('/api/offers/create', '/api/terms/3/card', '/api/recipient'):
                result = await self.request('POST', path, headers={
                    'origin': 'http://127.0.0.1:18766', 'x-csrf-token': 'legacy',
                })
                self.assertEqual(result.status_code, 500)
            for write in writes:
                write.assert_not_called()

    async def test_csrf_rejection_and_public_download_registration(self):
        old = await self.request('POST', '/api/chat',
                                   headers={'origin': 'http://127.0.0.1:18766', 'x-test-legacy': 'yes'})
        new = await self.request('POST', '/api/client/v1/trading/chat', headers={'x-test-staff': 'yes'})
        self.assertEqual((old.status_code, new.status_code), (403, 403))
        with patch('fastapi_pg_downloads.check_schema', new_callable=AsyncMock), patch(
            'platform_pg_documents.public_download', return_value=('public.pdf', b'public'),
        ):
            public = await self.request('GET', '/public/documents/token', headers={})
        absent = await self.request('GET', '/api/client/v1/trading/public/documents/token',
                                    headers={'x-test-staff': 'yes'})
        self.assertEqual((public.status_code, public.content), (200, b'public'))
        self.assertEqual(absent.status_code, 404)
