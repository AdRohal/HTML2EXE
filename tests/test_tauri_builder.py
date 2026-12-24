import json
import os
import tempfile
import unittest
from unittest import mock

from h2e import tauri_builder as t


def project(root, bundle=None):
    for d in ('src-tauri/icons', 'public/models/big', 'backups', 'src'):
        os.makedirs(os.path.join(root, d))
    with open(os.path.join(root, 'src-tauri', 'tauri.conf.json'), 'w') as f:
        json.dump({'productName': 'Demo', 'version': '1.0.0', 'bundle': bundle or {}}, f)
    with open(os.path.join(root, 'public', 'logo.svg'), 'w') as f:
        f.write('<svg/>')
    with open(os.path.join(root, 'LICENSE'), 'w') as f:
        f.write('x')


class TauriBuilderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        project(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_detects_and_plans(self):
        self.assertTrue(t.is_tauri(self.root))
        self.assertFalse(t.is_tauri(os.path.join(self.root, 'src')))
        p = t.plan(self.root)
        self.assertEqual(p['license'], 'LICENSE')
        self.assertIn('backups', p['neverShipped'])
        self.assertIn('public/models', [e['path'] for e in p['optional']])

    def test_only_public_paths_can_be_left_out(self):
        got = t.safe_excludes(self.root, ['public/models', 'src', '../x', 'public', 'public/../src'])
        self.assertEqual([os.path.basename(g) for g in got], ['models'])

    def test_licence_added_but_the_projects_own_choice_wins(self):
        self.assertIn('licenseFile', t.build_config(self.root, self.root)['bundle'])
        with open(os.path.join(self.root, 'src-tauri', 'tauri.conf.json'), 'w') as f:
            json.dump({'bundle': {'licenseFile': 'a', 'windows': {'nsis': {}, }}}, f)
        with open(os.path.join(self.root, 'src-tauri', 'tauri.conf.json'), 'w') as f:
            json.dump({'bundle': {'licenseFile': 'a', 'windows': {'nsis': {'installMode': 'currentUser'}}}}, f)
        self.assertEqual(t.build_config(self.root, self.root), {})

    def test_stale_expert_stops_the_build(self):
        os.makedirs(os.path.join(self.root, 'mt5', 'Experts'))
        os.makedirs(os.path.join(self.root, 'node_modules'))
        for name, age in (('A.ex5', 10000), ('A.mq5', 0)):
            path = os.path.join(self.root, 'mt5', 'Experts', name)
            open(path, 'w').close()
            when = os.path.getmtime(path) - age
            os.utime(path, (when, when))
        # past the Rust and CLI checks, so the refusal really comes from the expert
        with mock.patch.object(t.shutil, 'which', return_value='x'), mock.patch.object(t, 'tauri_cli', return_value=['x']):
            result = t.build(self.root)
        self.assertFalse(result['success'])
        self.assertIn('A.ex5 is older than A.mq5', result['error'])

    def test_a_folder_name_with_a_space_does_not_break_the_compiler_flags(self):
        root = os.path.join('C:' + os.sep, 'my projects', 'app')
        env = {}
        t.hide_user_paths(env, root, root)
        flags = env['CARGO_ENCODED_RUSTFLAGS'].split('\x1f')
        self.assertIn(f'--remap-path-prefix={root}=src', flags)
        self.assertTrue(all(f.startswith('--remap-path-prefix=') for f in flags))
        self.assertTrue(all(f.startswith('/d1trimfile:') for f in env['CFLAGS'].split()))
        env = {'RUSTFLAGS': '-Cdebuginfo=0'}
        t.hide_user_paths(env, root, root)
        self.assertNotIn('CARGO_ENCODED_RUSTFLAGS', env)

    # -- portable .exe, app folder -----------------------------------------------------------------------------------
    def write(self, rel, text='x'):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            f.write(text if isinstance(text, str) else json.dumps(text))

    def run_build(self, out_type):
        exe = os.path.join(self.root, 'target', 'release', 'demo.exe')
        self.write('target/release/demo.exe', 'program')
        os.makedirs(os.path.join(self.root, 'node_modules'), exist_ok=True)
        seen, out = [], os.path.join(self.root, 'made')

        def run(cmd, **_):
            seen.append(cmd)
            return mock.Mock(returncode=0, stdout=f'\x1b[1m    Built\x1b[0m application at: {exe}\n')
        with mock.patch.object(t.shutil, 'which', side_effect=lambda n: None if n == 'corepack' else 'x'), mock.patch.object(t.jobs, 'run', run), \
                mock.patch.object(t, 'tauri_cli', return_value=['tauri']), \
                mock.patch('h2e.source_builder.cargo_metadata', return_value={'target_directory': os.path.join(self.root, 'target')}):
            return t.build(self.root, out_dir=out, options={'name': 'My App', 'version': '2.0.0', 'outputType': out_type}), seen

    def test_portable_is_the_program_itself(self):
        result, seen = self.run_build('portable')
        self.assertTrue(result['success'], result)
        self.assertEqual(result['kind'], 'portable')
        with open(result['path']) as f:
            self.assertEqual(f.read(), 'program')
        self.assertTrue(result['path'].endswith('.exe') and os.path.isfile(result['path'] + '.sha256'))
        self.assertIn('--no-bundle', seen[0])

    def test_files_the_app_needs_go_next_to_the_program(self):
        self.write('data/a/b.txt')
        self.write('src-tauri/models/one.bin')
        self.write('src-tauri/bin/tool-x86_64-pc-windows-msvc.exe')
        self.write('src-tauri/tauri.conf.json', {'productName': 'Demo', 'bundle': {
            'resources': ['../data', 'models/*.bin'], 'externalBin': ['bin/tool']}})
        places = {p.replace(os.sep, '/') for _s, p in t.beside_program(self.root)}
        self.assertEqual(places, {'_up_/data/a/b.txt', 'models/one.bin', 'tool.exe'})
        self.assertIn('Application folder', self.run_build('portable')[0]['error'])
        result, _ = self.run_build('folder')
        self.assertTrue(result['success'], result)
        for place in places:
            self.assertTrue(os.path.isfile(os.path.join(result['path'], place)), place)

    def test_resources_with_their_own_target(self):
        self.write('src-tauri/x/one.txt')
        self.write('src-tauri/x/sub/two.txt')
        self.write('src-tauri/tauri.conf.json', {'bundle': {'resources': {'x': 'docs', 'x/one.txt': 'read.me'}}})
        self.assertEqual({p.replace(os.sep, '/') for _s, p in t.beside_program(self.root)}, {'docs/one.txt', 'docs/sub/two.txt', 'read.me'})


if __name__ == '__main__':
    unittest.main()
