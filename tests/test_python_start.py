"""How a packed Python program starts, and what is read from its code to make that work."""
import ast
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from h2e import node_imports, python_builder as pb, python_imports as pi, python_start as ps  # noqa: E402
from h2e.backends import registry  # noqa: E402
from test_missing_packages import Folder  # noqa: E402


class ShortNames(unittest.TestCase):
    def names(self, code, files=('config.json', 'assets/a.png', 'report.xlsx'), folders=('assets', 'static', 'data')):
        return ps.short_names([ast.parse(code)], lambda n: 'file' if n in files else 'folder' if n in folders else '')

    def test_names_that_need_the_project_folder(self):
        for code, want in (('open("config.json")', 'config.json'), ('pygame.image.load("assets/a.png")', 'assets/a.png'),
                           ('Path("./config.json").read_text()', 'config.json'), ('load(f"assets/{x}.png")', 'assets'),
                           ('open(os.path.join("assets", name))', 'assets'), ('StaticFiles(directory="static")', None),
                           ('os.listdir("data")', 'data'), ('NAME = "config.json"\nopen(NAME)', 'config.json'),
                           ('json.load(open("config.json"))\nopen("config.json", "w")', 'config.json')):
            self.assertEqual(self.names(code), [want or 'static'], code)

    def test_names_that_do_not(self):
        for code in ('open(Path(__file__).parent / "config.json")', 'open(os.path.join(HERE, "config.json"))', 'print("data")', 'x = "data"',
                     'df.to_excel("report.xlsx")\npd.read_excel("report.xlsx")', 'open("config.json", "w")', 'open("/config.json")',
                     'def res(p):\n    return os.path.join(sys._MEIPASS, p)\nopen(res("config.json"))', 'Flask(__name__, static_folder="static")'):
            self.assertEqual(self.names(code), [], code)


class Reading(Folder):
    def analyze(self, files, entry=''):
        self.write(files)
        return pb.analyze(self.root, entry)

    def test_console_and_window(self):
        for code, window in (('import tkinter', True), ('try:\n    import tkinter\nexcept ImportError:\n    pass\ninput()', False),
                             ('try:\n    import customtkinter\nexcept ImportError:\n    pass', True), ('import tkinter\ninput("name")', False),
                             ('try:\n    import tkinter\nexcept ImportError:\n    pass\nimport argparse', False)):
            self.assertEqual(self.analyze({'main.py': code})['gui'], window, code)
        self.assertTrue(self.analyze({'tool.pyw': 'print(1)'}, 'tool.pyw')['gui'])

    def test_where_it_starts(self):
        info = self.analyze({'main.py': 'open("config.json")', 'config.json': '{}'})
        self.assertEqual((info['workDir'], info['shortNames']), ('app', ['config.json']))
        info = self.analyze({'main.py': 'import sys\nopen("config.json")\nopen(sys.argv[1])'})
        self.assertEqual(info['workDir'], 'caller')
        self.assertIn('__file__', ' '.join(info['warnings']))

    def test_websites_with_their_own_command_are_refused(self):
        for files, word in (({'manage.py': 'from django.core.management import execute_from_command_line\nexecute_from_command_line([])'}, 'Django'),
                            ({'manage.py': 'import streamlit as st\nst.title("x")'}, 'Streamlit')):
            self.assertIn(word, self.analyze(files)['stop'][0])
            result, status = pb.convert({'pythonPath': self.root, 'exeName': 'x', 'outputDir': tempfile.gettempdir()})
            self.assertEqual(status, 400)
            self.assertIn(word, result['explain']['what'])

    def test_a_mark_at_the_start_and_big_files_are_read(self):
        with open(os.path.join(self.root, 'main.py'), 'wb') as fh:
            fh.write(b'\xef\xbb\xbfimport requests\nDATA = "' + b'x' * 700_000 + b'"\n')
        self.assertEqual(pb.analyze(self.root)['thirdParty'], ['requests'])

    def test_mistakes_name_the_file_and_line(self):
        self.write({'main.py': 'import helper', 'helper.py': 'V = 1\ndef x(:\n', 'old.py': 'print "x"'})
        bad = pb.mistakes([sys.executable], self.root, ['helper.py', 'old.py'])
        self.assertEqual([(n, at) for n, at, _t in bad], [('helper.py', 2), ('old.py', 1)])
        self.assertIn('Python 2', pb._mistake_words(bad[1])[0])
        self.assertIn('helper.py has a mistake in line 2', ' '.join(pb.analyze(self.root)['warnings']))

    def test_secrets_inside_folders_stay_out(self):
        self.write({'main.py': '', 'server/.env': 'A=1', 'server/a.txt': 'x', 'server/.git/config': 'x', 'server/sub/b.txt': 'x', 'web/dist/i.html': 'x'})
        got = {(os.path.relpath(s, self.root).replace(os.sep, '/'), d) for s, d in pb.find_data_entries(self.root)}
        self.assertEqual(got, {('server/a.txt', 'server'), ('server/sub/b.txt', 'server/sub'), ('web', 'web')})
        self.assertIn('server/.env is not packed', ' '.join(pb.analyze(self.root)['warnings']))

    def test_programs_started_as_a_package(self):
        self.write({'src/app/__init__.py': '', 'src/app/__main__.py': '', 'tools/run.py': ''})
        self.assertEqual(ps.package_of(self.root, 'src/app/__main__.py', ast.parse('from .core import x')), ('app', 'src'))
        self.assertEqual(ps.package_of(self.root, 'tools/run.py', ast.parse('import x')), ('', ''))
        self.assertEqual(ps.package_of(self.root, 'main.py', ast.parse('')), ('', ''))

    def test_modules_loaded_by_name(self):
        got = self.scan({'main.py': 'import uvicorn\nuvicorn.run("api.main:app")\nx = "site.settings"\ny = "config.json"', 'api/main.py': 'import rich',
                         'site/settings.py': '', 'config.py': 'import torch'})
        self.assertEqual((got['named'], sorted(got['required'])), (['api.main', 'site.settings'], ['rich', 'uvicorn']))

    def test_packages_other_packages_ask_for(self):
        got = self.scan({'main.py': 'import pandas as pd\nfrom fastapi.templating import Jinja2Templates\nfrom fastapi import Form\npd.read_excel("a.xls")'})
        self.assertEqual(got['implied'], ['jinja2', 'openpyxl', 'python_multipart', 'xlrd'])
        self.assertEqual(pi.package_for('python_multipart'), 'python-multipart')
        self.assertEqual(self.scan({'main.py': 'x.read_excel()'})['implied'], [])

    def test_names_in_other_alphabets_stay_apart(self):
        self.assertNotEqual(pb.safe_exe_name('我的应用'), pb.safe_exe_name('Приложение'))
        self.assertEqual(pb.safe_exe_name('Zoé App'), 'Zoe App')

    def test_notebooks_are_explained(self):
        self.write({'a.ipynb': '{}'})
        self.assertIn('notebook', json.dumps(registry.inspect_folder(self.root)['diagnostics']))


class Requirements(Folder):
    def lines(self, files):
        self.write(files)
        return pb.parse_requirements(self.root)['lines']

    def test_other_files_and_utf16(self):
        got = self.lines({'requirements.txt': 'rich\n-r more/dev.txt\n', 'more/dev.txt': 'click # x\n-c limits.txt\n-r ../requirements.txt', 'more/limits.txt': 'rich==1'})
        self.assertEqual(got[:2], ['rich', 'click'])
        self.assertTrue(got[2].startswith('-c "') and os.path.isfile(got[2][4:-1]))
        with open(os.path.join(self.root, 'requirements.txt'), 'w', encoding='utf-16') as fh:
            fh.write('humanize==4.9.0\n')
        self.assertEqual(pb.parse_requirements(self.root)['packages'], ['humanize'])

    @unittest.skipIf(sys.version_info < (3, 11), 'needs tomllib')
    def test_poetry(self):
        self.assertEqual(self.lines({'pyproject.toml': '[tool.poetry.dependencies]\npython = "^3.11"\nrich = "^13.2"\nclick = "~8.1.3"\ntoml = "*"\n'
                                     'small = "^0.6"\nuvicorn = {version = ">=0.2", extras = ["standard"]}\n'}),
                         ['rich>=13.2,<14', 'click>=8.1.3,<8.2', 'toml', 'small>=0.6,<0.7', 'uvicorn[standard]>=0.2'])

    def test_setup_files(self):
        self.assertEqual(self.lines({'setup.py': 'from setuptools import setup\nneed = ["rich", "click>8"]\nsetup(install_requires=need)'}), ['rich', 'click>8'])
        self.assertEqual(self.lines({'setup.cfg': '[options]\ninstall_requires =\n  attrs\n'}), ['attrs'])


class OwnFolder(Folder):
    def test_changed_files_are_kept_and_others_renewed(self):
        scope = {}
        exec(ps.START, scope)
        pack = os.path.join(self.root, 'pack')

        def start(build, a, b):
            self.write({'pack/a.json': a, 'pack/data/b.txt': b})
            with mock.patch.object(sys, '_MEIPASS', pack, create=True), mock.patch.dict(os.environ, {'LOCALAPPDATA': os.path.join(self.root, 'local')}):
                return scope['_h2e_own_folder']({'app_id': 'H2E-x', 'build': build, 'files': ['a.json', 'data']})
        home = start('1', 'old', 'old')
        with open(os.path.join(home, 'a.json'), 'w') as fh:
            fh.write('mine')
        start('2', 'new', 'new')
        with open(os.path.join(home, 'a.json')) as one, open(os.path.join(home, 'data', 'b.txt')) as two:
            self.assertEqual((one.read(), two.read()), ('mine', 'new'))

    def test_the_start_script_is_valid(self):
        compile(ps.start_source(pi.check_source(['json']), 'a "b"/it\'s.py', 'p', 'H2E-x', '1', ['x'], 'a'), 'start.py', 'exec')
        spec = pb.build_spec('m.py', '.', 'A', [], [], False, None, True, False, check_script='s.py', started=True)
        compile(spec, 'x.spec', 'exec')
        self.assertIn(ps.ENTRY_MODULE, spec)


class NodeReading(Folder):
    def test_servers_flags_and_patterns(self):
        self.write({'index.html': 'x', 'server.js': 'const e = require("express"); e().listen(1)'})
        self.assertIn('node', [c['backendId'] for c in registry.inspect_folder(self.root)['candidates']])
        self.write({'t.js': 'const re = /`/;\nconst a = require("ms");\nconst s = `require("nothere")`;\nconst q = a / 2; const z = 3 / require("real");'})
        self.assertEqual(node_imports.scan(self.root, 't.js')['required'], ['ms', 'real'])

    def test_a_start_command_with_flags(self):
        self.write({'package.json': '{"scripts": {"start": "node --env-file=.env src/server.js"}, "dependencies": {"express": "4"}}', 'src/server.js': ''})
        self.assertEqual(registry.inspect_folder(self.root)['candidates'][0]['selectedEntry'], 'src/server.js')


if __name__ == '__main__':
    unittest.main()
