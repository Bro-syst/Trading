"""Exact source hash boundary checks without WAHA or user data."""
import hashlib
import unittest

import platform_pg_wa_events as events


def wrap(fragment):
    return b'{"command":"wa-source-event-register-v2","payload":{"event":{"raw_event":' + fragment + b'}}}'


class WACanonicalBoundary(unittest.TestCase):
    def test_exact_decimal_and_unicode_match_profile(self):
        fragment = '{"z":1.234567890123456789,"a":"кириллица","n":9007199254740993}'.encode()
        expected = hashlib.sha256(events._canonical.canonical(fragment, webhook=True)).hexdigest()
        self.assertEqual(events._event_hash(wrap(fragment)), expected)
        self.assertEqual(events._raw_event_fragment(wrap(fragment).decode()), fragment)

    def test_raw_depth_bound_applies_to_event_not_envelope(self):
        accepted = b'{"a":' * 63 + b'0' + b'}' * 63
        self.assertEqual(events._event_hash(wrap(accepted)), hashlib.sha256(events._canonical.canonical(accepted, webhook=True)).hexdigest())
        rejected = b'{"a":' * 64 + b'0' + b'}' * 64
        with self.assertRaises(ValueError):
            events._event_hash(wrap(rejected))

    def test_rejects_duplicate_surrogate_and_expansion(self):
        for fragment in (b'{"a":1,"a":2}', b'{"x":"\\ud800"}', b'{"n":1e4097}'):
            with self.subTest(fragment=fragment), self.assertRaises(ValueError):
                events._event_hash(wrap(fragment))
