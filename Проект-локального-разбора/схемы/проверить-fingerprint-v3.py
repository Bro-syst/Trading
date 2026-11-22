#!/usr/bin/env python3
"""Project vector checker, not application code or JSON Schema validation."""
import copy
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).parent
DEC = {'source_rate','markup_pp','final_rate','delivery_days_min','delivery_days_max','amount','minimum'}
DEC_FIELDS = {'terms.' + x for x in DEC} | {'invoice.amount'}
PATTERN = re.compile(r'^-?(0|[1-9][0-9]*)(\.[0-9]+)?$')

def normalize_decimal(value):
    if value is None: return None
    if not isinstance(value, str) or not PATTERN.fullmatch(value): raise ValueError('invalid_decimal')
    value = value.rstrip('0').rstrip('.') if '.' in value else value
    return '0' if value == '-0' else value

def sorted_unique(items, key):
    keys = [key(x) for x in items]
    if len(keys) != len(set(keys)): raise ValueError('duplicate_set_member')
    items.sort(key=key)

def normalize_scope(scope):
    for key in ('source_version_ids', 'position_ids'):
        sorted_unique(scope[key], lambda x:x)

def normalize_position(pos):
    card = pos['card']
    for key in DEC: card['terms'][key] = normalize_decimal(card['terms'][key])
    if card['invoice'] is not None: card['invoice']['amount'] = normalize_decimal(card['invoice']['amount'])
    groups, items = card['terms']['groups'], card['group_items']
    sorted_unique(groups, lambda x:x)
    sorted_unique(items, lambda x:x['item_id'])
    vals = [x['value'] for x in items]
    if len(vals)!=len(set(vals)) or set(vals)!=set(groups): raise ValueError('group_values_mismatch')
    sorted_unique(pos['decisions'], lambda x:x['decision_id'])
    for d in pos['decisions']:
        s = d['subject']
        if s['type']=='field' and s['field'] in DEC_FIELDS:
            s['value'] = normalize_decimal(s['value'])
    for ev in card['provenance']:
        if ev['field'] in DEC_FIELDS: ev['value'] = normalize_decimal(ev['value'])
        sorted_unique(ev['source']['scope'], lambda x:x)
    if 'sources' in pos:
        sorted_unique(pos['sources'], lambda x:x['local_source_version_id'])
        sorted_unique(pos['files'], lambda x:x['local_attachment_version_id'])
        normalize_scope(pos['instruction_scope'])

def canon(obj, profile):
    obj=copy.deepcopy(obj)
    if profile == 'position-create-v3':
        del obj['payload']['confirmation']
        normalize_position(obj['payload'])
    elif profile == 'local-snapshot-v3':
        if ('id' in obj) != ('hash' in obj): raise ValueError('incomplete_snapshot_metadata')
        obj.pop('id', None)
        obj.pop('hash', None)
        sorted_unique(obj['positions'], lambda x:x['position_id'])
        for p in obj['positions']: normalize_position(p)
        task=obj['task_input']
        for k in ('source_rate','final_rate','markup_pp'): task[k]=normalize_decimal(task[k])
        for k in ('message_versions','file_versions'): sorted_unique(task[k], lambda x:x)
        normalize_scope(task['instruction_scope'])
    else: raise ValueError('unknown_profile')
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',',':'), allow_nan=False)

def check_mapping(local, server, m):
    """Проверка содержания одного синтетического mapping; не реализация сервиса."""
    p=copy.deepcopy(local['positions'][0]); q=copy.deepcopy(server['payload'])
    normalize_position(p); normalize_position(q)
    source_rows=m.get('sources') or [m]
    file_rows=m.get('files') or [m]
    source_map={x['local_source_version_id']:x for x in source_rows}
    file_map={x['local_attachment_version_id']:x for x in file_rows}
    if len(source_map)!=len(source_rows) or len(file_map)!=len(file_rows): raise ValueError('duplicate_mapping')
    if len({x['server_source_version_id'] for x in source_rows}) != len(source_rows) or len({x['server_attachment_version_id'] for x in file_rows}) != len(file_rows): raise ValueError('duplicate_mapping')
    source_ids={k:v['server_source_version_id'] for k,v in source_map.items()}
    file_ids={k:v['server_attachment_version_id'] for k,v in file_map.items()}
    if len(local['positions']) != 1: raise ValueError('unsupported_fixture_scope')
    if p['position_id'] != q['position_id'] or local['target']['target_chat_id'] != q['target']['chat_id'] or local['target']['mapping_revision'] != q['target']['mapping_revision']:
        raise ValueError('mapping_mismatch')
    if q['installation_namespace'] != m['installation_namespace'] or local['target']['instance_ref'] != m['instance_ref']:
        raise ValueError('mapping_mismatch')
    if p['enrichment']['position_id'] != p['position_id'] or p['enrichment']['position_revision'] != p['draft_revision']:
        raise ValueError('enrichment_mismatch')
    assessment=p['enrichment']['dadata_assessment']
    if assessment is not None and (assessment['position_id'] != p['position_id'] or assessment['position_revision'] != p['draft_revision'] or assessment['target_instance_ref'] != m['instance_ref'] or assessment['identity_snapshot'] != p['enrichment']['company']):
        raise ValueError('assessment_mismatch')
    def source_id(value):
        if value not in source_ids: raise ValueError('unknown_source')
        return source_ids[value]
    def file_id(value):
        if value not in file_ids: raise ValueError('unknown_file')
        return file_ids[value]
    local_card=copy.deepcopy(p['card']); local_company=local_card['company']
    for field in ('kpp','ogrn'):
        if local_company.pop(field) != p['enrichment']['company'][field]: raise ValueError('company_mismatch')
    if local_company['name'] != p['enrichment']['company']['name'] or local_company['inn'] != p['enrichment']['company']['inn']:
        raise ValueError('company_mismatch')
    for ev in local_card['provenance']:
        src=ev['source']; typ=src['type']
        local_source=src.pop('local_source_version_id'); local_file=src.pop('local_attachment_version_id')
        if typ == 'message': src['reference_id']=source_id(local_source)
        elif typ == 'file': src['reference_id']=file_id(local_file)
        elif typ == 'user': src['reference_id']=src['decision_id']
        else: raise ValueError('unknown_evidence_type')
    if local_card != q['card']: raise ValueError('card_mismatch')
    if p['client_text'] is None: expected_text=None
    else: expected_text={'text':p['client_text'],'expected_revision':None}
    if q['client_text'] != expected_text: raise ValueError('text_mismatch')
    expected_sources=[]
    for src in p['sources']:
        sid=src['local_source_version_id']; mapped=source_map.get(sid)
        if mapped is None: raise ValueError('unknown_source')
        if src['source_fingerprint'] != mapped['source_fingerprint']: raise ValueError('mapping_mismatch')
        expected_sources.append({'source_version_id':source_id(sid),'role':src['role'],'basis':src['basis'],'decision_id':src['decision_id'],'expected_revision':mapped['source_revision']})
    if sorted(expected_sources,key=lambda x:x['source_version_id']) != sorted(q['source_links'],key=lambda x:x['source_version_id']): raise ValueError('source_mismatch')
    expected_files=[]
    for doc in p['files']:
        if not doc['attach']: continue
        fid=doc['local_attachment_version_id']; mapped=file_map.get(fid)
        if mapped is None: raise ValueError('unknown_file')
        if doc['sha256'] != mapped['sha256']: raise ValueError('mapping_mismatch')
        expected_files.append({'attachment_version_id':file_id(fid),'source_version_id':source_id(doc['source_version_id']),'attachment_revision':mapped['attachment_revision'],'blob_id':mapped['server_blob_id'],'sha256':doc['sha256'],'role':doc['role'],'basis':doc['basis'],'decision_id':doc['decision_id']})
    if sorted(expected_files,key=lambda x:x['attachment_version_id']) != sorted(q['documents'],key=lambda x:x['attachment_version_id']): raise ValueError('file_mismatch')
    decisions=copy.deepcopy(p['decisions'])
    for d in decisions:
        subject=d['subject']
        if subject['type'] in ('source_link','document_link'):
            subject['source_version_id']=source_id(subject['source_version_id'])
        if subject['type']=='document_link': subject['attachment_version_id']=file_id(subject['attachment_version_id'])
    if decisions != q['decisions']: raise ValueError('decision_mismatch')
    enrichment=copy.deepcopy(p['enrichment'])
    for ev in enrichment['provenance']:
        if ev['source_version_id'] is not None: ev['source_version_id']=source_id(ev['source_version_id'])
        if ev['file_version_id'] is not None: ev['file_version_id']=file_id(ev['file_version_id'])
    if enrichment != q['enrichment']: raise ValueError('enrichment_mismatch')
    return True

def main():
    data=json.loads((ROOT/'fingerprint-v3.векторы.json').read_text(encoding='utf-8'))
    for case in data['cases']:
        try: actual=canon(case['input'],case['profile'])
        except ValueError as exc:
            if case.get('error') != str(exc): raise
            continue
        if 'error' in case: raise AssertionError(case['name'])
        assert actual==case['canonical_utf8'], case['name']
        assert hashlib.sha256(actual.encode()).hexdigest()==case['sha256'],case['name']
    byname={c['name']:c for c in data['cases']}
    for profile in ('local-snapshot-v3','position-create-v3'):
        base=byname[profile+'-base']['sha256']
        assert base==byname[profile+'-decimal-and-set-order']['sha256']
        assert base!=byname[profile+'-file-change']['sha256']
        assert base!=byname[profile+'-assessment-change']['sha256']
    pair=data['mapping_case']; check_mapping(pair['local'],pair['server'],pair['mapping'])
    base=byname['local-snapshot-v3-base']
    whole=copy.deepcopy(base['input']); whole['id']='11111111-1111-4111-8111-111111111111'; whole['hash']='0'*64
    assert canon(whole,'local-snapshot-v3')==base['canonical_utf8']
    mutations = [
        lambda x:x['payload']['documents'][0].__setitem__('sha256','f'*64),
        lambda x:x['payload']['card']['bank'].__setitem__('account','40700000000000000008'),
        lambda x:x['payload']['card']['terms'].__setitem__('delivery_day_type',None),
        lambda x:x['payload']['card']['company'].__setitem__('inn','9999999999'),
        lambda x:x['payload']['card']['provenance'][0].__setitem__('value','другая компания'),
        lambda x:x['payload']['decisions'][0]['subject'].__setitem__('role','supporting'),
        lambda x:x['payload']['enrichment']['dadata_assessment'].__setitem__('status','stale'),
        lambda x:x['payload']['source_links'][0].__setitem__('source_version_id','99999999-9999-4999-8999-999999999999'),
    ]
    for mutation in mutations:
        altered=copy.deepcopy(pair['server']); mutation(altered)
        try: check_mapping(pair['local'],altered,pair['mapping'])
        except ValueError: pass
        else: raise AssertionError('bad mapping accepted')
    # Дополнительная позиция с двумя независимыми источниками и файлами.
    multiple=copy.deepcopy(pair); loc=multiple['local']; payload=multiple['server']['payload']; mapping=multiple['mapping']; pos=loc['positions'][0]
    source2='aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa'; server_source2='bbbbbbbb-2222-4222-8222-bbbbbbbbbbbb'
    file2='cccccccc-3333-4333-8333-cccccccccccc'; server_file2='dddddddd-4444-4444-8444-dddddddddddd'; blob2='eeeeeeee-5555-4555-8555-eeeeeeeeeeee'
    mapping['sources']=[{'local_source_version_id':mapping['local_source_version_id'],'server_source_version_id':mapping['server_source_version_id'],'source_fingerprint':mapping['source_fingerprint'],'source_revision':mapping['source_revision']}, {'local_source_version_id':source2,'server_source_version_id':server_source2,'source_fingerprint':'9'*64,'source_revision':'r2'}]
    mapping['files']=[{'local_attachment_version_id':mapping['local_attachment_version_id'],'server_attachment_version_id':mapping['server_attachment_version_id'],'server_blob_id':mapping['server_blob_id'],'sha256':mapping['sha256'],'attachment_revision':mapping['attachment_revision']}, {'local_attachment_version_id':file2,'server_attachment_version_id':server_file2,'server_blob_id':blob2,'sha256':'8'*64,'attachment_revision':'r2'}]
    pos['sources'].append({'local_source_version_id':source2,'source_fingerprint':'9'*64,'role':'supporting','basis':'telegram','decision_id':None})
    pos['files'].append({'local_attachment_version_id':file2,'source_version_id':source2,'sha256':'8'*64,'role':'company','attach':True,'basis':'telegram','decision_id':None})
    loc['task_input']['message_versions'].append(source2); loc['task_input']['file_versions'].append(file2)
    payload['source_links'].append({'source_version_id':server_source2,'role':'supporting','basis':'telegram','decision_id':None,'expected_revision':'r2'})
    payload['documents'].append({'attachment_version_id':server_file2,'source_version_id':server_source2,'attachment_revision':'r2','blob_id':blob2,'sha256':'8'*64,'role':'company','basis':'telegram','decision_id':None})
    check_mapping(loc,multiple['server'],mapping)
    negatives=[
        lambda x:x['server']['payload']['documents'][1].__setitem__('source_version_id',mapping['server_source_version_id']),
        lambda x:x['server']['payload']['documents'][1].__setitem__('attachment_version_id',mapping['server_attachment_version_id']),
        lambda x:x['server']['payload']['source_links'][1].__setitem__('expected_revision','wrong'),
        lambda x:x['mapping']['files'].pop(),
        lambda x:x['mapping']['sources'][1].__setitem__('server_source_version_id',mapping['server_source_version_id']),
    ]
    for mutate in negatives:
        altered=copy.deepcopy(multiple); mutate(altered)
        try: check_mapping(altered['local'],altered['server'],altered['mapping'])
        except ValueError: pass
        else: raise AssertionError('bad multi-source/file mapping accepted')
    print('OK: multiple sources/files mapping and',len(negatives),'negative cases')
    print('OK:',len(data['cases']),'synthetic v3 byte/hash vectors; selected mapping constraints only')
if __name__=='__main__':main()
