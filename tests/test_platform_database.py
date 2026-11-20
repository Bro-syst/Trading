import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

try:
    import platform_database
except ModuleNotFoundError as exc:
    if exc.name not in {'dotenv', 'sqlalchemy', 'asyncpg'}:
        raise
    platform_database = None


@unittest.skipIf(platform_database is None, 'Установите requirements-platform.txt для тестов PostgreSQL')
class DatabaseConfigurationTests(unittest.TestCase):
    def test_url_from_file_and_percent_encoded_password(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=True):
            env = Path(directory) / '.env'
            env.write_text('DATABASE_URL=postgresql+asyncpg://u:p%2Bq@127.0.0.1:5432/db\n')
            url = platform_database.database_url(env)
            self.assertEqual(url.password, 'p+q')
            self.assertEqual(url.drivername, 'postgresql+asyncpg')

    def test_environment_overrides_file(self):
        with tempfile.TemporaryDirectory() as directory:
            env = Path(directory) / '.env'
            env.write_text('DATABASE_URL=postgresql+asyncpg://u:p@localhost/first\n')
            with patch.dict(os.environ, {'DATABASE_URL': 'postgresql+asyncpg://u:p@localhost/second'}):
                self.assertEqual(platform_database.database_url(env).database, 'second')

    def test_reject_missing_or_wrong_driver_without_exposing_secret(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=True):
            env = Path(directory) / '.env'
            with self.assertRaises(ValueError):
                platform_database.database_url(env)
            env.write_text('DATABASE_URL=postgresql://u:secret@localhost/db\n')
            with self.assertRaises(ValueError) as error:
                platform_database.database_url(env)
            self.assertNotIn('secret', str(error.exception))

    def test_engine_is_lazy_and_async(self):
        url = 'postgresql+asyncpg://u:p@localhost/db'
        engine, sessions = platform_database.create_database(url)
        self.assertEqual(engine.url.drivername, 'postgresql+asyncpg')
        self.assertIsNotNone(sessions)


if __name__ == '__main__':
    unittest.main()
