import json
import unittest
from uuid import uuid4
from urllib.error import HTTPError

from platform_pg_company_queries import suggest


class SuggestTest(unittest.TestCase):
    def test_queries_and_normalization(self):
        for query in ('7707083893', '1234567890123', 'ООО Пример'):
            calls = []
            def provider(value, token):
                calls.append((value, token))
                return json.dumps({'suggestions': [{'data': {'name': {'full_with_opf': 'ООО Пример'}, 'inn': '7707083893', 'ogrn': '1234567890123'}}]}).encode()
            result = suggest({'kind':'dadata_suggest_request', 'schema_version':3, 'request_id':str(uuid4()), 'query':query}, 'synthetic', read_provider=provider)
            self.assertEqual(calls, [(query, 'synthetic')])
            self.assertEqual(result['state'], 'ok')
            self.assertEqual(result['candidates'][0], {'name':'ООО Пример','inn':'7707083893','kpp':None,'ogrn':'1234567890123'})

    def test_errors_and_invalid_input(self):
        request = {'kind':'dadata_suggest_request','schema_version':3,'request_id':str(uuid4()),'query':'Тест'}
        self.assertEqual(suggest(request, '')['error_code'], 'authentication')
        def rate_limit(query, token):
            raise HTTPError('https://example.invalid', 429, '', {}, None)
        self.assertEqual(suggest(request, 'x', read_provider=rate_limit)['error_code'], 'rate_limited')
        self.assertEqual(suggest(request, 'x', read_provider=lambda *_: b'bad')['error_code'], 'invalid_response')
        for value in (' ', 'x' * 513, None):
            with self.assertRaises(ValueError):
                suggest({**request, 'query':value}, 'x')
