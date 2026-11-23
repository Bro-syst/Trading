"""Validation helpers for the forthcoming v3 position write path.

These functions are not exposed as commands until the complete transaction exists.
"""
from decimal import Decimal
import re

import web_core

_RATE = re.compile(r'(?:0|[1-9][0-9]{0,5})(?:\.[0-9]{1,6})?\Z')
_MARKUP = re.compile(r'-?(?:0|[1-9][0-9]{0,5})(?:\.[0-9]{1,6})?\Z')
_FINAL = re.compile(r'(?:0|[1-9][0-9]{0,6})(?:\.[0-9]{1,6})?\Z')


def validate_rates(terms):
    """Validate exact decimal syntax and consistency without rounding."""
    if not isinstance(terms, dict):
        raise ValueError('invalid terms')
    for field, pattern in (('source_rate', _RATE), ('markup_pp', _MARKUP), ('final_rate', _FINAL)):
        value = terms.get(field)
        if value is not None and (not isinstance(value, str) or not pattern.fullmatch(value)):
            raise ValueError('invalid ' + field)
    source, markup, final = (terms.get(k) for k in ('source_rate', 'markup_pp', 'final_rate'))
    if source is not None and markup is not None:
        result = Decimal(source) + Decimal(markup)
        if result < 0 or final is None or Decimal(final) != result:
            raise ValueError('inconsistent final_rate')


def validate_bank(bank):
    """Validate format and check key, without asserting ownership."""
    if not isinstance(bank, dict):
        raise ValueError('missing bank')
    actual = web_core.bank_key_status(bank)
    if actual == 'unchecked' or bank.get('check') != actual:
        raise ValueError('missing or inconsistent bank')
    if actual != 'valid':
        decision = bank.get('decision')
        kind = 'mismatch_reviewed' if actual == 'invalid' else 'unsupported_reviewed'
        required = {'kind', 'bik', 'account', 'actor_ref', 'reason', 'source', 'decided_at'}
        if (not isinstance(decision, dict) or set(decision) != required or decision['kind'] != kind
                or decision['bik'] != bank['bik'] or decision['account'] != bank['account']
                or any(not isinstance(decision[k], str) or not decision[k].strip()
                       for k in ('actor_ref', 'reason', 'source', 'decided_at'))):
            raise ValueError('bank decision required')
