import unittest

from platform_pg_position_validation import validate_bank, validate_rates


class PositionValidationTests(unittest.TestCase):
    def test_exact_rates(self):
        validate_rates({'source_rate': '999999.999999', 'markup_pp': '0.000001', 'final_rate': '1000000'})
        validate_rates({'source_rate': '1', 'markup_pp': '-0.1', 'final_rate': '0.9'})
        validate_rates({'source_rate': None, 'markup_pp': None, 'final_rate': None})
        for terms in (
            {'source_rate': '01'}, {'source_rate': '1e3'}, {'markup_pp': '+1'},
            {'source_rate': '1', 'markup_pp': '-2', 'final_rate': '0'},
            {'source_rate': '1', 'markup_pp': '0.1', 'final_rate': '1.100001'},
        ):
            with self.subTest(terms=terms), self.assertRaises(ValueError):
                validate_rates(terms)

    def test_bank_review_must_match_digits_and_kind(self):
        bank = {'bik': '123456789', 'account': '12345678901234567890', 'check': 'unsupported', 'decision': None}
        with self.assertRaises(ValueError):
            validate_bank(bank)
        bank['decision'] = {'kind': 'unsupported_reviewed', 'bik': bank['bik'], 'account': bank['account'],
                            'actor_ref': 'operator', 'reason': 'reviewed', 'source': 'document',
                            'decided_at': '2026-11-22T10:00:00Z'}
        validate_bank(bank)
        bank['decision']['account'] = '0' * 20
        with self.assertRaises(ValueError):
            validate_bank(bank)
