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


if __name__ == '__main__':
    unittest.main()
