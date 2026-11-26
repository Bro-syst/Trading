import asyncio
import json
import os
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock
from uuid import uuid4
from local_analysis.app import create_app
from local_analysis.telegram_health import TelegramHealth
from test_local_collector_status import call, ORIGIN

TOKEN = '123:synthetic_token'

class Response:
    status = 200
    def __init__(self, payload): self.payload = payload
    def read(self, maximum): return self.payload[:maximum]

class Connection:
    def __init__(self, payload): self.response = Response(payload); self.requests = []
    def request(self, *args, **kwargs): self.requests.append((args, kwargs))
    def getresponse(self): return self.response
    def close(self): pass

def payload(url='https://secret.example/hook', count=0, last=None):
    info = {'url': url, 'pending_update_count': count, 'last_error_message': 'secret error'}
    if last is not None: info['last_error_date'] = last
    return json.dumps({'ok': True, 'result': info}).encode()

class TelegramHealthTest(unittest.TestCase):
    def test_states_and_redaction(self):
        cases = [(payload('', 0), 'webhook_not_set'), (payload(count=2, last=1700000000), 'queued'),
                 (payload(last=1700000000), 'past_error'), (payload(), 'empty_queue'), (b'bad', 'unknown'),
                 (b'x' * 16385, 'unknown')]
        for response, expected in cases:
            conn = Connection(response)
            with self.subTest(expected=expected), mock.patch.dict(os.environ, {'TELEGRAM_HEALTH_BOT_TOKEN': TOKEN}), mock.patch('local_analysis.telegram_health.http.client.HTTPSConnection', return_value=conn) as create:
                result = TelegramHealth()._probe(TOKEN)
                self.assertEqual(result['state'], expected)
                self.assertIsNotNone(result['observed_at'])
                self.assertNotIn('secret', json.dumps(result))
                self.assertNotIn(TOKEN, json.dumps(result))
                create.assert_called_once_with('api.telegram.org', timeout=3)
                self.assertEqual(conn.requests[0][0][0], 'GET')
                self.assertTrue(conn.requests[0][0][1].endswith('/getWebhookInfo'))

    def test_disabled_error_and_cache(self):
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch('local_analysis.telegram_health.http.client.HTTPSConnection') as connect:
            self.assertEqual(TelegramHealth().read()['state'], 'not_configured')
            connect.assert_not_called()
        with mock.patch.dict(os.environ, {'TELEGRAM_HEALTH_BOT_TOKEN': TOKEN}), mock.patch('local_analysis.telegram_health.http.client.HTTPSConnection', side_effect=OSError('secret ' + TOKEN)) as connect:
            probe = TelegramHealth(); probe.read()
            self.wait_for_worker(probe)
            first = probe.read(); second = probe.read()
            self.assertEqual(first, second); self.assertEqual(first['state'], 'unknown'); self.assertNotIn(TOKEN, str(first)); self.assertEqual(connect.call_count, 1)

    @staticmethod
    def wait_for_worker(probe):
        worker = probe.worker
        if worker is not None:
            worker.join(timeout=1)
            assert not worker.is_alive()

    def test_stalled_worker_never_blocks_or_accumulates_and_late_result_is_unknown(self):
        started, release = threading.Event(), threading.Event()
        def stalled(token):
            started.set(); release.wait(2)
            return TelegramHealth._result('empty_queue', observed=True, pending=0)
        with mock.patch.dict(os.environ, {'TELEGRAM_HEALTH_BOT_TOKEN': TOKEN}), mock.patch('local_analysis.telegram_health._TIMEOUT', 0.02), mock.patch.object(TelegramHealth, '_probe', side_effect=stalled) as run:
            probe = TelegramHealth()
            before = time.monotonic(); self.assertEqual(probe.read()['state'], 'unknown')
            self.assertLess(time.monotonic() - before, 0.1); self.assertTrue(started.wait(1))
            for _ in range(100): self.assertEqual(probe.read()['state'], 'unknown')
            self.assertEqual(run.call_count, 1)
            time.sleep(0.03); release.set(); self.wait_for_worker(probe)
            result = probe.read()
            self.assertEqual(result['state'], 'unknown'); self.assertIsNotNone(result['observed_at'])
            self.assertEqual(run.call_count, 1)

    def test_token_change_cannot_return_previous_bot_result(self):
        started, release = threading.Event(), threading.Event()
        def stalled(token):
            started.set(); release.wait(2)
            return TelegramHealth._result('empty_queue', observed=True, pending=0)
        with mock.patch.dict(os.environ, {'TELEGRAM_HEALTH_BOT_TOKEN': TOKEN}), mock.patch.object(TelegramHealth, '_probe', side_effect=stalled):
            probe = TelegramHealth(); probe.read(); self.assertTrue(started.wait(1))
            os.environ['TELEGRAM_HEALTH_BOT_TOKEN'] = '456:other'
            self.assertEqual(probe.read()['state'], 'unknown')
            release.set(); self.wait_for_worker(probe)
            self.assertEqual(probe.read()['state'], 'unknown')
            self.wait_for_worker(probe)

    def test_endpoint_requires_session_and_does_not_leak(self):
        with TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'TELEGRAM_HEALTH_BOT_TOKEN': TOKEN}), mock.patch('local_analysis.telegram_health.http.client.HTTPSConnection', return_value=Connection(payload(count=4))):
            root = Path(tmp); (root / 'archive' / '_события').mkdir(parents=True)
            app = create_app(root / 'archive', root / 'state.sqlite', namespace=str(uuid4()), password='synthetic', origin=ORIGIN)
            async def scenario():
                denied = await call(app, '/local/v1/telegram-health')
                login = await call(app, '/local/v1/login', method='POST', body={'password':'synthetic'}, headers=[('origin', ORIGIN)])
                cookie = login[1][b'set-cookie'].decode().split(';')[0]
                allowed = await call(app, '/local/v1/telegram-health', headers=[('cookie', cookie)])
                for _ in range(100):
                    if allowed[2]['state'] == 'queued': break
                    await asyncio.sleep(0.005)
                    allowed = await call(app, '/local/v1/telegram-health', headers=[('cookie', cookie)])
                return denied, allowed
            denied, allowed = asyncio.run(scenario())
            self.assertEqual(denied[0], 401); self.assertEqual(allowed[0], 200)
            self.assertEqual(allowed[2]['state'], 'queued'); self.assertEqual(allowed[2]['pending_update_count'], 4)
            self.assertNotIn('secret', str(allowed)); self.assertNotIn(TOKEN, str(allowed))

if __name__ == '__main__': unittest.main()
