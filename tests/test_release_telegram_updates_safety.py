"""Isolated checks for legacy decisions that can affect Telegram source cards."""
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from sqlalchemy.exc import IntegrityError

import platform_pg_updates as updates


def rows(*, one=None, all_values=None):
    result = MagicMock()
    result.mappings.return_value.one_or_none.return_value = one
    result.mappings.return_value.one.return_value = one
    result.scalars.return_value.all.return_value = all_values or []
    return result


class UpdateSafety(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.session = AsyncMock()

    async def test_classify_invoice_refuses_another_company_or_existing_send(self):
        p = {'document_id': 8, 'classification': 'invoice', 'invoice_id': 12, 'reason': 'reviewed', 'source': 'operator'}
        with patch.object(updates.platform_pg_documents, 'lock_document', new_callable=AsyncMock, return_value=(5, {'classification': None, 'status': 'verified'})), \
             patch.object(updates.platform_pg_invoices, '_target_invoice_company', new_callable=AsyncMock, return_value=6):
            with self.assertRaisesRegex(ValueError, 'another company'):
                await updates.classify_document(self.session, p)
        self.session.execute.assert_not_awaited()
        self.session.scalar.return_value = True
        with patch.object(updates.platform_pg_documents, 'lock_document', new_callable=AsyncMock, return_value=(5, {'classification': None, 'status': 'verified'})), \
             patch.object(updates.platform_pg_invoices, '_target_invoice_company', new_callable=AsyncMock, return_value=5):
            with self.assertRaisesRegex(ValueError, 'recorded sends'):
                await updates.classify_document(self.session, p)
        self.session.execute.assert_not_awaited()

    async def test_company_identity_invalidates_verified_documents_and_audits(self):
        self.session.execute.side_effect = [rows(one={'id': 5, 'inn': None, 'inn_status': 'missing'}), rows(), rows(all_values=[7, 8]), rows()]
        p = {'company_id': 5, 'inn': '7601001509', 'inn_status': 'verified', 'reason': 'checked', 'confirmation_kind': 'user', 'confirmation_source': 'operator'}
        with patch.object(updates.platform_pg_invoices, '_require_version', new_callable=AsyncMock) as version, \
             patch.object(updates.platform_pg_invoices, '_history', new_callable=AsyncMock) as history:
            result = await updates._company_identity(self.session, p)
        self.assertEqual(result, {'company_id': 5, 'inn': '7601001509', 'inn_status': 'verified'})
        version.assert_awaited_once()
        self.assertEqual([call.args[1:4] for call in history.await_args_list], [('document', 7, 'identity_changed'), ('document', 8, 'identity_changed'), ('company', 5, 'identity_decision')])
        self.assertEqual(self.session.execute.await_args_list[-1].args[1]['ids'], [7, 8])

    async def test_company_unique_inn_conflict_is_safe(self):
        class Duplicate(Exception): sqlstate = '23505'
        self.session.execute.side_effect = [rows(one={'id': 5, 'inn': None, 'inn_status': 'missing'}), IntegrityError('statement', {}, Duplicate())]
        p = {'company_id': 5, 'inn': '7601001509', 'inn_status': 'verified', 'reason': 'checked', 'confirmation_kind': 'user', 'confirmation_source': 'operator'}
        with patch.object(updates.platform_pg_invoices, '_require_version', new_callable=AsyncMock):
            with self.assertRaisesRegex(ValueError, 'already belongs'):
                await updates._company_identity(self.session, p)

    async def test_document_verify_requires_confirmation_matching_inn_and_intact_file(self):
        doc = {'status': 'unverified', 'path': 'fake', 'sha256': 'fake'}
        p = {'document_id': 8, 'status': 'verified', 'reason': 'checked', 'document_inn': '7601001509', 'confirmation_kind': 'user', 'confirmation_source': 'operator'}
        self.session.execute.side_effect = [rows(one={'inn': '7601001509', 'inn_status': 'verified'}), rows()]
        with patch.object(updates.platform_pg_documents, 'lock_document', new_callable=AsyncMock, return_value=(5, doc)), \
             patch.object(updates.platform_pg_invoices, '_require_version', new_callable=AsyncMock), \
             patch.object(updates.platform_pg_invoices, '_history', new_callable=AsyncMock) as history, \
             patch.object(updates.core, 'document_file_intact', return_value=True):
            self.assertEqual(await updates._document_review(self.session, None, p), {'document_id': 8, 'status': 'verified'})
            self.assertEqual(history.await_args.args[4]['before'], 'unverified')
        self.session.execute.reset_mock(side_effect=True)
        self.session.execute.return_value = rows(one={'inn': '7601001509', 'inn_status': 'verified'})
        with patch.object(updates.platform_pg_documents, 'lock_document', new_callable=AsyncMock, return_value=(5, doc)), \
             patch.object(updates.platform_pg_invoices, '_require_version', new_callable=AsyncMock), \
             patch.object(updates.platform_pg_invoices, '_history', new_callable=AsyncMock) as history, \
             patch.object(updates.core, 'document_file_intact', return_value=False):
            with self.assertRaisesRegex(ValueError, 'missing or changed'):
                await updates._document_review(self.session, None, p)
            history.assert_not_awaited()

    async def test_request_reclassification_removes_and_replaces_explicit_links(self):
        self.session.execute.side_effect = [rows(one={'message_id': 1, 'data': '{"kind":"request","term_id":1,"block_id":2}'}), rows()]
        payload = {'request_id': 4, 'kind': 'mention', 'reason': 'reviewed', 'term_id': None, 'block_id': 3}
        with patch('platform_pg_messages._message', new_callable=AsyncMock, return_value={'id': 1}) as message, \
             patch('platform_pg_import._validate_request', new_callable=AsyncMock) as validate, \
             patch.object(updates.platform_pg_invoices, '_require_version', new_callable=AsyncMock), \
             patch.object(updates.platform_pg_invoices, '_history', new_callable=AsyncMock) as history:
            result = await updates._request_classification(self.session, payload)
        self.assertEqual(result['data'], {'kind': 'mention', 'block_id': 3})
        message.assert_awaited_once()
        validate.assert_awaited_once()
        self.assertEqual(history.await_args.args[4]['before']['term_id'], 1)

    async def test_batch_requires_explicit_confirmation_before_any_action(self):
        payload = {'action': 'batch', 'decisions': [{'action': 'company_identity', 'decision_confirmed': True, 'reason': 'checked'},
                                                   {'action': 'withdraw', 'decision_confirmed': False, 'reason': 'checked'}]}
        with patch.object(updates, '_company_identity', new_callable=AsyncMock) as identity:
            with self.assertRaisesRegex(ValueError, 'explicitly confirmed'):
                await updates.update(self.session, None, payload, check_version=False)
            identity.assert_not_awaited()

    async def test_company_identity_rejects_unconfirmed_and_invalid_inn_without_write(self):
        base = {'company_id': 5, 'inn': '7601001509', 'inn_status': 'verified', 'reason': 'checked'}
        with self.assertRaisesRegex(ValueError, 'confirmation'):
            await updates._company_identity(self.session, base, check_version=False)
        self.session.execute.assert_not_awaited()
        self.session.execute.return_value = rows(one={'id': 5, 'inn': None, 'inn_status': 'missing'})
        with patch.object(updates.platform_pg_invoices, '_require_version', new_callable=AsyncMock):
            with self.assertRaisesRegex(ValueError, 'invalid verified INN'):
                await updates._company_identity(self.session, {**base, 'inn': 'bad', 'confirmation_kind': 'user', 'confirmation_source': 'operator'})
        self.assertEqual(self.session.execute.await_count, 1)

    async def test_company_classification_records_prior_document_status(self):
        payload = {'document_id': 8, 'classification': 'company', 'reason': 'reviewed', 'source': 'operator', 'invoice_id': None}
        with patch.object(updates.platform_pg_documents, 'lock_document', new_callable=AsyncMock, return_value=(5, {'classification': None, 'status': 'verified'})), \
             patch.object(updates.platform_pg_invoices, '_history', new_callable=AsyncMock) as history:
            result = await updates.classify_document(self.session, payload)
        self.assertEqual(result['status'], 'verified')
        self.assertEqual(history.await_args.args[4]['previous_status'], 'verified')
        self.assertEqual(self.session.execute.await_count, 1)

    async def test_reopen_refuses_replaced_term_and_records_allowed_reopen(self):
        self.session.execute.return_value = rows(one={'offer_id': 1, 'active': 0})
        payload = {'action': 'reopen', 'term_id': 7, 'reason': 'checked', 'source': 'operator'}
        with patch('platform_pg_card_edit._lock_card', new_callable=AsyncMock, return_value=5), \
             patch.object(updates.platform_pg_invoices, '_require_version', new_callable=AsyncMock), \
             patch.object(updates.platform_pg_invoices, '_history', new_callable=AsyncMock) as history:
            self.session.scalar.return_value = True
            with self.assertRaisesRegex(ValueError, 'replaced term'):
                await updates._lifecycle(self.session, None, payload)
            history.assert_not_awaited()
            self.session.scalar.return_value = False
            self.assertEqual(await updates._lifecycle(self.session, None, payload), {'term_id': 7, 'active': True})
            self.assertEqual(history.await_args.args[4], {'reason': 'checked', 'source': 'operator'})

    async def test_document_mismatched_inn_and_unconfirmed_review_are_rejected(self):
        doc = {'status': 'unverified'}
        p = {'document_id': 8, 'status': 'verified', 'reason': 'checked', 'document_inn': 'other', 'confirmation_kind': 'user', 'confirmation_source': 'operator'}
        self.session.execute.return_value = rows(one={'inn': '7601001509', 'inn_status': 'verified'})
        with patch.object(updates.platform_pg_documents, 'lock_document', new_callable=AsyncMock, return_value=(5, doc)), \
             patch.object(updates.platform_pg_invoices, '_require_version', new_callable=AsyncMock), \
             patch.object(updates.platform_pg_invoices, '_history', new_callable=AsyncMock) as history:
            with self.assertRaisesRegex(ValueError, 'matching verified company INN'):
                await updates._document_review(self.session, None, p)
            with self.assertRaisesRegex(ValueError, 'confirmation'):
                await updates._document_review(self.session, None, {**p, 'confirmation_source': ''}, check_version=False)
            history.assert_not_awaited()
