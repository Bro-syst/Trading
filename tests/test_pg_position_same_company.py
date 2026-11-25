"""Requests of one company that differ only in the payment purpose are separate requests (PostgreSQL, disposable database)."""
import copy
import base64
import hashlib
import json
from uuid import UUID, uuid4
from sqlalchemy import text

import platform_pg_positions as positions
import platform_pg_sources_v1 as sources
import web_core
from tests.test_pg_sources_v1 import SourcePostgresTests, sample

INN = '4826139275'
FIRST = 'Оплата по Договору оказания услуг № 47 от 01.09.2026'
SECOND = 'Оплата по Договору 48 от 01.09.2026 за транспортные услуги'


class SameCompanyPostgresTests(SourcePostgresTests):
    async def _two_requests(self):
        """The shared base: a mapped chat, one registered message that carries both purposes, and a confirmed first request."""
        async def execute(cmd, data, key):
            import platform_pg_agent_operations as operations
            return await operations.execute(self.sessions, cmd, data, key, source_root=self.root)
        chat = await execute('chat', {'name': 'synthetic same company', 'platform': 'telegram'}, 'create00000000001')
        event = sample(); event['mapping']['chat_id'] = chat['chat_id']; obs = event['observation']
        bank = {'bik': '123456789', 'account': None, 'check': 'valid', 'decision': None}
        for digit in range(10):
            account = '407' + '0' * 16 + str(digit)
            if web_core.bank_key_status({'bik': bank['bik'], 'account': account}) == 'valid': bank['account'] = account; break
        text_body = f"ООО Ромашка ИНН {INN} БИК {bank['bik']} счёт {bank['account']} {FIRST}; {SECOND}"
        event['event']['text'] = text_body
        raw = event['event']['raw_event']; raw['message']['caption'] = text_body
        event['event']['raw_sha256'] = hashlib.sha256(sources.canonical(raw).encode()).hexdigest()
        await execute('source-mapping-set', {'schema_version': 1, 'archive_namespace': obs['archive_namespace'],
            'telegram_chat_id': obs['telegram_chat_id'], 'chat_id': chat['chat_id'], 'expected_revision': None, 'reason': 'test'}, 'mapping000000001')
        reg = await execute('source-event-register', event, 'register00000001')
        data = b'synthetic document'; digest = hashlib.sha256(data).hexdigest()
        attachment = event['event']['attachments'][0]['attachment_version_id']
        stage = await execute('source-file-stage', {'schema_version': 1, 'attachment_version_id': attachment,
            'source_version_id': reg['source_version_id'], 'name': 'test.pdf', 'size': len(data), 'sha256': digest,
            'data': base64.b64encode(data).decode()}, 'stage00000000001')
        published = await execute('source-file-publish', {'schema_version': 1, 'attachment_version_id': attachment,
            'source_version_id': reg['source_version_id'], 'blob_id': stage['blob_id'], 'expected_sha256': digest}, 'publish000000001')
        examples = json.loads((positions._SCHEMA_ROOT / 'серверный-api-v3.примеры.json').read_text())
        payload = copy.deepcopy(examples[0]['value']['payload'])
        payload['position_id'] = str(uuid4()); payload['target'] = {'chat_id': chat['chat_id'], 'mapping_revision': '1'}
        payload['source_links'] = [{'source_version_id': reg['source_version_id'], 'role': 'primary', 'basis': 'telegram', 'decision_id': None, 'expected_revision': reg['revision']}]
        payload['card']['bank'] = bank; payload['card']['provenance'] = []; payload['decisions'] = []
        payload['client_text'] = {'text': 'Подтверждённый текст', 'expected_revision': None}
        payload['documents'] = [{'attachment_version_id': attachment, 'source_version_id': reg['source_version_id'],
            'attachment_revision': published['revision'], 'blob_id': stage['blob_id'], 'sha256': digest,
            'role': 'company', 'basis': 'telegram', 'decision_id': None}]
        async with self.sessions() as session:
            instance = await session.scalar(text('SELECT instance_ref FROM platform_instance'))
        payload['enrichment']['position_id'] = payload['position_id']
        payload['enrichment']['dadata_assessment'] = {'kind': 'dadata_assessment', 'assessment_id': str(uuid4()),
            'position_id': payload['position_id'], 'position_revision': payload['enrichment']['position_revision'],
            'target_instance_ref': str(instance), 'identity_snapshot': copy.deepcopy(payload['enrichment']['company']),
            'lookup_request_id': None, 'checked_at': None, 'status': 'not_checked', 'candidates': [],
            'selected_candidate_index': None, 'selection_reason': None, 'error_code': None}
        # The company is a verified one: a second "create" of it is refused by the server.
        company = payload['card']['company']
        company.update(name='ООО Ромашка', inn=INN, inn_status='verified', confirmation_kind='user', confirmation_source='подтверждено оператором')
        payload['enrichment']['company'].update(name='ООО Ромашка', inn=INN)
        payload['enrichment']['dadata_assessment']['identity_snapshot'].update(name='ООО Ромашка', inn=INN)
        def provenance(field, value):
            start = text_body.index(value)
            return {'assertion_id': str(uuid4()), 'field': field, 'value': value, 'item_id': None,
                'source': {'type': 'message', 'reference_id': reg['source_version_id'], 'quote': value, 'start': start,
                           'end': start + len(value), 'page': None, 'region': None, 'decision_id': None, 'scope': [], 'decided_at': None}}
        for field, value in (('company.name', 'ООО Ромашка'), ('company.inn', INN), ('bank.bik', bank['bik']), ('bank.account', bank['account'])):
            payload['card']['provenance'].append(provenance(field, value))
        def with_purpose(base, purpose):
            result = copy.deepcopy(base)
            result['card']['terms']['payment_purpose'] = purpose
            result['card']['provenance'] = [item for item in result['card']['provenance'] if item['field'] != 'terms.payment_purpose']
            result['card']['provenance'].append(provenance('terms.payment_purpose', purpose))
            return result
        def reassign(value):
            value['position_id'] = str(uuid4()); value['enrichment']['position_id'] = value['position_id']
            value['enrichment']['dadata_assessment']['position_id'] = value['position_id']
            return value
        async def confirm(p):
            async with self.sessions.begin() as session:
                return await positions.position_confirm(session, self.root, p, [])
        return payload, with_purpose, reassign, confirm

    async def test_requests_of_one_company_differing_only_in_purpose_are_separate(self):
        payload, with_purpose, reassign, confirm = await self._two_requests()
        first = with_purpose(payload, FIRST)
        created = await confirm(first)
        self.assertEqual(created['outcome'], 'created')

        # Same company, a new position that differs only in the purpose, attached to the company that exists now.
        async with self.sessions() as session:
            revision = await session.scalar(text('SELECT revision FROM companies WHERE id=:id'), {'id': created['company_id']})
        second = reassign(with_purpose(payload, SECOND))
        attached = copy.deepcopy(second)
        attached['enrichment']['company_resolution'] = {'action': 'use_existing', 'existing_company_id': created['company_id'],
            'existing_company_revision': str(revision), 'reason': 'та же компания'}
        attached['card']['company']['existing_id'] = created['company_id']
        attached['card']['company']['expected_version'] = str(revision)

        # Created again as a new company: refused, the company is already there (the operator chooses the existing one).
        with self.assertRaises(positions.PositionConflict) as refused:
            await confirm(second)
        self.assertIn('company already exists', str(refused.exception))

        # Attached to the existing company: a separate request, with its own offer, terms and purpose.
        other = await confirm(attached)
        self.assertEqual(other['outcome'], 'created')
        self.assertEqual(other['company_id'], created['company_id'])
        self.assertNotEqual(other['offer_id'], created['offer_id'])
        self.assertNotEqual(other['term_ids'], created['term_ids'])
        async with self.sessions() as session:
            purposes = []
            for item in (first, attached):
                shown = await positions.position_show(session, {'schema_version': 3, 'installation_namespace': item['installation_namespace'], 'position_id': item['position_id']}, root=self.root)
                purposes.append(shown['position']['card']['terms']['payment_purpose'])
            companies = await session.scalar(text('SELECT count(*) FROM companies'))
            offers = await session.scalar(text('SELECT count(*) FROM offers'))
        self.assertEqual((companies, offers), (1, 2))
        self.assertEqual(purposes, [FIRST, SECOND])

        # Creating a request does not change the company: a company choice made earlier stays valid for the next request.
        async with self.sessions() as session:
            after = await session.scalar(text('SELECT revision FROM companies WHERE id=:id'), {'id': created['company_id']})
        self.assertEqual(after, revision)
        third = reassign(with_purpose(payload, 'Оплата по Договору оказания услуг'))
        third['enrichment']['company_resolution'] = copy.deepcopy(attached['enrichment']['company_resolution'])
        third['card']['company']['existing_id'] = created['company_id']
        third['card']['company']['expected_version'] = str(revision)
        self.assertEqual((await confirm(third))['company_id'], created['company_id'])

        # The repeat checks work by position, not by content: the same request again is «existing»,
        # the same position with another purpose is a conflict, the second request again is «existing».
        self.assertEqual((await confirm(first))['outcome'], 'existing')
        with self.assertRaises(positions.PositionConflict):
            await confirm(with_purpose(first, SECOND))
        self.assertEqual((await confirm(attached))['outcome'], 'existing')

    async def test_identical_request_with_a_new_position_id_is_a_new_request(self):
        payload, with_purpose, reassign, confirm = await self._two_requests()
        first = with_purpose(payload, FIRST)
        created = await confirm(first)
        async with self.sessions() as session:
            revision = await session.scalar(text('SELECT revision FROM companies WHERE id=:id'), {'id': created['company_id']})
        copy_of_first = reassign(copy.deepcopy(first))
        copy_of_first['enrichment']['company_resolution'] = {'action': 'use_existing', 'existing_company_id': created['company_id'],
            'existing_company_revision': str(revision), 'reason': 'та же компания'}
        copy_of_first['card']['company']['existing_id'] = created['company_id']
        copy_of_first['card']['company']['expected_version'] = str(revision)
        again = await confirm(copy_of_first)
        # The server does not compare contents: a fully identical request under another position id is created.
        self.assertEqual(again['outcome'], 'created')
        self.assertNotEqual(again['offer_id'], created['offer_id'])

    async def test_second_create_with_an_unverified_inn_makes_a_second_company(self):
        """The server refuses a second «create» only for a verified INN; the analysis app sends unverified ones,
        so it checks for an existing company itself before writing (SubmissionService._company_taken)."""
        payload, with_purpose, reassign, confirm = await self._two_requests()
        payload['card']['company'].update(inn_status='unverified', confirmation_kind=None, confirmation_source=None)
        await confirm(with_purpose(payload, FIRST))
        await confirm(reassign(with_purpose(payload, SECOND)))
        async with self.sessions() as session:
            self.assertEqual(await session.scalar(text('SELECT count(*) FROM companies')), 2)
