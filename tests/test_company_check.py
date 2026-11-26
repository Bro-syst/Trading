import json
import unittest
from importlib import util
from unittest.mock import patch

import platform_pg_company_queries as queries

INN = '7707083893'
OGRN = '1027700132195'
SAMPLE = {'suggestions': [{'value': 'ПАО СБЕРБАНК', 'data': {
    'inn': INN, 'ogrn': OGRN, 'kpp': '773601001', 'name': {'full_with_opf': 'ПУБЛИЧНОЕ АКЦИОНЕРНОЕ ОБЩЕСТВО СБЕРБАНК'},
    'state': {'status': 'ACTIVE'}, 'founders': [{'name': 'Банк России', 'share': {'type': 'PERCENT', 'value': 50.0}}],
    'finance': {'income': 100, 'year': 2025}}}]}


class QueryParsing(unittest.TestCase):
    def test_inn_ogrn_and_copied_spacing(self):
        self.assertEqual(queries.parse_company_query(INN), ('inn', INN))
        self.assertEqual(queries.parse_company_query(' 7707 083-893 '), ('inn', INN))
        self.assertEqual(queries.parse_company_query(OGRN), ('ogrn', OGRN))
        self.assertEqual(queries.parse_company_query('304500116000157'), ('ogrn', '304500116000157'))

    def test_clear_messages_for_mistakes(self):
        for raw, part in (('', 'только цифры'), ('abc', 'только цифры'), ('77070', '5 цифр'), ('7707083894', 'ИНН не прошёл'),
                          ('1027700132196', 'ОГРН не прошёл'), (None, 'ИНН'), (7707083893, 'ИНН')):
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, part):
                queries.parse_company_query(raw)


class CompanyCheck(unittest.TestCase):
    def test_lookup_by_inn_returns_full_provider_data_and_sends_only_the_number(self):
        seen = []
        def provider(identifiers, token):
            seen.append((identifiers, token))
            return json.dumps(SAMPLE).encode()
        result = queries.check_company(INN, 'key', read_provider=provider)
        self.assertEqual(seen, [({'inn': INN, 'kpp': None, 'ogrn': None}, 'key')])
        self.assertEqual((result['state'], result['query']), ('ok', {'kind': 'inn', 'value': INN}))
        self.assertEqual(result['candidates'][0]['data']['founders'][0]['name'], 'Банк России')
        self.assertEqual(result['candidates'][0]['provider_fields'], {'value': 'ПАО СБЕРБАНК'})

    def test_lookup_by_ogrn(self):
        seen = []
        queries.check_company(OGRN, 'key', read_provider=lambda i, t: seen.append(i) or json.dumps(SAMPLE).encode())
        self.assertEqual(seen, [{'inn': None, 'kpp': None, 'ogrn': OGRN}])

    def test_missing_key_and_not_found_are_states_not_errors(self):
        never = lambda i, t: self.fail('the provider must not be called without a key')
        self.assertEqual(queries.check_company(INN, '', read_provider=never)['error_code'], 'authentication')
        empty = queries.check_company(INN, 'key', read_provider=lambda i, t: b'{"suggestions": []}')
        self.assertEqual((empty['state'], empty['candidates']), ('not_found', []))

    def test_invalid_number_never_reaches_the_provider(self):
        with self.assertRaises(ValueError):
            queries.check_company('7707083894', 'key', read_provider=lambda i, t: self.fail('called'))


@unittest.skipUnless(all(util.find_spec(module) for module in ('fastapi', 'sqlalchemy')), 'requires platform test dependencies')
class Route(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from fastapi import FastAPI, HTTPException, Request
        from fastapi.responses import JSONResponse
        from fastapi_pg_company_check import pg_company_check

        async def client_access(request: Request):
            if request.headers.get('x-test-staff') != 'yes':
                raise HTTPException(401)
            if request.method == 'POST' and request.headers.get('x-csrf-token') != 'staff':
                raise HTTPException(403)

        def legacy_session(request):
            return ({'csrf': 'legacy'} if request.headers.get('x-test-legacy') == 'yes' else None), ''

        async def read_body(request, limit=1000000):
            self.limit = limit
            return await request.json()

        self.app = FastAPI()
        for access in (None, client_access):
            self.app.include_router(pg_company_check(18766, session=legacy_session, response=lambda s, d: JSONResponse(d, status_code=s),
                                                     read_body=read_body, client_access=access))

    async def post(self, path, body, headers):
        raw = json.dumps(body).encode()
        headers = {'host': '127.0.0.1:18766', 'content-type': 'application/json', 'content-length': str(len(raw)), **headers}
        messages = []
        async def receive():
            return {'type': 'http.request', 'body': raw, 'more_body': False}
        async def send(message):
            messages.append(message)
        await self.app({'type': 'http', 'method': 'POST', 'path': path, 'scheme': 'http', 'query_string': b'', 'raw_path': path.encode(),
                        'headers': [(k.encode(), v.encode()) for k, v in headers.items()]}, receive, send)
        return messages[0]['status'], json.loads(b''.join(m.get('body', b'') for m in messages[1:]) or b'null')

    async def test_both_prefixes_need_their_own_access_and_csrf(self):
        client = {'x-test-staff': 'yes', 'x-csrf-token': 'staff'}
        legacy = {'origin': 'http://127.0.0.1:18766', 'x-test-legacy': 'yes', 'x-csrf-token': 'legacy'}
        self.assertEqual((await self.post('/api/client/v1/trading/company-check', {'query': INN}, {}))[0], 401)
        self.assertEqual((await self.post('/api/client/v1/trading/company-check', {'query': INN}, {'x-test-staff': 'yes'}))[0], 403)
        self.assertEqual((await self.post('/api/company-check', {'query': INN}, {'x-test-legacy': 'yes', 'x-csrf-token': 'legacy'}))[0], 403)
        reply = {'query': {'kind': 'inn', 'value': INN}, 'state': 'ok', 'candidates': []}
        with patch('platform_pg_company_queries.check_company', return_value=reply) as check:
            self.assertEqual(await self.post('/api/client/v1/trading/company-check', {'query': INN}, client), (200, reply))
            self.assertEqual(await self.post('/api/company-check', {'query': INN}, legacy), (200, reply))
            self.assertEqual(check.call_count, 2)

    async def test_bad_input_is_a_clear_conflict(self):
        client = {'x-test-staff': 'yes', 'x-csrf-token': 'staff'}
        status, body = await self.post('/api/client/v1/trading/company-check', {'query': '123'}, client)
        self.assertEqual(status, 409)
        self.assertIn('3 цифр', body['error'])
        self.assertEqual((await self.post('/api/client/v1/trading/company-check', {'query': INN, 'x': 1}, client))[0], 409)


if __name__ == '__main__':
    unittest.main()
