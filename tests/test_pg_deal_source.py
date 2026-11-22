import unittest

from platform_pg_deal_source import project


class DealSourceTests(unittest.TestCase):
    def row(self):
        return {'term_id': 1, 'term_data': '{"rate":2,"rate_unit":"%","scope_confirmed":true,"amount":"100.00","currency":"RUB","conditions":{"number":9007199254740993}}',
                'active': 1, 'replaced_by': None, 'company_id': 1, 'message_id': 1, 'company_name': 'A', 'inn': None,
                'offer_date': '2026-11-20', 'chat_id': 1, 'chat_name': 'Source', 'platform_data': None,
                'fields_data': None, 'price_id': 1, 'markup': '1', 'price_reason': 'reason', 'price_event': '{"source":"operator"}',
                'invoice_data': '{"amount":"100","currency":"rub"}'}

    def test_projection_preserves_raw_number_and_confirmed_prices(self):
        source = project(self.row())
        self.assertEqual(source['suggested_source_percent'], '2')
        self.assertEqual(source['suggested_sale_percent'], '3')
        self.assertEqual(source['snapshot']['amount'], '100.00')
        self.assertEqual(source['snapshot']['raw_details']['conditions'], '{"number":9007199254740993}')
        self.assertEqual(source['snapshot']['warnings'], ['unrepresentable_conditions'])
        self.assertEqual(len(source['version']), 64)

    def test_unknown_rate_manual_sale_and_conflicting_amount(self):
        row = self.row()
        row['term_data'] = '{"rate":2,"amount":"100","currency":"RUB"}'
        row['fields_data'] = '{"after":{"final_rate":"3"}}'
        row['invoice_data'] = '{"amount":"110","currency":"RUB"}'
        source = project(row)
        self.assertIsNone(source['suggested_source_percent'])
        self.assertEqual(source['suggested_sale_percent'], '3')
        self.assertIsNone(source['snapshot']['amount'])
        self.assertIsNone(source['snapshot']['currency'])
        self.assertIn('unconfirmed_conditions', source['snapshot']['warnings'])

    def test_conflicts_precision_and_unconfirmed_conditions(self):
        import json
        row = self.row()
        row['term_data'] = json.dumps({'rate':'1.1234567','rate_unit':'%','amount':'-1','currency':'RUB','scope_confirmed':False})
        source = project(row)
        self.assertIsNone(source['suggested_source_percent']); self.assertIsNone(source['snapshot']['amount'])
        self.assertIn('unconfirmed_conditions', source['snapshot']['warnings'])
        row['term_data'] = json.dumps({'rate':'2','rate_unit':'%','amount':'100','currency':'USD'})
        self.assertIsNone(project(row)['snapshot']['amount'])
        row['term_data'] = json.dumps({'rate':'2','rate_unit':'%','amount':'100','currency':'RUB'})
        row['invoice_data'] = json.dumps({'amount':'100','currency':'RUB','discrepancies':['расхождение суммы']})
        self.assertIsNone(project(row)['snapshot']['amount'])
        row['markup'] = 'invalid'
        self.assertIsNone(project(row)['suggested_sale_percent'])

    def test_invalid_numeric_formats_and_invoice_fallback(self):
        for invalid in ('1e2', '+1', ' 1'):
            with self.subTest(invalid=invalid):
                row = self.row()
                import json
                row['term_data'] = json.dumps({'rate': invalid, 'rate_unit': '%', 'amount': invalid, 'currency': 'RUB', 'category': None, 'payment': 'condition'})
                row['invoice_data'] = '{"subject":"invoice subject"}'
                result = project(row)
                self.assertIsNone(result['suggested_source_percent'])
                self.assertIsNone(result['snapshot']['amount'])
                self.assertEqual(result['snapshot']['details']['subject'], 'invoice subject')
                self.assertIn('unrepresentable_conditions', result['snapshot']['warnings'])
                row['fields_data'] = '{"after":{"subject":null}}'
                self.assertIsNone(project(row)['snapshot']['details']['subject'])

    def test_price_projection_matches_manual_and_non_percent_sources(self):
        row = self.row()
        row['term_data'] = '{"rate":"1.12345678901234567890123456789","rate_unit":"RUB"}'
        row['markup'] = '0.00000000000000000000000000001'
        result = project(row)
        self.assertEqual(result['snapshot']['client_rate']['value'], '1.12345678901234567890123456790')
        self.assertIsNone(result['suggested_sale_percent'])
        row['term_data'] = '{"rate":"2","rate_unit":"день"}'
        row['markup'] = '1'
        result = project(row)
        self.assertEqual(result['snapshot']['client_rate']['value'], '3')
        self.assertIsNone(result['suggested_sale_percent'])
        self.assertIsNone(result['snapshot']['client_rate']['unit'])
        row['price_event'] = '{"source":"  "}'
        self.assertIsNone(project(row)['snapshot']['client_rate']['value'])
        row['fields_data'] = '{"after":{"final_rate":"7.5"}}'
        self.assertEqual(project(row)['snapshot']['client_rate']['value'], '7.5')
        self.assertEqual(project(row)['suggested_sale_percent'], '7.5')

    def test_irrelevant_provenance_does_not_change_version(self):
        row = self.row()
        row['term_data'] = '{"rate":2,"rate_unit":"%","field_provenance":{"rate":{"quote":"rate"},"bank":{"quote":"old"}}}'
        first = project(row)
        row['term_data'] = '{"rate":2,"rate_unit":"%","field_provenance":{"rate":{"quote":"rate"},"bank":{"quote":"new"}}}'
        self.assertEqual(first['version'], project(row)['version'])
        row['term_data'] = '{"rate":2,"rate_unit":"%","field_provenance":{"rate":{"quote":"changed"}}}'
        self.assertNotEqual(first['version'], project(row)['version'])

    def test_version_changes_with_relevant_projection(self):
        row = self.row()
        before = project(row)
        row['company_name'] = 'B'
        self.assertNotEqual(before['version'], project(row)['version'])
