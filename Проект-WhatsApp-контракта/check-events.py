#!/usr/bin/env python3
"""Synthetic WEBJS-like message checks, not a WAHA parser or server."""
import copy, hashlib, json, pathlib, subprocess, sys
from datetime import datetime, timezone
P = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(P.parent / 'Проверка-WAHA-хешей'))
from check_vectors import canonical
vectors = json.loads((P / 'event-vectors.json').read_text())
fixtures = json.loads((P / 'fixtures.json').read_text())
paths = json.loads((P / 'structural-paths.json').read_text())
reg = next(x['value'] for x in fixtures if x['valid'] and x['definition'] == 'request_wa-source-event-register-v2')
response = next(x['value'] for x in fixtures if x['valid'] and x['definition'] == 'response_wa-source-event-get-v2')
encoded = lambda o: json.dumps(o, ensure_ascii=False, separators=(',', ':')).encode()
sha = lambda b: hashlib.sha256(b).hexdigest()
for name in ('message', 'revocation'):
    vector = vectors[name]; data = encoded(vector['raw']); py = canonical(data)
    proc = subprocess.run(['node', str(P.parent/'Проверка-WAHA-хешей/check_vectors.mjs'), '--canonical'], input=data, capture_output=True, check=True)
    node = json.loads(proc.stdout)
    assert py.decode() == node['canonical'] and sha(py) == node['sha256'] == vector['event_sha256'], name

def valid_message(payload):
    o, e = payload['observation'], payload['event']; raw = e['raw_event']; msg = raw.get('payload', {})
    try:
        sent = datetime.fromtimestamp(msg['timestamp'], timezone.utc).isoformat().replace('+00:00', 'Z')
        return (o['platform'] == 'whatsapp' and raw['event'] == 'message.any' and raw['engine'] == 'WEBJS'
                and raw['session'] == o['session_id'] and msg['fromMe'] is False
                and msg['from'] == o['source_chat_id'] and msg['id'] == o['source_message_id']
                and msg['body'] == e['text'] and msg['participant'] == e['author']
                and msg['hasMedia'] is False and msg['media'] is None and msg['replyTo'] is None
                and not e['relations'] and not e['attachments'] and e['kind'] == 'message'
                and e['sent_at'] == sent and e['edited_at'] is None and e['hash_profile'] == 'waha-event-v1'
                and e['event_key'] == e['raw_sha256'] == sha(canonical(encoded(raw))))
    except (KeyError, TypeError, ValueError, OverflowError):
        return False
assert valid_message(reg['payload'])
assert reg == paths['whatsapp']['registration_request']
r = response['payload']['result']
assert r['observation'] == reg['payload']['observation'] and r['event'] == reg['payload']['event']
assert paths['whatsapp']['hypothetical_registration_response']['payload']['result']['event_key'] == vectors['message']['event_sha256']
frozen = (P/'frozen-registration.json').read_bytes()
assert json.loads(frozen) == reg and sha(frozen) == vectors['frozen_registration_sha256']
lookup = next(x['value']['payload']['result'] for x in fixtures if x['valid'] and x['definition']=='response_wa-source-operation-get-v2' and x['value']['payload']['result']['status']=='committed')
assert lookup['operation_sha256'] == sha(frozen) and lookup['event_identity']['observation'] == reg['payload']['observation'] and lookup['event_identity']['event_key'] == reg['payload']['event']['event_key']
created = next(x['value']['payload']['result'] for x in fixtures if x['valid'] and x['definition']=='response_wa-source-event-register-v2' and x['value']['payload']['result']['kind']=='message')
assert lookup['result'] == created
negative = []
for target, value in [('session','other'),('event','message.edited'),('engine','other')]:
    x=copy.deepcopy(reg['payload']);x['event']['raw_event'][target]=value;negative.append((target,x))
for target,value in [('from','other@g.us'),('id','other'),('body','other'),('timestamp',0),('fromMe',True),('participant','other@lid')]:
    x=copy.deepcopy(reg['payload']);x['event']['raw_event']['payload'][target]=value;negative.append((target,x))
x=copy.deepcopy(reg['payload']);x['event']['raw_sha256']='0'*64;negative.append(('hash',x))
x=copy.deepcopy(reg['payload']);x['event']['sent_at']=None;negative.append(('sent_at',x))
x=copy.deepcopy(reg['payload']);x['event']['attachments']=[{}];negative.append(('unverified attachment',x))
for label,x in negative:
    # Recalculate the source digest to isolate semantic mismatch, except the hash test itself.
    if label!='hash': x['event']['raw_sha256']=x['event']['event_key']=sha(canonical(encoded(x['event']['raw_event'])))
    assert not valid_message(x), label
print(f'Профиль на Python и Node согласован для двух примеров; 1 message и {len(negative)} негативных семантических векторов; операция и фиктивный readback сверены')
