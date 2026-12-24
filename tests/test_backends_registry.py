"""Folder inspection: what is found, how it is ranked, and what each result says about itself."""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from h2e import installer, jobs  # noqa: E402
from h2e.backends import base, registry, web_backend  # noqa: E402

REPORT_KEYS = {'backendId', 'label', 'name', 'dir', 'rel', 'entryPoints', 'selectedEntry', 'dependencies', 'assets', 'icon', 'packagingModel',
               'packagingLabel', 'targetRequirements', 'supportedOutputs', 'outputNotes', 'missingTools', 'warnings', 'notes', 'options'}
EXE = '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>WinExe</OutputType></PropertyGroup></Project>'


def fingerprint(folder):
    out = {}
    for root, _dirs, files in os.walk(folder):
        for name in files:
            path = os.path.join(root, name)
            with open(path, 'rb') as fh:
                out[os.path.relpath(path, folder)] = hashlib.sha256(fh.read()).hexdigest()
    return out


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='h2e-registry-')
        self.addCleanup(shutil.rmtree, self.root, True)

    def make(self, files):
        folder = tempfile.mkdtemp(dir=self.root)
        for rel, text in files.items():
            path = os.path.join(folder, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as fh:
                fh.write(text if isinstance(text, str) else json.dumps(text))
        return folder

    def inspect(self, files):
        folder = self.make(files)
        before = fingerprint(folder)
        result = registry.inspect_folder(folder)
        self.assertEqual(fingerprint(folder), before, 'inspecting must not change the folder')
        json.dumps(result)
        for report in result['candidates']:
            self.assertLessEqual(REPORT_KEYS, set(report))
            self.assertIn(report['packagingModel'], base.PACKAGING_MODELS)
            self.assertTrue(report['targetRequirements'], report['backendId'])
            self.assertTrue(report['supportedOutputs'], report['backendId'])
            for kind in base.OUTPUTS:                            # every output is offered or explained
                self.assertTrue(kind in report['supportedOutputs'] or report['outputNotes'].get(kind), (report['backendId'], kind))
        self.assertEqual(result['candidates'][-1]['backendId'], 'custom')
        return result

    def test_tauri_offers_every_output_and_is_honest_about_webview2(self):
        conf = {'package.json': {'dependencies': {'vite': '7'}}, 'src-tauri/tauri.conf.json': {'productName': 'T'}, 'src-tauri/r.txt': ''}
        with mock.patch.object(installer, 'find_wix', return_value='wix'):
            app = self.inspect(conf)['candidates'][0]
            self.assertEqual(app['supportedOutputs'], ['portable', 'folder', 'installer', 'msi'])
            self.assertIn('Only the Setup installer adds it', app['requirementsByOutput']['portable'][0])
            app = self.inspect({**conf, 'src-tauri/tauri.conf.json': {'bundle': {'resources': ['r.txt']}}})['candidates'][0]
        self.assertNotIn('portable', app['supportedOutputs'])
        self.assertIn('r.txt', app['outputNotes']['portable'])

    def first(self, files):
        report = self.inspect(files)['candidates'][0]
        return report['backendId'], report.get('kind'), report['packagingModel']

    def test_each_kind_of_project_comes_first(self):
        web, alone = base.BUNDLED_RUNTIME, base.STANDALONE
        cases = {
            'html': ({'index.html': '<h1>x</h1>', 'app.js': ''}, ('web', 'static', web)),
            'next': ({'package.json': {'dependencies': {'next': '16'}}, 'app/page.tsx': ''}, ('web', 'nextjs', web)),
            'python': ({'main.py': 'print(1)', 'requirements.txt': 'requests'}, ('python', None, alone)),
            'tauri': ({'package.json': {'dependencies': {'react': '19', 'vite': '7'}}, 'index.html': '', 'src-tauri/tauri.conf.json': {'productName': 'T'},
                       'src-tauri/Cargo.toml': '[package]\nname="t"'}, ('source', 'tauri', web)),
            'rust': ({'Cargo.toml': '[package]\nname = "tool"\nversion = "1.0.0"', 'src/main.rs': 'fn main() {}'}, ('source', 'rust', alone)),
            'electron': ({'package.json': {'name': 'shell', 'main': 'main.js', 'devDependencies': {'electron': '40'}}, 'main.js': '', 'index.html': ''},
                         ('source', 'electron', web)),
            'dotnet': ({'Desk.csproj': EXE}, ('source', 'dotnet', alone)),
            'node': ({'package.json': {'name': 'cli', 'bin': 'cli.js'}, 'cli.js': ''}, ('node', None, web)),
            'powershell': ({'main.ps1': 'Write-Output 1', 'data.txt': ''}, ('powershell', None, base.SYSTEM_RUNTIME_LAUNCHER)),
            'batch': ({'run.bat': '@echo off'}, ('batch', None, base.SYSTEM_RUNTIME_LAUNCHER)),
        }
        for name, (files, expected) in cases.items():
            with self.subTest(name):
                self.assertEqual(self.first(files), expected)

    def test_the_front_end_of_a_desktop_app_is_not_offered_as_a_website(self):
        result = self.inspect({'package.json': {'dependencies': {'react': '19', 'vite': '7'}}, 'index.html': '', 'src-tauri/tauri.conf.json': {}})
        self.assertEqual([c['backendId'] for c in result['candidates']], ['source', 'custom'])

    def test_helper_scripts_never_win_from_the_project(self):
        result = self.inspect({'package.json': {'dependencies': {'vite': '7'}}, 'index.html': '', 'build.ps1': '', 'start.bat': '',
                               'scripts/tool.py': 'print(1)'})
        self.assertEqual([c['backendId'] for c in result['candidates']], ['web', 'powershell', 'batch', 'custom'])
        nested = self.inspect({'index.html': '', 'tools/helper/Cargo.toml': '[package]\nname = "h"', 'tools/helper/src/main.rs': ''})
        self.assertEqual(nested['candidates'][0]['backendId'], 'web')

    def test_node_server_with_a_page_and_page_scripts(self):
        self.assertEqual(self.first({'package.json': {'main': 'server.js', 'dependencies': {'express': '5'}}, 'server.js': '', 'index.html': ''})[0], 'node')
        self.assertNotIn('node', [c['backendId'] for c in self.inspect({'index.html': '', 'main.js': ''})['candidates']])

    def test_a_monorepo_lists_its_apps(self):
        result = self.inspect({'package.json': {'workspaces': ['apps/*']}, 'apps/site/package.json': {'dependencies': {'astro': '5'}},
                               'apps/desk/src-tauri/tauri.conf.json': {'productName': 'Desk'}, 'apps/desk/package.json': {'dependencies': {'vite': '7'}}})
        self.assertEqual([(c['backendId'], c['rel']) for c in result['candidates']],
                         [('source', 'apps/desk'), ('web', 'apps/site'), ('custom', '')])

    def test_unknown_and_empty_folders_say_so(self):
        java = self.inspect({'src/Main.java': '', 'src/Other.java': ''})
        self.assertIn('Java', java['diagnostics']['unsupportedReason'])
        self.assertEqual([c['backendId'] for c in java['candidates']], ['custom'])
        self.assertIn('empty', self.inspect({})['diagnostics']['unsupportedReason'])
        self.assertEqual(self.inspect({'main.py': ''})['diagnostics']['unsupportedReason'], '')

    def test_one_unreadable_project_file_does_not_hide_the_others(self):
        result = self.inspect({'main.py': 'print(1)', 'package.json': '{broken', 'run.bat': ''})
        self.assertIn('python', [c['backendId'] for c in result['candidates']])
        with mock.patch.object(registry.BACKENDS['python'], 'detect', side_effect=OSError('locked')):
            result = self.inspect({'main.py': 'print(1)', 'run.bat': ''})
        self.assertEqual(result['candidates'][0]['backendId'], 'batch')
        self.assertIn('locked', result['diagnostics']['problems'][0])

    def test_a_single_script_path(self):
        folder = self.make({'one.ps1': '', 'two.ps1': '', 'a.bat': '', 'x.js': '', 'notes.txt': ''})
        for name, backend in (('two.ps1', 'powershell'), ('a.bat', 'batch'), ('x.js', 'node')):
            result = registry.inspect_folder(os.path.join(folder, name))
            self.assertEqual([(c['backendId'], c['selectedEntry']) for c in result['candidates']], [(backend, name)])
        with self.assertRaises(ValueError):
            registry.inspect_folder(os.path.join(folder, 'notes.txt'))
        with self.assertRaises(FileNotFoundError):
            registry.inspect_folder(os.path.join(folder, 'gone'))

    def test_looking_again_with_another_entry(self):
        folder = self.make({'main.ps1': '', 'other.ps1': '#Requires -Version 7', 'index.html': '', 'page.js': ''})
        again = registry.inspect_folder(folder, {'backendId': 'powershell', 'entry': 'other.ps1', 'name': 'x'})['candidates']
        self.assertEqual([(c['selectedEntry'], c['options'][0]['default']) for c in again], [('other.ps1', 'pwsh')])
        picked = registry.inspect_folder(folder, {'backendId': 'node', 'entry': 'page.js', 'name': 'page'})['candidates']
        self.assertEqual([(c['name'], c['selectedEntry']) for c in picked], [('page', 'page.js')])
        with self.assertRaises(ValueError):
            registry.inspect_folder(folder, {'backendId': 'powershell', 'entry': '..\\x.ps1'})

    def test_powershell_details(self):
        script = ('#Requires -Version 7\n#Requires -RunAsAdministrator\n#Requires -Modules Az.Accounts\n'
                  'Add-Type -AssemblyName System.Windows.Forms\nGet-Content settings.json\n')
        report = self.inspect({'main.ps1': script, 'settings.json': '{}', 'main.Tests.ps1': '', 'build.ps1': ''})['candidates'][0]
        options = {o['id']: o['default'] for o in report['options']}
        self.assertEqual((options['runtime'], options['uacAdmin'], options['hideConsole'], options['workDir']), ('pwsh', True, True, 'app'))
        self.assertEqual([e['file'] for e in report['entryPoints']], ['main.ps1', 'build.ps1'])
        self.assertEqual(report['targetRequirements'], ['PowerShell 7 (pwsh.exe) installed on the target PC', 'PowerShell module Az.Accounts'])
        own = self.inspect({'main.ps1': 'Get-Content "$PSScriptRoot\\settings.json"', 'settings.json': ''})['candidates'][0]
        self.assertEqual({o['id']: o['default'] for o in own['options']}['workDir'], 'caller')

    def test_batch_names_the_programs_it_needs(self):
        report = self.inspect({'run.bat': '@echo off\nrem java is not used\npython tool.py\ncall npm run x\necho git\npause\n'})['candidates'][0]
        self.assertEqual(report['dependencies'], ['Node.js', 'Python'])
        self.assertEqual(len(report['targetRequirements']), 3)
        self.assertTrue(any('keyboard' in w for w in report['warnings']))

    def test_a_personal_folder_is_not_packed_as_a_whole(self):
        home = tempfile.mkdtemp(dir=self.root)
        desktop = os.path.join(home, 'Desktop')
        os.makedirs(desktop)
        for name in ('tool.bat', 'passwords.txt'):
            with open(os.path.join(desktop, name), 'w', encoding='utf-8') as fh:
                fh.write('x')
        with mock.patch.dict(os.environ, {'USERPROFILE': home, 'HOME': home}):
            report = registry.inspect_folder(os.path.join(desktop, 'tool.bat'))['candidates'][0]
        self.assertFalse({o['id']: o['default'] for o in report['options']}['bundleAssets'])

    def staged_by_node(self, folder, entry, options=None):
        """The files a Node.js build would pack, without running npm or PyInstaller."""
        from h2e import script_builder
        seen = []

        def pack(build, *_args):
            seen.extend(sorted(os.path.relpath(os.path.join(r, f), build.stage_dir) for r, _d, fs in os.walk(build.stage_dir) for f in fs))
            raise script_builder.BuildError('stop here')
        with mock.patch.object(script_builder.Build, 'pack', pack), mock.patch('h2e.backends.node_script_backend.prepare_node_runtime', return_value=('x', 'v')):
            registry.build('node', {'dir': folder, 'name': 'X', 'selectedEntry': entry}, {'name': 'X', 'outputDir': os.path.join(self.root, 'out'), 'options': options or {}}, jobs.Job('t'))
        return seen

    @unittest.skipUnless(shutil.which('node'), 'Node.js is not installed')
    def test_node_never_packs_private_files(self):
        home = tempfile.mkdtemp(dir=self.root)
        desktop = os.path.join(home, 'Desktop')
        os.makedirs(desktop)
        for name in ('tool.js', 'passwords.txt'):
            with open(os.path.join(desktop, name), 'w', encoding='utf-8') as fh:
                fh.write('1')
        project = self.make({'package.json': {'main': 'a.js'}, 'a.js': '', 'data.json': '', '.npmrc': '//r/:_authToken=npm_secret', '.env.local': 'K=v'})
        with mock.patch.dict(os.environ, {'USERPROFILE': home, 'HOME': home}):
            self.assertEqual(self.staged_by_node(desktop, 'tool.js'), ['tool.js'])
            self.assertEqual(self.staged_by_node(project, 'a.js'), ['a.js', 'data.json', 'package.json'])

    def loose(self, files):
        home = tempfile.mkdtemp(dir=self.root)
        desktop = os.path.join(home, 'Desktop')
        for rel, text in files.items():
            path = os.path.join(desktop, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as fh:
                fh.write(text)
        patch = mock.patch.dict(os.environ, {'USERPROFILE': home, 'HOME': home})
        patch.start()
        self.addCleanup(patch.stop)
        return desktop

    @unittest.skipUnless(shutil.which('node'), 'Node.js is not installed')
    def test_a_loose_node_script_takes_along_only_the_files_it_uses(self):
        desktop = self.loose({
            'tool.js': "// see 'diary.txt'\nconst h = require('./helper');\nconst fs = require('fs');\nfs.readFileSync('data.json');\n"
                       "fs.readFileSync(path.join(__dirname, 'views', 'a.html'));\nserve(path.join(__dirname, 'public'));\n"
                       "fs.readFileSync('.env'); fs.readFileSync('../outside.txt'); open('Work'); fs.readdirSync(__dirname);\n",
            'helper.js': "export * from './lib/deep.mjs';", 'lib/deep.mjs': "import x from './more.mjs'; const again = require('../tool');",
            'lib/more.mjs': '', 'lib/unused.js': '', 'data.json': '{}', 'views/a.html': '', 'views/b.html': '', 'public/p.css': '', 'public/.env': 'K=v',
            'diary.txt': 'private', 'passwords.txt': 'private', '.env': 'K=v', 'Work/salary.xls': 'private'})
        report = registry.inspect_folder(os.path.join(desktop, 'tool.js'))['candidates'][0]
        options = {o['id']: o for o in report['options']}
        self.assertEqual([c['value'] for c in options['leaveOut']['choices']],
                         ['data.json', 'helper.js', 'lib/deep.mjs', 'lib/more.mjs', 'public/', 'views/a.html'])
        self.assertNotIn('passwords.txt', json.dumps(report))
        self.assertEqual(report['assets']['count'], 7)
        want = ['data.json', 'helper.js', 'lib/deep.mjs', 'lib/more.mjs', 'public/p.css', 'tool.js', 'views/a.html']
        self.assertEqual([f.replace(os.sep, '/') for f in self.staged_by_node(desktop, 'tool.js')], want)
        left = self.staged_by_node(desktop, 'tool.js', {'leaveOut': ['data.json', 'public/']})
        self.assertEqual([f.replace(os.sep, '/') for f in left], [f for f in want if f not in ('data.json', 'public/p.css')])

    def test_a_loose_script_that_opens_plain_file_names_starts_in_the_app(self):
        desktop = self.loose({'a.js': "require('fs').readFileSync('data.json')", 'b.js': "require('fs').readFileSync(__dirname + '/data.json')", 'data.json': ''})
        for name, want in (('a.js', 'app'), ('b.js', 'caller')):
            report = registry.inspect_folder(os.path.join(desktop, name))['candidates'][0]
            options = {o['id']: o for o in report['options']}
            self.assertEqual([c['value'] for c in options['leaveOut']['choices']], ['data.json'], name)
            self.assertEqual(options['workDir']['default'], want, name)

    def built(self, backend_id, candidate, result, config=None):
        with mock.patch.object(registry.get(backend_id), 'build', side_effect=result):
            return registry.build(backend_id, candidate, {'version': '1.0.0', **(config or {})}, jobs.Job('t'))

    def test_an_exe_saved_beside_a_loose_script_is_not_a_changed_project(self):
        desktop = self.loose({'tool.bat': 'x', 'tool.exe': 'old'})

        def build(*_a, touch=False):
            with open(os.path.join(desktop, 'tool.exe'), 'w', encoding='utf-8') as fh:
                fh.write('newer build')
            if touch:
                with open(os.path.join(desktop, 'tool.bat'), 'w', encoding='utf-8') as fh:
                    fh.write('changed')
            return {'success': True, 'exePath': os.path.join(desktop, 'tool.exe'), 'sizeMb': 1}
        self.assertTrue(self.built('batch', {'dir': desktop}, build)['sourceUnchanged'])
        self.assertFalse(self.built('batch', {'dir': desktop}, lambda *a: build(touch=True))['sourceUnchanged'])

    def test_desktop_apps_are_remembered_as_projects(self):
        from h2e.security import projects_root
        self.loose({'x.txt': ''})
        folder, other = self.make({'App.csproj': EXE}), self.make({'App.csproj': EXE})
        exe = os.path.join(folder, '..', 'App.exe')
        ok = lambda *a: {'success': True, 'path': exe, 'bytes': 1048576}
        candidate = {'dir': folder, 'kind': 'dotnet', 'project': 'App', 'name': 'App', 'label': '.NET'}
        config = {'name': 'My App', 'outputType': 'folder', 'iconData': 'data:x', 'options': {'program': 'App.exe'}}
        read = lambda name: json.load(open(os.path.join(projects_root(), name, 'project.json'), encoding='utf-8'))
        for _ in range(2):
            self.built('source', candidate, ok, config)
        meta = read('My App')
        self.assertEqual((meta['kind'], meta['backendId'], meta['sourceFolder'], meta['app']), ('universal', 'source', folder, {'kind': 'dotnet', 'project': 'App'}))
        self.assertEqual((meta['analysis']['frameworkLabel'], meta['options']['options'], len(meta['builds'])), ('.NET', {'program': 'App.exe'}, 2))
        self.assertNotIn('iconData', meta['options'])
        self.built('source', {**candidate, 'dir': other}, ok, config)          # same name, other project: the first stays
        self.assertEqual(read('My App')['sourceFolder'], folder)
        self.assertEqual((read('My App (2)')['sourceFolder'], read('My App (2)')['name']), (other, 'My App'))
        self.built('source', candidate, lambda *a: {'success': False, 'error': 'x'}, {**config, 'name': 'Failed'})
        self.assertFalse(os.path.exists(os.path.join(projects_root(), 'Failed')))

    def test_env_values_never_reach_the_page(self):
        result = self.inspect({'package.json': {'main': 'server.js', 'dependencies': {'express': '5'}}, 'server.js': '', '.env': 'API_KEY=sup3r-s3cret-value'})
        self.assertEqual(result['candidates'][0]['env']['vars'][0]['name'], 'API_KEY')
        self.assertNotIn('sup3r-s3cret-value', json.dumps(result))

    def test_msi_is_only_offered_with_wix(self):
        files = {'main.py': 'print(1)'}
        with mock.patch.object(installer, 'find_wix', return_value=None):
            report = self.inspect(files)['candidates'][0]
            self.assertNotIn('msi', report['supportedOutputs'])
            self.assertIn('WiX', report['outputNotes']['msi'])
        with mock.patch.object(installer, 'find_wix', return_value='wix.exe'), mock.patch.object(installer, 'wix_version', return_value=(5, '5.0.2')):
            self.assertIn('msi', self.inspect(files)['candidates'][0]['supportedOutputs'])

    def test_build_refuses_bad_requests(self):
        folder = self.make({'main.ps1': ''})
        for backend_id, candidate, config in (('nope', {'dir': folder}, {}), ('powershell', {}, {}), ('powershell', {'dir': folder + 'x'}, {}),
                                              ('powershell', {'dir': folder}, {'entry': '../x.ps1'}), ('powershell', {'dir': folder}, {'name': 'a/b'})):
            with self.assertRaises(ValueError):
                registry.build(backend_id, candidate, config, jobs.Job('t'))

    def test_build_refuses_a_destination_inside_the_project(self):
        folder = self.make({'main.ps1': '', 'package.json': {'main': 'i.js'}, 'i.js': ''})
        home = tempfile.mkdtemp(dir=self.root)
        with mock.patch.dict(os.environ, {'USERPROFILE': home, 'HOME': home}):
            for backend_id in ('powershell', 'node', 'python', 'web'):
                if backend_id in ('python', 'web'):
                    folder = self.make({'main.py': '', 'index.html': ''})
                result = registry.build(backend_id, {'dir': folder, 'name': 'X'}, {'name': 'X', 'outputDir': os.path.join(folder, 'out')}, jobs.Job('t'))
                self.assertFalse(result['success'], backend_id)
                self.assertIn('outside your source', result['error'], backend_id)


class RebuildTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.src = os.path.join(self.root, 'web')
        os.makedirs(self.src)
        with open(os.path.join(self.src, 'index.html'), 'w') as fh:
            fh.write('<h1>x</h1>')
        self.record = os.path.join(self.root, 'data', 'project.json')
        os.makedirs(os.path.dirname(self.record))

    def build(self, **config):
        candidate = registry.inspect_folder(self.src)['candidates'][0]
        return registry.build('web', candidate, {'name': 'Shop', 'version': '1.0.0', **config}, mock.Mock())

    def test_a_cancelled_rebuild_keeps_the_app_in_projects(self):
        def create(_data):
            with open(self.record, 'w') as fh:
                fh.write('{}')
            return {'success': True}, 200
        with mock.patch.object(web_backend, 'project_dir_for', return_value=os.path.dirname(self.record)), \
                mock.patch.object(web_backend.projects, 'create', create), \
                mock.patch.object(web_backend.exe_build, 'build_exe', side_effect=jobs.JobCancelled()):
            with self.assertRaises(jobs.JobCancelled):
                self.build()
            self.assertFalse(os.path.exists(self.record))        # the first build: nothing was built yet
            with open(self.record, 'w') as fh:
                fh.write('{"builds": [1]}')
            with self.assertRaises(jobs.JobCancelled):
                self.build()
            with open(self.record) as fh:
                self.assertEqual(fh.read(), '{"builds": [1]}')

    def test_a_version_an_msi_cannot_have_is_said_before_the_build(self):
        with mock.patch.object(web_backend.exe_build, 'build_exe') as made, self.assertRaisesRegex(ValueError, '255'):
            self.build(version='2026.1.0', outputType='msi')
        made.assert_not_called()


if __name__ == '__main__':
    unittest.main()
