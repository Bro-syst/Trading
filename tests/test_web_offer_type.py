"""Operator type corrections keep source, invoice and concurrency checks."""
from contextlib import closing
import unittest
import test_invoice_independent as fixtures
import web_core as core
from web_offer_types import change_offer_type


class WebOfferType(unittest.TestCase):
    setUp = fixtures.InvoiceIndependent.setUp
    cli = fixtures.InvoiceIndependent.cli
    snapshot = fixtures.InvoiceIndependent.snapshot
    message = fixtures.InvoiceIndependent.message
    company_offer = fixtures.InvoiceIndependent.company_offer
    invoice = fixtures.InvoiceIndependent.invoice

    def item(self, db, term):
        return next(x for x in core.search(db, self.root, {'date': fixtures.DAY})['items'] if x['term_id'] == term)

    def test_change_both_ways_preserves_invoice_and_source(self):
        _, created = self.company_offer(self.a, self.cid)
        term = created['term_ids'][0]
        with closing(core.connect(self.root)) as db:
            db.execute('BEGIN IMMEDIATE')
            before = self.item(db, term)
            first = change_offer_type(db, self.root, term, {'date': fixtures.DAY, 'version': before['version'], 'offer_type': 'invoice'})['item']
            self.assertEqual(first['offer_type'], 'invoice')
            invoice_id = first['invoice']['id']
            self.assertEqual(first['message_id'], before['message_id'])
            with self.assertRaises(ValueError):
                change_offer_type(db, self.root, term, {'date': fixtures.DAY, 'version': before['version'], 'offer_type': 'company'})
            final = change_offer_type(db, self.root, term, {'date': fixtures.DAY, 'version': first['version'], 'offer_type': 'company'})['item']
            self.assertEqual(final['offer_type'], 'company')
            self.assertIsNotNone(db.execute('SELECT id FROM invoices WHERE id=?', (invoice_id,)).fetchone())
            self.assertEqual(final['message_id'], before['message_id'])
            restored = change_offer_type(db, self.root, term, {'date': fixtures.DAY, 'version': final['version'], 'offer_type': 'invoice'})['item']
            self.assertEqual(restored['invoice']['id'], invoice_id)
            db.rollback()
