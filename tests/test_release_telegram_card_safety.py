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
