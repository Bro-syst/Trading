"""The saved reason of a failed run and the model's answer are readable by the operator."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

from local_analysis.app import create_app
from tests.local_analysis.test_http import call

ORIGIN = 'http://127.0.0.1:8769'


class FailureRouteTest(unittest.TestCase):
    def test_latest_failure_of_the_run_is_returned(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'archive' / '_события').mkdir(parents=True)
            app = create_app(root / 'archive', root / 'state.sqlite', namespace=str(uuid4()), password='synthetic', origin=ORIGIN)
            task = str(uuid4())
            with app.state.store.transaction() as db:
                db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)', (task, 'chat', 'r0', 'needs_review', json.dumps({'id': task, 'revision': 'r0'})))
                for run, detail in (('run-1', 'старая причина'), ('run-2', 'причина'), ('run-2', 'позднейшая причина')):
                    db.execute('INSERT INTO events(task_id,kind,data) VALUES (?,?,?)', (task, 'analysis_failure', json.dumps(
                        {'run_id': run, 'code': 'internal_error', 'detail': detail, 'http_status': 200, 'content': '{"reply":"ок"}', 'at': 'now'})))

            async def scenario():
                _, headers, _ = await call(app, 'POST', '/local/v1/login', {'password': 'synthetic'}, [('origin', ORIGIN)])
                auth = [('cookie', headers[b'set-cookie'].decode().split(';')[0])]
                status, _, body = await call(app, 'GET', f'/local/v1/tasks/{task}/analysis-failure/run-2', headers=auth)
                self.assertEqual(status, 200)
                self.assertEqual((body['failure']['detail'], body['failure']['content'], body['failure']['http_status']),
                                 ('позднейшая причина', '{"reply":"ок"}', 200))
                _, _, body = await call(app, 'GET', f'/local/v1/tasks/{task}/analysis-failure/other', headers=auth)
                self.assertIsNone(body['failure'])
                status, _, _ = await call(app, 'GET', f'/local/v1/tasks/{uuid4()}/analysis-failure/run-2', headers=auth)
                self.assertEqual(status, 404)
                status, _, _ = await call(app, 'GET', f'/local/v1/tasks/{task}/analysis-failure/run-2')
                self.assertEqual(status, 401)
            asyncio.run(scenario())


if __name__ == '__main__':
    unittest.main()
