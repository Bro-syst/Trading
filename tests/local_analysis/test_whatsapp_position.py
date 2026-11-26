import copy
import json
import unittest
from pathlib import Path
from local_analysis.prepare_snapshot import snapshot_hash
from local_analysis.submission import DefiniteRejection
from local_analysis.whatsapp_position import position_candidate

class PositionCandidateTest(unittest.TestCase):
    def test_confirm_candidate_translates_only_verified_ids(self):
        fixtures=json.loads((Path(__file__).resolve().parents[2]/'Проект-WhatsApp-контракта'/'position-v4.fixtures.json').read_text())
        p=copy.deepcopy(next(x['value']['payload'] for x in fixtures if x['valid'] and x['definition']=='request_position-confirm-v3'))
        local='44444444-4444-4444-8444-444444444444'; server=p['source_links'][0]['source_version_id']
        card=copy.deepcopy(p['card']); card['company'].update(kpp=None,ogrn=None)
        for assertion in card['provenance']:
            source=assertion['source']; source['local_source_version_id']=local; source['local_attachment_version_id']=None; source.pop('reference_id')
        source={'local_source_version_id':local,'source_fingerprint':'a'*64,'role':'primary','basis':'whatsapp','decision_id':None}
        scope={'kind':'selected_sources','source_version_ids':[local],'position_ids':[]}
        position={'position_id':p['position_id'],'draft_revision':'r1','card':card,'client_text':None,'sources':[source],
                  'files':[],'instruction_scope':scope,'decisions':p['decisions'],'enrichment':p['enrichment']}
        task={'title':'','instruction':None,'instruction_scope':scope,'kind':None,'source_rate':None,'final_rate':None,'markup_pp':None,
              'chat_id':'55555555-5555-4555-8555-555555555555','message_versions':[local],'file_versions':[]}
        snapshot={'id':p['confirmation']['snapshot_id'],'hash':'','task_revision':'r1','target':{'instance_ref':p['instance_ref'],
          'target_chat_id':1,'mapping_revision':'r1','archive_chat_id':task['chat_id'],'origin':'https://fixture.invalid','label':'fixture'},
          'positions':[position],'task_input':task}
        snapshot['hash']=snapshot_hash(snapshot)
        pre=p['source_state_preconditions'][0]
        result=position_candidate(snapshot,p['position_id'],pre['mapping']['key']['archive_namespace'],p['confirmation']['confirmed_at'],p['instance_ref'],{local:pre})
        self.assertEqual(result['payload']['source_links'][0]['source_version_id'],server)
        self.assertEqual(result['payload']['card']['provenance'][0]['source']['reference_id'],server)
        self.assertEqual(result['payload']['source_state_preconditions'],[pre])
        snapshot['positions'][0]['card']['company']['name']='changed'
        with self.assertRaises(DefiniteRejection): position_candidate(snapshot,p['position_id'],pre['mapping']['key']['archive_namespace'],p['confirmation']['confirmed_at'],p['instance_ref'],{local:pre})

if __name__ == '__main__': unittest.main()
