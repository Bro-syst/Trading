"""Pure deal transition rules; callers persist state and history atomically.

The caller must lock the deal and check its version before applying a transition.
"""
from copy import deepcopy

OPEN = frozenset(('created', 'under_review', 'in_progress', 'paid'))
CLOSED = frozenset(('completed', 'cancelled'))
EMPTY_ACTION = {'text': None, 'due_date': None, 'party': None}


class InvalidTransition(ValueError):
    """The command is incompatible with the current deal state."""


def transition(state, command, reason, confirmed, at, *, previous_cancel_status=None,
               corrected_event_id=None):
    """Return the new state, history kind and correction reference.

    Event lookup is deliberately left to the transaction-owning caller: it must
    identify the current, uncorrected transition while holding the deal lock.
    """
    if not isinstance(confirmed, bool) or not (reason is None or isinstance(reason, str)):
        raise ValueError('Invalid transition arguments')
    reason = reason if reason and reason.strip() else None
    result = deepcopy(state)
    status = state['status']
    if state['archived']:
        if command != 'unarchive':
            raise InvalidTransition()
        result['archived'] = False
        return result, 'unarchived', None
    if command == 'unarchive':
        raise InvalidTransition()
    if command == 'archive':
        if status in OPEN and not confirmed:
            raise InvalidTransition()
        result['archived'] = True
        return result, 'archived', None
    forward = {'review': ('created', 'under_review'),
               'execute': ('under_review', 'in_progress'),
               'mark_paid': ('in_progress', 'paid'),
               'complete': ('paid', 'completed')}
    if command in forward:
        expected, target = forward[command]
        if status != expected or (command == 'complete' and not confirmed):
            raise InvalidTransition()
        result['status'] = target
        if command == 'mark_paid':
            result['paid_at'] = at
        if command == 'complete':
            result['closed_at'] = at
            result['next_action'] = dict(EMPTY_ACTION)
        return result, 'transitioned', None
    if command == 'cancel':
        if status not in ('created', 'under_review', 'in_progress') or not confirmed:
            raise InvalidTransition()
        result.update(status='cancelled', closed_at=at, next_action=dict(EMPTY_ACTION))
        return result, 'cancelled', None
    if command == 'restore_cancelled':
        if status != 'cancelled' or not reason or previous_cancel_status not in ('created', 'under_review', 'in_progress'):
            raise InvalidTransition()
        result.update(status=previous_cancel_status, closed_at=None)
        return result, 'restored', None
    corrections = {'correct_completed': ('completed', 'paid'), 'correct_paid': ('paid', 'in_progress')}
    if command in corrections:
        expected, target = corrections[command]
        if status != expected or not confirmed or not reason or not corrected_event_id:
            raise InvalidTransition()
        result['status'] = target
        result['closed_at' if command == 'correct_completed' else 'paid_at'] = None
        return result, 'corrected', corrected_event_id
    raise InvalidTransition()
