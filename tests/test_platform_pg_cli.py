"""JSON error contract for the local PostgreSQL command line."""
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import tempfile
import unittest
from unittest.mock import patch


@unittest.skipUnless(all(importlib.util.find_spec(name) for name in ('asyncpg', 'sqlalchemy', 'fastapi')),
                     'requires PostgreSQL platform dependencies')
class PostgreSQLCLIErrors(unittest.TestCase):
    def test_driver_rejection_is_json_without_connection_details(self):
        from asyncpg import InvalidAuthorizationSpecificationError
        import platform_pg_cli

        output, error_output = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as root, \
             patch('platform_database.database_url', return_value=object()), \
             patch('platform_database.create_database',
                   side_effect=InvalidAuthorizationSpecificationError('synthetic-private-role')), \
             patch('sys.stdin', io.StringIO('{}')), redirect_stdout(output), redirect_stderr(error_output):
            result = platform_pg_cli.main(['--root', root, 'status'])
        self.assertEqual(result, 1)
        self.assertEqual(json.loads(output.getvalue()), {
            'ok': False, 'error': 'Ошибка PostgreSQL', 'code': 'InvalidAuthorizationSpecificationError',
        })
        self.assertEqual(error_output.getvalue(), '')
