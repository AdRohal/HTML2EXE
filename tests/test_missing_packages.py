"""Programs whose packages are not listed anywhere: they are found in the code, installed, or the build stops with a clear message."""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from h2e import jobs, node_imports, python_builder as pb, python_imports as pi  # noqa: E402
from h2e.backends import registry  # noqa: E402
from h2e.backends.powershell_backend import PowerShellBackend  # noqa: E402


class Folder(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='h2e-imports-')
        self.addCleanup(shutil.rmtree, self.root, True)

    def write(self, files):
        for rel, text in files.items():
            path = os.path.join(self.root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as fh:
                fh.write(text)

    def scan(self, files, entry='main.py'):
        self.write(files)
        return pi.scan(self.root, entry, pb.walk_py, pb._parse)


class PythonImports(Folder):
    def test_only_what_the_program_reaches_counts(self):
        got = self.scan({'main.py': 'import os, helper\nfrom pkg.a import b\nimport customtkinter as ctk', 'helper.py': 'import requests',
                         'pkg/__init__.py': 'import yaml', 'pkg/a/__init__.py': '', 'pkg/a/b.py': 'from .. import c\nfrom . import d',
                         'pkg/c.py': 'import numpy', 'pkg/a/d.py': 'import rich', 'other.py': 'import torch'})
        self.assertEqual(sorted(got['required']), ['customtkinter', 'numpy', 'requests', 'rich', 'yaml'])
        self.assertEqual(got['optional'], {})

    def test_optional_and_foreign_imports(self):
        got = self.scan({'main.py': 'from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import torch\n'
                         'try:\n    import ujson as json\nexcept ImportError:\n    import simplejson as json\n'
                         'import sys\nif sys.platform == "linux":\n    import gi\n'
                         'try:\n    open("x")\nexcept Exception:\n    import rich\n'
                         'def later():\n    import psutil\n'})
        self.assertEqual((sorted(got['required']), sorted(got['optional'])), (['psutil', 'rich'], ['gi', 'ujson']))

    def test_folders_the_program_adds_to_its_path(self):
        got = self.scan({'main.py': 'import sys\nsys.path.insert(0, "libs")\nimport mytool', 'libs/mytool.py': 'import requests'})
        self.assertEqual((got['paths'], list(got['required'])), (['libs'], ['requests']))

    def test_dotnet_parts_are_not_packages(self):
        got = self.scan({'main.py': 'import clr\nclr.AddReference("My.Lib")\nfrom System import Action\nimport My.Lib\nimport rich'})
        self.assertEqual(sorted(got['required']), ['clr', 'rich'])

    def test_names_on_pypi(self):
        for module, package in {'PIL.Image': 'Pillow', 'cv2': 'opencv-python', 'google.cloud.storage': 'google-cloud-storage', 'win32gui': 'pywin32',
                                'customtkinter': 'customtkinter', 'my_private_thing': '', 'google.something': ''}.items():
            self.assertEqual(pi.package_for(module), package)

    def test_plan_knows_what_is_listed(self):
        needs = self.scan({'main.py': 'import PIL, sv_ttk, Tkinter, zzunknown'})
        self.assertEqual(pi.plan(needs, ['pillow']), {'add': ['sv_ttk'], 'unknown': ['zzunknown'], 'python2': ['Tkinter']})

    def test_typed_packages_are_names_and_nothing_else(self):
        self.assertEqual(pi.typed_packages('requests, rich>=13,<15; my-lib[all]==1.0'), ['requests', 'rich>=13,<15', 'my-lib[all]==1.0'])
        for bad in ('--index-url=http://x', 'x @ http://x', '-e .', '../x', 'git+https://x'):
            with self.assertRaises(ValueError, msg=bad):
                pi.typed_packages(bad)

    def test_the_page_is_told_before_the_build(self):
        self.write({'tool.py': 'import customtkinter\nimport zzunknown\n'})
        report = registry.inspect_folder(self.root)['candidates'][0]
        self.assertEqual(report['adds'], ['customtkinter'])
        self.assertIn('zzunknown', ' '.join(report['warnings']))

    def test_the_check_does_nothing_in_normal_use(self):
        scope = {}
        exec(pi.check_source(['json']), scope)                   # no variable set: it returns, and leaves no name behind
        self.assertNotIn('_h2e_check', scope)


class PythonEnvironment(Folder):
    def prepare(self, code, gone, isolated=True, pip=0, lines=()):
        needs, ran = self.scan({'main.py': code}), []
        job = jobs.Job('t')

        def run(cmd, **_):
            ran.append(cmd)
            if 'venv' in cmd:
                os.makedirs(os.path.join(self.root, 'cache', 'venv', 'Scripts'))
                open(os.path.join(self.root, 'cache', 'venv', 'Scripts', 'python.exe'), 'w').close()
            return pip if cmd[-1] in ('customtkinter', 'rich') else 0
        job.run_cmd = run
        with mock.patch.object(pb, 'not_installed', side_effect=gone):
            reqs = {'file': 'requirements.txt' if lines else None, 'lines': list(lines), 'packages': list(lines)}
            return pb.prepare_python(job, self.root, os.path.join(self.root, 'cache'), reqs, isolated, needs), ran

    def test_a_package_nobody_listed_is_installed(self):
        (py, info), ran = self.prepare('import customtkinter', [['customtkinter'], ['customtkinter'], []])
        self.assertEqual((info['isolated'], info['added']), (True, ['customtkinter']))
        self.assertTrue(any(cmd[-1] == 'customtkinter' and 'install' in cmd for cmd in ran))

    def test_an_incomplete_requirements_file_is_completed(self):
        (_py, info), _ran = self.prepare('import requests, rich', [['rich'], []], lines=['requests'])
        self.assertEqual(info['added'], ['rich'])

    def test_unknown_packages_stop_the_build(self):
        with self.assertRaises(pb.NotReady) as caught:
            self.prepare('import zzunknown', [['zzunknown']])
        self.assertIn('zzunknown', caught.exception.what)
        self.assertIn('Extra Python packages', caught.exception.fix)

    def test_an_unknown_one_among_known_ones_stops_it_before_any_download(self):
        with mock.patch.object(jobs.Job, 'run_cmd', side_effect=AssertionError('nothing may run')), self.assertRaises(pb.NotReady):
            self.prepare('import zzunknown, customtkinter', [['customtkinter', 'zzunknown']])

    def test_a_package_that_cannot_be_installed_stops_the_build(self):
        with self.assertRaises(RuntimeError):
            self.prepare('import customtkinter', [['customtkinter'], ['customtkinter']], pip=1)

    def test_an_optional_one_does_not(self):
        code = 'try:\n    import rich\nexcept ImportError:\n    rich = None'
        (_py, info), _ran = self.prepare(code, [['rich'], ['rich'], ['rich']], pip=1)
        self.assertEqual((info['added'], info['left_out']), ([], ['rich']))

    def test_without_a_clean_environment_nothing_is_installed(self):
        with self.assertRaises(pb.NotReady) as caught:
            self.prepare('import customtkinter', [['customtkinter']], isolated=False)
        self.assertIn('Clean environment', caught.exception.fix)

    def test_python_2_programs_are_refused(self):
        with self.assertRaises(pb.NotReady) as caught:
            self.prepare('import Tkinter', [[]])
        self.assertIn('Python 2', caught.exception.what)

    def test_not_installed_asks_the_real_python(self):
        self.assertEqual(pb.not_installed([sys.executable], ['json', 'zz_nope', 'google.zz_nope']), ['zz_nope', 'google.zz_nope'])


class NodeImports(Folder):
    def test_packages_in_code_not_in_text(self):
        self.write({'a.js': "// require('commented')\nconst x = require('axios'), fs = require('fs');\nimport {\n  y\n} from '@me/pkg/sub';\nimport 'dotenv/config';\n"
                            "const s = \"require('text')\"; const t = `import 'template'`;\nimport n from 'node:os'; require('./b');\nawait import('open');\n"
                            "try { require('fsevents') } catch {}\nconsole.log('import z from', 'nothing');\n",
                    'b.js': "module.exports = require('chalk')", 'c.js': "require('unused')"})
        self.assertEqual(node_imports.scan(self.root, 'a.js'),
                         {'required': ['@me/pkg', 'axios', 'chalk', 'dotenv', 'open'], 'optional': ['fsevents']})

    def test_the_version_the_project_uses(self):
        self.write({'node_modules/chalk/package.json': '{"version": "4.1.2"}'})
        self.assertEqual(node_imports.specs(self.root, ['chalk', 'left', 'x'], {'devDependencies': {'left': '^1.2.0', 'x': 'file:../x'}}),
                         ['chalk@4.1.2', 'left@^1.2.0', 'x'])


class PowerShellModules(unittest.TestCase):
    def test_modules_the_other_pc_needs(self):
        code = "Import-Module ActiveDirectory\nimport-module -Name 'Az.Accounts'\nImport-Module .\\mine.psm1\nImport-Module BitsTransfer\n#Requires -Modules ImportExcel\n"
        self.assertEqual(PowerShellBackend.modules(code), ['ActiveDirectory', 'Az.Accounts', 'ImportExcel'])


if __name__ == '__main__':
    unittest.main()
