"""Card edits used when preparing Telegram text preserve review and provenance."""
import unittest
from unittest.mock import AsyncMock, patch

import platform_pg_card_edit as cards


class CardEditSafety(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.session = AsyncMock()
        self.item = {
            'term_id': 7, 'date': '2026-11-23', 'version': 'v1',
            'message_id': 3, 'company_id': 5,
            'terms': {'rate': '10', 'rate_unit': '%'},
            'client_fields': {'subject': 'original'},
            'public_text': {'revision': None, 'stale': False},
            'client_comment': {'revision': 9, 'text': 'old'},
        }

    async def test_source_rate_cannot_change_after_sending(self):
        self.session.scalar.return_value = 1
        with self.assertRaisesRegex(ValueError, 'ранее отправленного'):
            await cards._edit_source_rate(self.session, None, self.item, '11')
        self.session.execute.assert_not_awaited()

    async def test_source_rate_noop_does_not_touch_database(self):
        result = await cards._edit_source_rate(self.session, None, self.item, '10')
        self.assertIs(result, self.item)
        self.session.scalar.assert_not_awaited()
        self.session.execute.assert_not_awaited()

    async def test_changed_rate_records_before_after_and_refreshes_card(self):
        self.session.scalar.return_value = None
        updated = {**self.item, 'version': 'v2'}
        with patch.object(cards, '_history', new_callable=AsyncMock) as history, \
             patch.object(cards, '_current_card', new_callable=AsyncMock, return_value=updated) as current:
            result = await cards._edit_source_rate(self.session, None, self.item, '11,5')
        self.assertIs(result, updated)
        args = history.await_args.args
        self.assertEqual(args[1:4], ('term', 7, 'source_rate_edit'))
        self.assertEqual(args[4]['before']['rate'], '10')
        self.assertEqual(args[4]['after']['rate'], '11.5')
        current.assert_awaited_once_with(self.session, None, '2026-11-23', 7)

    async def test_comment_clear_preserves_previous_revision(self):
        refreshed = {**self.item, 'client_comment': {'text': '', 'revision': 10}}
        with patch.object(cards, '_history', new_callable=AsyncMock) as history, \
             patch.object(cards, '_current_card', new_callable=AsyncMock, return_value=refreshed):
            result = await cards._edit_comment(self.session, None, self.item, '   ')
        self.assertEqual(result['client_comment'], {'text': '', 'revision': 10})
        self.assertEqual(history.await_args.args[1:4], ('client_comment', 7, 'save'))
        self.assertEqual(history.await_args.args[4]['previous_revision'], 9)
        self.assertEqual(history.await_args.args[4]['text'], '')

    async def test_invalid_comment_and_review_never_record_history(self):
        with patch.object(cards, '_history', new_callable=AsyncMock) as history:
            with self.assertRaises(ValueError):
                await cards._edit_comment(self.session, None, self.item, 'x' * 20001)
            with self.assertRaises(ValueError):
                await cards._edit_review(self.session, None, self.item, 'true')
        history.assert_not_awaited()

    async def test_review_revoke_records_current_state(self):
        with patch.object(cards, '_history', new_callable=AsyncMock) as history, \
             patch.object(cards, '_current_card', new_callable=AsyncMock, return_value=self.item):
            await cards._edit_review(self.session, None, self.item, False)
        self.assertEqual(history.await_args.args[1:4], ('offer_review', 7, 'revoke'))
        self.assertEqual(history.await_args.args[4]['state_hash'], 'v1')
        self.assertIs(history.await_args.args[4]['accepted'], False)

    async def test_markup_requires_source_rate_and_value(self):
        no_rate = {**self.item, 'terms': {}}
        with self.assertRaisesRegex(ValueError, 'наценку'):
            await cards._edit_markup(self.session, None, self.item, '  ')
        with self.assertRaisesRegex(ValueError, 'ставка источника'):
            await cards._edit_markup(self.session, None, no_rate, '1')
        self.session.execute.assert_not_awaited()
        self.session.scalar.assert_not_awaited()

    async def test_lock_card_rejects_s1_position_and_out_of_range(self):
        self.session.scalar.side_effect = [5, 7, 1]
        with patch.object(cards, 'wa_schema', AsyncMock(return_value=False)), \
             self.assertRaises(cards.UnsupportedPositionVersion):
            await cards._lock_card(self.session, 7)
        self.assertEqual(self.session.scalar.await_count, 3)
        self.session.scalar.reset_mock()
        self.assertIsNone(await cards._lock_card(self.session, 2**63))
        self.session.scalar.assert_not_awaited()

    async def test_save_public_text_checks_revision_and_audits(self):
        self.session.in_transaction = lambda: True
        self.session.scalar.return_value = 'synthetic source'
        item = {**self.item, 'public_text': {'revision': None, 'text': 'old'}}
        payload = {'date': item['date'], 'version': 'v1', 'revision': None, 'text': 'new'}
        with patch.object(cards, '_lock_card', new_callable=AsyncMock, return_value=5), \
             patch.object(cards, '_current_card', new_callable=AsyncMock, return_value=item), \
             patch.object(cards, '_history', new_callable=AsyncMock) as history, \
             patch.object(cards.platform_pg_card_search, 'public_text', new_callable=AsyncMock, return_value={'text': 'new', 'revision': 12}):
            result = await cards.save_public_text(self.session, None, 7, payload)
            self.assertEqual(result, {'term_id': 7, 'version': 'v1', 'text': 'new', 'revision': 12})
            self.assertEqual(history.await_args.args[4], {'version': 'v1', 'text': 'new'})
            history.reset_mock()
            with self.assertRaisesRegex(ValueError, 'Текст изменился'):
                await cards.save_public_text(self.session, None, 7, {**payload, 'revision': 4})
            history.assert_not_awaited()

    async def test_withdraw_and_reopen_check_revisions_and_log(self):
        self.session.in_transaction = lambda: True
        item = {**self.item, 'operator_review': {'revision': 2}}
        payload = {'date': item['date'], 'version': 'v1', 'action': 'withdraw', 'reason': 'reviewed',
                   'public_revision': None, 'comment_revision': 9, 'review_revision': 2}
        with patch.object(cards, '_lock_card', new_callable=AsyncMock, return_value=5), \
             patch.object(cards, '_current_card', new_callable=AsyncMock, return_value=item), \
             patch.object(cards, '_history', new_callable=AsyncMock) as history:
            result = await cards.offer_lifecycle(self.session, None, 7, payload)
            self.assertEqual(result, {'active': False, 'term_id': 7})
            self.assertEqual(history.await_args.args[1:4], ('term', 7, 'withdraw'))
            history.reset_mock()
            with self.assertRaisesRegex(ValueError, 'Карточка изменилась'):
                await cards.offer_lifecycle(self.session, None, 7, {**payload, 'comment_revision': 3})
            history.assert_not_awaited()
        reopen = {**payload, 'action': 'reopen', 'public_revision': None, 'comment_revision': None, 'review_revision': None}
        with patch.object(cards, '_lock_card', new_callable=AsyncMock, return_value=5), \
             patch.object(cards.platform_pg_lifecycle, 'withdrawn_offers', new_callable=AsyncMock, return_value={'items': [{'term_id': 7, 'version': 'v1', 'reopenable': False}]}), \
             patch.object(cards, '_history', new_callable=AsyncMock) as history:
            with self.assertRaisesRegex(ValueError, 'cannot be reopened'):
                await cards.offer_lifecycle(self.session, None, 7, reopen)
            history.assert_not_awaited()

    async def test_field_edit_revises_fresh_public_text_and_keeps_history(self):
        item = {**self.item, 'public_text': {'revision': 3, 'stale': False}}
        updated = {**item, 'version': 'v2', 'client_fields': {'subject': 'new'}}
        final = {**updated, 'public_text': {'revision': 4, 'stale': False}}
        self.session.scalar.return_value = 'synthetic source'
        revision = {'version': 'v2', 'text': 'updated', 'previous_revision': 3}
        with patch.object(cards, '_history', new_callable=AsyncMock) as history, \
             patch.object(cards, '_current_card', new_callable=AsyncMock, side_effect=[updated, final]), \
             patch.object(cards, '_public_prior', new_callable=AsyncMock, return_value={}), \
             patch.object(cards.core, 'render_public_projection', side_effect=[('old', {}), ('new', {})]), \
             patch.object(cards.core, 'client_field_text_revision', return_value=revision):
            self.assertEqual(await cards._edit_fields(self.session, None, item, {'subject': 'new'}), final)
        self.assertEqual([call.args[1:4] for call in history.await_args_list], [('client_fields', 7, 'edit'), ('public_text', 7, 'save')])
        self.assertEqual(history.await_args_list[1].args[4], revision)

    async def test_reopen_success_records_user_reason(self):
        self.session.in_transaction = lambda: True
        payload = {'date': '2026-11-23', 'version': 'v1', 'action': 'reopen', 'reason': 'reviewed',
                   'public_revision': None, 'comment_revision': None, 'review_revision': None}
        with patch.object(cards, '_lock_card', new_callable=AsyncMock, return_value=5), \
             patch.object(cards.platform_pg_lifecycle, 'withdrawn_offers', new_callable=AsyncMock, return_value={'items': [{'term_id': 7, 'version': 'v1', 'reopenable': True}]}), \
             patch.object(cards, '_history', new_callable=AsyncMock) as history:
            self.assertEqual(await cards.offer_lifecycle(self.session, None, 7, payload), {'active': True, 'term_id': 7})
            self.assertEqual(history.await_args.args[4], {'reason': 'reviewed', 'source': 'Пользователь веб-кабинета'})
