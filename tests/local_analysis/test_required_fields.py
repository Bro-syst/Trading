"""The INN is required before a position can be prepared for writing; the incoming rate is not (the price is negotiated)."""
import unittest

from local_analysis.prepare_snapshot import required_issues


def card(inn=None, source_rate=None, final_rate=None):
    return {'company': {'name': 'ООО Тест', 'inn': inn}, 'terms': {'source_rate': source_rate, 'final_rate': final_rate}}


class RequiredFieldsTest(unittest.TestCase):
    def codes(self, **values):
        return [issue['code'] for issue in required_issues(card(**values))]

    def test_missing_inn_blocks(self):
        self.assertEqual(self.codes(), ['missing_inn'])
        self.assertEqual(self.codes(inn='  ', source_rate='7.5'), ['missing_inn'])

    def test_a_request_without_a_rate_is_normal(self):
        self.assertEqual(self.codes(inn='4826139275'), [])
        self.assertEqual(self.codes(inn='4826139275', source_rate=''), [])

    def test_rates_never_block(self):
        self.assertEqual(self.codes(inn='4826139275', source_rate='7.5'), [])
        self.assertEqual(self.codes(inn='4826139275', source_rate='0'), [])
        self.assertEqual(self.codes(inn='4826139275', source_rate='7.5', final_rate=None), [])

    def test_issues_block_and_carry_a_description(self):
        for issue in required_issues(card()):
            self.assertTrue(issue['blocking'] and issue['description'])


if __name__ == '__main__':
    unittest.main()
