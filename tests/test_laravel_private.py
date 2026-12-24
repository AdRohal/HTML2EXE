"""What a Laravel app may take along, and how its files get ready for the first start."""
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from h2e import exe_build, launcher, secrets  # noqa: E402
from h2e.backends import registry  # noqa: E402

FILES = {'artisan': 'x', 'composer.json': '{"require": {"laravel/framework": "^13"}}', 'vendor/autoload.php': 'x', 'public/index.php': 'x',
         'database/database.sqlite': 'JANE', 'database/database.sqlite-wal': 'JANE', 'database/migrations/a.php': 'x',
         'storage/app/.gitignore': '*', 'storage/app/public/photo.png': 'JANE', 'storage/framework/sessions/abc': 'JANE',
         'bootstrap/cache/config.php': 'JANE', 'bootstrap/cache/services.php': 'x', '.env': 'APP_KEY=base64:secretsecret', '.env.example': 'APP_ENV=local\nAPP_DEBUG=true\nMAIL_HOST=127.0.0.1\nREDIS_HOST=127.0.0.1\nDB_PASSWORD=changeme1\n'}


class LaravelTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.app = os.path.join(self.root, 'shop')
        for rel, text in FILES.items():
            path = os.path.join(self.app, *rel.split('/'))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w') as fh:
                fh.write(text)

    def packed(self, with_data):
        out = exe_build.stage_copy(self.app, os.path.join(self.root, 'stage'), exe_build._laravel_ignore(self.app, with_data))
        return {os.path.relpath(os.path.join(r, f), out).replace(os.sep, '/') for r, _d, fs in os.walk(out) for f in fs}

    def test_the_developers_data_is_packed_only_when_asked(self):
        out = self.packed(False)
        self.assertIn('database/migrations/a.php', out)
        self.assertIn('storage/app/.gitignore', out)
        self.assertFalse([f for f in out if 'sqlite' in f or 'photo' in f or 'sessions' in f or f == '.env'])
        self.assertTrue(os.path.isdir(os.path.join(self.root, 'stage', 'storage', 'app', 'public')))
        out = self.packed(True)
        self.assertTrue({'database/database.sqlite', 'storage/app/public/photo.png'} <= out)
        self.assertNotIn('storage/framework/sessions/abc', out)
        self.assertNotIn('bootstrap/cache/config.php', out)      # it holds the values of .env
        self.assertIn('bootstrap/cache/services.php', out)

    def test_the_choice_is_offered_and_off(self):
        found = registry.inspect_folder(self.app)['candidates'][0]
        self.assertIs(next(o for o in found['options'] if o['id'] == 'packData')['default'], False)

    def test_checksums_cover_every_file(self):
        exe_build.write_sums(self.app)
        with open(os.path.join(self.app, '.h2e-sums.json')) as fh:
            self.assertEqual(len(json.load(fh)), len(FILES))

    def test_values_of_the_example_file_are_no_secret(self):
        self.assertTrue(secrets.is_example(self.app, 'MAIL_HOST', '127.0.0.1'))
        self.assertFalse(secrets.is_example(self.app, 'MAIL_HOST', 'mail.shop.example'))
        self.assertTrue(secrets.is_example(self.app, 'REDIS_HOST', '127.0.0.1'))
        self.assertFalse(secrets.is_example(self.app, 'DB_PASSWORD', 'changeme1'))
        self.assertTrue(secrets.is_example(self.app, 'DB_HOST', '127.0.0.1'))        # only a comment in the example file
        self.assertFalse(secrets.is_example(self.app, 'DB_HOST', 'db.shop.example'))

    def test_the_app_does_not_start_in_debug_mode(self):
        scope = {'__name__': 'launcher', '__file__': os.path.join(self.root, 'main.py')}
        exec(launcher.render_launcher({'mode': 'php', 'php_framework': 'laravel', 'build_id': '1', 'app_id': 'H2E-x'}), scope)
        os.remove(os.path.join(self.app, '.env'))
        with mock.patch.object(scope['subprocess'], 'run'):
            scope['_prepare_laravel']('php', 'ini', self.app)
        with open(os.path.join(self.app, '.env')) as fh:
            text = fh.read()
        self.assertTrue(re.search('^APP_ENV=production$', text, re.M) and re.search('^APP_DEBUG=false$', text, re.M), text)

    def server_app(self, *argv):
        scope = {'__name__': 'launcher', '__file__': os.path.join(self.root, 'main.py')}
        with mock.patch.object(sys, 'argv', ['app.exe', *argv]):
            exec(launcher.render_launcher({'mode': 'php', 'php_framework': 'laravel', 'build_id': '1', 'app_id': 'H2E-x', 'servers': ['MySQL'],
                                           'needs': ['ConnectionStrings__Database'], 'laravel_driver': 'mysql'}), scope)
        return scope

    def test_a_database_server_is_asked_for(self):
        with open(os.path.join(self.app, '.env'), 'a') as fh:
            fh.write('\nDB_CONNECTION=mysql\nDB_PASSWORD=mine\n')
        seen = registry.inspect_folder(self.app)['candidates'][0]
        self.assertTrue(any('asks which database' in w for w in seen['warnings']), seen['warnings'])
        self.assertFalse(any('of its own' in w for w in seen['warnings']))
        scope = self.server_app()
        self.assertEqual(scope['first_time']({}), ['ConnectionStrings__Database'])
        self.assertEqual(scope['setup_fields']({}, '')[0]['kind'], 'MySQL')
        saved = scope['make_connection']('MySQL', {'host': 'db', 'port': '3307', 'database': 'shop', 'user': 'u', 'password': 'a;b="c'})
        with mock.patch.dict(scope, {'site_settings': lambda _d: {'ConnectionStrings__Database': saved}}):
            env = scope['_laravel_env']('', self.app)
        self.assertEqual([env['DB_' + n] for n in ('CONNECTION', 'HOST', 'PORT', 'DATABASE', 'USERNAME', 'PASSWORD')], ['mysql', 'db', '3307', 'shop', 'u', 'a;b="c'])

    def test_the_reason_in_the_words_of_laravel(self):
        says = self.server_app()['laravel_says']
        self.assertEqual(says(self.app), '')
        log = os.path.join(self.app, 'storage', 'logs', 'laravel.log')
        os.makedirs(os.path.dirname(log))
        for line, reason in (('Vite manifest not found at: C:\\x (View: C:\\y) {"exception":"[object]', 'Vite manifest not found at: C:\\x'),
                             ("SQLSTATE[HY000] [1045] Access denied for user 'u' (Connection: mysql, SQL: select 1) {\"exc", "Access denied for user 'u'")):
            with open(log, 'a') as fh:
                fh.write(f'[2026-01-01 10:00:00] production.ERROR: {line}\n#0 trace\n')
            self.assertEqual(says(self.app), reason)

    def test_the_real_env_file_decides_not_the_copy(self):
        self.assertEqual(exe_build.laravel_driver(self.app), '')
        with open(os.path.join(self.app, '.env.example'), 'a') as fh:
            fh.write('DB_CONNECTION=sqlite\n')
        self.assertEqual(exe_build.laravel_driver(self.app), 'sqlite')
        with open(os.path.join(self.app, '.env'), 'a') as fh:
            fh.write('\nDB_CONNECTION=pgsql\n')
        self.assertEqual(exe_build.laravel_driver(self.app), 'pgsql')

    def test_the_builders_test_never_uses_a_real_database(self):
        scope = self.server_app('--selftest-out=x')
        with mock.patch.dict(scope, {'site_settings': lambda _d: {'ConnectionStrings__Database': 'Server=db;Database=shop'}}):
            env = scope['_laravel_env']('', self.app)
        self.assertEqual(env['DB_CONNECTION'], 'sqlite')
        self.assertTrue(env['DB_DATABASE'].startswith(self.app))

    def test_tables_are_tried_again_until_they_are_made(self):
        scope = self.server_app()
        said = b'  Illuminate\\Database\\QueryException\n\n  SQLSTATE[HY000] [2002] No connection could be made (Connection: mysql, SQL: select 1)\n' \
               b'  PDO::__construct("SQLSTATE[HY000] [2002] No connection could be made")\n'
        one, two = {'DB_CONNECTION': 'mysql', 'DB_HOST': 'a'}, {'DB_CONNECTION': 'mysql', 'DB_HOST': 'b'}
        with mock.patch.object(scope['subprocess'], 'run', return_value=mock.Mock(returncode=1, stdout=said, stderr=b'')) as run:
            self.assertEqual(scope['_prepare_laravel']('php', 'ini', self.app, one), 'No connection could be made')
            run.return_value = mock.Mock(returncode=0, stdout=b'', stderr=b'')

            def migrations(env):
                run.reset_mock()
                self.assertEqual(scope['_prepare_laravel']('php', 'ini', self.app, env), '')
                return sum('migrate' in c.args[0] for c in run.call_args_list)
            self.assertEqual([migrations(e) for e in (one, one, two)], [1, 0, 1])     # another database gets its tables too


if __name__ == '__main__':
    unittest.main()
