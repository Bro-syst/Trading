"""HTTP error handling for the Telegram client router, with isolated dependencies."""
import unittest
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient

import fastapi_pg_telegram as api


class TelegramHTTPFailures(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        async def access(request: Request):
            request.state.trading_actor = {'id': 'test'}
        app = FastAPI()
        app.include_router(api.pg_telegram(None, access))
        self.client = AsyncClient(transport=ASGITransport(app=app), base_url='http://test')
        self.addAsyncCleanup(self.client.aclose)

    def assert_safe(self, response, status, code):
        self.assertEqual(response.status_code, status)
        body = response.json()
        self.assertEqual(body['code'], code)
        self.assertEqual(UUID(body['request_id']).version, 4)
        self.assertNotIn('secret-path', response.text)
        self.assertEqual(response.headers['cache-control'], 'no-store')

    async def test_file_lookups_report_domain_and_storage_failures_safely(self):
        for suffix in ('/message-files/by-key/' + str(uuid4()), '/message-files/' + str(uuid4())):
            with self.subTest(suffix=suffix):
                with patch.object(api.files, 'get_file', new_callable=AsyncMock,
                                  side_effect=api.service.TelegramError(404, 'file_not_found')):
                    self.assert_safe(await self.client.get(api.PREFIX + suffix), 404, 'file_not_found')
                with patch.object(api.files, 'get_file', new_callable=AsyncMock,
                                  side_effect=RuntimeError('secret-path')):
                    self.assert_safe(await self.client.get(api.PREFIX + suffix), 503, 'storage_unavailable')

    async def test_preview_malformed_body_and_storage_error(self):
        response = await self.client.post(api.PREFIX + '/messages/preview', content=b'{bad',
                                          headers={'content-type': 'application/json'})
        self.assert_safe(response, 422, 'invalid_request')
        with patch.object(api.preview_service, 'preview', new_callable=AsyncMock,
                          side_effect=RuntimeError('secret-path')):
            response = await self.client.post(api.PREFIX + '/messages/preview', json={})
        self.assert_safe(response, 503, 'storage_unavailable')

    async def test_upload_fails_closed_when_key_or_storage_unavailable(self):
        payload = {'name': 'a.txt', 'mime_type': 'text/plain', 'content_base64': 'YQ=='}
        headers = {'idempotency-key': str(uuid4())}
        with patch.object(api.service, 'load_key', side_effect=OSError('secret-path')):
            response = await self.client.post(api.PREFIX + '/message-files', json=payload, headers=headers)
        self.assert_safe(response, 503, 'storage_unavailable')
        with patch.object(api.service, 'load_key', return_value=b'k' * 32), \
             patch.object(api.roles, 'execute', new_callable=AsyncMock, side_effect=RuntimeError('secret-path')):
            response = await self.client.post(api.PREFIX + '/message-files', json=payload, headers=headers)
        self.assert_safe(response, 503, 'storage_unavailable')
