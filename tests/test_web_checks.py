"""Websites: no empty window or error page may be delivered, and what an app saves must still be there at the next start."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from h2e import exe_build, jobs, projects  # noqa: E402
from h2e.backends import registry  # noqa: E402
from h2e.explain import explain  # noqa: E402
from h2e.launcher import render_launcher  # noqa: E402


def put(root, files):
    for rel, text in files.items():
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write(text)
    return root


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)

    def names(self, files):
        put(self.tmp, files)
        return [(c['backendId'], c['rel']) for c in registry.inspect_folder(self.tmp)['candidates'] if c['backendId'] != 'custom']


class SelfTestTests(Base):
    def run_site(self, files):
        """The verdict about a site, from the real launcher and the real check, without PyInstaller."""
        site = put(os.path.join(self.tmp, 'site'), files)
        start = exe_build.start_page(site)
        main = os.path.join(self.tmp, 'main.py')
        with open(main, 'w', encoding='utf-8') as fh:
            fh.write(render_launcher({'mode': 'static', 'dev_project': site, 'start': start, 'base': exe_build.base_path(site, start)}))
        real = subprocess.Popen
        with mock.patch.object(exe_build.subprocess, 'Popen', lambda cmd, **kw: real([sys.executable, main, *cmd[1:]], **kw)):
            return exe_build.self_test('app.exe', self.tmp, jobs.Job('t'))

    def test_a_normal_site_passes(self):
        got = self.run_site({'index.html': '<link rel="stylesheet" href="a.css"><script src="./js/a.js"></script><script src="https://cdn.example/x.js"></script>',
                             'a.css': '', 'js/a.js': ''})
        self.assertTrue(got['ok'], got)

    def test_names_with_accents_and_spaces(self):
        got = self.run_site({'index.html': '<link rel=stylesheet href="feuilles de style/été.css"><script src="js/scr%C3%AFpt.js?v=1#x"></script>',
                             'feuilles de style/été.css': '', 'js/scrïpt.js': ''})
        self.assertTrue(got['ok'], got)

    def test_a_site_made_for_a_subfolder_is_served_there(self):
        got = self.run_site({'index.html': '<script type="module" crossorigin src="/my-repo/assets/i.js"></script>', 'assets/i.js': ''})
        self.assertTrue(got['ok'], got)

    def test_a_page_without_any_of_its_scripts_is_refused(self):
        got = self.run_site({'index.html': '<div id="root"></div><script src="/src/main.js"></script>'})
        self.assertIn('/src/main.js', got['broken'])

    def test_one_missing_file_is_a_warning(self):
        got = self.run_site({'index.html': '<link href="gone.css" rel="stylesheet"><script src="a.js"></script>', 'a.js': ''})
        self.assertFalse(got['ok'])
        self.assertNotIn('broken', got)
        self.assertIn('gone.css', got['text'])

    def test_a_site_without_index_opens_with_its_home_page(self):
        self.assertTrue(self.run_site({'contact.html': 'c', 'home page.html': 'x', 'home.html': '<h1>Home</h1>'})['ok'])
        self.assertEqual(exe_build.start_page(os.path.join(self.tmp, 'site')), 'home.html')
        self.assertEqual(exe_build.start_page(os.path.join(self.tmp, 'site'), 'contact.html'), 'contact.html')
        self.assertEqual(exe_build.start_page(os.path.join(self.tmp, 'site'), '..\\main.py'), 'home.html')

    def test_a_server_that_does_not_start_is_refused(self):
        report = {'results': [{'path': '/', 'status': 0}], 'startError': 'stopped'}

        def fake(cmd, **_kw):
            with open(cmd[1].split('=', 1)[1], 'w', encoding='utf-8') as fh:
                json.dump(report, fh)
            return mock.Mock(wait=lambda timeout=None: 0)
        with mock.patch.object(exe_build.subprocess, 'Popen', fake):
            self.assertIn('server does not start', exe_build.self_test('x', self.tmp, jobs.Job('t'))['broken'])
            report.update(startError='', results=[{'path': '/', 'status': 500}])
            got = exe_build.self_test('x', self.tmp, jobs.Job('t'))
        self.assertNotIn('broken', got)                          # its database may be missing on this PC only
        self.assertIn('500', got['text'])


class LauncherTests(unittest.TestCase):
    def load(self, app_id):
        space = {'__name__': 'launcher', '__file__': os.path.abspath(__file__)}
        exec(compile(render_launcher({'app_id': app_id, 'dev_project': '.'}), 'launcher', 'exec'), space)  # noqa: S102 - our own code
        return space

    def test_the_port_stays_the_same_and_is_never_shared(self):
        one = self.load('H2E-One')
        port = one['app_port']()
        self.assertEqual(port, self.load('H2E-One')['app_port']())
        self.assertNotEqual(port, self.load('H2E-Two')['app_port']())
        server = one['LocalServer'](('127.0.0.1', port), one['StaticHandler'])
        self.addCleanup(server.server_close)
        second = self.load('H2E-One')['app_port']()
        self.assertNotEqual(second, port)
        self.assertLess(second, 49152)

    def test_saved_data_is_kept(self):
        self.assertIn('private_mode=False, storage_path=os.path.join(app_data_dir(), "webview")', render_launcher({}))


class NameTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(exe_build.safe_exe_name("L'app de Zoé"), 'L_app_de_Zoe')
        self.assertEqual(exe_build.safe_exe_name('My App'), 'My_App')
        self.assertNotEqual(exe_build.safe_exe_name('приложение'), exe_build.safe_exe_name('应用'))
        self.assertEqual(exe_build.safe_exe_name(' '), 'App')


class DetectTests(Base):
    def test_a_website_beside_a_tool_is_offered_too(self):
        self.assertEqual(self.names({'shop/index.html': 'x', 'tool/main.py': 'print(1)'}), [('python', ''), ('web', 'shop')])

    def test_the_page_of_a_python_program_is_not_a_project(self):
        self.assertEqual(self.names({'main.py': 'import webview\nwebview.start()', 'web/index.html': 'x', 'ui/index.html': 'x'}), [('python', '')])

    def test_a_site_in_a_folder_with_any_name(self):
        self.assertEqual(self.names({'My Site v2/index.html': 'x', 'docs/index.html': 'x'}), [('web', 'My Site v2')])

    def test_a_drive_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'whole drive'):
            registry.inspect_folder(os.path.splitdrive(self.tmp)[0] + '\\')

    def test_first_page_can_be_chosen(self):
        put(self.tmp, {'b.html': 'x', 'home.html': 'x'})
        option = registry.inspect_folder(self.tmp)['candidates'][0]['options'][0]
        self.assertEqual((option['id'], option['default'], len(option['choices'])), ('startPage', 'home.html', 2))

    def test_php_settings_are_offered(self):
        put(self.tmp, {'index.php': "<?php parse_ini_file(__DIR__ . '/.env');", '.env': 'DB_PASSWORD=hunter22secret'})
        web = registry.inspect_folder(self.tmp)['candidates'][0]
        self.assertEqual([v['name'] for v in web['env']['vars']], ['DB_PASSWORD'])
        self.assertIn('getenv()', web['warnings'][0])


class RecordTests(Base):
    def test_rebuild_gets_the_settings_and_failures_are_not_listed(self):
        put(self.tmp, {'site/index.html': 'x'})
        web = registry.inspect_folder(os.path.join(self.tmp, 'site'))['candidates'][0]
        config = {'name': 'Shop', 'version': '2.3.4', 'publisher': 'Me', 'outputType': 'folder', 'options': {'windowWidth': 900}}
        record = os.path.join(self.tmp, 'record')
        paths = {'return_value': record}
        with mock.patch.object(projects, 'project_dir_for', **paths), mock.patch('h2e.backends.web_backend.project_dir_for', **paths), \
                mock.patch.object(projects.workspace, 'working_copy_path', return_value=os.path.join(self.tmp, 'work')), \
                mock.patch.object(exe_build, 'build_exe') as build:
            build.return_value = {'success': False, 'error': 'no'}
            registry.build('web', web, config, jobs.Job('t'))
            self.assertFalse(os.path.exists(os.path.join(record, 'project.json')))
            build.return_value = {'success': True, 'exePath': 'x.exe', 'sizeMb': 1, 'selfTest': {'ok': True, 'text': 'Tested'}}
            registry.build('web', web, config, jobs.Job('t'))
            build.return_value = {'success': False, 'error': 'no'}
            registry.build('web', web, {**config, 'version': '9.9.9'}, jobs.Job('t'))
        with open(os.path.join(record, 'project.json'), encoding='utf-8') as fh:
            meta = json.load(fh)
        self.assertEqual((meta['kind'], meta['backendId'], meta['options']['version'], meta['options']['outputType'], len(meta['builds'])),
                         ('universal', 'web', '2.3.4', 'folder', 1))


class ExplainTests(unittest.TestCase):
    def test_current_vite(self):
        got = explain(['[vite]: Rolldown failed to resolve import "left-pad" from "src/main.js".'], '"npm run build" failed')
        self.assertIn('left-pad', got['what'])


if __name__ == '__main__':
    unittest.main()
