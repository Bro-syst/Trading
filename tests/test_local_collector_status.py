"""The collector status light only observes that the collector's port accepts a connection."""
import asyncio
import json
import socket
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock
from uuid import uuid4

from local_analysis.app import create_app

ORIGIN = 'http://127.0.0.1:8769'


async def call(app, path, *, method='GET', body=None, headers=()):
    raw = json.dumps(body).encode() if body is not None else b''
    request_headers = [(b'host', b'127.0.0.1:8769'), (b'content-type', b'application/json')]
    request_headers += [(key.encode(), value.encode()) for key, value in headers]
    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': method, 'scheme': 'http',
             'path': path, 'raw_path': path.encode(), 'query_string': b'', 'headers': request_headers,
             'client': ('127.0.0.1', 1234), 'server': ('127.0.0.1', 8769), 'root_path': ''}
    sent, delivered = [], False
    async def receive():
        nonlocal delivered
        if not delivered:
            delivered = True
            return {'type': 'http.request', 'body': raw, 'more_body': False}
        await asyncio.sleep(100)
    async def send(message):
        sent.append(message)
    await app(scope, receive, send)
    start = next(item for item in sent if item['type'] == 'http.response.start')
    data = b''.join(item.get('body', b'') for item in sent if item['type'] == 'http.response.body')
    return start['status'], dict(start['headers']), json.loads(data) if data else None


class FakeCollector:
    """A listener that records every byte it is sent."""
    def __init__(self):
        self.server = socket.socket()
        self.server.bind(('127.0.0.1', 0))
        self.server.listen(5)
        self.port = self.server.getsockname()[1]
        self.received = []
        self.connections = 0
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                client, _ = self.server.accept()
            except OSError:
                return
            self.connections += 1
            client.settimeout(0.5)
            try:
                self.received.append(client.recv(1024))
            except OSError:
                pass
            client.close()

    def close(self):
        self.server.close()


def signal(collector_port):
    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        (root / 'archive' / '_события').mkdir(parents=True)
        app = create_app(root / 'archive', root / 'state.sqlite', namespace=str(uuid4()), password='synthetic',
                         origin=ORIGIN, collector_port=collector_port)

        async def scenario():
            status, headers, _ = await call(app, '/local/v1/login', method='POST', body={'password': 'synthetic'},
                                            headers=[('origin', ORIGIN)])
            assert status == 200
            auth = [('cookie', headers[b'set-cookie'].decode().split(';')[0])]
            first = await call(app, '/local/v1/diagnostics', headers=auth)
            second = await call(app, '/local/v1/diagnostics', headers=auth)
            return first, second
        return asyncio.run(scenario())


class CollectorStatusTest(unittest.TestCase):
    def test_listening_port_is_available_and_nothing_is_sent(self):
        fake = FakeCollector()
        try:
            (status, _, body), (_, _, again) = signal(fake.port)
        finally:
            fake.close()
        self.assertEqual(status, 200)
        self.assertEqual(body['collector']['state'], 'available')
        self.assertRegex(body['collector']['observed_at'], r'^\d{4}-\d{2}-\d{2}T')
        # The other three signals are still unobserved.
        for name in ('delivery', 'tunnel', 'webhook'):
            self.assertEqual(body[name], {'state': 'unknown', 'observed_at': None})
        # The probe sends no bytes, and a second read within seconds reuses the first result.
        self.assertTrue(all(chunk == b'' for chunk in fake.received))
        self.assertEqual(fake.connections, 1)
        self.assertEqual(again['collector'], body['collector'])

    def test_closed_port_is_unavailable(self):
        fake = FakeCollector()
        port = fake.port
        fake.close()
        (_, _, body), _ = signal(port)
        self.assertEqual(body['collector']['state'], 'unavailable')
        self.assertIsNotNone(body['collector']['observed_at'])

    def test_timeout_and_other_errors_are_unknown(self):
        for error in (TimeoutError(), OSError('network unreachable')):
            with mock.patch('local_analysis.app.socket.create_connection', side_effect=error):
                (_, _, body), _ = signal(8768)
            self.assertEqual(body['collector']['state'], 'unknown', repr(error))

    def test_without_a_configured_port_nothing_is_probed(self):
        with mock.patch('local_analysis.app.socket.create_connection', side_effect=AssertionError('must not probe')):
            (_, _, body), _ = signal(None)
        self.assertEqual(body['collector'], {'state': 'unknown', 'observed_at': None})


if __name__ == '__main__':
    unittest.main()
