"""Route-boundary tests; no database or real user data."""
import json
import sys
import types
import unittest
from unittest.mock import AsyncMock, patch

import platform_pg_api


class Session:
    async def __aenter__(self): return self
    async def __aexit__(self, *args): pass
    async def execute(self, *args): pass
    async def scalar(self, *args): return 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'


async def request(app, command, payload, *, execute=False, key=None):
    body = json.dumps({'command': command, 'payload': payload}).encode()
    path = '/agent/v1/execute' if execute else '/agent/v1/query'
    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1',
             'method': 'POST', 'scheme': 'http', 'path': path,
             'raw_path': path.encode(), 'query_string': b'', 'server': ('test', 80),
             'client': ('test', 1), 'headers': [(b'content-type', b'application/json'),
                 (b'content-length', str(len(body)).encode())]}
    if key is not None: scope['headers'].append((b'idempotency-key', key.encode()))
    sent = []
    received = False
    async def receive():
        nonlocal received
        if not received:
            received = True
            return {'type': 'http.request', 'body': body, 'more_body': False}
        return {'type': 'http.disconnect'}
    async def send(message): sent.append(message)
    await app(scope, receive, send)
    return sent[0]['status'], json.loads(sent[1]['body'])


class V3RouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_capabilities_and_v3_errors(self):
        app = platform_pg_api.create_app(lambda: Session())
        class ResultTooLarge(ValueError): pass
        module = types.SimpleNamespace(ResultTooLarge=ResultTooLarge, dispatch=AsyncMock(side_effect=ResultTooLarge()))
        with patch('agent_api.authorize', return_value=True), \
             patch('platform_pg_migrate.check_schema', new=AsyncMock()), \
             patch.dict(sys.modules, {'platform_pg_company_queries': module}):
            code, value = await request(app, 'capabilities', {'schema_version': 3})
            self.assertEqual(code, 200)
            self.assertEqual(value['features'], [])
            self.assertNotIn('position-confirm', {item['command'] for item in value['commands']})
            self.assertNotIn('source-event-register', {item['command'] for item in value['commands']})
            self.assertEqual(value['instance_ref'], 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa')
            code, value = await request(app, 'company-find', {'schema_version': 3})
            self.assertEqual((code, value['error']['code'], value['schema_version']), (422, 'result_too_large', 3))
            code, value = await request(app, 'capabilities', {'schema_version': 3, 'extra': 1})
            self.assertEqual((code, value['error']['code']), (422, 'invalid_input'))
