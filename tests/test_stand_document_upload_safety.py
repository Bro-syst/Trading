"""Registered attachments remain scoped and preserve the prepared card text."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, Mock, patch

import platform_pg_document_upload as uploads


class DocumentUploadSafety(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name).resolve()
        self.session = AsyncMock()
        self.session.in_transaction = Mock(return_value=True)
        self.payload = {
            'date': '2026-11-24',
            'version': 'before',
            'files': [{'name': 'invoice.txt', 'data': 'aW52b2ljZQ=='}],
        }
        self.card = {
            'term_id': 7, 'company_id': 3, 'message_id': 5, 'source_chat_id': 2,
            'version': 'before', 'invoice': {'id': 11}, 'unknown': ['invoice_review'],
            'documents': [], 'company_documents': [],
            'public_text': {'revision': 21, 'text': 'Prepared', 'stale': False},
        }

    async def test_stale_card_error_takes_precedence_over_invalid_attachment(self):
        bad = {**self.payload, 'files': [{'name': 'invoice.txt', 'data': '!'}]}
        for card, message in [(None, 'Данные изменились'), (self.card, 'Неверное содержимое')]:
            with self.subTest(active=bool(card)), \
                 patch.object(uploads.platform_pg_card_edit, '_lock_card', return_value=3), \
                 patch.object(uploads.platform_pg_card_edit, '_current_card', return_value=card):
                with self.assertRaisesRegex(ValueError, message):
                    await uploads.upload(self.session, self.root, 7, bad, [])
        self.session.execute.assert_not_awaited()
        self.assertFalse(list(self.root.iterdir()))

    async def test_upload_rejects_invoice_owned_by_another_company(self):
        company, dates = Mock(), Mock()
        company.mappings.return_value.one.return_value = {'inn': None, 'inn_status': 'unverified'}
        dates.scalars.return_value.all.return_value = []
        self.session.execute.side_effect = [company, dates]
        self.session.scalar.return_value = None
        with patch.object(uploads.platform_pg_card_edit, '_lock_card', return_value=3), \
             patch.object(uploads.platform_pg_card_edit, '_current_card', return_value=self.card):
            with self.assertRaisesRegex(ValueError, 'another company'):
                await uploads.upload(self.session, self.root, 7, self.payload, [])
        self.assertFalse(list(self.root.iterdir()))

    async def test_invoice_upload_preserves_text_when_only_document_changes(self):
        company, dates, state, linked = Mock(), Mock(), Mock(), Mock()
        company.mappings.return_value.one.return_value = {'inn': '1234567890', 'inn_status': 'verified'}
        dates.scalars.return_value.all.return_value = [self.payload['date']]
        state.mappings.return_value.one.return_value = {
            'message_row': json.dumps({'id': 5}), 'term_row': json.dumps({'id': 7}),
            'classification_event': 2,
        }
        linked.all.return_value = [(1, 5, 'invoice import')]
        self.session.scalar.side_effect = [1, 42]
        self.session.execute.side_effect = [company, dates, linked, state, Mock(), linked, state]
        other = {**self.card, 'term_id': 9, 'company_id': 14}
        new = {**self.card, 'version': 'after', 'documents': [{'id': 42}], 'unknown': []}
        saved = []
        with patch.object(uploads.platform_pg_card_edit, '_lock_card', return_value=3), \
             patch.object(uploads.platform_pg_card_edit, '_current_card', side_effect=[self.card, new]), \
             patch.object(uploads.platform_pg_card_edit, '_history') as history, \
             patch.object(uploads.platform_pg_card_search, 'search',
                          side_effect=[{'items': [self.card, other]}, {'items': [new, other]}]), \
             patch.object(uploads.platform_pg_invoices, 'invoice_issues', return_value=[]), \
             patch.object(uploads.platform_pg_risks, 'reasons', return_value={7: []}):
            result = await uploads.upload(self.session, self.root, 7, self.payload, saved)
        self.assertEqual(result['version'], 'after')
        self.assertEqual(result['documents'], [{'document_id': 42, 'path': saved[0], 'status': 'unverified'}])
        self.assertEqual((self.root / saved[0]).read_bytes(), b'invoice')
        self.assertEqual(self.session.scalar.await_args.args[1]['digest'], hashlib.sha256(b'invoice').hexdigest())
        self.assertEqual(history.await_args.args[1:4], ('public_text', 7, 'save'))
        self.assertEqual(history.await_args.args[4], {
            'version': 'after', 'text': 'Prepared', 'reason': 'document_upload',
            'previous_revision': 21, 'document_ids': [42],
        })
