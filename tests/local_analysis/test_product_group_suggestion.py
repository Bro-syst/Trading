"""Product groups for automatic suggestion: the dictionary words reach the form and the model,
and a model group outside the dictionary is dropped instead of failing the run."""
import asyncio
import importlib.util
import json
import tempfile
import unittest
import uuid
from pathlib import Path

from local_analysis.app import create_app
from local_analysis.run_routes import Cancellation
from test_http import call
from web_core import product_group_keywords, product_groups

PURPOSE = ('Оплата по договору 990 от 17.06.2026 за: упаковку, услуги по упаковке, товар, материалы, бумагу, '
           'Древесные материалы, Материалы из дерева, Целлюлоза, Сырье')


class DictionaryTest(unittest.TestCase):
    def test_split_groups_and_words(self):
        groups = product_groups()
        self.assertIn('Стройматериалы', groups)
        self.assertIn('Древесные материалы', groups)
        self.assertIn('Упаковка, тара и бумага', groups)
        self.assertNotIn('Стройматериалы и древесные материалы', groups)
        self.assertEqual(groups[-1], 'Другое / группа не определена')
        words = product_group_keywords()
        self.assertLessEqual(set(words), set(groups))
        self.assertNotIn('Другое / группа не определена', words, 'the fallback group is never suggested')
        self.assertIn('целлюлоз', words['Древесные материалы'])
        self.assertIn('упаков', words['Упаковка, тара и бумага'])
        # General words decide nothing and a bare "тар" would also match "тариф".
        every = {word for items in words.values() for word in items}
        self.assertFalse(every & {'товар', 'материал', 'сырье', 'продукц', 'услуг', 'тар'})
        for items in words.values():
            self.assertEqual(items, [word.lower().replace('ё', 'е') for word in items])
            self.assertEqual(len(items), len(set(items)))


def message_archive(root, text):
    events = root / 'archive' / '_события'; events.mkdir(parents=True)
    (events / '1.json').write_text(json.dumps({'update': {'update_id': 1, 'message': {
        'message_id': 1, 'date': 1700000000, 'chat': {'id': 2}, 'text': text}}}, ensure_ascii=False))


async def login(app, origin):
    _, headers, session = await call(app, 'POST', '/local/v1/login', {'password': 'x'}, [('origin', origin)])
    return [('cookie', headers[b'set-cookie'].decode().split(';')[0]), ('origin', origin), ('x-csrf-token', session['csrf_token'])]


class ServiceTest(unittest.TestCase):
    def test_product_groups_response_carries_words(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); message_archive(root, 'synthetic'); origin = 'http://127.0.0.1:8769'
            app = create_app(root / 'archive', root / 'state.db', namespace=uuid.uuid4(), password='x', origin=origin)

            async def run():
                status, _, body = await call(app, 'GET', '/local/v1/product-groups', headers=await login(app, origin))
                self.assertEqual(status, 200)
                self.assertEqual(body['items'], product_groups())
                self.assertEqual(body['keywords'], product_group_keywords())
            asyncio.run(run())

    def test_model_group_outside_dictionary_is_dropped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); message_archive(root, PURPOSE); origin = 'http://127.0.0.1:8769'

            def hook(context, readers, cancellation, *, validate_snapshot):
                source = context['message_versions'][0]['source_version_id']
                claim = lambda value, excerpt: {'name': 'terms.groups', 'value': value, 'source_type': 'message', 'reference_id': source,
                                                'excerpt': excerpt, 'page': None, 'uncertain': False, 'dialogue_ids': []}
                fields = [claim('Древесные материалы', 'Древесные материалы'), claim('Стройматериалы и древесные материалы', 'Материалы из дерева'),
                          claim('Упаковка, тара и бумага', 'упаковку')]
                response = {'schema_version': 3, 'task_id': context['task_id'], 'task_revision': context['task_revision'], 'reply': 'ok',
                            'positions': [{'position_id': None, 'draft_ref': 'a', 'kind': 'company', 'fields': fields, 'source_ids': [source], 'file_ids': []}],
                            'questions': []}
                return {'task_id': context['task_id'], 'run_id': context['run_id'], 'task_revision': context['task_revision'],
                        'outcome': 'completed', 'extraction_results': [], 'analysis_result': {'response': response}}
            app = create_app(root / 'archive', root / 'state.db', namespace=uuid.uuid4(), password='x', origin=origin,
                             analysis_hook=hook, ledger_path=root / 'ledger.db')

            async def run():
                auth = await login(app, origin)
                _, _, chats = await call(app, 'GET', '/local/v1/chats', headers=auth); cid = chats['items'][0]['id']
                _, _, messages = await call(app, 'GET', f'/local/v1/chats/{cid}/messages', headers=auth); source = messages['items'][0]['source_version_id']
                body = {'chat_id': cid, 'title': None, 'message_versions': [source], 'file_versions': [],
                        'instruction_scope': {'kind': 'selected_sources', 'source_version_ids': [source], 'position_ids': []},
                        'kind': None, 'source_rate': None, 'final_rate': None, 'markup_pp': None, 'instruction': None}
                _, _, created = await call(app, 'POST', '/local/v1/tasks', body, auth + [('idempotency-key', 'create')])
                task = created['task']; path = f"/local/v1/tasks/{task['id']}/analysis"
                _, _, started = await call(app, 'POST', path, {'expected_revision': task['revision']}, auth + [('idempotency-key', 'run')])
                for _ in range(100):
                    _, _, state = await call(app, 'GET', path + '/' + started['run_id'], headers=auth)
                    if state['state'] in ('completed', 'failed'): break
                    await asyncio.sleep(.01)
                self.assertEqual((state['state'], state['application']), ('completed', 'applied'))
                _, _, detail = await call(app, 'GET', f"/local/v1/tasks/{task['id']}", headers=auth)
                claims = [claim['value'] for claim in detail['positions'][0]['raw_claims'] if claim['name'] == 'terms.groups']
                self.assertEqual(claims, ['Древесные материалы', 'Упаковка, тара и бумага'])
                # A candidate only: the card has no groups until the operator saves the form.
                self.assertEqual(detail['positions'][0]['card']['group_items'], [])
            asyncio.run(run())


@unittest.skipUnless(importlib.util.find_spec('jsonschema'), 'jsonschema not installed')
class RequestTest(unittest.TestCase):
    def test_model_request_carries_dictionary_and_rule(self):
        from local_analysis.run_analysis import run_analysis
        source = str(uuid.uuid4())
        context = {'task_id': str(uuid.uuid4()), 'run_id': str(uuid.uuid4()), 'task_revision': 'r0',
                   'message_versions': [{'source_version_id': source, 'text': PURPOSE, 'author': 'Тест', 'sent_at': '2026-11-25T10:00:00+00:00'}],
                   'file_versions': [], 'parameters': {'final_rate': None, 'instruction': None, 'kind': None, 'markup_pp': None, 'source_rate': None,
                   'instruction_scope': {'kind': 'selected_sources', 'position_ids': [], 'source_version_ids': [source]}},
                   'dialogue': [], 'manual_values': [], 'selected_positions': [], 'questions': []}
        sent = []

        def transport(body, key, timeout):
            sent.append(body)
            answer = {'schema_version': 3, 'task_id': context['task_id'], 'task_revision': 'r0', 'reply': 'ok', 'questions': [], 'positions': []}
            return 200, [json.dumps({'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(answer)}}]}).encode()]
        run_analysis(context, {}, Cancellation(), api_key='x', validate_snapshot=lambda _: True, transport=transport)
        self.assertEqual(len(sent), 1)
        request = sent[0] if isinstance(sent[0], dict) else json.loads(sent[0])
        text = json.dumps(request, ensure_ascii=False)
        self.assertIn('Древесные материалы', text)
        self.assertIn('целлюлоз', text)
        self.assertIn('terms.groups', text)


if __name__ == '__main__':
    unittest.main()
