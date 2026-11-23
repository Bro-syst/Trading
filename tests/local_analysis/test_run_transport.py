import importlib.util
import json
import unittest
import uuid
from local_analysis.run_analysis import run_analysis
from local_analysis.run_routes import Cancellation, public_run_error


class PublicRunErrorTest(unittest.TestCase):
    def test_public_error_contains_only_allowlisted_stage_and_code(self):
        cases = (
            ('extraction', 'ocr_failed', 'ocr', 'ocr_engine_error'),
            ('extraction', 'integrity_mismatch', 'extraction', 'hash_mismatch'),
            ('analysis', 'network', 'openrouter', 'network_error'),
            ('analysis', 'authentication', 'openrouter', 'authentication'),
            ('analysis', 'private value', 'openrouter', 'internal_error'),
        )
        for stage, code, public_stage, public_code in cases:
            with self.subTest(code=code):
                error = {'stage': stage, 'code': code, 'message': 'private text', 'retryable': True}
                self.assertEqual(public_run_error(error, stage), {'stage': public_stage, 'code': public_code})

@unittest.skipUnless(importlib.util.find_spec('jsonschema'), 'jsonschema not installed')
class InjectedTransportTest(unittest.TestCase):
    def test_real_l23_helper_uses_injected_synthetic_transport(self):
        task,run,source=(str(uuid.uuid4()) for _ in range(3))
        context={'task_id':task,'run_id':run,'task_revision':'r0','message_versions':[{'source_version_id':source,'text':'synthetic','author':None,'sent_at':'2026-01-01T00:00:00+00:00'}], 'file_versions':[], 'parameters':{'kind':None,'source_rate':None,'final_rate':None,'markup_pp':None,'instruction':None,'instruction_scope':{'kind':'selected_sources','source_version_ids':[source],'position_ids':[]}},'dialogue':[],'manual_values':[],'selected_positions':[],'questions':[]}
        calls=[]
        def transport(body,key,timeout):
            calls.append((json.loads(body),key,timeout))
            response={'schema_version':3,'task_id':task,'task_revision':'r0','reply':'synthetic', 'positions':[{'position_id':None,'draft_ref':'a','kind':'company','fields':[],'source_ids':[source],'file_ids':[]}], 'questions':[]}
            envelope={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(response)}}]}
            return 200,[json.dumps(envelope).encode()]
        outcome=run_analysis(context,{},Cancellation(),api_key='synthetic',validate_snapshot=lambda _:True,transport=transport)
        self.assertEqual(outcome['outcome'],'completed');self.assertEqual(len(calls),1)
        self.assertEqual(outcome['analysis_result']['response']['positions'][0]['draft_ref'],'a')

class ExtractionCompletionTest(unittest.TestCase):
    def test_inconsistent_page_operations_never_complete(self):
        from copy import deepcopy
        from local_analysis.run_routes import extraction_complete
        doc={'file_version_id':'f','mime_type':'application/pdf','status':'complete','total_pages':2,'pages':[
            {'page_number':1,'ocr_state':'complete','text_layer_state':'present'},
            {'page_number':2,'ocr_state':'complete','text_layer_state':'empty'}]}
        import hashlib
        item={'ocr_required_page_numbers':[1,2], 'prepared_pages':[{'file_version_id':'f','page_number':n,'content':b'page','size_bytes':4,'sha256':hashlib.sha256(b'page').hexdigest()} for n in (1,2)], 'page_ocr_evidence':[{'file_version_id':'f','page_number':n} for n in (1,2)]}
        self.assertTrue(extraction_complete(item,doc))
        for change in ('unknown_total','failed_page','missing_page','missing_ocr','wrong_file'):
            d,i=deepcopy(doc),deepcopy(item)
            if change=='unknown_total': d['total_pages']=None
            elif change=='failed_page': d['pages'][1]['ocr_state']='failed'
            elif change=='missing_page': d['pages'].pop()
            elif change=='missing_ocr': i['ocr_required_page_numbers']=[1]
            else: i['prepared_pages'][1]['file_version_id']='other'
            with self.subTest(change=change): self.assertFalse(extraction_complete(i,d))
