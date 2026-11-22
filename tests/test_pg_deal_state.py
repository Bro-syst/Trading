import unittest

from platform_pg_deal_state import InvalidTransition, transition
import platform_pg_deals as deals


class DealTransitions(unittest.TestCase):
    def setUp(self):
        self.state = {'status': 'created', 'archived': False, 'paid_at': None,
                      'closed_at': None, 'next_action': {'text': 'call', 'due_date': '2026-01-01', 'party': 'source'}}

    def apply(self, command, **kwargs):
        self.state, kind, ref = transition(self.state, command, kwargs.pop('reason', None),
                                            kwargs.pop('confirmed', True), 'now', **kwargs)
        return kind, ref

    def test_input_validation(self):
        for value in (True, 0, -1, 9007199254740992):
            with self.subTest(id=value), self.assertRaises(deals.DealError): deals.ident(value)
        for value in ('1e2', '+1', ' 1', '1.1234567', '-1'):
            with self.subTest(amount=value), self.assertRaises(deals.DealError): deals.decimal(value, amount=True)
        for value in ({'text': None, 'due_date': '2026-02-30', 'party': None},
                      {'text': None, 'due_date': None, 'party': 'other'}, {'text': None}):
            with self.subTest(action=value), self.assertRaises(deals.DealError): deals.action(value)
        with self.assertRaises(deals.DealError): deals.fields({'unknown': None}, partial=True)
        self.assertEqual(deals.action(None), {'text':None, 'due_date':None, 'party':None})
        self.assertEqual(deals.string('  ', 5), None)

    def test_forward_corrections_and_repeat(self):
        for command in ('review', 'execute', 'mark_paid', 'complete'):
            self.apply(command)
        self.assertEqual(self.state['paid_at'], 'now')
        self.assertEqual(self.state['closed_at'], 'now')
        self.assertIsNone(self.state['next_action']['text'])
        self.assertEqual(self.apply('correct_completed', reason='error', corrected_event_id=2), ('corrected', 2))
        self.assertEqual(self.state['paid_at'], 'now')
        self.assertIsNone(self.state['closed_at'])
        self.apply('correct_paid', reason='error', corrected_event_id=1)
        self.assertIsNone(self.state['paid_at'])
        self.apply('mark_paid')
        self.assertEqual(self.state['status'], 'paid')

    def test_cancel_restore_archive(self):
        action = self.state['next_action'].copy()
        self.apply('cancel')
        self.assertIsNone(self.state['next_action']['text'])
        self.apply('archive')
        with self.assertRaises(InvalidTransition):
            self.apply('restore_cancelled', reason='error', previous_cancel_status='created')
        self.apply('unarchive')
        self.apply('restore_cancelled', reason='error', previous_cancel_status='created')
        self.assertIsNone(self.state['next_action']['text'])
        self.assertEqual(action['text'], 'call')

    def test_invalid_commands_and_confirmation(self):
        for command in ('execute', 'mark_paid', 'complete', 'restore_cancelled', 'correct_paid', 'unarchive', 'unknown'):
            with self.subTest(command=command), self.assertRaises(InvalidTransition):
                self.apply(command)
        for command in ('archive', 'cancel'):
            with self.subTest(command=command), self.assertRaises(InvalidTransition):
                self.apply(command, confirmed=False)
        self.apply('review')
        self.apply('execute')
        self.apply('mark_paid')
        for kwargs in ({'reason': None, 'corrected_event_id': 1}, {'reason': 'x', 'confirmed': False, 'corrected_event_id': 1}, {'reason': 'x'}):
            with self.subTest(kwargs=kwargs), self.assertRaises(InvalidTransition):
                self.apply('correct_paid', **kwargs)
        with self.assertRaises(InvalidTransition):
            self.apply('cancel')
