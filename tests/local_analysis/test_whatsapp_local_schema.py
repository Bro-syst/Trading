import copy
import json
import unittest
from pathlib import Path
from local_analysis.whatsapp_local_schema import valid

class LocalSchemaTest(unittest.TestCase):
    def test_v2_snapshot_requires_explicit_whatsapp_source(self):
        path=Path(__file__).resolve().parents[2]/'Проект-локального-разбора'/'схемы'/'локальный-api-v3.примеры.json'
        examples=json.loads(path.read_text()); value=copy.deepcopy(next(v['data'] for v in examples if v.get('schema')=='PrepareResponse' and v.get('valid')))
        value['schema_version']=2; value['source']='whatsapp'; value['snapshot']['source_identity']={'platform':'whatsapp',
          'archive_namespace':'00000000-0000-4000-8000-000000000001','session_id':'s','source_chat_id':'123@g.us'}
        self.assertTrue(valid('PrepareResponse',value))
        del value['snapshot']['source_identity']['session_id']
        self.assertFalse(valid('PrepareResponse',value))

if __name__=='__main__': unittest.main()
