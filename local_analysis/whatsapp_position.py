"""Build a v4 position candidate from a reviewed local snapshot and v2 readbacks.

This function does not approve a snapshot, send a command, or establish current
state. The caller must hold the durable user approval and repeat checks at send.
"""
from copy import deepcopy
import json
from pathlib import Path
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from .prepare_snapshot import snapshot_hash
from .submission import DefiniteRejection, PositionWriter, confirm_template

_ROOT = Path(__file__).resolve().parent.parent
_SCHEMA = json.loads((_ROOT / 'Проект-WhatsApp-контракта' / 'position-v4.schema.json').read_text())
_ENRICHMENT = json.loads((_ROOT / 'Проект-локального-разбора' / 'схемы' / 'ocr-dadata-v3.schema.json').read_text())
_REGISTRY = Registry().with_resource(_ENRICHMENT['$id'], Resource.from_contents(_ENRICHMENT))


def validate_position_schema(definition, value):
    schema={'$schema':_SCHEMA['$schema'], '$defs':_SCHEMA['$defs'], '$ref':'#/$defs/'+definition}
    return Draft202012Validator(schema,registry=_REGISTRY,format_checker=FormatChecker()).is_valid(value)


def position_candidate(snapshot, position_id, namespace, confirmed_at, instance_ref, preconditions):
    if snapshot_hash(snapshot) != snapshot['hash'] or snapshot['target']['instance_ref'] != instance_ref:
        raise DefiniteRejection('snapshot_changed')
    template = confirm_template(snapshot, position_id, namespace, confirmed_at)
    if template['documents'] or template['card']['invoice'] is not None:
        raise DefiniteRejection('unsupported_capability')
    links = template['source_links']
    ids = [link['source_version_id'] for link in links]
    if not ids or len(set(ids)) != len(ids) or set(ids) != set(preconditions):
        raise DefiniteRejection('mapping_incomplete')
    if any(link['basis'] not in ('whatsapp','user') for link in links):
        raise DefiniteRejection('mapping_incomplete')
    if sum(link['role'] == 'primary' for link in links) != 1:
        raise DefiniteRejection('mapping_incomplete')
    server_ids = [preconditions[local]['source_version_id'] for local in ids]
    if len(set(server_ids)) != len(server_ids): raise DefiniteRejection('mapping_incomplete')
    mapping = {}
    for local in ids:
        item = preconditions[local]
        if item['attachments'] or item['mapping']['key']['platform'] != 'whatsapp' or item['mapping']['key']['archive_namespace'] != str(namespace) or item['mapping']['chat_id'] != snapshot['target']['target_chat_id'] or item['mapping']['revision'] != snapshot['target']['mapping_revision']:
            raise DefiniteRejection('snapshot_changed')
        mapping[local] = {'source_version_id':item['source_version_id'], 'revision':item['event_revision']}
    translated = PositionWriter._apply_mapping(template, mapping, {})
    translated['schema_version'] = 4
    translated['instance_ref'] = instance_ref
    translated['source_state_preconditions'] = [deepcopy(preconditions[local]) for local in ids]
    translated['affected_position_preconditions'] = []
    envelope = {'command':'position-confirm','payload':translated}
    if not validate_position_schema('request_position-confirm-v3', envelope):
        raise DefiniteRejection('invalid_input')
    return envelope


class PositionV4Recovery:
    """Use the existing durable StepJournal; v4 never queries legacy status."""
    def __init__(self, journal, target, verify_sources, verify_position=None):
        from .whatsapp_wire import WhatsAppWire
        self.journal, self.target, self.verify_sources, self.verify_position = journal, target, verify_sources, verify_position
        self.transport = WhatsAppWire(journal.store, target)

    def _verify_step(self, step, *, allow_restore=False):
        import hashlib
        from uuid import UUID
        with self.journal.store.connect() as db:
            if not allow_restore and db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone():
                raise DefiniteRejection('snapshot_changed')
        if step.protocol != 'position-v4' or (step.target_origin,step.target_instance) != (self.target.origin,self.target.instance_ref):
            raise DefiniteRejection('target_changed')
        try:
            value=UUID(step.key)
            if str(value) != step.key or value.version != 4: raise ValueError()
        except (ValueError,TypeError,AttributeError): raise DefiniteRejection('snapshot_changed') from None
        if hashlib.sha256(step.body).hexdigest() != step.body_sha256: raise DefiniteRejection('snapshot_changed')
        try:
            request=json.loads(step.body)
            if request['payload'].get('instance_ref') != step.target_instance or not validate_position_schema('request_'+request['command']+'-v3',request):
                raise ValueError()
        except (ValueError,KeyError,TypeError): raise DefiniteRejection('snapshot_changed') from None
        payload=request['payload']
        files=bool(payload.get('documents')) or any(c.get('attachments') for c in payload.get('source_state_preconditions',[]))
        capabilities=self.transport.capabilities(files=files)
        if len(step.body) > capabilities['max_json_bytes']: raise DefiniteRejection('unsupported_capability')
        return request

    def send(self, step_id):
        from .submission import UnknownReply
        step=self.journal.load(step_id)
        if step is None: raise ValueError('unknown step')
        if step.state != 'prepared': return step
        request=self._verify_step(step)
        try:
            if not callable(self.verify_sources) or self.verify_sources(deepcopy(request['payload']['source_state_preconditions'])) is not True:
                raise DefiniteRejection('snapshot_changed')
        except DefiniteRejection: raise
        except Exception: raise DefiniteRejection('snapshot_changed') from None
        step=self.journal._transition(step,'sending')
        try:
            response=self.transport._call('execute',step.body,step.key)
            if not validate_position_schema('response_'+request['command']+'-v3',response): raise UnknownReply()
            self.journal.record_v4_evidence(step.id,'execute',response)
        except UnknownReply:
            return self.journal._transition(step,'unknown',error='transport')
        # A valid response is evidence, not a confirmed current position.
        return self.journal._transition(step,'unknown',response=response,error='readback_required')

    def retry_unknown(self, step_id):
        """Explicit retry only after a valid unknown lookup, with the same key/body."""
        from .submission import UnknownReply, canonical
        step=self.journal.load(step_id)
        if step is None: raise ValueError('unknown step')
        if step.state != 'unknown' or step.response is not None: return step
        self._verify_step(step)
        query={'command':'wa-position-operation-get-v4','payload':{'schema_version':4,'instance_ref':step.target_instance,'idempotency_key':step.key}}
        try: lookup=self.transport._call('query',canonical(query))
        except UnknownReply: return step
        if not validate_position_schema('response_wa-position-operation-get-v4',lookup): return step
        self.journal.record_v4_evidence(step.id,'lookup',lookup)
        result=lookup['payload']
        if result['instance_ref'] != step.target_instance or result['idempotency_key'] != step.key: return step
        if result['result']['status'] == 'committed': return self.reconcile(step_id)
        if result['result']['status'] != 'unknown': return step
        step=self.journal._transition(step,'prepared')
        return self.send(step.id)

    def reconcile(self, step_id, *, allow_restore=False):
        from .submission import UnknownReply, canonical
        step=self.journal.load(step_id)
        if step is None: raise ValueError('unknown step')
        if step.state != 'unknown': return step
        request=self._verify_step(step,allow_restore=allow_restore); payload=request['payload']
        query={'command':'wa-position-operation-get-v4','payload':{'schema_version':4,'instance_ref':step.target_instance,'idempotency_key':step.key}}
        try: lookup=self.transport._call('query',canonical(query))
        except UnknownReply: return step
        if not validate_position_schema('response_wa-position-operation-get-v4',lookup): return step
        self.journal.record_v4_evidence(step.id,'lookup',lookup)
        response=lookup['payload']
        if response['instance_ref'] != step.target_instance or response['idempotency_key'] != step.key: return step
        result=response['result']
        identity={'installation_namespace':payload['installation_namespace'],'position_id':payload['position_id']}
        if (result.get('status') != 'committed' or result.get('command') != request['command'] or
            result.get('position_identity') != identity or result.get('operation_sha256') != step.body_sha256 or
            result.get('operation_hash_profile') != 'frozen-request-bytes-sha256-v1'):
            return step
        original=result['result']
        if step.response is not None and step.response != original: return step
        if request['command']=='position-confirm' and original.get('outcome')=='existing':
            if original.get('current_position_show') != identity: return step
            committed=original['creation_result']
        else: committed=original
        if 'position_id' in committed and committed['position_id'] != payload['position_id']: return step
        query={'command':'position-show','payload':{'schema_version':4,**identity}}
        try: show=self.transport._call('query',canonical(query))
        except UnknownReply: return step
        if not validate_position_schema('response_position-show-v3',show): return step
        self.journal.record_v4_evidence(step.id,'show',show)
        if (show['position'] != committed.get('readback') or show['revision'] != committed.get('revision') or
            show['position']['summary']['position_id'] != payload['position_id'] or
            show['position']['summary']['revision'] != show['revision'] or
            ('creation_fingerprint' in committed and show['creation_fingerprint'] != committed['creation_fingerprint'])): return step
        if request['command']=='position-confirm':
            position=show['position']
            if (position['card'] != payload['card'] or position['kind'] != payload['card']['kind'] or
                position['chat_id'] != payload['target']['chat_id'] or position['mapping_revision'] != payload['target']['mapping_revision'] or
                [x['link'] for x in position['source_links']] != payload['source_links'] or
                [x['link'] for x in position['documents']] != payload['documents'] or
                position['current_decisions'] != payload['decisions']): return step
            expected_text=payload['client_text']; actual_text=position['client_text']
            if (expected_text is None) != (actual_text is None): return step
            if expected_text is not None and (actual_text['text'] != expected_text['text'] or actual_text['stale']): return step
            enrichment=position['enrichment']; expected=payload['enrichment']
            if enrichment is None or any(enrichment.get(k) != expected.get(k) for k in ('company','company_resolution','dadata_assessment','provenance','position_revision')): return step
        else:
            # Updates require the caller's complete independently captured
            # postcondition; a response echo does not establish correctness.
            try:
                if not callable(self.verify_position) or self.verify_position(deepcopy(request),deepcopy(show)) is not True: return step
            except Exception: return step
        links=show['position']['source_links']; ids=[x['link']['source_version_id'] for x in links]
        states=show['source_states']; state_by_id={s['source_version_id']:s for s in states}
        if len(ids)!=len(set(ids)) or len(states)!=len(state_by_id) or set(ids)!=set(state_by_id): return step
        primary=[link['link']['source_version_id'] for link in links if link['link']['role']=='primary']
        if len(primary)!=1 or primary[0] != show['position']['summary']['primary_source_version_id']: return step
        conditions={x['source_version_id']:x for x in payload['source_state_preconditions']}
        if len(conditions)!=len(payload['source_state_preconditions']) or not set(ids)<=set(conditions): return step
        for sid in ids:
            state, expected=state_by_id[sid], conditions[sid]
            if (state['current_state']!='current' or state['revocation_event_ids'] or state['recheck_required'] or
                any(state[k]!=expected[k] for k in ('observation_id','observation_state_revision','event_revision'))): return step
        try:
            if not callable(self.verify_sources) or self.verify_sources(deepcopy(payload['source_state_preconditions'])) is not True: return step
        except Exception: return step
        return self.journal._transition(step,'confirmed',response=original)
