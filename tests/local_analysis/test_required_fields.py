"""The INN and the incoming rate are required before a position can be prepared for writing."""
import unittest

from local_analysis.prepare_snapshot import required_issues


def card(inn=None, source_rate=None, final_rate=None):
    return {'company': {'name': 'ООО Тест', 'inn': inn}, 'terms': {'source_rate': source_rate, 'final_rate': final_rate}}


class RequiredFieldsTest(unittest.TestCase):
    def codes(self, **values):
        return [issue['code'] for issue in required_issues(card(**values))]

    def test_both_missing(self):
        self.assertEqual(self.codes(), ['missing_inn', 'missing_source_rate'])
        self.assertEqual(self.codes(inn='  ', source_rate=''), ['missing_inn', 'missing_source_rate'])

    def test_each_one_is_checked_alone(self):
        self.assertEqual(self.codes(inn='4826139275'), ['missing_source_rate'])
        self.assertEqual(self.codes(source_rate='7.5'), ['missing_inn'])

    def test_the_outgoing_rate_is_desirable_but_does_not_block(self):
        self.assertEqual(self.codes(inn='4826139275', source_rate='7.5'), [])
        self.assertEqual(self.codes(inn='4826139275', source_rate='0'), [])

    def test_issues_block_and_carry_a_description(self):
        for issue in required_issues(card()):
            self.assertTrue(issue['blocking'] and issue['description'])


if __name__ == '__main__':
    unittest.main()
