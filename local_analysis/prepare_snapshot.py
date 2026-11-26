"""Build a truthful v3 local confirmation snapshot from durable operator state.

`source_fingerprint` is the existing collector *component* fingerprint in the
current claim postcheck, matched by Telegram chat/message identity. It is not
the SHA-256 of the raw update. This function performs no network calls, does not
confirm a snapshot, and never treats an unresolved company as a create choice.
"""
import copy
import hashlib
import json
import re
import uuid
from zoneinfo import ZoneInfo
from .claims import archive_snapshot
from .store import Fault
from platform_pg_position_validation import validate_rates

DEC={'source_rate','markup_pp','final_rate','delivery_days_min','delivery_days_max','amount','minimum'}
DEC_FIELDS={'terms.'+x for x in DEC}|{'invoice.amount'}

def _require(value, code='snapshot_changed', status=409):
    if not value: raise Fault(status,code)
def _decimal(value):
    if value is None:return None
    _require(isinstance(value,str) and bool(re.fullmatch(r'-?(0|[1-9][0-9]*)(\.[0-9]+)?',value)),'invalid_input',422)
    result=value.rstrip('0').rstrip('.') if '.' in value else value
    return '0' if result=='-0' else result

def _sort_unique(values,key):
    keys=[key(x) for x in values]; _require(len(keys)==len(set(keys)),'invalid_input',422);values.sort(key=key)

def snapshot_hash(snapshot):
    """Project local-snapshot-v3 canonicalization; verify vectors separately."""
    value=copy.deepcopy(snapshot);value.pop('id',None);value.pop('hash',None)
    _sort_unique(value['positions'],lambda p:p['position_id'])
    for pos in value['positions']:
        card=pos['card']
        for k in DEC:card['terms'][k]=_decimal(card['terms'][k])
        if card['invoice'] is not None:card['invoice']['amount']=_decimal(card['invoice']['amount'])
        _sort_unique(card['terms']['groups'],lambda x:x);_sort_unique(card['group_items'],lambda x:x['item_id'])
        values=[x['value'] for x in card['group_items']];_require(len(values)==len(set(values)) and set(values)==set(card['terms']['groups']),'invalid_input',422)
        _sort_unique(pos['decisions'],lambda d:d['decision_id'])
        for d in pos['decisions']:
            s=d['subject']
            if s['type']=='field' and s['field'] in DEC_FIELDS:s['value']=_decimal(s['value'])
        for evidence in card['provenance']:
            if evidence['field'] in DEC_FIELDS:evidence['value']=_decimal(evidence['value'])
            _sort_unique(evidence['source']['scope'],lambda x:x)
        _sort_unique(pos['sources'],lambda x:x['local_source_version_id']);_sort_unique(pos['files'],lambda x:x['local_attachment_version_id'])
        for k in ('source_version_ids','position_ids'):_sort_unique(pos['instruction_scope'][k],lambda x:x)
    task=value['task_input']
    for k in ('source_rate','final_rate','markup_pp'):task[k]=_decimal(task[k])
    for k in ('message_versions','file_versions'):_sort_unique(task[k],lambda x:x)
    for k in ('source_version_ids','position_ids'):_sort_unique(task['instruction_scope'][k],lambda x:x)
    canonical=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    return hashlib.sha256(canonical).hexdigest()

def _issue(code,description,refs=()):
    return {'code':code,'description':description,'blocking':True,'source_refs':list(refs)}

def required_issues(card):
    """The company's INN is required for every position, besides the name and the bank details.

    The incoming rate is not: requests without a rate are normal (the price is negotiated).
    """
    issues=[]
    if not str(card['company'].get('inn') or '').strip():issues.append(_issue('missing_inn','Не указан ИНН компании'))
    return issues

def build_snapshot(db,store,task,position_ids,target):
    """Return {snapshot, blocking, warnings}; caller holds one local transaction.

    Target must already be capability-checked by the caller. Missing company
    resolution and an unperformed bank check are explicit blocking issues; a stale
    DaData assessment is a warning and is left out of the snapshot.
    It is not a user confirmation or an authorization to write externally.
    """
    _require(isinstance(position_ids,list) and position_ids and all(isinstance(x,str) for x in position_ids) and len(set(position_ids))==len(position_ids),'invalid_input',422)
    _require(task['state'] not in ('deferred','completed'),'blocked',422)
    required={'label','origin','instance_ref','mapping_revision','archive_chat_id','target_chat_id'}
    _require(isinstance(target,dict) and set(target)==required,'invalid_input',422)
    _require(target['archive_chat_id']==task['chat_id'])
    mapping=db.execute('SELECT data,scope FROM mappings WHERE chat_id=?',(task['chat_id'],)).fetchone();_require(bool(mapping))
    mapped=json.loads(mapping['data']);scope=json.loads(mapping['scope'])
    _require(mapped['revision']==target['mapping_revision'] and mapped['target_chat_id']==target['target_chat_id'] and scope['target_instance_ref']==target['instance_ref'])
    row=db.execute('SELECT state,data FROM claim_checks WHERE task_id=?',(task['id'],)).fetchone();_require(bool(row) and row['state']=='current')
    checks=json.loads(row['data']);_require(checks['task_revision']==task['revision'])
    is_whatsapp = getattr(store.archive,'source','telegram') == 'whatsapp'
    index=store.archive.index()
    if is_whatsapp:
        _require(checks.get('source') == 'whatsapp' and scope.get('target_platform') == 'whatsapp')
        records={}
        for v in index.values():
            if v['current']:
                key=(v['source_chat_id'],v['source_message_id'])
                records[key]=store.archive.context(v['id'])
    else:
        _require(isinstance(checks.get('zone'),str))
        try: records,warnings=archive_snapshot(store.archive,ZoneInfo(checks['zone']))
        except Exception: raise Fault(503,'archive_unavailable')
        if warnings: raise Fault(503,'archive_unavailable')
    component_by_member={}
    for comp in checks['components']:
        _require(bool(re.fullmatch(r'[0-9a-f]{64}',comp['fingerprint'])))
        for member in comp['members']:
            key=tuple(member);_require(key not in component_by_member)
            record=records.get(key)
            members=record.get('members') if is_whatsapp and record else record.get('context_members') if record else None
            _require(record and record['fingerprint']==comp['fingerprint'] and not record['problems'] and set(map(tuple,members))==set(map(tuple,comp['members'])))
            component_by_member[key]=comp['fingerprint']
    hashes={r['version_id']:r['source_hash'] for r in db.execute('SELECT version_id,source_hash FROM membership WHERE task_id=?',(task['id'],))}
    for vid in task['message_versions']:
        v=index.get(vid);_require(v and v['current'] and v['chat_id']==task['chat_id'] and hashes.get(vid)==v['sha256'])
    positions=[];blocking=[];position_warnings=[]
    if is_whatsapp:
        for vid in task['message_versions']:
            if not index[vid]['sent_at']:
                blocking.append(_issue('source_time_unknown','Не подтверждено время исходного сообщения',[vid]))
    for pid in position_ids:
        row=db.execute('SELECT data FROM drafts WHERE task_id=? AND id=?',(task['id'],pid)).fetchone()
        if not row: raise Fault(404,'not_found')
        draft=json.loads(row[0]);card=copy.deepcopy(draft['card'])
        _require(draft['status'] not in ('already_accounted','submitting','saved','partial','unknown'),'blocked',422)
        try:
            validate_rates(card['terms'])
        except ValueError:
            blocking.append(_issue('invalid_rates','Проверьте ставки: итог должен совпадать с суммой входящей ставки и наценки и не быть отрицательным'))
        if draft['prior_card_review_required']:blocking.append(_issue('prior_card_review_required','Требуется проверка прежней карточки'))
        if not card['kind'] or not card['company']['name']:blocking.append(_issue('missing_company','Не указаны тип или название компании'))
        blocking.extend(required_issues(card))
        from .question_checks import bank_issue
        issue = bank_issue(card)
        if issue: blocking.append(issue)
        for issue in card['issues']:
            if issue['blocking']:blocking.append(copy.deepcopy(issue))
        links=[json.loads(r[0]) for r in db.execute('SELECT data FROM links WHERE task_id=?',(task['id'],))]
        links=[x for x in links if x['position_id']==pid and x['decision']=='confirm']
        sources=[];files=[]
        for link in links:
            vid=link['source_version_id'];v=index.get(vid)
            _require(v and vid in task['message_versions'] and v['current'] and hashes.get(vid)==v['sha256'])
            if link['attachment_version_id'] is None:
                key=(v['source_chat_id'],v['source_message_id']) if is_whatsapp else (int(v['telegram_chat_id']),v['telegram_message_id'])
                fingerprint=component_by_member.get(key);_require(bool(fingerprint))
                if is_whatsapp: _require(link['basis'] in ('whatsapp','user'),'blocked',422)
                sources.append({'local_source_version_id':vid,'source_fingerprint':fingerprint,'role':link['role'],'basis':link['basis'],'decision_id':link['decision_id']})
            else:
                f=v.get('file');_require(f and f['version_id']==link['attachment_version_id'] and f['received']=='saved' and f['version_id'] in task['file_versions'])
                use=db.execute('SELECT human_review,attachment FROM file_uses WHERE task_id=? AND position_id=? AND file_version_id=?',(task['id'],pid,f['version_id'])).fetchone()
                # The operator's send is the confirmation of the files it lists; a separate
                # "viewed" mark stays in local history when given, but is not required.
                attach=bool(use and use['attachment']=='selected')
                files.append({'local_attachment_version_id':f['version_id'],'source_version_id':vid,'sha256':f['sha256'],'role':link['role'],'attach':attach,'basis':link['basis'],'decision_id':link['decision_id']})
        if sum(x['role']=='primary' for x in sources)!=1:blocking.append(_issue('source_link_required','Нужен один подтверждённый основной источник'))
        source_ids={s['local_source_version_id'] for s in sources}
        if any(f['source_version_id'] not in source_ids for f in files):blocking.append(_issue('source_link_required','Файл не связан с подтверждённым источником'))
        decisions=[json.loads(r[0]) for r in db.execute('SELECT data FROM decisions WHERE task_id=? AND position_id=? ORDER BY rowid',(task['id'],pid))]
        file_links = {(item['source_version_id'], item['local_attachment_version_id']) for item in files}
        # Older decisions remain in local history. A new snapshot must not
        # disclose source or file versions removed from its approved scope.
        decisions = [item for item in decisions if (
            item['subject']['type'] == 'field'
            or item['subject']['type'] == 'source_link' and item['subject']['source_version_id'] in source_ids
            or item['subject']['type'] == 'document_link' and
               (item['subject']['source_version_id'], item['subject']['attachment_version_id']) in file_links
        )]
        decision_by_id={x['decision_id']:x for x in decisions};_require(len(decision_by_id)==len(decisions),'blocked',422)
        superseded={x['supersedes'] for x in decisions if x['supersedes'] is not None}
        _require(superseded<=set(decision_by_id),'blocked',422)
        for evidence in card['provenance']:
            source=evidence['source'];typ=source['type']
            if typ=='user':
                decision=decision_by_id.get(source['decision_id']);subject=decision['subject'] if decision else {}
                _require(decision and source['scope']==[pid] and decision['decided_at']==source['decided_at'] and subject.get('type')=='field' and subject.get('field')==evidence['field'] and subject.get('item_id')==evidence['item_id'] and subject.get('value')==evidence['value'] and decision['decision_id'] not in superseded and subject.get('outcome')==('clear' if evidence['value'] is None else 'set'),'blocked',422)
            elif typ=='message':
                source_id=source['local_source_version_id'];v=index.get(source_id,{})
                m=v.get('message',{});text=v.get('text') if is_whatsapp else m.get('text',m.get('caption'))
                _require(source_id in source_ids and isinstance(text,str) and isinstance(source['quote'],str) and type(source['start']) is int and type(source['end']) is int and 0<=source['start']<=source['end']<=len(text) and text[source['start']:source['end']]==source['quote'],'blocked',422)
            elif typ=='file':_require(source['local_attachment_version_id'] in {x['local_attachment_version_id'] for x in files} and (source['page'] is not None or source['region'] or source['quote']),'blocked',422)
            else:raise Fault(422,'blocked')
        for link in sources+files:
            if link['basis']=='user':
                decision=decision_by_id.get(link['decision_id']);subject=decision['subject'] if decision else {}
                source_id=link.get('local_source_version_id',link.get('source_version_id'))
                typ='document_link' if 'local_attachment_version_id' in link else 'source_link'
                _require(decision and decision['position_id']==pid and decision['decision_id'] not in superseded and subject.get('type')==typ and subject.get('outcome')=='confirm' and subject.get('source_version_id')==source_id and subject.get('role')==link['role'],'blocked',422)
                if typ=='document_link':_require(subject.get('attachment_version_id')==link['local_attachment_version_id'] and subject.get('sha256')==link['sha256'],'blocked',422)
        identity=copy.deepcopy(draft['company_identity'])
        _require(identity['name']==card['company']['name'] and identity['inn']==card['company']['inn'] and identity['kpp']==card['company']['kpp'] and identity['ogrn']==card['company']['ogrn'],'blocked',422)
        resolved=db.execute('SELECT instance_ref,identity,data FROM company_resolutions WHERE task_id=? AND position_id=?',(task['id'],pid)).fetchone()
        resolution={'action':'unresolved','existing_company_id':None,'existing_company_revision':None,'reason':None}
        if resolved:
            candidate=json.loads(resolved['data'])
            if (resolved['instance_ref']==target['instance_ref'] and json.loads(resolved['identity'])==identity
                and candidate.get('action') in ('create','use_existing') and candidate.get('existing_company_id')==card['company']['existing_id']
                and candidate.get('existing_company_revision')==card['company']['expected_version'] and candidate.get('reason')):
                resolution=candidate
        if resolution['action']=='unresolved':blocking.append(_issue('company_resolution_required','Компания требует явного решения'))
        assessment=copy.deepcopy(draft['dadata_assessment'])
        # The server binds an assessment to this exact draft revision. A later edit, link or
        # file choice makes it stale: it stays in local history but is not sent (the server
        # accepts a position without one). The interface re-runs the check before sending.
        if assessment is not None and (draft['dadata_assessment_freshness']!='current' or assessment.get('position_revision')!=draft['revision']):
            assessment=None
            position_warnings.append({**_issue('dadata_stale','Сверка DaData устарела и не будет передана; она сохранена в локальной истории'),'blocking':False})
        enrichment_provenance=[]
        for evidence in card['provenance']:
            if evidence['field'] not in ('company.name','company.inn','company.kpp','company.ogrn'):continue
            src=evidence['source']
            enrichment_provenance.append({'field':evidence['field'],'origin':src['type'],'source_version_id':src['local_source_version_id'],'file_version_id':src['local_attachment_version_id'],'page_number':src['page'],'description':None})
        for field in ('kpp', 'ogrn'):
            audit = db.execute('''SELECT json_extract(data,'$.value') AS value FROM events
                WHERE task_id=? AND kind='company_identity_edit'
                AND json_extract(data,'$.position_id')=? AND json_extract(data,'$.field')=?
                ORDER BY id DESC LIMIT 1''', (task['id'], pid, field)).fetchone()
            if (identity[field] is not None and audit and audit['value'] == identity[field]
                    and not any(item['field'] == 'company.' + field for item in enrichment_provenance)):
                enrichment_provenance.append({'field': 'company.' + field, 'origin': 'user',
                                              'source_version_id': None, 'file_version_id': None,
                                              'page_number': None, 'description': 'Введено оператором'})
        enrichment={'kind':'position_enrichment','schema_version':3,'position_id':pid,'position_revision':draft['revision'],'company':identity,'provenance':enrichment_provenance,'company_resolution':resolution,'dadata_assessment':assessment}
        positions.append({'position_id':pid,'draft_revision':draft['revision'],'card':card,'client_text':draft['client_text'],'sources':sources,'files':files,'instruction_scope':copy.deepcopy(task['instruction_scope']),'decisions':decisions,'enrichment':enrichment})
    task_input={k:copy.deepcopy(task[k]) for k in ('title','instruction','instruction_scope','kind','source_rate','final_rate','markup_pp','chat_id','message_versions','file_versions')}
    snapshot={'id':str(uuid.uuid4()),'hash':'','task_revision':task['revision'],'target':copy.deepcopy(target),'positions':positions,'task_input':task_input}
    if is_whatsapp:
        ids={index[vid]['source_chat_id'] for vid in task['message_versions']}
        _require(len(ids)==1)
        snapshot['source_identity']={'platform':'whatsapp','archive_namespace':str(store.archive.namespace),'session_id':store.archive.session,'source_chat_id':next(iter(ids))}
    snapshot['hash']=snapshot_hash(snapshot)
    return {'snapshot':snapshot,'blocking':blocking,'warnings':position_warnings}
