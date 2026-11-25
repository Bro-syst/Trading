"""A stored «create the company» decision goes stale when the company appears on the server before the request is sent."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from uuid import uuid4

from local_analysis.store import LocalStore
from local_analysis.submission import AgentTarget, DefiniteRejection, UnknownReply
from local_analysis.submission_service import SubmissionService, empty_position

INN = '4826139275'


class StaleCompanyCreateTest(TestCase):
    def run_case(self, action, *, found=False, lookup_fails=False, inn=INN, retry=False, position_exists=False, show_fails=False):
        """Queue one position whose decision is `action` and run the writer; the server search answers `found`."""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = LocalStore(root / 'state.sqlite', SimpleNamespace(root=root, namespace=str(uuid4())))
            target = AgentTarget('https://synthetic.invalid', str(uuid4()), 'a' * 48)
            searches = []
            def checked_query(instance_ref, command, payload):
                searches.append((instance_ref, command, payload))
                if lookup_fails: raise UnknownReply()
                return {'items': [{'company_id': 7}] if found else [], 'next_cursor': None}
            target.checked_query = checked_query
            service = SubmissionService(store, target)
            writes = []
            service.writer.write = lambda *args, **kwargs: writes.append(args) or {'state': 'unknown', 'step': 'step'}
            service._fresh = lambda *args, **kwargs: None
            def show(confirmation):
                if show_fails: raise UnknownReply()
                if position_exists: return {'position': {}}
                raise DefiniteRejection('not_found')
            service.writer._show = show
            template = {'position_id': 'position', 'installation_namespace': str(uuid4()),
                        'card': {'company': {'name': 'ООО Ромашка', 'inn': inn, 'inn_status': 'unverified', 'existing_id': None}},
                        'enrichment': {'company_resolution': {'action': action, 'existing_company_id': None, 'existing_company_revision': None, 'reason': 'выбор'}}}
            with store.transaction() as db:
                db.execute('INSERT INTO approved_snapshots VALUES (?,?,?)', ('snapshot', 'task', json.dumps({'snapshot': {'id': 'snapshot', 'hash': 'h'}})))
                db.execute('INSERT INTO submissions VALUES (?,?,?,?,?,?)', ('submission', 'snapshot', 'partial' if retry else 'queued',
                    json.dumps([{'template': template, 'sources': [], 'files': []}]), json.dumps([empty_position('position')]), 'key'))
                db.execute('INSERT INTO drafts VALUES (?,?,?)', ('task', 'position', json.dumps({'status': 'submitting'})))
                db.execute('INSERT INTO company_resolutions VALUES (?,?,?,?,?)', ('task', 'position', target.instance_ref, '{}', json.dumps({'action': action})))
            service.work('submission', explicit_resume=retry)
            with store.connect() as db:
                submission = db.execute('SELECT state,result FROM submissions').fetchone()
                status = json.loads(db.execute('SELECT data FROM drafts').fetchone()[0])['status']
                decisions = db.execute('SELECT count(*) FROM company_resolutions').fetchone()[0]
            return SimpleNamespace(writes=len(writes), searches=searches, state=submission['state'],
                                   position=json.loads(submission['result'])[0]['state'], draft=status, decisions=decisions)

    def test_create_decision_is_dropped_when_the_company_already_exists(self):
        outcome = self.run_case('create', found=True)
        # Nothing is written: a second company with the same INN would be a duplicate.
        self.assertEqual(outcome.writes, 0)
        self.assertEqual((outcome.state, outcome.position), ('failed', 'rejected'))
        # The draft is editable again and the company is resolved anew at the next send (it then finds the existing one).
        self.assertEqual(outcome.draft, 'needs_review')
        self.assertEqual(outcome.decisions, 0)
        self.assertEqual(outcome.searches[0][1:], ('company-find', {'schema_version': 3, 'inn': INN, 'name': None, 'cursor': None, 'limit': 1}))

    def test_create_decision_stays_when_the_company_is_still_new(self):
        outcome = self.run_case('create', found=False)
        self.assertEqual((outcome.writes, outcome.decisions), (1, 1))

    def test_other_decisions_and_unusable_inn_are_not_searched(self):
        self.assertEqual(self.run_case('use_existing', found=True).searches, [])
        self.assertEqual(self.run_case('create', found=True, inn=None).searches, [])
        self.assertEqual(self.run_case('create', found=True, inn='123').searches, [])
        self.assertEqual(self.run_case('use_existing', found=True).writes, 1)

    def test_a_position_already_on_the_server_is_left_to_the_server(self):
        # The same position written earlier (with its company): the server answers «existing» or a conflict, not the app.
        outcome = self.run_case('create', found=True, position_exists=True)
        self.assertEqual((outcome.writes, outcome.decisions), (1, 1))
        # Whether the position is there is unknown: the send is not refused either.
        outcome = self.run_case('create', found=True, show_fails=True)
        self.assertEqual((outcome.writes, outcome.decisions), (1, 1))

    def test_unavailable_search_does_not_block_the_send(self):
        # The server stays the final guard; an unanswered search is not a reason to refuse.
        outcome = self.run_case('create', lookup_fails=True)
        self.assertEqual((outcome.writes, outcome.decisions), (1, 1))

    def test_resuming_an_interrupted_send_keeps_its_bytes(self):
        outcome = self.run_case('create', found=True, retry=True)
        self.assertEqual((outcome.writes, outcome.searches), (1, []))
