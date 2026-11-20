"""Agent HTTP contract across the legacy and FastAPI adapters."""
import asyncio
from contextlib import closing
import http.client
import importlib.util
import json
import shutil
import sqlite3
import threading
import unittest
from unittest.mock import patch

import test_invoice_independent as fixture
import web

KEY = 'a' * 43
OPERATION = 'parity-operation-0001'
HOST = 'agent-gateway.invalid'


@unittest.skipUnless(importlib.util.find_spec('fastapi'), 'Install requirements-platform.txt')
class AgentParity(unittest.TestCase):
    setUp = fixture.InvoiceIndependent.setUp
    cli = fixture.InvoiceIndependent.cli
    snapshot = fixture.InvoiceIndependent.snapshot
    message = fixture.InvoiceIndependent.message
    company_offer = fixture.InvoiceIndependent.company_offer
    invoice = fixture.InvoiceIndependent.invoice

    def test_authorization_idempotency_and_errors(self):
        from fastapi_search import create_app

        second = self.root.parent / 'agent-asgi'
        shutil.copytree(self.root, second)
        server = web.ThreadingHTTPServer(('127.0.0.1', 0), web.Handler)
        server.root = self.root
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        app = create_app(second, server.server_port, {})

        async def asgi(path, payload, headers):
            body = json.dumps(payload).encode()
            headers = {'host':HOST, 'content-type':'application/json', 'content-length':str(len(body)), **headers}
            messages = []
            async def receive():
                return {'type':'http.request', 'body':body, 'more_body':False}
            async def send(message):
                messages.append(message)
            await app({'type':'http','method':'POST','path':path,'scheme':'http',
                       'query_string':b'', 'headers':[(k.encode(),v.encode()) for k,v in headers.items()]}, receive, send)
            return messages[0]['status'], json.loads(messages[1]['body'])

        def legacy(path, payload, headers):
            conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=10)
            try:
                conn.request('POST', path, json.dumps(payload), {'Host':HOST,'Content-Type':'application/json', **headers})
                response = conn.getresponse()
                return response.status, json.loads(response.read())
            finally:
                conn.close()

        cases = [
            ('/agent/v1/query', {'command':'status','payload':{}}, {}, 401),
            ('/agent/unknown', {}, {'Authorization':'Bearer '+KEY}, 404),
            ('/agent/v1/query', [], {'Authorization':'Bearer '+KEY}, 422),
            ('/agent/v1/query', {'command':'status','payload':{}}, {'Authorization':'Bearer '+KEY}, 200),
            ('/agent/v1/query', {'command':'status','payload':{}}, {'Authorization':'Bearer '+'b'*43}, 401),
            ('/agent/v1/query', {'command':'status','payload':{}}, {'Authorization':'Bearer '+KEY,'Host':'wrong'}, 401),
            ('/agent/v1/execute', {'command':'chat','payload':{'name':'Parity Test'}}, {'Authorization':'Bearer '+KEY}, 422),
            ('/agent/v1/execute', {'command':'backup','payload':{}}, {'Authorization':'Bearer '+KEY,'Idempotency-Key':OPERATION}, 422),
            ('/agent/v1/execute', {'command':'chat','payload':{'name':'Parity Test'}}, {'Authorization':'Bearer '+KEY,'Idempotency-Key':OPERATION}, 200),
            ('/agent/v1/execute', {'command':'chat','payload':{'name':'Parity Test'}}, {'Authorization':'Bearer '+KEY,'Idempotency-Key':OPERATION}, 200),
            ('/agent/v1/execute', {'command':'chat','payload':{'name':'Different'}}, {'Authorization':'Bearer '+KEY,'Idempotency-Key':OPERATION}, 409),
        ]
        with patch.dict('os.environ', {'AGENT_API_KEY':KEY, 'AGENT_API_PROXY_HOST':HOST}):
            for path, payload, headers, expected in cases:
                with self.subTest(path=path, payload=payload, headers=headers):
                    old = legacy(path, payload, headers)
                    new = asyncio.run(asgi(path, payload, {k.lower():v for k,v in headers.items()}))
                    self.assertEqual(old, new)
                    self.assertEqual(old[0], expected, old)
        for root in (self.root, second):
            with closing(sqlite3.connect(root/'registry.sqlite')) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM chats WHERE name='Parity Test'").fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM operations WHERE key=?", ('agent:'+OPERATION,)).fetchone()[0], 1)
