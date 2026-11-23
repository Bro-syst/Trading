import json
import unittest
from pathlib import Path

import platform_pg_positions as positions

ROOT = Path(__file__).resolve().parents[1] / 'Проект-локального-разбора' / 'схемы'


class PositionContractTests(unittest.TestCase):
    def test_creation_fingerprint_project_vectors(self):
        vectors = json.loads((ROOT / 'fingerprint-v3.векторы.json').read_text())
        for case in vectors['cases']:
            if case['profile'] != 'position-create-v3': continue
            with self.subTest(case=case['name']):
                if 'error' in case:
                    with self.assertRaises(ValueError): positions.creation_fingerprint(case['input']['payload'])
                else:
                    self.assertEqual(positions.creation_fingerprint(case['input']['payload']), case['sha256'])

    def test_schema_rejects_unexpected_field(self):
        examples = json.loads((ROOT / 'серверный-api-v3.примеры.json').read_text())
        payload = examples[0]['value']['payload']
        positions.validate_dto('position-confirm', payload)
        payload['unexpected'] = 'not allowed'
        with self.assertRaises(ValueError): positions.validate_dto('position-confirm', payload)
