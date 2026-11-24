"""Offline adapter and execution-loop safety checks for Telegram delivery."""
import asyncio
import io
import json
import unittest
from unittest.mock import AsyncMock, patch
from urllib.error import HTTPError

import platform_pg_telegram_transport as transport
import platform_pg_telegram_worker as worker


class Adapter(unittest.IsolatedAsyncioTestCase):
    async def test_endpoint_validation_and_disabled_proxy(self):
        for endpoint in ('https://127.0.0.1:123', 'http://localhost:123', 'http://127.0.0.1',
                         'http://user@127.0.0.1:123', 'http://127.0.0.1:123/path', 'http://127.0.0.1:123?q=1'):
            with self.subTest(endpoint=endpoint), patch.dict('os.environ', {'TRADING_TELEGRAM_CLOSED_TEST': '1', 'TRADING_TELEGRAM_FAKE_API_BASE': endpoint}):
                with self.assertRaises(ValueError): transport.BotAPI()
        with patch.dict('os.environ', {'TRADING_TELEGRAM_CLOSED_TEST': '0', 'TRADING_TELEGRAM_FAKE_API_BASE': 'http://127.0.0.1:123'}):
            with self.assertRaises(ValueError): transport.BotAPI()

    async def test_only_direct_consistent_responses_are_trusted(self):
        class Response:
            def __init__(self, status, body): self.status, self.body = status, body
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self, limit): return self.body[:limit]
        with patch.dict('os.environ', {'TRADING_TELEGRAM_CLOSED_TEST': '1', 'TRADING_TELEGRAM_FAKE_API_BASE': 'http://127.0.0.1:123'}):
            api = transport.BotAPI()
        cases = [(200, b'not json', False), (200, b'[]', False), (200, b'x'*65537, False),
                 (400, b'{"ok":true}', False), (200, b'{"ok":false,"error_code":400}', False),
                 (200, b'{"ok":true,"result":{"message_id":9}}', True)]
        for status, raw, trusted in cases:
            with self.subTest(status=status, raw=raw[:20]), patch.object(api.opener, 'open', return_value=Response(status, raw)):
                self.assertEqual(api._request('42:fake', 'sendMessage', b'{}', 'application/json')['trusted'], trusted)
        with patch.object(api.opener, 'open', side_effect=HTTPError('http://127.0.0.1', 429, 'fake', {}, io.BytesIO(b'{"ok":false,"error_code":429}'))):
            result = api._request('42:fake', 'sendMessage', b'{}', 'application/json')
            self.assertTrue(result['trusted'])
            self.assertEqual(worker.classify(result)['reason_code'], 'rate_limited')
        for token, method in [('bad/token', 'sendMessage'), ('x', 'other')]:
            with self.assertRaises(ValueError): api._request(token, method, b'{}', 'application/json')
        self.assertIsNone(transport._NoRedirect().redirect_request(None, None, 302, '', {}, 'http://evil'))

    async def test_chat_verification_and_caption_attachment(self):
        with patch.dict('os.environ', {'TRADING_TELEGRAM_CLOSED_TEST': '1', 'TRADING_TELEGRAM_FAKE_API_BASE': 'http://127.0.0.1:123'}):
            api = transport.BotAPI()
        for response, expected in [({'trusted': False}, False),
                                   ({'trusted': True, 'body': {'ok': True, 'result': {'id': -55, 'type': 'group'}}}, True),
                                   ({'trusted': True, 'body': {'ok': True, 'result': {'id': -56, 'type': 'group'}}}, False),
                                   ({'trusted': True, 'body': {'ok': True, 'result': {'id': -55, 'type': 'channel'}}}, False)]:
            with patch.object(api, '_request', return_value=response):
                self.assertEqual(await api.check('fake', '-55'), expected)
        part = {'kind': 'file_caption', 'text': 'caption', 'file': {'name': 'x".txt', 'mime_type': 'text/plain'}}
        with patch.object(api, '_request', return_value={'trusted': True}) as req:
            await api.send('fake', '-55', part, b'payload')
            self.assertIn(b'caption', req.call_args.args[2])
            self.assertIn(b'payload', req.call_args.args[2])
            self.assertIn(b'filename="x_.txt"', req.call_args.args[2])
        with self.assertRaises(ValueError): await api.send('fake', '-55', part, None)

    async def test_serve_single_owner_idle_and_clean_stop(self):
        event = asyncio.Event()
        fake = AsyncMock()
        fake.active = True
        fake.start.return_value = True
        fake.run_once.return_value = False
        async def set_stop():
            await asyncio.sleep(.01)
            event.set()
        task = asyncio.create_task(set_stop())
        with patch.object(worker, 'Worker', return_value=fake):
            await worker.serve(None, None, None, event, idle_seconds=.02)
        await task
        fake.stop.assert_awaited_once()
        fake.start.return_value = False
        with patch.object(worker, 'Worker', return_value=fake), self.assertRaises(worker.telegram.TelegramError):
            await worker.serve(None, None, None, asyncio.Event())


class WorkerCommand(unittest.TestCase):
    def test_operator_command_and_safe_failure_output(self):
        import contextlib
        import platform_database
        import platform_pg_migrate
        class Connection:
            async def __aenter__(self): return self
            async def __aexit__(self, *args): pass
        class Engine:
            def connect(self): return Connection()
            async def dispose(self): pass
        argv = ['worker', 'attest-stopped', '--actor', 'tester', '--reason', 'synthetic review', '--stopped']
        engine = Engine()
        output = io.StringIO()
        with patch('sys.argv', argv), patch.object(platform_database, 'database_url', return_value='fake'), \
             patch.object(platform_database, 'create_database', return_value=(engine, None)), \
             patch.object(platform_pg_migrate, 'check_schema', new=AsyncMock()), \
             patch.object(worker, 'attest_stopped', new=AsyncMock(return_value=True)) as attest, contextlib.redirect_stdout(output):
            worker.main()
            self.assertEqual(attest.await_args.kwargs['stopped'], True)
            self.assertEqual(attest.await_args.kwargs['history_reviewed'], False)
            self.assertIn('Attestation recorded', output.getvalue())
        output = io.StringIO()
        with patch('sys.argv', argv), patch.object(platform_database, 'database_url', return_value='fake'), \
             patch.object(platform_database, 'create_database', return_value=(engine, None)), \
             patch.object(platform_pg_migrate, 'check_schema', new=AsyncMock()), \
             patch.object(worker, 'attest_stopped', new=AsyncMock(return_value=False)), contextlib.redirect_stdout(output):
            with self.assertRaises(SystemExit): worker.main()
            self.assertIn('remains restricted', output.getvalue())
        output = io.StringIO()
        with patch('sys.argv', argv), patch.object(platform_database, 'database_url', side_effect=ValueError('fake sensitive value')), contextlib.redirect_stdout(output):
            with self.assertRaises(SystemExit): worker.main()
            self.assertIn('ValueError', output.getvalue())
            self.assertNotIn('fake sensitive value', output.getvalue())

    def test_serve_command_uses_explicit_root_and_fake_transport(self):
        import contextlib
        import platform_database
        import platform_pg_migrate
        class Connection:
            async def __aenter__(self): return self
            async def __aexit__(self, *args): pass
        class Engine:
            def connect(self): return Connection()
            async def dispose(self): pass
        output = io.StringIO()
        with patch('sys.argv', ['worker', 'serve', '--root', '/private/tmp']), \
             patch.object(platform_database, 'database_url', return_value='fake'), \
             patch.object(platform_database, 'create_database', return_value=(Engine(), None)), \
             patch.object(platform_pg_migrate, 'check_schema', new=AsyncMock()), \
             patch.object(transport, 'BotAPI', return_value=object()), \
             patch.object(worker, 'serve', new=AsyncMock()) as serve, contextlib.redirect_stdout(output):
            worker.main()
            self.assertEqual(str(serve.await_args.args[1]), '/private/tmp')
            self.assertIn('Delivery worker stopped', output.getvalue())
