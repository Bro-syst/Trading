"""Integration of the portal authentication boundary with the Trading application."""
from contextlib import asynccontextmanager
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

PORTAL_PACKAGE = importlib.util.find_spec('app')


@unittest.skipUnless(PORTAL_PACKAGE, 'Install the backend from portals/backend')
class PortalComposition(unittest.IsolatedAsyncioTestCase):
    def test_shared_database_requires_auth_schema_and_same_endpoint(self):
        from sqlalchemy.engine import make_url

        from fastapi_portal_auth import validate_portal_database

        url = make_url('postgresql+asyncpg://trading@127.0.0.1/db')
        auth = 'postgresql+asyncpg://iam@127.0.0.1:5432/db'
        validate_portal_database(url, SimpleNamespace(database_url=auth, database_schema='auth'))
        with self.assertRaises(ValueError):
            validate_portal_database(url, SimpleNamespace(database_url=auth, database_schema='public'))
        with self.assertRaises(ValueError):
            validate_portal_database(url, SimpleNamespace(database_url=auth + '_other', database_schema='auth'))

    async def test_combined_lifespan_releases_portal_engine_on_shutdown_and_failed_start(self):

        from fastapi_portal_auth import integrated_lifespan

        events = []

        @asynccontextmanager
        async def trading(_):
            events.append('trading:startup')
            try:
                yield
            finally:
                events.append('trading:shutdown')

        dispose = AsyncMock(side_effect=lambda: events.append('portal:dispose'))
        ready = AsyncMock(return_value=SimpleNamespace(ready=True))
        lifespan = integrated_lifespan(trading)
        with patch('fastapi_portal_auth.evaluate_runtime_readiness', ready), patch(
            'fastapi_portal_auth.dispose_engine', dispose
        ):
            async with lifespan(None):
                events.append('serving')
            ready.return_value = SimpleNamespace(ready=False, reason='schema_revision_mismatch')
            with self.assertRaisesRegex(RuntimeError, 'schema_revision_mismatch'):
                async with lifespan(None):
                    self.fail('Application started with an invalid schema')
        self.assertEqual(events, [
            'trading:startup', 'serving', 'trading:shutdown', 'portal:dispose',
            'trading:startup', 'trading:shutdown', 'portal:dispose',
        ])

    async def test_readiness_detects_portal_failure_after_start(self):
        from httpx import ASGITransport, AsyncClient

        from fastapi_search import create_app

        @asynccontextmanager
        async def sessions():
            yield object()

        with TemporaryDirectory() as temp:
            probe = AsyncMock(return_value=SimpleNamespace(ready=True))
            with patch('platform_pg_migrate.check_schema', new_callable=AsyncMock), patch(
                'fastapi_portal_auth.evaluate_runtime_readiness', probe
            ):
                application = create_app(Path(temp), 18814, pg_sessions=sessions,
                                         source_root=Path(temp), portal_auth=True)
                async with AsyncClient(transport=ASGITransport(app=application),
                                       base_url='http://127.0.0.1:18814') as http:
                    self.assertEqual((await http.get('/health/ready')).status_code, 200)
                    probe.return_value = SimpleNamespace(ready=False)
                    self.assertEqual((await http.get('/health/ready')).status_code, 503)
                    self.assertEqual((await http.get('/health/live')).status_code, 200)

    async def test_routes_scope_errors_csrf_and_match_legacy_boundary(self):
        from httpx import ASGITransport, AsyncClient

        from app.infrastructure.config.settings import get_settings
        from app.modules.client_iam.api.dependencies import get_client_auth_service
        from app.modules.client_iam.application.errors import ClientAuthError
        from fastapi_search import create_app

        settings = get_settings()
        seen = []

        class Service:
            async def current_principal(self, token):
                seen.append(token)
                raise ClientAuthError('client_session_invalid')

        with TemporaryDirectory() as temp:
            root = Path(temp)
            application = create_app(root, 18814, pg_sessions=object(), source_root=root, portal_auth=True)
            application.dependency_overrides[get_client_auth_service] = Service
            async with AsyncClient(transport=ASGITransport(app=application),
                                   base_url='http://127.0.0.1:18814') as http:
                self.assertEqual((await http.get('/api/chat-directory')).json(), {'error': 'Требуется вход'})
                self.assertEqual((await http.get('/api/client/v1/trading/chat-directory', headers={'Host': 'localhost'})).status_code, 403)
                self.assertEqual(seen, [])
                http.cookies.set(settings.client_access_cookie_name, 'revoked')
                response = await http.get('/api/client/v1/trading/chat-directory')
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.json()['code'], 'client_session_invalid')
                self.assertEqual(seen, ['revoked'])
                self.assertTrue(response.headers['X-Request-ID'])
                self.assertEqual((await http.get('/api/client/v1/users/me')).status_code, 401)
                self.assertEqual((await http.get('/api/client/v1/trading/public/documents/test')).status_code, 404)
                self.assertEqual((await http.get('/api/admin/v1/trading/chat-directory')).status_code, 404)
                self.assertEqual((await http.post('/api/client/v1/auth/login', json={})).json()['code'], 'validation_error')

                class ActiveService:
                    async def current_principal(self, token):
                        return object()

                application.dependency_overrides[get_client_auth_service] = ActiveService
                http.cookies.set(settings.client_csrf_cookie_name, 'test')
                response = await http.post('/api/client/v1/trading/chat', json={})
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json()['code'], 'csrf_failed')
                response = await http.post('/api/client/v1/trading/chat', json={},
                                     headers={'Origin': 'https://outside.example', settings.csrf_header_name: 'test'})
                self.assertEqual(response.status_code, 403)

    async def test_deal_routes_require_client_session_and_derive_actor(self):
        from httpx import ASGITransport, AsyncClient

        from app.infrastructure.config.settings import get_settings
        from app.modules.client_iam.api.dependencies import get_client_auth_service
        from fastapi_search import create_app

        settings = get_settings()
        identity = SimpleNamespace(user_id='employee-id', email='employee@example.test')
        database = SimpleNamespace(commit=AsyncMock())

        class ActiveService:
            async def current_principal(self, token):
                return SimpleNamespace(identity=identity)

        @asynccontextmanager
        async def sessions():
            yield database

        with TemporaryDirectory() as temp:
            root = Path(temp)
            application = create_app(root, 18814, pg_sessions=sessions, source_root=root, portal_auth=True)
            application.dependency_overrides[get_client_auth_service] = ActiveService
            transport = ASGITransport(app=application)
            async with AsyncClient(transport=transport, base_url='http://127.0.0.1:18814') as http:
                self.assertEqual((await http.post('/api/deals', json={})).status_code, 404)
                self.assertEqual((await http.post('/api/admin/v1/trading/deals', json={})).status_code, 404)
                endpoint = '/api/client/v1/trading/deals'
                self.assertEqual((await http.post(endpoint, json={})).status_code, 403)
                http.cookies.set(settings.client_csrf_cookie_name, 'test')
                headers = {
                    'Origin': settings.client_panel_frontend_origin,
                    settings.csrf_header_name: 'test',
                }
                with patch('fastapi_pg_deals.check_schema', new_callable=AsyncMock), \
                     patch('platform_pg_write_gateway.acquire', new_callable=AsyncMock), \
                     patch('platform_pg_deals.create', new_callable=AsyncMock, return_value={'item': {}}) as create:
                    response = await http.post(endpoint, json={'term_id': 1}, headers=headers)
                self.assertEqual(response.status_code, 200)
                create.assert_awaited_once_with(
                    database, {'term_id': 1}, {'id': identity.user_id, 'name': identity.email},
                )
                database.commit.assert_awaited_once()
