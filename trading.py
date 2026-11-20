#!/usr/bin/env python3
"""Local registry CLI. JSON input on stdin, JSON result on stdout."""
import argparse
import datetime as dt
import contextvars
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import uuid
from decimal import Decimal, InvalidOperation

SCHEMA = '''
CREATE TABLE IF NOT EXISTS chats(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL REFERENCES chats(id), date TEXT NOT NULL, time TEXT, author TEXT, source_id TEXT, version INTEGER NOT NULL, text TEXT NOT NULL, path TEXT NOT NULL UNIQUE, sha256 TEXT NOT NULL, source_file TEXT, source_heading TEXT, source_copy_path TEXT, source_copy_sha256 TEXT, reply_block_id INTEGER REFERENCES blocks(id), registered_at TEXT NOT NULL, UNIQUE(chat_id,source_id,version));
CREATE TABLE IF NOT EXISTS companies(id INTEGER PRIMARY KEY, name TEXT NOT NULL, inn TEXT, inn_status TEXT NOT NULL CHECK(inn_status IN ('verified','missing','unverified','conflict')));
CREATE UNIQUE INDEX IF NOT EXISTS unique_verified_inn ON companies(inn) WHERE inn_status='verified';
CREATE TABLE IF NOT EXISTS offers(id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), message_id INTEGER NOT NULL REFERENCES messages(id));
CREATE TABLE IF NOT EXISTS terms(id INTEGER PRIMARY KEY, offer_id INTEGER NOT NULL REFERENCES offers(id), data TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)), previous_id INTEGER REFERENCES terms(id));
CREATE TABLE IF NOT EXISTS requests(id INTEGER PRIMARY KEY, message_id INTEGER NOT NULL REFERENCES messages(id), data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS documents(id INTEGER PRIMARY KEY, message_id INTEGER NOT NULL REFERENCES messages(id), company_id INTEGER NOT NULL REFERENCES companies(id), name TEXT NOT NULL, path TEXT NOT NULL UNIQUE, sha256 TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'unverified');
CREATE TABLE IF NOT EXISTS blocks(id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL REFERENCES chats(id), date TEXT NOT NULL, items TEXT NOT NULL, documents TEXT NOT NULL, plan_data TEXT NOT NULL, plan_hash TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sends(id INTEGER PRIMARY KEY, block_id INTEGER NOT NULL REFERENCES blocks(id), term_id INTEGER REFERENCES terms(id), document_id INTEGER REFERENCES documents(id), actual_text TEXT, actual_hash TEXT, recorded_at TEXT NOT NULL, CHECK((term_id IS NULL) != (document_id IS NULL)));
CREATE TABLE IF NOT EXISTS coverage(id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL REFERENCES chats(id), data TEXT NOT NULL, recorded_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, entity TEXT NOT NULL, entity_id INTEGER, action TEXT NOT NULL, data TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS risk_decisions(id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL REFERENCES chats(id), date TEXT NOT NULL, term_id INTEGER NOT NULL REFERENCES terms(id), risk TEXT NOT NULL, state_hash TEXT NOT NULL, reason TEXT NOT NULL, at TEXT NOT NULL);
PRAGMA user_version=1;
'''

def now(): return dt.datetime.now().astimezone().isoformat(timespec='seconds')
def canonical(x): return json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
def sha(b): return hashlib.sha256(b).hexdigest()
def require(cond, msg):
    if not cond: raise ValueError(msg)
def valid_date(x):
    require(isinstance(x,str), 'date must be YYYY-MM-DD')
    try: require(dt.date.fromisoformat(x).isoformat()==x, 'date must be YYYY-MM-DD')
    except ValueError: raise ValueError('date must be YYYY-MM-DD')
def normalize_invoice_data(data):
    require(isinstance(data, dict), 'invoice data required')
    allowed = {'number', 'date', 'amount', 'currency', 'due_date', 'subject', 'vat',
               'description', 'field_provenance', 'discrepancies'}
    require(not set(data) - allowed, 'unknown invoice field')
    for key in ('number', 'currency', 'subject', 'vat', 'description'):
        require(data.get(key) is None or isinstance(data[key], str), 'invalid invoice field ' + key)
    for key in ('date', 'due_date'):
        if data.get(key) is not None:
            valid_date(data[key])
    if data.get('amount') is not None:
        require(isinstance(data['amount'], str), 'amount must be an exact decimal string')
        try:
            amount = Decimal(data['amount'].replace(',', '.'))
        except InvalidOperation:
            raise ValueError('invalid invoice amount') from None
        require(amount.is_finite() and amount >= 0, 'invalid invoice amount')
        data = dict(data, amount=str(amount))
    require(isinstance(data.get('field_provenance', {}), dict), 'field_provenance must be an object')
    return data


def validate_invoice_discrepancies(data):
    values = data.get('discrepancies', [])
    require(isinstance(values, list) and all(isinstance(value, str) and value.strip() for value in values),
            'invalid discrepancies')


def valid_inn(s):
    if not isinstance(s,str) or not s.isascii() or not s.isdigit(): return False
    n=list(map(int,s))
    if len(n)==10: return sum(a*b for a,b in zip(n,[2,4,10,3,5,9,4,6,8]))%11%10==n[9]
    if len(n)==12: return sum(a*b for a,b in zip(n,[7,2,4,10,3,5,9,4,6,8]))%11%10==n[10] and sum(a*b for a,b in zip(n,[3,7,2,4,10,3,5,9,4,6,8]))%11%10==n[11]
    return False

def pricing_markup(payload, terms):
    try:
        markup = Decimal(str(payload['markup']).replace(',', '.'))
        require(markup.is_finite(), 'invalid markup')
        for term in terms:
            rate = term.get('rate')
            final = Decimal(str(rate)) + markup if rate is not None else None
            require(final is not None and final.is_finite() and final >= 0, 'invalid final rate')
    except (KeyError, InvalidOperation, ValueError):
        raise ValueError('invalid markup or rate')
    return markup


def company_create_identity(payload):
    company = payload.get('company')
    require(isinstance(company, dict) and isinstance(company.get('name'), str) and company['name'].strip(),
            'company name required')
    inn = company.get('inn')
    status = company.get('inn_status', 'unverified' if inn else 'missing')
    require(status in ('verified', 'missing', 'unverified', 'conflict') and (inn is None or isinstance(inn, str)),
            'invalid company identity')
    if status == 'verified':
        require(valid_inn(inn), 'invalid verified INN')
        source = company.get('confirmation_source')
        require(company.get('confirmation_kind') in ('user', 'document_or_external') and
                isinstance(source, str) and source.strip(), 'confirmation kind and source required')
    if status == 'missing':
        require(not inn, 'missing INN must be empty')
    return company, inn, status


def identity_needs_review(company):
    return company['inn_status'] not in ('verified', 'unverified') or not valid_inn(company['inn'])

def identity_conflict(db, company):
    return identity_conflict_against(company, db.execute(
        'SELECT id,name,inn,inn_status FROM companies WHERE id!=?', (company['company_id'],)
    ))

def identity_conflict_against(company, others):
    for other in others:
        same_name=other['name'].strip().casefold()==company['name'].strip().casefold()
        same_inn=bool(company['inn']) and other['inn']==company['inn']
        safe_pair=(same_inn and same_name and valid_inn(company['inn']) and
                   company['inn_status'] in ('verified','unverified') and other['inn_status'] in ('verified','unverified'))
        if (same_name or same_inn) and not safe_pair: return True
    return False

def related_company_ids(db, company):
    ids=[company['company_id']]
    if valid_inn(company['inn']):
        ids.extend(r['id'] for r in db.execute('SELECT id FROM companies WHERE id!=? AND inn=?', (company['company_id'],company['inn'])))
    return ids

def safe(root, rel):
    p=(root / rel).resolve()
    require(p.is_relative_to(root), 'path outside project root')
    return p

# Tracks newly-created files within an agent API transaction, per request thread.
AGENT_FILE_TRACKER = contextvars.ContextVar('agent_file_tracker', default=None)

def save_file(root, directory, suffix, data):
    folder=safe(root, directory); folder.mkdir(parents=True,exist_ok=True)
    dest=folder/(uuid.uuid4().hex+suffix)
    fd,tmp=tempfile.mkstemp(dir=folder, prefix='.pending-')
    try:
        with os.fdopen(fd,'wb') as f: f.write(data); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,dest)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)
    relative=str(dest.relative_to(root))
    tracker=AGENT_FILE_TRACKER.get()
    if tracker is not None: tracker.append(relative)
    return relative

def validate_correction(payload):
    require(isinstance(payload.get('reason'), str) and payload['reason'].strip()
            and isinstance(payload.get('cancels'), bool), 'reason and cancels required')


def row(db, table, id):
    require(isinstance(id,int) and not isinstance(id,bool), f'{table} id required')
    r=db.execute(f'SELECT * FROM {table} WHERE id=?',(id,)).fetchone()
    require(r is not None, f'{table} {id} not found')
    return r

def registered_files(db):
    files=[(r['path'],r['sha256']) for table in ('messages','documents') for r in db.execute(f'SELECT path,sha256 FROM {table}')] + [(r['source_copy_path'],r['source_copy_sha256']) for r in db.execute('SELECT source_copy_path,source_copy_sha256 FROM messages WHERE source_copy_path IS NOT NULL')]
    if db.execute('PRAGMA user_version').fetchone()[0]>=2:
        for record in db.execute("SELECT data FROM history WHERE entity='document_issue' AND action='open'"):
            issue=json.loads(record['data'])
            if issue.get('path'): files.append((issue['path'],issue['sha256']))
    return files

def verify_files(root, files, errors):
    registered=set()
    for path,digest in files:
        registered.add(path)
        try:
            f=safe(root,path); require(f.is_file() and sha(f.read_bytes())==digest,f"missing or changed: {path}")
        except (ValueError,OSError) as e: errors.append(str(e))
    orphans=[]
    for directory in ('дни','компании'):
        base=root/directory
        if base.exists():
            for f in base.rglob('*'):
                if f.is_file() and len(f.stem)==32 and all(c in '0123456789abcdef' for c in f.stem) and str(f.relative_to(root)) not in registered: orphans.append(str(f.relative_to(root)))
    if orphans: errors.extend('orphan: '+x for x in orphans)
    return {'valid':not errors,'errors':errors,'registered_files':len(registered),'orphans':orphans}

def hist(db, entity, id, action, data): db.execute('INSERT INTO history(entity,entity_id,action,data,at) VALUES(?,?,?,?,?)',(entity,id,action,canonical(data),now()))
def context_hash(db, exclude_block=None):
    state={table:[list(r) for r in db.execute(f'SELECT * FROM {table} ORDER BY id')] for table in ('messages','companies','offers','terms','requests','documents')}
    state['sends']=[list(r) for r in db.execute('SELECT * FROM sends WHERE block_id IS NOT ? ORDER BY id',(exclude_block,))]
    if db.execute('PRAGMA user_version').fetchone()[0]>=2:
        for table in ('pricing','company_vat','corrections') + (('invoices','invoice_offers','document_classification') if db.execute('PRAGMA user_version').fetchone()[0]>=3 else ()):
            state[table]=[list(r) for r in db.execute(f'SELECT * FROM {table} ORDER BY rowid')]
    if db.execute('PRAGMA user_version').fetchone()[0]>=3:
        state['document_issues']=[list(r) for r in db.execute("SELECT * FROM history WHERE entity='document_issue' ORDER BY id")]
    return sha(canonical(state).encode())
def normalize_term(t):
    require(isinstance(t,dict),'term must be an object')
    t=dict(t)
    require(isinstance(t.get('category'),str) and t['category'].strip(),'category required')
    if t.get('rate') is not None:
        try:
            v=Decimal(str(t['rate']).replace(',','.')); require(v.is_finite() and v>=0,'invalid rate'); t['rate']=str(v)
        except (InvalidOperation, ValueError): raise ValueError('invalid rate')
    if t.get('duration') is not None:
        require(isinstance(t['duration'],(int,float)) and not isinstance(t['duration'],bool) and t['duration']>=0,'invalid duration')
        require(t.get('duration_unit') in ('day','hour','week','month'), 'duration unit required')
    require(t.get('color') in (None,'green','yellow','red','зелёный','зеленый','жёлтый','желтый','красный'), 'invalid color')
    require(isinstance(t.get('scope_confirmed',False),bool) and isinstance(t.get('review',False),bool),'invalid review flags')
    return t

def validate_provenance(db, root, term):
    provenance=term.get('field_provenance', {})
    require(isinstance(provenance,dict),'field_provenance must be an object')
    for field, evidence in provenance.items():
        require(field in term and field != 'field_provenance','provenance field must exist in terms')
        require(isinstance(evidence,dict) and set(evidence) <= {'message_id','quote'},'invalid field provenance')
        message=row(db,'messages',evidence.get('message_id'))
        f=safe(root,message['path']); require(f.is_file() and sha(f.read_bytes())==message['sha256'] and sha(message['text'].encode())==message['sha256'],'provenance source missing or changed')
        if 'quote' in evidence:
            quote=evidence['quote']; require(isinstance(quote,str) and quote.strip() and quote in message['text'],'quote must be an exact substring of source')

def provenance_candidates(term):
    result={}
    provenance=term.get('field_provenance',{})
    if not isinstance(provenance,dict): return result
    for field, evidence in provenance.items():
        if not isinstance(evidence,dict) or set(evidence)-{'message_id','quote'} or field not in term or field=='field_provenance': continue
        if type(evidence.get('message_id')) is int:
            result[field]=evidence
    return result

def provenance_projection(candidates, messages):
    result={}
    for field, evidence in candidates.items():
        message=messages.get(evidence['message_id'])
        if not message or ('quote' in evidence and (not isinstance(evidence['quote'],str) or not evidence['quote'].strip() or evidence['quote'] not in message['text'])): continue
        result[field]={**evidence,'source_path':message['path'],'source_chat_id':message['chat_id'],'source_date':message['date'],'attribution':'указано оператором'}
    return result

def provenance_sources(db, term):
    candidates=provenance_candidates(term)
    messages={item['message_id']: db.execute('SELECT * FROM messages WHERE id=?',(item['message_id'],)).fetchone()
              for item in candidates.values()}
    return provenance_projection(candidates,messages)

def invalid_provenance(db, term, root=None):
    if 'field_provenance' not in term: return False
    value=term['field_provenance']
    if not isinstance(value,dict) or len(provenance_sources(db,term))!=len(value): return True
    if root is not None:
        try: validate_provenance(db,root,term)
        except (OSError,ValueError,TypeError,KeyError): return True
    return False

REQUEST_KINDS=('request','mention','negotiation','counteroffer','clarification','withdrawal','ambiguous')

def validate_request(db, message, req, require_kind=False):
    require(isinstance(req,dict) and isinstance(req.get('text'),str) and req['text'].strip(),'request text required')
    require(req.get('kind','request') in REQUEST_KINDS,'invalid request kind')
    if require_kind: require('kind' in req,'reply items require explicit kind')
    block_id=req.get('block_id'); block_id=message['reply_block_id'] if block_id is None else block_id; term_id=req.get('term_id')
    if message['reply_block_id'] is not None and block_id is not None: require(block_id==message['reply_block_id'],'request block differs from reply block')
    if block_id is not None:
        block=row(db,'blocks',block_id); require(block['chat_id']==message['chat_id'],'block belongs to another chat')
    if term_id is not None:
        row(db,'terms',term_id)
        if block_id is not None: require(term_id in {x['term_id'] for x in json.loads(block['items'])},'term not in referenced block')

def readable_fields(value, indent=0, field=None):
    """Render every stored field, including unfamiliar structures and nulls."""
    pad=' ' * indent
    if isinstance(value,dict):
        if not value: return pad+'(пусто)\n'
        labels={'category':'Назначение','rate':'Ставка','duration':'Срок','duration_unit':'Единица срока','vat':'НДС','color':'Светофор','conditions':'Условия','restrictions':'Ограничения','amount':'Сумма','minimum':'Минимум','currency':'Валюта','scope_confirmed':'Область применения подтверждена','review':'Требует проверки','field_provenance':'Происхождение полей','message_id':'ID сообщения','quote':'Цитата','source_path':'Путь к исходнику','source_chat_id':'ID чата-источника','company':'Компания','inn':'ИНН','term_id':'ID варианта','reason':'Причина','reasons':'Причины','terms':'Условия','text':'Текст','kind':'Тип','block_id':'ID блока'}
        return ''.join(pad+'- '+labels.get(key,str(key))+':\n'+readable_fields(item,indent+2,key) for key,item in value.items())
    if isinstance(value,list):
        if not value: return pad+'(пусто)\n'
        return ''.join(pad+'-\n'+readable_fields(item,indent+2) for item in value)
    if value is None: return pad+'неизвестно\n'
    if isinstance(value,bool): return pad+('да' if value else 'нет')+'\n'
    if field=='duration_unit' and isinstance(value,str): value={'day':'дни','hour':'часы','week':'недели','month':'месяцы'}.get(value,value)
    if field=='color' and isinstance(value,str): value={'green':'зелёная','yellow':'жёлтая','red':'красная'}.get(value,value)
    return pad+str(value)+'\n'

def review_reasons(record, term, *, multiple_sources, has_identity_conflict, version_conflict,
                   invalid_source, price=None, vat_conflict=False, source_intact=True):
    reasons = [reason for present, reason in (
        (identity_needs_review(record), 'identity_review'),
        (term.get('review') or not term.get('scope_confirmed'), 'terms_review'),
        (term.get('rate') is None, 'rate_unknown'),
        (multiple_sources, 'multiple_sources_review'),
        (has_identity_conflict, 'possible_identity_conflict_review'),
        (version_conflict, 'message_versions_review'),
    ) if present]
    supported = {'category', 'rate', 'duration', 'duration_unit', 'vat', 'color', 'conditions',
                 'scope_confirmed', 'review', 'amount', 'minimum', 'currency', 'restrictions',
                 'field_provenance', 'groups', 'vat_classification'}
    if price is not None:
        supported |= {'rate_unit', 'rate_type', 'rate_basis', 'rate_text', 'duration_text',
                      'duration_max', 'duration_day_type', 'payment', 'color_source', 'color_date'}
        reasons.extend(reason for present, reason in (
            (price['markup'] is None, 'markup_not_agreed'),
            (price['markup'] is not None and price['pricing_source'] is None, 'pricing_source_unknown'),
            (term.get('rate_unit') not in ('%', 'percent'), 'rate_unit_unknown'),
            (term.get('duration_text') and term.get('duration') is None, 'duration_unit_unknown'),
            (term.get('duration_max') is not None and term.get('duration_max') != term.get('duration')
             and not term.get('duration_text'), 'duration_range_review'),
            (term.get('color') and (not term.get('color_source') or term.get('color_date') != record['date']),
             'color_provenance_review'),
            (term.get('duration_day_type') not in (None, 'calendar', 'working'), 'duration_day_type_review'),
            (vat_conflict, 'company_vat_conflict'),
            (any(isinstance(term.get(key), (dict, list, bool)) for key in (
                'vat', 'payment', 'duration_text', 'conditions', 'restrictions', 'amount',
                'minimum', 'currency', 'rate_type', 'rate_basis')), 'unsupported_structured_condition'),
            (not source_intact, 'source_missing_or_changed'),
        ) if present)
    if set(term) - supported:
        reasons.append('unrendered_fields_review')
    if invalid_source:
        reasons.append('invalid_field_provenance_review')
    return reasons


def plan_risk_reasons(record, term, *, version2, own, own_invoice_company, possible_invoice_matches,
                      reclassified_issue, sent, suspicious, sent_before, identity_conflict,
                      version_conflict, multiple_sources, past, mentions, negotiation,
                      invalid_source, client_fields):
    # Ordering is part of the legacy plan contract and the card's deterministic version.
    supported = {'category','rate','duration','duration_unit','vat','color','conditions','scope_confirmed','review','amount','minimum','currency','restrictions','field_provenance','groups','vat_classification'}
    if version2: supported |= {'rate_unit','rate_type','rate_basis','rate_text','duration_text','duration_max','duration_day_type','payment','color_source','color_date'}

    flags = (
        (not record['active'], 'inactive'),
        (own, 'recipient_source_today'),
        (own_invoice_company, 'recipient_company_invoice_review'),
        (possible_invoice_matches, 'possible_invoice_match_review'),
        (reclassified_issue, 'reclassified_invoice_document_review'),
        (sent, 'already_sent'),
        (suspicious, 'possible_recipient_company_review'),
        (sent_before, 'company_previously_sent_review'),
        (identity_needs_review(record), 'identity_review'),
        (identity_conflict, 'possible_identity_conflict_review'),
        (version_conflict, 'message_versions_review'),
        (not term.get('scope_confirmed', False) or term.get('review', False), 'terms_review'),
        (term.get('rate') is None, 'rate_unknown'),
        (set(term) - supported, 'unrendered_fields_review'),
        (multiple_sources, 'multiple_sources_review'),
        (past, 'past_recipient_source_review'),
        (mentions, 'recipient_mention_review'),
        (negotiation, 'negotiation_review'),
        (invalid_source, 'invalid_field_provenance_review'),
        (version2 and client_fields, 'client_fields_web_only'),
    )
    return [reason for present, reason in flags if present]

def plan_risk_overridable(risk):
    return risk.endswith('_review') and risk not in (
        'identity_review', 'terms_review', 'unrendered_fields_review', 'message_versions_review',
        'invalid_field_provenance_review', 'reclassified_invoice_document_review',
    )


def plan(db, chat_id, date, apply_decisions=True, exclude_block=None, root=None):
    row(db,'chats',chat_id); valid_date(date)
    result=[]; context=context_hash(db,exclude_block) if apply_decisions else None
    version2 = db.execute('PRAGMA user_version').fetchone()[0]>=2
    factual = ' AND NOT EXISTS (SELECT 1 FROM corrections corr WHERE corr.send_id=s.id AND corr.cancels=1)' if version2 else ''
    records=db.execute('''SELECT t.id term_id,t.data,t.active,o.company_id,o.message_id,c.name,c.inn,c.inn_status,m.chat_id source_chat,m.date,m.path source_path,ch.name source_chat_name FROM terms t JOIN offers o ON o.id=t.offer_id JOIN companies c ON c.id=o.company_id JOIN messages m ON m.id=o.message_id JOIN chats ch ON ch.id=m.chat_id WHERE m.date=? ORDER BY t.id''',(date,)).fetchall()
    for r in records:
        t=json.loads(r['data']); reason='ok'
        related=related_company_ids(db,r); related_sql=','.join('?' for _ in related)
        own=db.execute(f'SELECT 1 FROM offers o JOIN messages m ON m.id=o.message_id WHERE o.company_id IN ({related_sql}) AND m.chat_id=? AND m.date=? LIMIT 1',(*related,chat_id,date)).fetchone()
        invoice=None
        if db.execute('PRAGMA user_version').fetchone()[0]>=3:
            invoice=db.execute('SELECT io.invoice_id FROM invoice_offers io JOIN terms t ON t.offer_id=io.offer_id WHERE t.id=?',(r['term_id'],)).fetchone()
        own_company=own; possible_invoice_matches=[]
        if invoice:
            import web_core as core
            possible_invoice_matches=core.invoice_matches(db,invoice['invoice_id'])
        reclassified_issue=False
        if not invoice and db.execute('PRAGMA user_version').fetchone()[0]>=3:
            reclassified_issue=bool(db.execute('''SELECT 1 FROM history h JOIN terms t ON t.offer_id=h.entity_id
                JOIN history issue ON issue.entity='document_issue' AND issue.action='open' AND json_extract(issue.data,'$.invoice_id')=json_extract(h.data,'$.previous_invoice_id')
                WHERE h.entity='offer' AND h.action='invoice_to_company' AND t.id=?
                AND NOT EXISTS(SELECT 1 FROM history resolved WHERE resolved.entity='document_issue' AND resolved.action='resolve' AND resolved.entity_id=issue.id) LIMIT 1''',(r['term_id'],)).fetchone())
        if invoice:
            own=db.execute('''SELECT 1 FROM offers o JOIN messages m ON m.id=o.message_id
                WHERE m.chat_id=? AND (EXISTS(SELECT 1 FROM invoice_offers io WHERE io.offer_id=o.id AND io.invoice_id=?)
                OR EXISTS(SELECT 1 FROM history h WHERE h.entity='offer' AND h.entity_id=o.id AND h.action='invoice_to_company' AND json_extract(h.data,'$.previous_invoice_id')=?)) LIMIT 1''',(chat_id,invoice['invoice_id'],invoice['invoice_id'])).fetchone()
        sent=db.execute('SELECT 1 FROM sends s JOIN blocks b ON b.id=s.block_id WHERE s.term_id=? AND b.chat_id=?'+factual,(r['term_id'],chat_id)).fetchone()
        sent_company=db.execute(f'SELECT 1 FROM sends s JOIN blocks b ON b.id=s.block_id JOIN terms t ON t.id=s.term_id JOIN offers o ON o.id=t.offer_id WHERE o.company_id IN ({related_sql}) AND b.chat_id=? AND t.offer_id != (SELECT offer_id FROM terms WHERE id=?) AND s.block_id IS NOT ?'+factual+' LIMIT 1',(*related,chat_id,r['term_id'],exclude_block)).fetchone()
        sent_previous=db.execute('''WITH RECURSIVE ancestors(id,previous_id) AS (SELECT id,previous_id FROM terms WHERE id=? UNION ALL SELECT t.id,t.previous_id FROM terms t JOIN ancestors a ON t.id=a.previous_id) SELECT 1 FROM ancestors a JOIN sends s ON s.term_id=a.id JOIN blocks b ON b.id=s.block_id WHERE b.chat_id=? AND s.block_id IS NOT ?'''+factual+' LIMIT 1',(r['term_id'],chat_id,exclude_block)).fetchone()
        sources=db.execute(f'SELECT COUNT(DISTINCT m.chat_id) FROM offers o JOIN messages m ON m.id=o.message_id WHERE o.company_id IN ({related_sql}) AND m.date=?',(*related,date)).fetchone()[0]
        if invoice:
            sent_company=db.execute('SELECT 1 FROM sends s JOIN blocks b ON b.id=s.block_id JOIN terms t ON t.id=s.term_id JOIN invoice_offers io ON io.offer_id=t.offer_id WHERE io.invoice_id=? AND b.chat_id=? AND t.id!=? AND s.block_id IS NOT ?'+factual+' LIMIT 1',(invoice['invoice_id'],chat_id,r['term_id'],exclude_block)).fetchone()
            sources=db.execute('SELECT COUNT(DISTINCT m.chat_id) FROM invoice_offers io JOIN offers o ON o.id=io.offer_id JOIN messages m ON m.id=o.message_id WHERE io.invoice_id=? AND m.date=?',(invoice['invoice_id'],date)).fetchone()[0]
            own_company=db.execute(f'SELECT 1 FROM offers o JOIN messages m ON m.id=o.message_id LEFT JOIN invoice_offers io ON io.offer_id=o.id WHERE o.company_id IN ({related_sql}) AND m.chat_id=? AND m.date=? AND io.offer_id IS NULL LIMIT 1',(*related,chat_id,date)).fetchone()
        past=db.execute(f'SELECT 1 FROM offers o JOIN messages m ON m.id=o.message_id WHERE o.company_id IN ({related_sql}) AND m.chat_id=? AND m.date<? LIMIT 1',(*related,chat_id,date)).fetchone()
        suspicious=db.execute('''SELECT 1 FROM offers o JOIN companies c ON c.id=o.company_id JOIN messages m ON m.id=o.message_id
          WHERE m.chat_id=? AND m.date=? AND o.company_id NOT IN (SELECT value FROM json_each(?)) AND (lower(trim(c.name))=lower(trim(?)) OR (c.inn IS NOT NULL AND c.inn=?)) LIMIT 1''',(chat_id,date,canonical(related),r['name'],r['inn'])).fetchone()
        has_identity_conflict=identity_conflict(db,r)
        version_conflict=db.execute('''SELECT 1 FROM messages m1 JOIN messages m2 ON m1.chat_id=m2.chat_id AND m1.source_id=m2.source_id AND m1.id!=m2.id WHERE m1.id=? AND m1.source_id IS NOT NULL AND (m2.version>m1.version OR EXISTS(SELECT 1 FROM offers o JOIN terms t ON t.offer_id=o.id AND t.active=1 WHERE o.message_id=m2.id)) LIMIT 1''',(r['message_id'],)).fetchone()
        mentions=False; negotiation=False
        ancestors={x[0] for x in db.execute('WITH RECURSIVE a(id,previous_id) AS (SELECT id,previous_id FROM terms WHERE id=? UNION ALL SELECT t.id,t.previous_id FROM terms t JOIN a ON t.id=a.previous_id) SELECT id FROM a',(r['term_id'],))}
        for request in db.execute('SELECT q.data,m.reply_block_id FROM requests q JOIN messages m ON m.id=q.message_id WHERE m.chat_id=? AND m.date<=?',(chat_id,date)):
            q=json.loads(request['data']); text=str(q.get('text','')).casefold()
            if (len(r['name'].strip())>=3 and r['name'].casefold() in text) or (r['inn'] and r['inn'] in text): mentions=True
            if q.get('kind') in ('negotiation','counteroffer','clarification','withdrawal','ambiguous'):
                if isinstance(q.get('term_id'),int) and not isinstance(q.get('term_id'),bool) and q['term_id'] in ancestors: negotiation=True
                elif q.get('term_id') is None:
                    block_id=q.get('block_id'); block_id=request['reply_block_id'] if block_id is None else block_id
                    block=db.execute('SELECT items FROM blocks WHERE id=? AND chat_id=?',(block_id,chat_id)).fetchone() if isinstance(block_id,int) and not isinstance(block_id,bool) else None
                    if block and ancestors.intersection(x['term_id'] for x in json.loads(block['items'])): negotiation=True
        # The CLI renderer does not use the web's client fields.
        client_fields = version2 and db.execute(
            "SELECT 1 FROM history WHERE entity='client_fields' AND entity_id=? AND action='edit' LIMIT 1",
            (r['term_id'],),
        ).fetchone()
        risks = plan_risk_reasons(
            r, t, version2=version2, own=own, own_invoice_company=invoice and own_company,
            possible_invoice_matches=possible_invoice_matches, reclassified_issue=reclassified_issue,
            sent=sent, suspicious=suspicious, sent_before=sent_previous or sent_company,
            identity_conflict=has_identity_conflict, version_conflict=version_conflict,
            multiple_sources=sources>1, past=past, mentions=mentions, negotiation=negotiation,
            invalid_source=invalid_provenance(db,t,root), client_fields=client_fields,
        )
        unresolved=[]
        for risk in risks:
            decision=apply_decisions and plan_risk_overridable(risk) and db.execute('SELECT 1 FROM risk_decisions WHERE chat_id=? AND date=? AND term_id=? AND risk=? AND state_hash=? LIMIT 1',(chat_id,date,r['term_id'],risk,context)).fetchone()
            if not decision: unresolved.append(risk)
        reason=unresolved[0] if unresolved else 'ok'
        result.append({'term_id':r['term_id'],'company_id':r['company_id'],'company':r['name'],'inn':r['inn'],'terms':t,'reason':reason,'reasons':unresolved,'message_id':r['message_id'],'source_path':r['source_path'],'source_chat_id':r['source_chat'],'source_chat':r['source_chat_name'],'inn_status':r['inn_status'],'field_provenance':provenance_sources(db,t)})
    return result

def block_stale(db, b, root):
    if db.execute("SELECT 1 FROM history h, json_each(h.data,'$.affected_block_ids') j WHERE h.entity='offer' AND h.action='invoice_to_company' AND j.value=? LIMIT 1",(b['id'],)).fetchone(): return True
    before=json.loads(b['plan_data']); current=plan(db,b['chat_id'],b['date'],exclude_block=b['id'],root=root)
    own_sent={r[0] for r in db.execute('SELECT term_id FROM sends WHERE block_id=? AND term_id IS NOT NULL',(b['id'],))}
    old={x['term_id']:x for x in before}
    for item in current:
        if item['term_id'] in own_sent and item['reason']=='already_sent' and old.get(item['term_id'],{}).get('reason')=='ok':
            item['reasons']=[x for x in item['reasons'] if x!='already_sent']; item['reason']=item['reasons'][0] if item['reasons'] else 'ok'
    # Older snapshots predate additional presentation fields; compare the fields they recorded.
    comparable=[{key:item.get(key) for key in old[item['term_id']]} if item['term_id'] in old else item for item in current]
    if canonical(before)!=canonical(comparable): return True
    companies={x['company_id'] for x in json.loads(b['items'])}
    for item in json.loads(b['items']):
        try: validate_provenance(db,root,item['terms'])
        except (OSError,ValueError,TypeError,KeyError): return True
    docs=[dict(r) for r in db.execute('SELECT id,company_id,name,path,status FROM documents ORDER BY id') if r['company_id'] in companies]
    for d in docs:
        record=row(db,'documents',d['id'])
        try:
            f=safe(root,record['path'])
            if not f.is_file() or sha(f.read_bytes())!=record['sha256']: return True
        except (OSError,ValueError): return True
    return canonical(docs)!=canonical(json.loads(b['documents']))

def chat_platform(db, chat_id):
    record=db.execute("SELECT data FROM history WHERE entity='chat' AND entity_id=? AND action='platform' ORDER BY id DESC LIMIT 1",(chat_id,)).fetchone()
    return json.loads(record['data']).get('platform') if record else None

def chat_hidden(db, chat_id):
    record=db.execute("SELECT data FROM history WHERE entity='chat' AND entity_id=? AND action='visibility' ORDER BY id DESC LIMIT 1",(chat_id,)).fetchone()
    return bool(json.loads(record['data']).get('hidden')) if record else False

def invoice_to_company_terms(before, data, source_condition=None, source_text=None):
    after=dict(before)
    require(after.get('conditions') is None or isinstance(after['conditions'],str),'structured conditions require manual review')
    labels={'number':'Номер','date':'Дата','amount':'Сумма','currency':'Валюта','due_date':'Срок оплаты','subject':'Назначение','vat':'НДС условия'}
    details='; '.join(labels[k]+': '+str(data[k]) for k in labels if data.get(k) is not None)
    if details: after['conditions']='\n'.join(x for x in (after.get('conditions'), details) if x)
    if source_condition is not None:
        require(isinstance(source_condition,str) and source_condition.strip() and source_condition in source_text,'source_condition must be an exact excerpt of the offer message')
        after['conditions']='\n'.join(x for x in (after.get('conditions'),source_condition) if x)
    if data.get('amount') is not None and after.get('amount') is None: after['amount']=data['amount']
    if data.get('currency') is not None and after.get('currency') is None: after['currency']=data['currency']
    conflicts=[k for k in ('amount','currency','vat') if before.get(k) is not None and data.get(k) is not None and str(before[k])!=str(data[k])]
    if conflicts: after['review']=True
    return after,conflicts


def export_paths(root, payload):
    date=payload.get('date',dt.date.today().isoformat()); valid_date(date); output=safe(root,payload.get('directory','generated')); output.mkdir(parents=True,exist_ok=True)
    dest=output/f'{date}-report.md'; index=output/f'{date}-index.md'; requests=output/f'{date}-requests.md'; plans=output/f'{date}-plans.md'; sends=output/f'{date}-sends.md'
    require(not any(x.exists() for x in (dest,index,requests,plans,sends)),'report already exists; choose another directory')
    return date, (dest, index, requests, plans, sends)


def export_reports(root, paths, rows, companies, reqs, blocks, sent):
    dest, index, requests, plans, sends = paths
    header='# Сформировано, не редактировать вручную\n\nВремя: '+now()+'\n\nПроверена только загруженная история; её полнота не предполагается.\n\n'
    report=header+'## Предложения\n\n'
    for r in rows:
        term=json.loads(r['data'])
        for key in ('rate','duration','duration_unit','vat','color','amount','minimum','currency','conditions','restrictions'): term.setdefault(key,None)
        report+=f"### Вариант {r['id']}: {r['name']}\n\nИНН: {r['inn'] or 'не указан'}; статус: {r['inn_status']}. Чат: {r['chat']}; сообщение {r['message_id']}; исходник: {r['source_path']}.\n\nУсловия:\n"+readable_fields(term)+'\n'
    index_text=header+''.join(f"- {r['id']}: {r['name']}, ИНН {r['inn'] or 'не указан'}, статус {r['inn_status']}\n" for r in companies)
    requests_text=header
    for r in reqs:
        requests_text+=f"## Запись {r['id']}; чат {r['chat_id']}; сообщение {r['message_id']}\n\nИсходник: {r['source_path']}\n\n"+readable_fields(json.loads(r['data']))+'\n'
    plans_text=header
    for b in blocks:
        plans_text+=f"## Блок {b['id']}; чат {b['chat_id']}; создан {b['created_at']}\n\nПлан на момент подготовки:\n"
        for item in json.loads(b['plan_data']):
            plans_text+=readable_fields(item)+'\n'
        plans_text+='Снимок подготовленного текста:\n\n'+b['text']+'\n\nКарточки на момент подготовки:\n'+readable_fields(json.loads(b['documents']))+'\n'
    sends_text=header
    for send in sent:
        sends_text+=f"## Запись {send['id']}; блок {send['block_id']}\n\nВариант: {send['term_id'] if send['term_id'] is not None else 'не указан'}; документ: {send['document_id'] if send['document_id'] is not None else 'не указан'}; зафиксировано: {send['recorded_at']}.\n\nФактический текст: "
        sends_text+=('неизвестен\n\n' if send['actual_text'] is None else '\n\n'+send['actual_text']+'\n\n')
    for path,content in ((dest,report),(index,index_text),(requests,requests_text),(plans,plans_text),(sends,sends_text)):
        with path.open('x',encoding='utf-8') as f: f.write(content)
    return {'path':str(dest.relative_to(root)),'index':str(index.relative_to(root)),'requests':str(requests.relative_to(root)),'plans':str(plans.relative_to(root)),'sends':str(sends.relative_to(root)),'count':len(rows)}


def execute(db, root, command, p):
    require(isinstance(p,dict),'JSON input must be an object')
    if db.execute('PRAGMA user_version').fetchone()[0] in (2,3):
        import web_core as core
        if db.execute('PRAGMA user_version').fetchone()[0]==3 and command in ('invoice-create','invoice-update','invoice-review'):
            reason=p.get('reason'); require(isinstance(reason,str) and reason.strip(),'reason required')
            if command=='invoice-review':
                invoice=row(db,'invoices',p.get('invoice_id')); require(isinstance(p.get('source'),str) and p['source'].strip(),'review source required')
                state=core.invoice_state(db,root,invoice['id']); hist(db,'invoice',invoice['id'],'review',{'state_hash':state,'source':p['source'],'reason':reason}); return {'invoice_id':invoice['id'],'state_hash':state}
            invoice=row(db,'invoices',p.get('invoice_id')) if command=='invoice-update' else None
            cid=invoice['company_id'] if invoice else p.get('company_id'); row(db,'companies',cid)
            mid=invoice['message_id'] if invoice else p.get('message_id'); row(db,'messages',mid)
            data=normalize_invoice_data(p.get('data'))
            provenance=data.get('field_provenance',{})
            for field,evidence in provenance.items():
                require(field in data and field not in ('field_provenance','discrepancies') and isinstance(evidence,dict) and set(evidence)=={'document_id','operator_text'} and isinstance(evidence['operator_text'],str) and evidence['operator_text'].strip(),'invalid invoice field provenance')
                doc=row(db,'documents',evidence['document_id']); require(doc['company_id']==cid,'provenance document company mismatch')
                cls=db.execute('SELECT * FROM document_classification WHERE document_id=?',(doc['id'],)).fetchone(); require(invoice and cls and cls['classification']=='invoice' and cls['invoice_id']==invoice['id'],'provenance document must belong to invoice')
            validate_invoice_discrepancies(data)
            if invoice:
                db.execute('UPDATE invoices SET data=? WHERE id=?',(canonical(data),invoice['id'])); iid=invoice['id']; hist(db,'invoice',iid,'update',{'before':json.loads(invoice['data']),'after':data,'reason':reason})
            else:
                iid=db.execute('INSERT INTO invoices(company_id,message_id,data,created_at) VALUES(?,?,?,?)',(cid,mid,canonical(data),now())).lastrowid; hist(db,'invoice',iid,'create',{'data':data,'company_id':cid,'message_id':mid,'reason':reason})
            return {'invoice_id':iid}
        if db.execute('PRAGMA user_version').fetchone()[0]==3 and command=='invoice-show':
            invoice=row(db,'invoices',p.get('invoice_id'))
            return {'invoice':{'id':invoice['id'],'company_id':invoice['company_id'],'message_id':invoice['message_id'],**json.loads(invoice['data'])},'documents':core.documents(db,root,invoice['company_id'],invoice['id'],False),'offers':[dict(x) for x in db.execute('SELECT o.id,o.message_id,io.reason FROM offers o JOIN invoice_offers io ON io.offer_id=o.id WHERE io.invoice_id=? ORDER BY o.id',(invoice['id'],))],'possible_invoice_matches':core.invoice_matches(db,invoice['id']),'issues':core.invoice_issues(db,root,invoice['id']),'history':[dict(x) for x in db.execute("SELECT * FROM history WHERE entity='invoice' AND entity_id=? ORDER BY id",(invoice['id'],))]}
        if db.execute('PRAGMA user_version').fetchone()[0]==3 and command=='invoice-link-document':
            doc=row(db,'documents',p.get('document_id')); target=row(db,'invoices',p.get('invoice_id')); require(doc['company_id']==target['company_id'],'invoice belongs to another company')
            require(not db.execute('SELECT 1 FROM sends WHERE document_id=? LIMIT 1',(doc['id'],)).fetchone(),'cannot relink a document with recorded sends')
            old=db.execute('SELECT * FROM document_classification WHERE document_id=?',(doc['id'],)).fetchone(); require(old and old['classification']=='invoice' and old['invoice_id']!=target['id'],'document must belong to another invoice')
            previous=row(db,'invoices',old['invoice_id']); provenance=json.loads(previous['data']).get('field_provenance',{})
            require(not any(isinstance(e,dict) and e.get('document_id')==doc['id'] for e in provenance.values()),'update old invoice provenance before relinking document')
            reason=p.get('reason'); source=p.get('source'); require(isinstance(reason,str) and reason.strip() and isinstance(source,str) and source.strip(),'reason and source required')
            db.execute('UPDATE document_classification SET invoice_id=? WHERE document_id=?',(target['id'],doc['id'])); db.execute("UPDATE documents SET status='unverified' WHERE id=?",(doc['id'],))
            hist(db,'document',doc['id'],'invoice_relink',{'previous_invoice_id':old['invoice_id'],'invoice_id':target['id'],'previous_status':doc['status'],'reason':reason,'source':source})
            return {'document_id':doc['id'],'previous_invoice_id':old['invoice_id'],'invoice_id':target['id'],'status':'unverified'}
        if db.execute('PRAGMA user_version').fetchone()[0]==3 and command=='invoice-link-offer':
            term=row(db,'terms',p.get('term_id')); offer=row(db,'offers',term['offer_id']); target=row(db,'invoices',p.get('invoice_id'))
            require(not db.execute('SELECT 1 FROM sends s JOIN terms t ON t.id=s.term_id WHERE t.offer_id=? LIMIT 1',(offer['id'],)).fetchone(),'cannot relink an offer with recorded sends')
            require(target['company_id']==offer['company_id'],'invoice belongs to another company')
            reason=p.get('reason'); source=p.get('source'); require(isinstance(reason,str) and reason.strip() and isinstance(source,str) and source.strip(),'reason and source required')
            old=db.execute('SELECT * FROM invoice_offers WHERE offer_id=?',(offer['id'],)).fetchone(); require(old,'offer is not an invoice offer'); require(old['invoice_id']!=target['id'],'offer already linked to invoice'); require(db.execute('SELECT COUNT(*) FROM invoice_offers WHERE invoice_id=?',(old['invoice_id'],)).fetchone()[0]==1,'relink requires the old invoice to have exactly one offer')
            db.execute('UPDATE invoice_offers SET invoice_id=?,reason=? WHERE offer_id=?',(target['id'],reason,offer['id']))
            hist(db,'offer',offer['id'],'invoice_relink',{'previous_invoice_id':old['invoice_id'],'invoice_id':target['id'],'reason':reason,'source':source}); hist(db,'invoice',old['invoice_id'],'identified_as',{'invoice_id':target['id'],'reason':reason,'source':source})
            return {'offer_id':offer['id'],'previous_invoice_id':old['invoice_id'],'invoice_id':target['id']}
        if db.execute('PRAGMA user_version').fetchone()[0]==3 and command=='invoice-offer-to-company':
            term=row(db,'terms',p.get('term_id')); offer=row(db,'offers',term['offer_id'])
            reason=p.get('reason'); source=p.get('source'); require(isinstance(reason,str) and reason.strip() and isinstance(source,str) and source.strip(),'reason and source required')
            old=db.execute('SELECT * FROM invoice_offers WHERE offer_id=?',(offer['id'],)).fetchone(); require(old,'offer is not an invoice offer')
            require(not db.execute('SELECT 1 FROM sends s JOIN terms t ON t.id=s.term_id WHERE t.offer_id=? LIMIT 1',(offer['id'],)).fetchone(),'cannot reclassify an offer with recorded sends')
            invoice=row(db,'invoices',old['invoice_id'])
            dismiss=p.get('dismiss_issue_ids',[]); require(isinstance(dismiss,list) and all(isinstance(x,int) and not isinstance(x,bool) for x in dismiss) and len(dismiss)==len(set(dismiss)),'invalid issue ids')
            issue_reason=p.get('issue_reason'); require(not dismiss or isinstance(issue_reason,str) and issue_reason.strip(),'issue reason required')
            open_issues={x['id'] for x in core.invoice_issues(db,root,invoice['id'])}
            require(set(dismiss)<=open_issues,'issue must be open and linked to the previous invoice')
            require(not dismiss or db.execute('SELECT count(*) FROM invoice_offers WHERE invoice_id=?',(invoice['id'],)).fetchone()[0]==1,'cannot dismiss an issue for an invoice shared by other offers')
            terms=db.execute('SELECT * FROM terms WHERE offer_id=? ORDER BY id',(offer['id'],)).fetchall()
            require(len(terms)==1,'reclassification requires exactly one term; applicability of invoice data is ambiguous')
            data=json.loads(invoice['data']); before=json.loads(terms[0]['data'])
            source_condition=p.get('source_condition')
            source_text=row(db,'messages',offer['message_id'])['text'] if source_condition is not None else None
            after,conflicts=invoice_to_company_terms(before,data,source_condition,source_text)
            affected=[]
            for block in db.execute('SELECT id,items FROM blocks'):
                if any(item.get('term_id')==terms[0]['id'] for item in json.loads(block['items'])): affected.append(block['id'])
            db.execute('UPDATE terms SET data=? WHERE id=?',(canonical(after),terms[0]['id']))
            db.execute('DELETE FROM invoice_offers WHERE offer_id=?',(offer['id'],))
            for issue_id in dismiss: hist(db,'document_issue',issue_id,'resolve',{'document_id':None,'disposition':'not_applicable','reason':issue_reason,'source':source,'offer_id':offer['id'],'previous_invoice_id':invoice['id']})
            event={'previous_invoice_id':invoice['id'],'previous_link_reason':old['reason'],'reason':reason,'source':source,'term_id':terms[0]['id'],'before':before,'after':after,'invoice_data':data,'source_condition':source_condition,'affected_block_ids':affected,'dismissed_issue_ids':dismiss,'conflicting_fields':conflicts}
            hist(db,'offer',offer['id'],'invoice_to_company',event); hist(db,'invoice',invoice['id'],'offer_reclassified',{'offer_id':offer['id'],'reason':reason,'source':source})
            return {'offer_id':offer['id'],'term_id':terms[0]['id'],'previous_invoice_id':invoice['id'],'offer_type':'company','affected_block_ids':affected,'invoice_retained':True}
        if db.execute('PRAGMA user_version').fetchone()[0]==3 and command=='company-create':
            c,inn,status=company_create_identity(p)
            existing=db.execute("SELECT id FROM companies WHERE inn=? AND inn_status='verified'",(inn,)).fetchone() if status=='verified' else None
            cid=existing[0] if existing else db.execute('INSERT INTO companies(name,inn,inn_status) VALUES(?,?,?)',(c['name'],inn,status)).lastrowid
            if not existing: hist(db,'company',cid,'create',{'name':c['name'],'inn':inn,'inn_status':status,'source':p.get('source')})
            if status=='verified': hist(db,'company',cid,'identity_decision',{'inn':inn,'inn_status':status,'confirmation_kind':c['confirmation_kind'],'confirmation_source':c['confirmation_source'],'reason':c['confirmation_source']})
            return {'company_id':cid,'existing':bool(existing)}
        if db.execute('PRAGMA user_version').fetchone()[0]==3 and command=='document-classify':
            doc=row(db,'documents',p.get('document_id')); require(not db.execute('SELECT 1 FROM document_classification WHERE document_id=?',(doc['id'],)).fetchone(),'document already classified')
            classification=p.get('classification'); reason=p.get('reason'); source=p.get('source')
            require(classification in ('company','invoice') and isinstance(reason,str) and reason.strip() and isinstance(source,str) and source.strip(),'classification, reason and source required')
            invoice_id=p.get('invoice_id')
            if classification=='invoice':
                require(row(db,'invoices',invoice_id)['company_id']==doc['company_id'],'invoice belongs to another company'); require(not db.execute('SELECT 1 FROM sends WHERE document_id=? LIMIT 1',(doc['id'],)).fetchone(),'cannot reclassify a document with recorded sends')
                db.execute("UPDATE documents SET status='unverified' WHERE id=?",(doc['id'],))
            else: require(invoice_id is None,'company document cannot have invoice_id')
            db.execute('INSERT INTO document_classification VALUES(?,?,?)',(doc['id'],classification,invoice_id)); hist(db,'document',doc['id'],'classification',{'classification':classification,'invoice_id':invoice_id,'reason':reason,'source':source,'previous_status':doc['status']}); return {'document_id':doc['id'],'classification':classification,'invoice_id':invoice_id,'status':'unverified' if classification=='invoice' else doc['status']}
        if command=='chat-platform':
            chat=row(db,'chats',p.get('chat_id')); platform=p.get('platform')
            require(platform in ('telegram','whatsapp'), 'Укажите Telegram или WhatsApp')
            old=chat_platform(db,chat['id'])
            if old != platform: hist(db,'chat',chat['id'],'platform',{'platform':platform,'previous':old,'reason':p.get('reason') or 'Указание пользователя'})
            return {'chat_id':chat['id'],'platform':platform}
        if command=='chat-visibility':
            chat=row(db,'chats',p.get('chat_id')); hidden=p.get('hidden')
            require(type(hidden) is bool,'hidden must be boolean')
            if chat_hidden(db,chat['id']) != hidden:
                hist(db,'chat',chat['id'],'visibility',{'hidden':hidden,'reason':p.get('reason') or 'Решение пользователя'})
            return {'chat_id':chat['id'],'hidden':hidden}
        if command in ('draft','confirm','check-draft'):
            raise ValueError('Команда v1 недоступна для v2; используйте web-prepare/web-confirm/web-block')
        if command=='recipient':
            chat=row(db,'chats',p.get('chat_id')); enabled=p.get('enabled'); require(isinstance(enabled,bool),'enabled must be boolean')
            db.execute('UPDATE chats SET recipient=? WHERE id=?',(int(enabled),chat['id'])); hist(db,'chat',chat['id'],'recipient',{'enabled':enabled,'reason':p.get('reason')}); return {'chat_id':chat['id'],'recipient':enabled}
        if command=='pricing':
            reason=p.get('reason'); require(isinstance(reason,str) and reason.strip(),'reason required')
            group='term_ids' in p
            require(not (group and 'term_id' in p),'provide term_id or term_ids, not both')
            ids=p.get('term_ids') if group else [p.get('term_id')]
            require(isinstance(ids,list) and ids and all(isinstance(x,int) and not isinstance(x,bool) for x in ids) and len(ids)==len(set(ids)),'distinct term_ids required')
            require(isinstance(p.get('source'),str) and p['source'].strip(),'pricing confirmation source required')
            terms=[row(db,'terms',i) for i in ids]
            markup=pricing_markup(p, (json.loads(term['data']) for term in terms))
            rule_id=None
            if group:
                rule_id=db.execute('INSERT INTO history(entity,entity_id,action,data,at) VALUES(?,?,?,?,?)',('pricing_rule',None,'set',canonical({'term_ids':ids,'markup':str(markup),'reason':reason,'source':p['source']}),now())).lastrowid
            pricing_ids=[]
            for term in terms:
                pricing_id=db.execute('INSERT INTO pricing(term_id,markup,reason,recorded_at) VALUES(?,?,?,?)',(term['id'],str(markup),reason,now())).lastrowid
                hist(db,'pricing',pricing_id,'set',{'term_id':term['id'],'markup':str(markup),'reason':reason,'source':p.get('source'),'pricing_rule_id':rule_id})
                pricing_ids.append(pricing_id)
            return {'pricing_rule_id':rule_id,'pricing_ids':pricing_ids} if group else {'pricing_id':pricing_ids[0]}
        if command=='document-issue-resolve':
            issue_id=p.get('issue_id'); issue=row(db,'history',issue_id)
            require(issue['entity']=='document_issue' and issue['action']=='open','document issue not found')
            require(not db.execute("SELECT 1 FROM history WHERE entity='document_issue' AND entity_id=? AND action='resolve'",(issue_id,)).fetchone(),'issue already resolved')
            reason=p.get('reason'); require(isinstance(reason,str) and reason.strip(),'resolution reason required')
            data=json.loads(issue['data']); cid=p.get('company_id',data.get('company_id')); row(db,'companies',cid)
            if db.execute('PRAGMA user_version').fetchone()[0]>=3:
                classification=p.get('classification',data.get('classification')); invoice_id=p.get('invoice_id',data.get('invoice_id'))
                require(classification in ('company','invoice'),'document classification required')
                if classification=='invoice': require(row(db,'invoices',invoice_id)['company_id']==cid,'invoice belongs to another company')
                else: require(invoice_id is None,'company document cannot have invoice_id')
            if p.get('document_id') is not None:
                doc=row(db,'documents',p['document_id']); require(doc['message_id']==data['message_id'] and doc['company_id']==cid,'document does not match issue')
                did=doc['id']
                if db.execute('PRAGMA user_version').fetchone()[0]>=3:
                    cls=db.execute('SELECT * FROM document_classification WHERE document_id=?',(did,)).fetchone(); require(cls and cls['classification']==classification and cls['invoice_id']==invoice_id,'document classification mismatch')
            else:
                path=p.get('path') or (str(safe(root,data['path'])) if data.get('path') else None)
                require(isinstance(path,str) and path,'available file or document_id required')
                saved=safe(root,data['path']) if data.get('path') else None
                if saved is not None and Path(path).expanduser().resolve()==saved:
                    require(saved.is_file(),'saved attachment missing or changed')
                    content=saved.read_bytes(); require(sha(content)==data['sha256'],'saved attachment missing or changed')
                    company=row(db,'companies',cid); folder=f"компании/{company['inn'] if company['inn_status']=='verified' else 'id-'+str(cid)}/документы"
                    rel=save_file(root,folder,saved.suffix,content)
                    did=db.execute('INSERT INTO documents(message_id,company_id,name,path,sha256) VALUES(?,?,?,?,?)',(data['message_id'],cid,data['name'],rel,data['sha256'])).lastrowid
                else:
                    result=execute(db,root,'document',{'message_id':data['message_id'],'company_id':cid,'path':path,**({'classification':classification,'invoice_id':invoice_id} if db.execute('PRAGMA user_version').fetchone()[0]>=3 else {})})
                    require('document_id' in result,'file is still unavailable'); did=result['document_id']
                    db.execute('UPDATE documents SET name=? WHERE id=?',(data['name'],did))
            if db.execute('PRAGMA user_version').fetchone()[0]>=3 and not db.execute('SELECT 1 FROM document_classification WHERE document_id=?',(did,)).fetchone():
                db.execute('INSERT INTO document_classification VALUES(?,?,?)',(did,classification,invoice_id)); hist(db,'document',did,'classification',{'classification':classification,'invoice_id':invoice_id})
            resolved_doc=row(db,'documents',did); file=safe(root,resolved_doc['path']); require(file.is_file() and sha(file.read_bytes())==resolved_doc['sha256'],'document missing or changed')
            hist(db,'document_issue',issue_id,'resolve',{'document_id':did,'company_id':cid,'reason':reason})
            return {'issue_id':issue_id,'document_id':did,'status':'resolved','document_status':row(db,'documents',did)['status']}
        if command=='company-vat':
            c=row(db,'companies',p.get('company_id')); valid_date(p.get('date'))
            require(all(isinstance(p.get(k),str) and p[k].strip() for k in ('value','source','status')),'value, source and status required')
            require(p['status'] in ('unverified','user_confirmed','document_or_external','conflict'),'invalid VAT confirmation status')
            id=db.execute('INSERT INTO company_vat(company_id,value,source,date,status,recorded_at) VALUES(?,?,?,?,?,?)',(c['id'],p['value'],p['source'],p['date'],p['status'],now())).lastrowid; hist(db,'company_vat',id,'record',dict(p)); return {'company_vat_id':id}
        if command=='correction':
            send=row(db,'sends',p.get('send_id')); validate_correction(p)
            id=db.execute('INSERT INTO corrections(send_id,reason,cancels,recorded_at) VALUES(?,?,?,?)',(send['id'],p['reason'],int(p['cancels']),now())).lastrowid; hist(db,'send',send['id'],'correction',dict(p)); return {'correction_id':id}
        if command in ('plan','tasks'):
            chat=row(db,'chats',p.get('chat_id')); date=p.get('date',dt.date.today().isoformat())
            return {'items':core.queue(db,root,chat['id'],date),'recipient':bool(chat['recipient']),'coverage_warning':'Проверена только загруженная история; её полнота не предполагается.'}
        if command=='search': return core.search(db,root,p)
        if command=='web-prepare': return core.prepare(db,root,p)
        if command=='web-block': return core.block(db,root,p.get('block_id'))
        if command=='web-confirm': return core.confirm(db,root,p.get('block_id'),p)
    if command=='init': return {'schema_version':db.execute('PRAGMA user_version').fetchone()[0]}
    if command=='chat':
        name=p.get('name'); require(isinstance(name,str) and name.strip(),'name required')
        platform=p.get('platform'); version=db.execute('PRAGMA user_version').fetchone()[0]
        require(platform is None or (version>=2 and platform in ('telegram','whatsapp')),'Укажите Telegram или WhatsApp для схемы v2')
        existing=db.execute('SELECT id FROM chats WHERE name=?',(name.strip(),)).fetchone()
        if existing and platform:
            old=chat_platform(db,existing['id']); require(old in (None,platform),'Чат с таким названием уже зарегистрирован в другом мессенджере; уточните его название')
        cur=db.execute('INSERT OR IGNORE INTO chats(name) VALUES(?)',(name.strip(),)); chat_id=db.execute('SELECT id FROM chats WHERE name=?',(name.strip(),)).fetchone()[0]
        if cur.rowcount and version>=2: hist(db,'chat',chat_id,'create',{'name':name.strip()})
        if platform and chat_platform(db,chat_id)!=platform: hist(db,'chat',chat_id,'platform',{'platform':platform,'previous':None,'reason':'Указание пользователя'})
        return {'chat_id':chat_id,'created':bool(cur.rowcount),**({'platform':chat_platform(db,chat_id),'hidden':chat_hidden(db,chat_id)} if version>=2 else {})}
    if command=='ingest':
        chat=p.get('chat_id'); row(db,'chats',chat); date=p.get('date',dt.date.today().isoformat()); valid_date(date)
        text=p.get('text'); require(isinstance(text,str) and text,'text required'); source=p.get('source_id'); require(source is None or isinstance(source,str) and source,'invalid source_id')
        h=sha(text.encode()); version=1
        if source:
            previous=db.execute('SELECT * FROM messages WHERE chat_id=? AND source_id=? ORDER BY version DESC LIMIT 1',(chat,source)).fetchone()
            if previous:
                if previous['sha256']==h: return {'message_id':previous['id'],'duplicate':True}
                version=previous['version']+1
        dup=bool(db.execute('SELECT 1 FROM messages WHERE chat_id=? AND sha256=?',(chat,h)).fetchone())
        source_file=p.get('source_file'); heading=p.get('source_heading'); require(source_file is None or isinstance(source_file,str) and source_file,'invalid source_file'); require(heading is None or isinstance(heading,str),'invalid source_heading')
        reply=p.get('reply_block_id');
        if reply is not None: require(row(db,'blocks',reply)['chat_id']==chat,'reply block belongs to another chat')
        source_data=None
        if source_file is not None:
            source_path=Path(source_file).expanduser(); source_path=source_path if source_path.is_absolute() else root/source_path; source_path=source_path.resolve(); require(source_path.is_file(),'source_file not found'); source_data=source_path.read_bytes()
        path=save_file(root,f'дни/{date}/входящие/chat-{chat}', '.txt',text.encode())
        source_copy=save_file(root,f'дни/{date}/входящие/chat-{chat}',source_path.suffix,source_data) if source_data is not None else None
        cur=db.execute('INSERT INTO messages(chat_id,date,time,author,source_id,version,text,path,sha256,source_file,source_heading,source_copy_path,source_copy_sha256,reply_block_id,registered_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(chat,date,p.get('time'),p.get('author'),source,version,text,path,h,source_file,heading,source_copy,sha(source_data) if source_data is not None else None,reply,now()))
        hist(db,'message',cur.lastrowid,'ingest',{'path':path,'version':version})
        return {'message_id':cur.lastrowid,'path':path,'source_copy_path':source_copy,'source_file':source_file,'source_heading':heading,'version':version,'warnings':['possible_duplicate'] if dup and not source else []}
    if command=='import':
        message=row(db,'messages',p.get('message_id')); offers=p.get('offers',[]); requests=p.get('requests',[])
        require(isinstance(offers,list) and isinstance(requests,list),'offers and requests must be arrays')
        require(not db.execute('SELECT 1 FROM offers WHERE message_id=? UNION ALL SELECT 1 FROM requests WHERE message_id=? LIMIT 1',(message['id'],message['id'])).fetchone(),'message already imported')
        if message['reply_block_id'] is not None: require(row(db,'blocks',message['reply_block_id'])['chat_id']==message['chat_id'],'reply block belongs to another chat')
        prepared=[]
        for o in offers:
            require(isinstance(o,dict),'offer must be object'); terms=o.get('terms'); require(isinstance(terms,list) and terms,'terms required'); ts=[normalize_term(t) for t in terms]
            require(o.get('kind','offer')=='offer','only offer items can enter offers')
            if message['reply_block_id'] is not None: require(o.get('kind')=='offer','reply offers require explicit kind')
            for t in ts: validate_provenance(db,root,t)
            if 'invoice_id' in o:
                require(db.execute('PRAGMA user_version').fetchone()[0]>=3 and 'company_id' in o,'invoice requires v3 and existing company_id')
                invoice=row(db,'invoices',o['invoice_id']); require(invoice['company_id']==o['company_id'],'invoice belongs to another company')
                require(isinstance(o.get('invoice_link_reason'),str) and o['invoice_link_reason'].strip(),'explicit invoice link reason required')
            if 'company_id' in o: row(db,'companies',o['company_id'])
            else:
                c=o.get('company'); require(isinstance(c,dict) and isinstance(c.get('name'),str) and c['name'].strip(),'company name required')
                status=c.get('inn_status','unverified' if c.get('inn') else 'missing'); require(status in ('verified','missing','unverified','conflict'),'invalid inn_status'); inn=c.get('inn'); require(inn is None or isinstance(inn,str),'INN must be string')
                if status=='verified':
                    require(valid_inn(inn),'invalid verified INN')
                    if db.execute('PRAGMA user_version').fetchone()[0]>=2:
                        require(c.get('confirmation_kind') in ('user','document_or_external') and isinstance(c.get('confirmation_source'),str) and c['confirmation_source'].strip(),'confirmation kind and source required')
                if status=='missing': require(not inn,'missing INN must be empty')
            prepared.append((o,ts))
        for req in requests: validate_request(db,message,req,require_kind=message['reply_block_id'] is not None)
        if p.get('preview'): return {'preview':True,'offers':len(offers),'terms':sum(len(x[1]) for x in prepared),'requests':len(requests)}
        company_ids=[]; term_ids=[]; request_ids=[]
        for o,ts in prepared:
            if 'company_id' in o: cid=o['company_id']
            else:
                c=o['company']; inn=c.get('inn'); status=c.get('inn_status','unverified' if inn else 'missing'); existing=db.execute("SELECT id FROM companies WHERE inn=? AND inn_status='verified'",(inn,)).fetchone() if status=='verified' else None
                cid=existing[0] if existing else db.execute('INSERT INTO companies(name,inn,inn_status) VALUES(?,?,?)',(c['name'],inn,status)).lastrowid
                if status=='verified' and db.execute('PRAGMA user_version').fetchone()[0]>=2:
                    hist(db,'company',cid,'identity_decision',{'inn':inn,'inn_status':status,'confirmation_kind':c['confirmation_kind'],'confirmation_source':c['confirmation_source'],'reason':c['confirmation_source']})
            company_ids.append(cid); oid=db.execute('INSERT INTO offers(company_id,message_id) VALUES(?,?)',(cid,message['id'])).lastrowid
            if 'invoice_id' in o:
                db.execute('INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES(?,?,?)',(oid,o['invoice_id'],o['invoice_link_reason'])); hist(db,'invoice',o['invoice_id'],'link_offer',{'offer_id':oid,'reason':o['invoice_link_reason']})
            for t in ts:
                tid=db.execute('INSERT INTO terms(offer_id,data) VALUES(?,?)',(oid,canonical(t))).lastrowid; term_ids.append(tid); hist(db,'term',tid,'import',t)
        for req in requests: request_ids.append(db.execute('INSERT INTO requests(message_id,data) VALUES(?,?)',(message['id'],canonical(req))).lastrowid)
        return {'company_ids':company_ids,'term_ids':term_ids,'request_ids':request_ids}
    if command=='document':
        m=row(db,'messages',p.get('message_id')); cid=p.get('company_id'); raw=p.get('path'); name=p.get('name')
        if db.execute('PRAGMA user_version').fetchone()[0]>=3:
            classification=p.get('classification'); require(classification in ('company','invoice'),'document classification required')
            if classification=='invoice':
                invoice=row(db,'invoices',p.get('invoice_id')); require(cid is not None and invoice['company_id']==cid,'invoice belongs to another company')
            else: require(p.get('invoice_id') is None,'company document cannot have invoice_id')
        if db.execute('PRAGMA user_version').fetchone()[0]>=2:
            require(raw is None or isinstance(raw,str) and raw.strip(),'invalid document path')
            require(name is None or isinstance(name,str) and name.strip(),'invalid document name')
            if cid is not None: row(db,'companies',cid)
            source=Path(raw).expanduser().resolve() if raw else None
            available=bool(source and source.is_file())
            data=None
            if available:
                try: data=source.read_bytes()
                except OSError: available=False
            if not available or cid is None:
                title=name or (source.name if source else None); require(title,'document name required')
                rel=save_file(root,f"дни/{m['date']}/реквизиты",source.suffix,data) if available else None
                issue={'message_id':m['id'],'company_id':cid,'name':title,'original_path':raw,'path':rel,'sha256':sha(data) if data is not None else None,'file_available':available,**({'classification':classification,'invoice_id':p.get('invoice_id')} if db.execute('PRAGMA user_version').fetchone()[0]>=3 else {}),'reason':'company_unresolved' if available else 'file_unavailable','reasons':(['file_unavailable'] if not available else [])+(['company_unresolved'] if cid is None else [])}
                issue_id=db.execute('INSERT INTO history(entity,entity_id,action,data,at) VALUES(?,?,?,?,?)',('document_issue',None,'open',canonical(issue),now())).lastrowid
                return {'document_issue_id':issue_id,'status':'review','file_saved':available,'reason':issue['reason']}
        m=row(db,'messages',p.get('message_id')); c=row(db,'companies',cid); source=Path(raw or '').expanduser().resolve(); require(source.is_file(),'document file not found')
        data=source.read_bytes(); folder=f"компании/{c['inn'] if c['inn_status']=='verified' else 'id-'+str(c['id'])}/документы"; rel=save_file(root,folder,source.suffix,data)
        try:
            did=db.execute('INSERT INTO documents(message_id,company_id,name,path,sha256) VALUES(?,?,?,?,?)',(m['id'],c['id'],source.name,rel,sha(data))).lastrowid
            if db.execute('PRAGMA user_version').fetchone()[0]>=3:
                db.execute('INSERT INTO document_classification VALUES(?,?,?)',(did,classification,p.get('invoice_id'))); hist(db,'document',did,'classification',{'classification':classification,'invoice_id':p.get('invoice_id')})
        except Exception:
            safe(root,rel).unlink(missing_ok=True)
            raise
        return {'document_id':did,'path':rel,'status':'unverified'}
    if command in ('plan','draft'):
        chat=p.get('chat_id'); date=p.get('date',dt.date.today().isoformat()); items=plan(db,chat,date,root=root)
        result={'items':items,'coverage_warning':'Проверена только загруженная история; полнота не предполагается.'}
        if command=='draft':
            selected=[x for x in items if x['reason']=='ok']; lines=[]
            exclusions=[x for x in items if x['reason']!='ok']; reason_summary={}
            # A manual risk decision must not put two sources of the same company/invoice in a block.
            for index, item in enumerate(selected):
                for previous in selected[:index]:
                    same_company=previous['company_id'] in related_company_ids(db,item)
                    if db.execute('PRAGMA user_version').fetchone()[0]>=3:
                        import web_core as core
                        left=core.invoice_for_term(db,previous['term_id']); right=core.invoice_for_term(db,item['term_id'])
                        same_kind=(left or {}).get('id')==(right or {}).get('id')
                    else: same_kind=True
                    if same_company and same_kind:
                        require(row(db,'terms',previous['term_id'])['offer_id']==row(db,'terms',item['term_id'])['offer_id'],'Выберите один источник для компании в блоке')
            for item in exclusions:
                for reason in item['reasons']: reason_summary[reason]=reason_summary.get(reason,0)+1
            if not selected:
                result.update({'block_id':None,'items':[],'exclusions':exclusions,'text':'','documents':[],'document_warnings':[],'reason_summary':reason_summary,'warning':'Нет подходящих предложений; черновик не создан.','warning_code':'NO_ELIGIBLE_ITEMS'})
                return result
            for x in selected:
                t=x['terms']; fields=[]
                for key,label in (('vat','НДС'),('color','Светофор'),('amount','Сумма'),('minimum','Минимум'),('currency','Валюта'),('conditions','Условия'),('restrictions','Ограничения')):
                    if t.get(key) is not None and t.get(key)!='':
                        value=t[key]
                        if key=='color': value={'green':'зелёная','yellow':'жёлтая','red':'красная'}.get(value,value)
                        fields.append(f"{label}: {value}")
                lines.append(f"{x['company']} (ИНН {x['inn']}) — {t['category']}, {t['rate']}%" + (f", срок: {t['duration']} { {'day':'дн.','hour':'ч.','week':'нед.','month':'мес.'}.get(t.get('duration_unit'),t.get('duration_unit',''))}" if t.get('duration') is not None else '') + (', '+', '.join(fields) if fields else ''))
            docs=[dict(r) for r in db.execute('SELECT id,company_id,name,path,status FROM documents WHERE company_id IN (SELECT o.company_id FROM offers o JOIN terms t ON t.offer_id=o.id WHERE t.id IN (%s))'%(','.join('?' for _ in selected) or 'NULL'),[x['term_id'] for x in selected])]
            for doc in docs:
                record=row(db,'documents',doc['id']); f=safe(root,record['path']); require(f.is_file() and sha(f.read_bytes())==record['sha256'],'document missing or changed')
            text='\n'.join(lines); ph=sha(canonical(items).encode()); bid=db.execute('INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at) VALUES(?,?,?,?,?,?,?,?)',(chat,date,canonical(selected),canonical(docs),canonical(items),ph,text,now())).lastrowid
            # Re-evaluate immediately before returning.
            require(sha(canonical(plan(db,chat,date,root=root)).encode())==ph,'draft became stale')
            hist(db,'block',bid,'draft',{'template_version':'1','plan_hash':ph})
            result.update({'block_id':bid,'items':selected,'exclusions':exclusions,'reason_summary':reason_summary,'text':text,'documents':[d for d in docs if d['status']=='verified'],'document_warnings':[dict(d, warning='Карточка не проверена и не готова к прикреплению.') for d in docs if d['status']!='verified'],'template_version':'1'})
        return result
    if command=='check-draft':
        b=row(db,'blocks',p.get('block_id')); return {'block_id':b['id'],'stale':block_stale(db,b,root),'items':plan(db,b['chat_id'],b['date'],root=root)}
    if command=='confirm':
        b=row(db,'blocks',p.get('block_id')); stale=block_stale(db,b,root); require(not stale or p.get('stale_send_confirmed') is True,'draft is stale; prepare again or explicitly confirm actual stale send')
        ids=p.get('term_ids',[]); docs=p.get('document_ids',[]); require(isinstance(ids,list) and isinstance(docs,list),'IDs must be arrays'); require(len(ids)==len(set(ids)) and len(docs)==len(set(docs)),'duplicate IDs')
        require(ids or docs,'nothing to confirm')
        allowed={x['term_id']:x['company_id'] for x in json.loads(b['items'])}; require(all(i in allowed for i in ids),'term not in draft')
        require(not any(db.execute('SELECT 1 FROM sends s JOIN blocks b ON b.id=s.block_id WHERE b.chat_id=? AND s.term_id=?',(b['chat_id'],i)).fetchone() for i in ids),'term already confirmed')
        document_warnings=[]; extra_documents=[]
        for d in docs:
            doc=row(db,'documents',d); in_draft=d in {x['id'] for x in json.loads(b['documents'])}
            require(doc['company_id'] in allowed.values(),'document company not in draft')
            if not in_draft:
                require(stale and p.get('stale_send_confirmed') is True and isinstance(p.get('extra_document_reason'),str) and p['extra_document_reason'].strip(),'document not in draft; actual send requires a reason')
                extra_documents.append(d); document_warnings.append(f'Документ {d} не входил в черновик; записан факт отправки.')
            if doc['status']!='verified': document_warnings.append(f'Документ {d} имеет статус {doc["status"]}; записан факт отправки без подтверждения пригодности.')
            require(not db.execute('SELECT 1 FROM sends s JOIN blocks b ON b.id=s.block_id WHERE b.chat_id=? AND s.document_id=?',(b['chat_id'],d)).fetchone(),'document already confirmed')
        actual=p.get('actual_text'); require(actual is None or isinstance(actual,str),'actual_text must be string or null'); ah=sha(actual.encode()) if actual is not None else None
        for tid in ids: db.execute('INSERT INTO sends(block_id,term_id,actual_text,actual_hash,recorded_at) VALUES(?,?,?,?,?)',(b['id'],tid,actual,ah,now()))
        for did in docs: db.execute('INSERT INTO sends(block_id,document_id,actual_text,actual_hash,recorded_at) VALUES(?,?,?,?,?)',(b['id'],did,actual,ah,now()))
        
        if stale or document_warnings: hist(db,'block',b['id'],'confirm_stale_send' if stale else 'confirm_document_warnings',{'term_ids':ids,'document_ids':docs,'warning':'Фактическая отправка устаревшего блока; актуальность не подтверждена.' if stale else None,'extra_document_ids':extra_documents,'extra_document_reason':p.get('extra_document_reason') if extra_documents else None,'document_warnings':document_warnings})
        return {'confirmed_term_ids':ids,'confirmed_document_ids':docs,'actual_text_known':actual is not None,'stale':stale,'warnings':(['Фактическая отправка устаревшего блока; актуальность не подтверждена.'] if stale else [])+document_warnings}
    if command=='search':
        date=p.get('date',dt.date.today().isoformat()); valid_date(date); rows=db.execute('SELECT t.id,t.data,c.name,c.inn,c.inn_status,c.id company_id,m.chat_id,m.date,m.id message_id,m.path source_path,ch.name source_chat FROM terms t JOIN offers o ON o.id=t.offer_id JOIN companies c ON c.id=o.company_id JOIN messages m ON m.id=o.message_id JOIN chats ch ON ch.id=m.chat_id WHERE t.active=1 AND m.date=?',(date,)).fetchall(); results=[]
        search_risks={}
        if rows:
            search_risks={x['term_id']:x['reasons'] for x in plan(db,rows[0]['chat_id'],date,apply_decisions=False,root=root)}
        for r in rows:
            t=json.loads(r['data']); unknown=[]; mismatch=False
            unknown.extend(x for x in search_risks.get(r['id'],[]) if x in ('possible_identity_conflict_review','message_versions_review','multiple_sources_review','unrendered_fields_review','invalid_field_provenance_review'))
            if identity_needs_review(r): unknown.append('identity_review')
            if not t.get('scope_confirmed',False) or t.get('review',False): unknown.append('terms_review')
            for key,op in (('min_rate','min'),('max_rate','max')):
                if p.get(key) is not None:
                    try: limit=Decimal(str(p[key])); require(limit.is_finite(),'invalid rate filter')
                    except InvalidOperation: raise ValueError('invalid rate filter')
                    if t.get('rate') is None: unknown.append('rate')
                    elif db.execute('PRAGMA user_version').fetchone()[0]>=2 and (not t.get('rate_type') or not t.get('rate_basis') or not p.get('rate_type') or not p.get('rate_basis') or p.get('rate_type')!=t.get('rate_type') or p.get('rate_basis')!=t.get('rate_basis') or t.get('rate_unit') not in ('%','percent')): unknown.append('rate_comparability')
                    elif (op=='min' and Decimal(t['rate'])<limit) or (op=='max' and Decimal(t['rate'])>limit): mismatch=True
            for key in ('category','color','vat'):
                if p.get(key) is not None:
                    if t.get(key) is None: unknown.append(key)
                    else:
                        wanted=str(p[key]).casefold().replace('ё','е'); value=str(t[key]).casefold().replace('ё','е')
                        if key=='color':
                            colors={'green':'зеленый','зеленая':'зеленый','yellow':'желтый','желтая':'желтый','red':'красный','красная':'красный'}; wanted=colors.get(wanted,wanted); value=colors.get(value,value)
                        if key=='category':
                            for alias in ('стромат','стройматериалы'):
                                wanted=wanted.replace(alias,'строительные материалы'); value=value.replace(alias,'строительные материалы')
                        if wanted not in value: mismatch=True
            if p.get('max_duration') is not None:
                if t.get('duration') is None or t.get('duration_unit')!='day': unknown.append('duration')
                elif t['duration']>p['max_duration']: mismatch=True
            if not mismatch: results.append({'term_id':r['id'],'company':r['name'],'inn':r['inn'],'source_chat_id':r['chat_id'],'source_chat':r['source_chat'],'message_id':r['message_id'],'source_path':r['source_path'],'company_id':r['company_id'],'inn_status':r['inn_status'],'terms':t,'match':'possible' if unknown else 'full','unknown':unknown,'field_provenance':provenance_sources(db,t),'documents':[dict(x) for x in db.execute('SELECT id,path,status FROM documents WHERE company_id=(SELECT o.company_id FROM offers o JOIN terms t ON t.offer_id=o.id WHERE t.id=?)',(r['id'],))]})
        return {'items':results}
    if command=='review':
        items=[]
        for r in db.execute('SELECT t.id,t.data,c.id company_id,c.name,c.inn,c.inn_status,m.id message_id,m.path source_path,m.chat_id,ch.name source_chat,m.date FROM terms t JOIN offers o ON o.id=t.offer_id JOIN companies c ON c.id=o.company_id JOIN messages m ON m.id=o.message_id JOIN chats ch ON ch.id=m.chat_id WHERE t.active=1 ORDER BY t.id'):
            t=json.loads(r['data'])
            multiple_sources=db.execute('SELECT COUNT(DISTINCT m.chat_id) FROM offers o JOIN messages m ON m.id=o.message_id WHERE o.company_id IN (SELECT value FROM json_each(?))',(canonical(related_company_ids(db,r)),)).fetchone()[0]>1
            version_conflict=db.execute('''SELECT 1 FROM messages m1 JOIN messages m2 ON m1.chat_id=m2.chat_id AND m1.source_id=m2.source_id AND m1.id!=m2.id WHERE m1.id=? AND m1.source_id IS NOT NULL AND (m2.version>m1.version OR EXISTS(SELECT 1 FROM offers o JOIN terms t ON t.offer_id=o.id AND t.active=1 WHERE o.message_id=m2.id)) LIMIT 1''',(r['message_id'],)).fetchone()
            price=None; vat_conflict=False; intact=True
            if db.execute('PRAGMA user_version').fetchone()[0]>=2:
                price=core.price_info(db,r['id'],t)
                vat_conflict=core.vat(db,r['company_id'])['conflict']
                try:
                    msg=row(db,'messages',r['message_id']); intact=core.search_source_intact(root,msg)
                except (OSError,ValueError): intact=False
            reasons=review_reasons(r,t,multiple_sources=multiple_sources,has_identity_conflict=identity_conflict(db,r),
                                   version_conflict=version_conflict,invalid_source=invalid_provenance(db,t,root),
                                   price=price,vat_conflict=vat_conflict,source_intact=intact)
            invoice=core.invoice_for_term(db,r['id']) if db.execute('PRAGMA user_version').fetchone()[0]>=3 else None
            if invoice:
                state=core.invoice_state(db,root,invoice['id'])
                if not db.execute("SELECT 1 FROM history WHERE entity='invoice' AND entity_id=? AND action='review' AND json_extract(data,'$.state_hash')=? LIMIT 1",(invoice['id'],state)).fetchone(): reasons.append('invoice_review')
                if core.invoice_issues(db,root,invoice['id']) or any(not d['ready'] for d in core.documents(db,root,r['company_id'],invoice['id'],False)): reasons.append('invoice_document_review')
            if reasons: items.append({'offer_type':'invoice' if invoice else 'company','invoice':invoice,'term_id':r['id'],'company_id':r['company_id'],'company':r['name'],'inn':r['inn'],'inn_status':r['inn_status'],'message_id':r['message_id'],'source_path':r['source_path'],'source_chat_id':r['chat_id'],'source_chat':r['source_chat'],'date':r['date'],'terms':t,'field_provenance':provenance_sources(db,t),'reasons':reasons})
        docs=[dict(r) for r in db.execute("SELECT d.id,d.company_id,c.name company,c.inn,c.inn_status,d.status,d.path,d.name,m.id message_id,m.path source_path,m.chat_id source_chat_id,ch.name source_chat,m.date FROM documents d JOIN companies c ON c.id=d.company_id JOIN messages m ON m.id=d.message_id JOIN chats ch ON ch.id=m.chat_id WHERE d.status!='verified' ORDER BY d.id")]
        for doc in docs: doc['reasons']=['document_'+doc['status']]
        if db.execute('PRAGMA user_version').fetchone()[0]>=2:
            for record in db.execute("SELECT d.id,d.company_id,c.name company,c.inn,c.inn_status,d.status,d.path,d.name,d.sha256,m.id message_id,m.path source_path,m.chat_id source_chat_id,ch.name source_chat,m.date FROM documents d JOIN companies c ON c.id=d.company_id JOIN messages m ON m.id=d.message_id JOIN chats ch ON ch.id=m.chat_id WHERE d.status='verified' ORDER BY d.id"):
                doc=dict(record)
                try:
                    f=safe(root,doc['path']); intact=f.is_file() and sha(f.read_bytes())==doc['sha256']
                except (OSError,ValueError): intact=False
                if not intact:
                    doc.pop('sha256'); doc['reasons']=['document_missing_or_changed']; docs.append(doc)
        ambiguous=[]
        for r in db.execute('SELECT q.id,q.data,m.id message_id,m.path source_path,m.chat_id,ch.name source_chat,m.date FROM requests q JOIN messages m ON m.id=q.message_id JOIN chats ch ON ch.id=m.chat_id ORDER BY q.id'):
            data=json.loads(r['data'])
            if data.get('kind')=='ambiguous': ambiguous.append({'request_id':r['id'],'data':data,'message_id':r['message_id'],'source_path':r['source_path'],'source_chat_id':r['chat_id'],'source_chat':r['source_chat'],'date':r['date'],'reasons':['classification_review']})
        result={'items':items,'documents':docs,'requests':ambiguous}
        if db.execute('PRAGMA user_version').fetchone()[0]>=2:
            result['document_issues']=[{'id':r['id'],**json.loads(r['data']),'recorded_at':r['at']} for r in db.execute("SELECT h.* FROM history h WHERE h.entity='document_issue' AND h.action='open' AND NOT EXISTS (SELECT 1 FROM history x WHERE x.entity='document_issue' AND x.action='resolve' AND x.entity_id=h.id) ORDER BY h.id")]
        return result
    if command=='update':
        if p.get('action')=='batch':
            decisions=p.get('decisions'); require(isinstance(decisions,list) and decisions,'decisions must be a nonempty array')
            for decision in decisions:
                require(isinstance(decision,dict) and decision.get('action') in ('company_identity','document_review','risk_decision','request_classification','withdraw','replace'),'invalid batch decision')
                require(decision.get('decision_confirmed') is True,'each decision must be explicitly confirmed')
                require(isinstance(decision.get('reason'),str) and decision['reason'].strip(),'each decision requires a reason')
            return {'decisions':[execute(db,root,'update',decision) for decision in decisions]}
        if p.get('action')=='request_classification':
            request=row(db,'requests',p.get('request_id')); message=row(db,'messages',request['message_id']); before=json.loads(request['data']); after=dict(before)
            kind=p.get('kind'); require(kind in REQUEST_KINDS,'invalid request kind')
            reason=p.get('reason'); require(isinstance(reason,str) and reason.strip(),'decision reason required')
            after['kind']=kind
            for field in ('term_id','block_id'):
                if field in p:
                    if p[field] is None: after.pop(field,None)
                    else: after[field]=p[field]
            validate_request(db,message,after,require_kind=True)
            db.execute('UPDATE requests SET data=? WHERE id=?',(canonical(after),request['id']))
            hist(db,'request',request['id'],'request_classification',{'before':before,'after':after,'reason':reason})
            return {'request_id':request['id'],'kind':kind,'data':after}
        if p.get('action')=='risk_decision':
            chat=p.get('chat_id'); date=p.get('date'); term=p.get('term_id'); reason=p.get('reason'); require(isinstance(reason,str) and reason.strip(),'decision reason required'); items=plan(db,chat,date,root=root); item=next((x for x in items if x['term_id']==term),None); require(item is not None,'term not in plan'); risk=item['reason']; require(risk.endswith('_review') and risk not in ('identity_review','terms_review','message_versions_review','unrendered_fields_review','invalid_field_provenance_review'),'this reason cannot be overridden'); fingerprint=context_hash(db)
            did=db.execute('INSERT INTO risk_decisions(chat_id,date,term_id,risk,state_hash,reason,at) VALUES(?,?,?,?,?,?,?)',(chat,date,term,risk,fingerprint,reason,now())).lastrowid; hist(db,'risk_decision',did,'approve',{'chat_id':chat,'date':date,'term_id':term,'risk':risk,'state_hash':fingerprint,'reason':reason}); return {'decision_id':did,'risk':risk,'state_hash':fingerprint}
        if p.get('action')=='document_review':
            if db.execute('PRAGMA user_version').fetchone()[0]>=2 and p.get('status')=='verified':
                require(p.get('confirmation_kind') in ('user','document_or_external') and isinstance(p.get('confirmation_source'),str) and p['confirmation_source'].strip(),'confirmation kind and source required')
            doc=row(db,'documents',p.get('document_id')); company=row(db,'companies',doc['company_id']); status=p.get('status'); require(status in ('verified','unverified','conflict'),'invalid document status'); reason=p.get('reason'); require(isinstance(reason,str) and reason.strip(),'decision reason required')
            if status=='verified':
                require(company['inn_status']=='verified' and p.get('document_inn')==company['inn'],'verified document requires matching verified company INN'); f=safe(root,doc['path']); require(f.is_file() and sha(f.read_bytes())==doc['sha256'],'document missing or changed')
            db.execute('UPDATE documents SET status=? WHERE id=?',(status,doc['id'])); hist(db,'document',doc['id'],'review',{'before':doc['status'],'status':status,'document_inn':p.get('document_inn'),'reason':reason,'confirmation_kind':p.get('confirmation_kind','unspecified'),'confirmation_source':p.get('confirmation_source')}); return {'document_id':doc['id'],'status':status}
        if p.get('action')=='company_identity':
            if db.execute('PRAGMA user_version').fetchone()[0]>=2 and p.get('inn_status')=='verified':
                require(p.get('confirmation_kind') in ('user','document_or_external') and isinstance(p.get('confirmation_source'),str) and p['confirmation_source'].strip(),'confirmation kind and source required')
            c=row(db,'companies',p.get('company_id')); inn=p.get('inn'); status=p.get('inn_status'); require(status in ('verified','missing','unverified','conflict'),'invalid inn_status'); require(inn is None or isinstance(inn,str),'INN must be string')
            if status=='verified': require(valid_inn(inn),'invalid verified INN')
            if status=='missing': require(not inn,'missing INN must be empty')
            reason=p.get('reason'); require(isinstance(reason,str) and reason.strip(),'decision reason required')
            db.execute('UPDATE companies SET inn=?,inn_status=? WHERE id=?',(inn,status,c['id']))
            if c['inn']!=inn or c['inn_status']!=status:
                for d in db.execute("SELECT id,status FROM documents WHERE company_id=? AND status='verified'",(c['id'],)).fetchall():
                    db.execute("UPDATE documents SET status='unverified' WHERE id=?",(d['id'],)); hist(db,'document',d['id'],'identity_changed',{'previous_status':d['status'],'company_id':c['id']})
            hist(db,'company',c['id'],'identity_decision',{'before':dict(c),'inn':inn,'inn_status':status,'reason':reason,'confirmation_kind':p.get('confirmation_kind','unspecified'),'confirmation_source':p.get('confirmation_source')}); return {'company_id':c['id'],'inn':inn,'inn_status':status}
        if p.get('action')=='reopen':
            old=row(db,'terms',p.get('term_id')); require(not old['active'],'term already active'); require(isinstance(p.get('reason'),str) and p['reason'].strip() and isinstance(p.get('source'),str) and p['source'].strip(),'reason and confirmation source required')
            require(not db.execute('SELECT 1 FROM terms WHERE previous_id=?',(old['id'],)).fetchone(),'replaced term cannot be reopened')
            db.execute('UPDATE terms SET active=1 WHERE id=?',(old['id'],)); hist(db,'term',old['id'],'reopen',{'reason':p['reason'],'source':p['source']}); return {'term_id':old['id'],'active':True}
        old=row(db,'terms',p.get('term_id')); require(old['active'],'term already inactive'); action=p.get('action'); require(action in ('withdraw','replace'),'action must be withdraw or replace'); require(isinstance(p.get('reason'),str) and p['reason'].strip(),'decision reason required')
        data=normalize_term(p.get('terms')) if action=='replace' else None
        if data is not None: validate_provenance(db,root,data)
        db.execute('UPDATE terms SET active=0 WHERE id=?',(old['id'],)); new=None
        if data is not None: new=db.execute('INSERT INTO terms(offer_id,data,previous_id) VALUES(?,?,?)',(old['offer_id'],canonical(data),old['id'])).lastrowid
        hist(db,'term',old['id'],action,{'new_term_id':new,'reason':p.get('reason')}); return {'term_id':old['id'],'new_term_id':new}
    if command in ('status','list'):
        result={table:[dict(r) for r in db.execute(f'SELECT * FROM {table} ORDER BY id')] for table in ('chats','companies','blocks','sends','coverage')}
        if db.execute('PRAGMA user_version').fetchone()[0]>=2:
            for chat in result['chats']: chat['platform']=chat_platform(db,chat['id'])
        for record in result['coverage']: record['data']=json.loads(record['data'])
        for block in result['blocks']:
            for field in ('items','documents','plan_data'): block[field]=json.loads(block[field])
        review=execute(db,root,'review',{})
        issue_count=len(review.get('document_issues',[]))
        result['open_reviews']={'items':len(review['items']),'documents':len(review['documents']),'requests':len(review['requests']),'total':len(review['items'])+len(review['documents'])+len(review['requests'])+issue_count}
        if db.execute('PRAGMA user_version').fetchone()[0]>=2: result['open_reviews']['document_issues']=issue_count
        result['coverage_warning']='Наличие сообщений не доказывает полноту интервала.'
        return result
    if command=='history':
        result={'history':[dict(x) for x in db.execute('SELECT * FROM history ORDER BY id')]}
        result['requests']=[dict(x) for x in db.execute('SELECT * FROM requests ORDER BY id')]
        result['blocks']=[dict(x) for x in db.execute('SELECT * FROM blocks ORDER BY id')]
        result['sends']=[dict(x) for x in db.execute('SELECT * FROM sends ORDER BY id')]
        return result
    if command=='coverage':
        chat=p.get('chat_id'); row(db,'chats',chat)
        if 'record' in p:
            require(isinstance(p['record'],dict),'record must be object'); db.execute('INSERT INTO coverage(chat_id,data,recorded_at) VALUES(?,?,?)',(chat,canonical(p['record']),now()))
        return {'records':[{'id':r['id'],'data':json.loads(r['data']),'recorded_at':r['recorded_at']} for r in db.execute('SELECT * FROM coverage WHERE chat_id=?',(chat,))], 'warning':'Наличие сообщений не доказывает полноту интервала.'}
    if command=='export':
        date, paths = export_paths(root, p)
        rows = db.execute('SELECT t.id,c.name,c.inn,c.inn_status,t.data,m.id message_id,m.path source_path,ch.name chat FROM terms t JOIN offers o ON o.id=t.offer_id JOIN companies c ON c.id=o.company_id JOIN messages m ON m.id=o.message_id JOIN chats ch ON ch.id=m.chat_id WHERE m.date=? AND t.active=1 ORDER BY t.id',(date,)).fetchall()
        companies = db.execute('SELECT id,name,inn,inn_status FROM companies ORDER BY id').fetchall()
        requests = db.execute('SELECT q.id,q.data,m.id message_id,m.path source_path,m.chat_id FROM requests q JOIN messages m ON m.id=q.message_id WHERE m.date=? ORDER BY q.id',(date,)).fetchall()
        blocks = db.execute('SELECT * FROM blocks WHERE date=? ORDER BY id',(date,)).fetchall()
        sends = db.execute('SELECT s.* FROM sends s JOIN blocks b ON b.id=s.block_id WHERE b.date=? ORDER BY s.id',(date,)).fetchall()
        return export_reports(root, paths, rows, companies, requests, blocks, sends)
    if command=='verify':
        errors=[]; integrity=db.execute('PRAGMA integrity_check').fetchall()
        if any(r[0]!='ok' for r in integrity): errors += [r[0] for r in integrity]
        errors += [str(tuple(r)) for r in db.execute('PRAGMA foreign_key_check')]
        return verify_files(root, registered_files(db), errors)
    if command=='backup':
        target=safe(root,p.get('directory','backups/'+dt.datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8])); require(not target.exists(),'backup destination exists'); target.mkdir(parents=True)
        out=sqlite3.connect(target/'registry.sqlite'); out.row_factory=sqlite3.Row
        try:
            db.backup(out)
            require(out.execute('PRAGMA integrity_check').fetchone()[0]=='ok','backup database integrity failed')
            require(not out.execute('PRAGMA foreign_key_check').fetchone(),'backup foreign key check failed')
            snapshot_files=registered_files(out)
        finally: out.close()
        files=[]
        for path,digest in snapshot_files:
            src=safe(root,path); require(src.is_file() and sha(src.read_bytes())==digest,'source file missing or changed'); dst=target/'files'/path; dst.parent.mkdir(parents=True,exist_ok=True); shutil.copyfile(src,dst); require(sha(dst.read_bytes())==digest,'copied file hash mismatch'); files.append({'path':path,'sha256':digest})
        manifest={'created_at':now(),'database_sha256':sha((target/'registry.sqlite').read_bytes()),'files':files}
        pending=target/'manifest.pending'
        with pending.open('x',encoding='utf-8') as f:
            f.write(canonical(manifest)); f.flush(); os.fsync(f.fileno())
        os.replace(pending,target/'manifest.json')
        return {'path':str(target.relative_to(root)),'files':len(files)}
    if command=='restore':
        source=safe(root,p.get('backup_directory','')); dest=safe(root,p.get('destination','')); require(source.is_dir() and source!=root,'backup directory required'); require(dest!=root and not dest.exists(),'restore destination must not exist')
        manifest=json.loads((source/'manifest.json').read_text(encoding='utf-8')); database=source/'registry.sqlite'; require(sha(database.read_bytes())==manifest['database_sha256'],'backup database hash mismatch')
        probe=sqlite3.connect(f'file:{database}?mode=ro',uri=True); probe.row_factory=sqlite3.Row
        try:
            require(probe.execute('PRAGMA integrity_check').fetchone()[0]=='ok','backup database integrity failed'); require(not probe.execute('PRAGMA foreign_key_check').fetchone(),'backup foreign key check failed')
            listed={(x['path'],x['sha256']) for x in manifest['files']}; actual=set(registered_files(probe)); require(listed==actual,'backup manifest differs from database')
        finally: probe.close()
        for item in manifest['files']:
            f=safe(source/'files',item['path']); require(f.is_file() and sha(f.read_bytes())==item['sha256'],'backup file hash mismatch')
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.restore-', dir=dest.parent) as temporary:
            staged = Path(temporary) / 'instance'
            staged.mkdir()
            shutil.copyfile(database, staged / 'registry.sqlite')
            for item in manifest['files']:
                src = safe(source / 'files', item['path'])
                dst = safe(staged, item['path'])
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst)
                require(sha(dst.read_bytes()) == item['sha256'], 'restored file hash mismatch')
            require(sha((staged / 'registry.sqlite').read_bytes()) == manifest['database_sha256'],
                    'restored database hash mismatch')
            require(not dest.exists(), 'restore destination must not exist')
            staged.rename(dest)
        return {'path':str(dest.relative_to(root)),'database':str((dest/'registry.sqlite').relative_to(root)),'files':len(manifest['files'])}
    raise ValueError('unknown command')

def main():
    parser=argparse.ArgumentParser(description='Локальный прототип реестра: JSON на stdin, JSON на stdout.', formatter_class=argparse.RawDescriptionHelpFormatter, epilog='''Команды:
  init, chat, ingest, import, document, search, plan, draft, check-draft,
  confirm, review, update, coverage, status, list, history, export, verify,
  backup, restore.
Примеры JSON: chat: {"name":"Чат"}; plan: {"chat_id":1,"date":"2026-11-17"};
review: {}; draft: {"chat_id":1,"date":"2026-11-17"}.
Полный контракт: КОНТРАКТ-CLI.md. Отправка выполняется человеком.''')
    parser.add_argument('--root',default='.',help='корень экземпляра'); parser.add_argument('--db',default='trading.sqlite',help='база внутри корня'); parser.add_argument('command',help='команда из списка ниже'); args=parser.parse_args()
    try:
        root=Path(args.root).expanduser().resolve(); root.mkdir(parents=True,exist_ok=True); dbpath=Path(args.db).expanduser(); dbpath=dbpath if dbpath.is_absolute() else root/dbpath; dbpath=dbpath.resolve(); require(dbpath.is_relative_to(root),'database must be inside project root')
        payload=json.load(sys.stdin); db=sqlite3.connect(dbpath,timeout=10); db.row_factory=sqlite3.Row; db.execute('PRAGMA foreign_keys=ON'); db.execute('PRAGMA busy_timeout=10000')
        version=db.execute('PRAGMA user_version').fetchone()[0]; require(version in (0,1,2,3),'unsupported schema version')
        if version==0:
            require(args.command=='init','database not initialized'); require(not db.execute("SELECT 1 FROM sqlite_master WHERE type IN ('table','view','trigger') AND name NOT LIKE 'sqlite_%' LIMIT 1").fetchone(),'nonempty database with unknown schema'); db.executescript(SCHEMA)
        else:
            require(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='risk_decisions'").fetchone() is not None and {'source_copy_path','reply_block_id'} <= {r[1] for r in db.execute('PRAGMA table_info(messages)')} and {'documents','plan_data'} <= {r[1] for r in db.execute('PRAGMA table_info(blocks)')},'unsupported or incomplete schema version 1')
        if version==3: require(all(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone() for name in ('invoices','invoice_offers','document_classification')),'incomplete schema v3')
        if version in (2,3):
            require('actual_time' in {r[1] for r in db.execute('PRAGMA table_info(sends)')},'Несовместимый ранний вариант схемы v2; создайте новый экземпляр или повторите миграцию с v1 в новый каталог')
        if version in (2,3) and args.command not in ('backup','restore'):
            db.execute('BEGIN IMMEDIATE')
        with db: result=execute(db,root,args.command,payload)
        db.close(); print(json.dumps({'ok':True,**result},ensure_ascii=False))
    except (ValueError,TypeError,KeyError,OSError,sqlite3.Error,json.JSONDecodeError) as e:
        print(json.dumps({'ok':False,'error':str(e),'code':type(e).__name__},ensure_ascii=False)); sys.exit(1)
if __name__=='__main__': main()
