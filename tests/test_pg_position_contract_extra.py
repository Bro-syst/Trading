"""Additional contract checks for position evidence and source relationships."""
import copy
import json
import unittest
from uuid import uuid4

import platform_pg_positions as positions


class PositionEvidenceContract(unittest.TestCase):
    def setUp(self):
        self.position, self.source, self.attachment = (str(uuid4()) for _ in range(3))
        self.first, self.second = str(uuid4()), str(uuid4())

    def decision(self, identifier, subject, previous=None):
        return {'decision_id': identifier, 'position_id': self.position,
                'supersedes': previous, 'subject': subject}

    def test_decision_graph_rejects_foreign_duplicate_branch_and_wrong_subject(self):
        subject = {'type': 'source_link', 'source_version_id': self.source,
                   'role': 'primary', 'outcome': 'confirm'}
        root = self.decision(self.first, subject)
        branch = self.decision(self.second, subject, self.first)
        invalid_sets = [
            [root, copy.deepcopy(root)],
            [root, {**branch, 'position_id': str(uuid4())}],
            [root, branch, self.decision(str(uuid4()), subject, self.first)],
            [root, self.decision(self.second, {**subject, 'source_version_id': str(uuid4())}, self.first)],
            [self.decision(self.first, subject, self.second), self.decision(self.second, subject, self.first)],
        ]
        for decisions in invalid_sets:
            with self.subTest(decisions=decisions), self.assertRaises(ValueError):
                positions.validate_decision_graph(self.position, decisions)

    def test_document_decision_must_be_current_and_match_role_and_hash(self):
        subject = {'type': 'document_link', 'source_version_id': self.source,
                   'attachment_version_id': self.attachment, 'role': 'company',
                   'outcome': 'confirm', 'sha256': 'a' * 64}
        heads = positions.validate_decision_graph(self.position, [self.decision(self.first, subject)])
        source = {'source_version_id': self.source, 'basis': 'telegram', 'decision_id': None}
        document = {'source_version_id': self.source, 'attachment_version_id': self.attachment,
                    'basis': 'user', 'decision_id': self.first, 'role': 'company', 'sha256': 'a' * 64}
        positions.validate_user_links([source], [document], heads)
        for change in ({'sha256': 'b' * 64}, {'role': 'invoice'}, {'decision_id': self.second},
                       {'decision_id': None}, {'basis': 'telegram'}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                positions.validate_user_links([source], [{**document, **change}], heads)
        with self.assertRaises(ValueError):
            positions.validate_user_links([], [document], heads)
        with self.assertRaises(ValueError):
            positions.validate_user_links([source, source], [], heads)
        with self.assertRaises(ValueError):
            positions.validate_user_links([source], [document, document], heads)

    def test_selected_evidence_fields_and_decimal_comparison(self):
        item = str(uuid4())
        card = {'company': {'name': 'Example'}, 'bank': {'account': '123'},
                'terms': {'groups': ['oil'], 'amount': '12.00'}, 'invoice': None,
                'group_items': [{'item_id': item, 'value': 'oil'}]}
        self.assertEqual(positions._selected(card, 'name', None), ('company.name', 'Example'))
        self.assertEqual(positions._selected(card, 'terms.groups', item.upper()), ('terms.groups', 'oil'))
        self.assertEqual(positions._selected(card, 'terms.groups', str(uuid4())), ('terms.groups', None))
        self.assertTrue(positions._equal_field('terms.amount', '12.0', '12.00'))
        self.assertFalse(positions._equal_field('company.name', 'Example', 'Other'))
        for field, identifier in [('company.unknown', None), ('invoice.number', None),
                                  ('company.name', item), ('a.b.c', None), ('unknown', None)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                positions._selected(card, field, identifier)
        card['bank']['name'] = 'Duplicate'
        with self.assertRaises(ValueError): positions._selected(card, 'name', None)

    def test_telegram_relationship_requires_same_observation_album_or_reference(self):
        def record(chat, message, album=None, replies=(), forward=None):
            return {'original_request': json.dumps({'payload': {
                'observation': {'telegram_chat_id': chat, 'message_id': message},
                'event': {'relations': {'album_id': album, 'replies': list(replies), 'forward': forward}}}})}
        a = record('-1', '10', album='album')
        self.assertTrue(positions._telegram_related(a, record('-1', '10')))
        self.assertTrue(positions._telegram_related(a, record('-1', '11', album='album')))
        self.assertFalse(positions._telegram_related(a, record('-2', '11', album='album')))
        self.assertTrue(positions._telegram_related(a, record('-2', '11', replies=[{'telegram_chat_id': '-1', 'message_id': '10'}])))
        self.assertTrue(positions._telegram_related(a, record('-2', '11', forward={'telegram_chat_id': '-1', 'message_id': '10'})))
        self.assertFalse(positions._telegram_related(a, record('-2', '11')))

class PositionShowSafety(unittest.IsolatedAsyncioTestCase):
    async def test_document_availability_and_assessment_freshness(self):
        import hashlib
        import tempfile
        from pathlib import Path
        from unittest.mock import AsyncMock, MagicMock

        identity = {'schema_version': 3, 'installation_namespace': str(uuid4()), 'position_id': str(uuid4())}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            (root / 'available.pdf').write_bytes(b'synthetic')
            (root / 'corrupt.pdf').write_bytes(b'changed')
            documents = [{'document_id': n} for n in range(4)]
            snapshot = {'documents': documents, 'enrichment': {'dadata_assessment': {'status': 'synthetic'}}}
            position = {'snapshot': json.dumps(snapshot), 'creation_fingerprint': 'fingerprint', 'revision': 2,
                        'contract_version': 3, 'company_revision': 1, 'current_company_revision': 2}
            digest = hashlib.sha256(b'synthetic').hexdigest()
            records = [None, {'path': 'available.pdf', 'sha256': digest, 'status': 'registered'},
                       {'path': 'corrupt.pdf', 'sha256': digest, 'status': 'registered'},
                       {'path': '../escape.pdf', 'sha256': digest, 'status': 'registered'}]
            def response(row):
                result = MagicMock(); result.mappings.return_value.one_or_none.return_value = row
                return result
            session = MagicMock(info={})
            session.execute = AsyncMock(side_effect=[response(position)] + [response(x) for x in records])
            result = await positions.position_show(session, identity, root=root)
            self.assertEqual([d['availability'] for d in result['position']['documents']],
                             ['missing', 'available', 'corrupt', 'missing'])
            self.assertEqual(result['position']['enrichment']['assessment_freshness'], 'stale')
            self.assertEqual(result['revision'], '2')
            for company_revision, current, expected in [(1, 1, 'current'), (None, 1, 'unknown')]:
                session.execute = AsyncMock(side_effect=[response({**position, 'snapshot': json.dumps({'documents': [], 'enrichment': {'dadata_assessment': {}}}),
                                                                  'company_revision': company_revision, 'current_company_revision': current})])
                result = await positions.position_show(session, identity, root=root)
                self.assertEqual(result['position']['enrichment']['assessment_freshness'], expected)
            session.execute = AsyncMock(return_value=response(None))
            with self.assertRaises(LookupError): await positions.position_show(session, identity, root=root)

class PositionHistorySafety(unittest.IsolatedAsyncioTestCase):
    async def test_cursor_is_bound_to_position_command_and_page_size(self):
        from unittest.mock import AsyncMock, MagicMock, patch
        identity = {'schema_version': 2, 'installation_namespace': str(uuid4()),
                    'position_id': str(uuid4()), 'cursor': None, 'limit': 1}
        rows = [{'sequence': 1, 'ordinal': 1, 'recorded_at': '2026-01-01T00:00:00Z',
                 'decision': {'decision_id': str(uuid4())}},
                {'sequence': 2, 'ordinal': 1, 'recorded_at': '2026-01-01T00:00:01Z',
                 'decision': {'decision_id': str(uuid4())}}]
        session = MagicMock()
        session.scalar = AsyncMock(side_effect=[1, 2])
        result = MagicMock(); result.mappings.return_value.all.return_value = rows
        session.execute = AsyncMock(return_value=result)
        with patch.dict('os.environ', {'AGENT_API_KEY': 'synthetic-test-key'}):
            page = await positions.position_audit_history(session, 'position-decisions-list', identity)
            self.assertEqual(len(page['items']), 1)
            self.assertIsNotNone(page['next_cursor'])
            for changes, command in [({'position_id': str(uuid4())}, 'position-decisions-list'),
                                     ({'limit': 2}, 'position-decisions-list'),
                                     ({}, 'position-provenance-history')]:
                session.scalar = AsyncMock(return_value=1)
                with self.subTest(changes=changes, command=command), self.assertRaisesRegex(ValueError, 'invalid cursor'):
                    await positions.position_audit_history(session, command, {**identity, 'cursor': page['next_cursor'], **changes})
            session.scalar = AsyncMock(return_value=1)
            result.mappings.return_value.all.return_value = rows[1:]
            last = await positions.position_audit_history(session, 'position-decisions-list', {**identity, 'cursor': page['next_cursor']})
            self.assertIsNone(last['next_cursor'])
            self.assertEqual(last['items'][0]['decision'], rows[1]['decision'])
            params = session.execute.await_args.args[1]
            self.assertEqual((params['after'], params['ordinal'], params['watermark']), (1, 1, 2))

class PositionContentSafety(unittest.TestCase):
    def setUp(self):
        import web_core
        examples = json.loads((positions._SCHEMA_ROOT / 'серверный-api-v3.примеры.json').read_text())
        self.payload = copy.deepcopy(examples[0]['value']['payload'])
        self.source = self.payload['source_links'][0]['source_version_id']
        bank = self.payload['card']['bank']
        bank['account'] = next('407' + '0' * 16 + str(i) for i in range(10)
                               if web_core.bank_key_status({'bik': bank['bik'], 'account': '407' + '0' * 16 + str(i)}) == 'valid')
        text = 'Пример ' + bank['bik'] + ' ' + bank['account']
        self.payload['card']['terms']['subject'] = None
        self.payload['decisions'] = []
        self.payload['card']['provenance'] = []
        for field, value in [('company.name', 'Пример'), ('bank.bik', bank['bik']), ('bank.account', bank['account'])]:
            start = text.index(value)
            self.payload['card']['provenance'].append({'assertion_id': str(uuid4()), 'field': field, 'value': value, 'item_id': None,
                'source': {'type': 'message', 'reference_id': self.source, 'quote': value, 'start': start, 'end': start + len(value),
                           'page': None, 'region': None, 'decision_id': None, 'scope': [], 'decided_at': None}})
        self.texts = {self.source: text}
        self.instance = str(uuid4())

    def test_provenance_requires_exact_current_source_quote_and_complete_coverage(self):
        positions.validate_position_content(self.payload, self.texts, set(), self.instance)
        for mutate, error in [('foreign', 'foreign source'), ('quote', 'invalid source quote'),
                              ('duplicate', 'duplicate assertion'), ('missing', 'incomplete provenance'),
                              ('mismatch', 'evidence does not match card')]:
            payload = copy.deepcopy(self.payload)
            evidence = payload['card']['provenance']
            if mutate == 'foreign': evidence[0]['source']['reference_id'] = str(uuid4())
            if mutate == 'quote': evidence[0]['source']['quote'] = 'wrong'
            if mutate == 'duplicate': evidence[1]['assertion_id'] = evidence[0]['assertion_id']
            if mutate == 'missing': evidence.pop()
            if mutate == 'mismatch': evidence[0]['value'] = 'другое'
            with self.subTest(mutate=mutate), self.assertRaisesRegex(ValueError, error):
                positions.validate_position_content(payload, self.texts, set(), self.instance)
