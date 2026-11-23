import glob
import json
import unittest
from local_analysis.prepare_snapshot import snapshot_hash
from local_analysis.store import Fault

class SnapshotHashTest(unittest.TestCase):
    def test_project_local_snapshot_vectors(self):
        path=glob.glob('Проект-локального-разбора/схемы/fingerprint-v3.векторы.json')[0]
        with open(path,encoding='utf-8') as stream: cases=json.load(stream)['cases']
        for case in cases:
            if case['profile']!='local-snapshot-v3':continue
            with self.subTest(case=case['name']):
                if 'error' in case:
                    with self.assertRaises((Fault,ValueError,KeyError)): snapshot_hash(case['input'])
                else:self.assertEqual(snapshot_hash(case['input']),case['sha256'])
