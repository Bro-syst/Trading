"""A clear message must become a draft even when the model's reply is formatted loosely;
real errors stay errors and say why."""
import importlib.util
import json
import sqlite3
import unittest
import uuid

from local_analysis.run_analysis import run_analysis
from local_analysis.run_routes import Cancellation, record_failure
from local_analysis.store import LocalStore

TEXT = ('ООО «Терминал Ильинка»\nИНН 4826139275\nКПП 302501001\nБИК 041203602\nР/с 40702810705710000378\n'
        'К/с 30101810500000000602\nНазначение платежа: Предоплата по счету N421\nБез НДС\nСумма 5 540 070₽\nЦена 7,5%')


def setup():
    task, run, source = (str(uuid.uuid4()) for _ in range(3))
    context = {'task_id': task, 'run_id': run, 'task_revision': 'r0',
               'message_versions': [{'source_version_id': source, 'text': TEXT, 'author': 'Leo', 'sent_at': '2026-11-23T17:29:17+00:00'}],
               'file_versions': [], 'parameters': {'final_rate': None, 'instruction': None, 'kind': None, 'markup_pp': None, 'source_rate': None,
               'instruction_scope': {'kind': 'selected_sources', 'position_ids': [], 'source_version_ids': [source]}},
               'dialogue': [], 'manual_values': [], 'selected_positions': [], 'questions': []}
    return task, source, context


def field(source, name, value, **extra):
    return {'name': name, 'value': value, 'source_type': 'message', 'reference_id': source, 'excerpt': None,
            'page': None, 'uncertain': False, 'dialogue_ids': [], **extra}


@unittest.skipUnless(importlib.util.find_spec('jsonschema'), 'jsonschema not installed')
class ToleranceTest(unittest.TestCase):
    def setUp(self):
        self.task, self.source, self.context = setup()
        self.good = [field(self.source, 'company.name', 'ООО «Терминал Ильинка»'), field(self.source, 'company.inn', '4826139275'),
                     field(self.source, 'bank.bik', '041203602'), field(self.source, 'bank.account', '40702810705710000378')]

    def answer(self, fields, **changes):
        value = {'schema_version': 3, 'task_id': self.task, 'task_revision': 'r0', 'reply': 'Готово', 'questions': [],
                 'positions': [{'position_id': None, 'draft_ref': 'a', 'kind': 'invoice', 'fields': fields,
                                'source_ids': [self.source], 'file_ids': []}]}
        value.update(changes)
        return value

    def analyse(self, content, status=200):
        def transport(body, key, timeout):
            if status != 200: return status, [content.encode()]
            return 200, [json.dumps({'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]}).encode()]
        return run_analysis(self.context, {}, Cancellation(), api_key='x', validate_snapshot=lambda _: True, transport=transport)

    def assertCompleted(self, content):
        outcome = self.analyse(content)
        self.assertEqual(outcome['outcome'], 'completed', outcome['analysis_result']['error'])
        return outcome['analysis_result']['response']

    def test_formatting_deviations_still_produce_a_draft(self):
        text = json.dumps(self.answer(self.good), ensure_ascii=False)
        for name, content in (('plain', text), ('fence', '```json\n' + text + '\n```'), ('fence without language', '```\n' + text + '\n```'),
                              ('text around', 'Вот результат:\n' + text + '\nГотово.')):
            with self.subTest(name):
                self.assertEqual(len(self.assertCompleted(content)['positions'][0]['fields']), 4)

    def test_numbers_become_text_and_omitted_keys_are_filled(self):
        response = self.assertCompleted(json.dumps(self.answer(self.good + [field(self.source, 'terms.amount', 5540070)])))
        amount = [f for f in response['positions'][0]['fields'] if f['name'] == 'terms.amount'][0]
        self.assertEqual(amount['value'], '5540070')
        short = {'name': 'company.inn', 'value': '4826139275', 'source_type': 'message', 'reference_id': self.source}
        field_ = self.assertCompleted(json.dumps(self.answer([short])))['positions'][0]['fields'][0]
        self.assertEqual((field_['uncertain'], field_['page'], field_['dialogue_ids']), (False, None, []))

    def test_unsupported_field_is_dropped_and_reported_not_silently_lost(self):
        response = self.assertCompleted(json.dumps(self.answer(self.good + [field(self.source, 'bank.correspondent_account', '30101810500000000602')])))
        self.assertNotIn('bank.correspondent_account', [f['name'] for f in response['positions'][0]['fields']])
        self.assertIn('bank.correspondent_account', response['reply'])
        self.assertEqual(len(response['positions'][0]['fields']), 4)

    def test_real_errors_stay_errors_and_name_the_reason(self):
        cases = (('not json', 'Извините, не могу помочь.', 'invalid_response', 'не является JSON'),
                 ('wrong type', json.dumps({**self.answer(self.good), 'positions': 'нет'}), 'invalid_response', 'positions'),
                 ('foreign source', json.dumps(self.answer([field(self.source, 'company.inn', '1', reference_id=str(uuid.uuid4()))])), 'invalid_references', 'ссылки'),
                 ('other task', json.dumps({**self.answer(self.good), 'task_id': str(uuid.uuid4())}), 'invalid_references', 'идентификатор'))
        for name, content, code, reason in cases:
            with self.subTest(name):
                error = self.analyse(content)['analysis_result']['error']
                self.assertEqual(error['code'], code)
                self.assertIn(reason, error['detail'])

    def test_provider_status_is_named(self):
        for status, body, code, reason in ((400, '{"error":{"message":"model not found"}}', 'invalid_response', 'model not found'),
                                          (402, '{"error":{"message":"Insufficient credits"}}', 'forbidden', 'Insufficient credits'),
                                          (404, 'No endpoints', 'invalid_response', 'No endpoints')):
            with self.subTest(status):
                result = self.analyse(body, status=status)['analysis_result']
                self.assertEqual(result['error']['code'], code)
                self.assertIn(f'HTTP {status}', result['error']['detail'])
                self.assertIn(reason, result['error']['detail'])
                self.assertEqual(result['debug']['http_status'], status)

    def test_cut_off_reply_is_reported_as_such(self):
        def transport(body, key, timeout):
            return 200, [json.dumps({'choices': [{'finish_reason': 'length', 'message': {'content': '{"schema'}}]}).encode()]
        result = run_analysis(self.context, {}, Cancellation(), api_key='x', validate_snapshot=lambda _: True, transport=transport)['analysis_result']
        self.assertEqual(result['error']['code'], 'incomplete_response')
        self.assertIn('finish_reason=length', result['error']['detail'])

    def test_instruction_asks_for_one_position_per_payment(self):
        sent = []
        def transport(body, key, timeout):
            sent.append(json.loads(body)['messages'][0]['content'])
            return 200, [json.dumps({'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(self.answer(self.good))}}]}).encode()]
        run_analysis(self.context, {}, Cancellation(), api_key='x', validate_snapshot=lambda _: True, transport=transport)
        self.assertIn('single position of kind invoice that holds the company, bank and invoice fields together', sent[0])
        # Several companies listed in one message are several positions; a list of purposes is not.
        self.assertIn('gives one position per company or payment, each with its own fields and the same source id', sent[0])
        self.assertIn("a list of payment purposes or services under one company stays in that company's position", sent[0])
        # The price is the incoming rate; the VAT fields take the portal's list.
        self.assertIn('the words "price" or "rate" (цена, ставка) with a percentage are the incoming rate', sent[0])
        self.assertIn('terms.source_rate', sent[0])
        self.assertIn('НДС 22%, НДС 20%, НДС 10%, НДС 7%, НДС 5%, НДС 0%, Безотчёт, Без НДС, не указан', sent[0])

    def test_broken_installation_is_not_reported_as_a_bad_answer(self):
        # A package built for another Python is found but cannot be loaded; the model's answer was fine.
        from unittest.mock import patch
        import sys
        reply = json.dumps(self.answer(self.good))
        with patch.dict(sys.modules, {'jsonschema': None}):
            result = self.analyse(reply)['analysis_result']
        self.assertEqual(result['error']['code'], 'internal_error')
        self.assertIn('jsonschema', result['error']['detail'])
        self.assertIn(sys.executable, result['error']['detail'])
        # The same answer completes in a healthy environment.
        self.assertEqual(self.analyse(reply)['analysis_result']['outcome'], 'completed')


class FailureRecordTest(unittest.TestCase):
    def test_reason_goes_to_the_private_event_and_the_dialogue(self):
        db = sqlite3.connect(':memory:')
        db.execute('CREATE TABLE events(id INTEGER PRIMARY KEY AUTOINCREMENT,task_id TEXT,kind TEXT NOT NULL,data TEXT NOT NULL)')
        db.execute('CREATE TABLE dialogue(id TEXT PRIMARY KEY,task_id TEXT NOT NULL,data TEXT NOT NULL)')
        with self.assertLogs('local_analysis', 'WARNING') as logs:
            record_failure(db, LocalStore, 't1', 'run1', {'stage': 'openrouter', 'code': 'invalid_response'},
                           'ответ модели не является JSON', {'http_status': 200, 'content': 'Извините'})
        self.assertIn('run=run1', logs.output[0])
        event = json.loads(db.execute("SELECT data FROM events WHERE kind='analysis_failure'").fetchone()[0])
        self.assertEqual((event['code'], event['http_status'], event['content']), ('invalid_response', 200, 'Извините'))
        note = json.loads(db.execute('SELECT data FROM dialogue').fetchone()[0])
        self.assertEqual(note['role'], 'agent')
        self.assertIn('не является JSON', note['text'])
        db.close()


if __name__ == '__main__':
    unittest.main()
