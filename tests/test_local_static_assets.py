"""Every script and style the page loads is served: a module missing from the whitelist leaves the page blank."""
import asyncio
import re
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

from local_analysis.app import create_app

STATIC = Path(__file__).resolve().parent.parent / 'local_analysis' / 'static'


async def get(app, path):
    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': 'GET', 'scheme': 'http',
             'path': path, 'raw_path': path.encode(), 'query_string': b'', 'headers': [(b'host', b'127.0.0.1:8769')],
             'client': ('127.0.0.1', 1234), 'server': ('127.0.0.1', 8769), 'root_path': ''}
    sent = []
    async def receive():
        return {'type': 'http.request', 'body': b'', 'more_body': False}
    async def send(message):
        sent.append(message)
    await app(scope, receive, send)
    return next(item for item in sent if item['type'] == 'http.response.start')['status']


class StaticAssetsTest(unittest.TestCase):
    def test_every_static_file_and_import_is_served(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'archive' / '_события').mkdir(parents=True)
            app = create_app(root / 'archive', root / 'state.sqlite', namespace=str(uuid4()), password='synthetic',
                             origin='http://127.0.0.1:8769')
            files = sorted(path.name for path in STATIC.iterdir() if path.suffix in ('.mjs', '.css', '.svg'))
            self.assertIn('bank-check.mjs', files)
            self.assertIn('icon-close.svg', files)
            # Every relative import of a served module is itself a served file.
            imported = {name for file in files if file.endswith('.mjs')
                        for name in re.findall(r"from '\./([\w.-]+\.mjs)'", (STATIC / file).read_text(encoding='utf-8'))}
            self.assertLessEqual(imported, set(files))

            async def scenario():
                return {name: await get(app, '/assets/' + name) for name in files}
            statuses = asyncio.run(scenario())
        self.assertEqual({name: status for name, status in statuses.items() if status != 200}, {})


if __name__ == '__main__':
    unittest.main()
