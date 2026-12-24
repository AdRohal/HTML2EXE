import base64
import io
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from h2e import source_builder as s
from h2e import tauri_builder as t


def write(root, rel, text=''):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


class SourceBuilderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        env = mock.patch.dict(os.environ, {'LOCALAPPDATA': self.root + '-local'})       # build copies go there
        env.start()
        self.addCleanup(shutil.rmtree, self.root + '-local', True)
        self.addCleanup(env.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def monorepo(self):
        write(self.root, 'package.json', json.dumps({'packageManager': 'pnpm@10.0.0'}))
        write(self.root, 'pnpm-workspace.yaml', 'packages: [apps/*]')
        write(self.root, 'apps/desktop/package.json', json.dumps({'dependencies': {'react': '19'}}))
        write(self.root, 'apps/desktop/src-tauri/tauri.conf.json', json.dumps({'productName': 'Desk', 'version': '0.1.0'}))
        write(self.root, 'backups/old/src-tauri/tauri.conf.json', '{}')
        return os.path.join(self.root, 'apps', 'desktop')

    def test_finds_a_tauri_app_inside_a_monorepo_and_skips_backups(self):
        app = self.monorepo()
        found = s.find_apps(self.root)
        self.assertEqual([(a['kind'], a['name'], a['rel']) for a in found], [('tauri', 'Desk', 'apps/desktop')])
        self.assertEqual(os.path.normcase(t.workspace_root(app)), os.path.normcase(self.root))
        self.assertEqual(t.install_command(self.root)[-2:], ['pnpm', 'install'])
        write(app, 'public/favicon.png')
        p = s.plan(found[0])
        self.assertEqual((p['name'], p['frontEnd']), ('Desk', 'React'))
        self.assertTrue(p['install'])

    def test_picking_the_source_folder_of_an_app_finds_the_app(self):
        app = self.monorepo()
        os.makedirs(os.path.join(app, 'src'))
        self.assertEqual(s.find_apps(os.path.join(app, 'src'))[0]['name'], 'Desk')

    def test_missing_resource_is_reported_and_stops_the_build(self):
        write(self.root, 'src-tauri/tauri.conf.json', json.dumps({'bundle': {'resources': {'../gone.bin': 'gone.bin'}}}))
        self.assertEqual(t.missing_resources(self.root), ['../gone.bin'])
        self.assertTrue(any('gone.bin' in n for n in t.plan(self.root)['problems']))
        self.assertFalse(t.build(self.root)['success'])

    def test_version_mismatch_warning_names_the_packages(self):
        log = 'Error Found version mismatched Tauri packages.\ntauri (v2.13.0) : @tauri-apps/api (v2.11.1)\n'
        self.assertIn('@tauri-apps/api@~2.13', t.mismatch_warning(log))

    def test_chosen_name_version_publisher_and_icon_go_into_the_build_only(self):
        app = self.monorepo()
        conf = os.path.join(app, 'src-tauri', 'tauri.conf.json')
        with open(conf, encoding='utf-8') as f:
            before = f.read()
        from PIL import Image
        buf = io.BytesIO()
        Image.new('RGBA', (64, 32), (200, 0, 0, 255)).save(buf, 'PNG')
        icon = 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode()
        options = t.clean_options({'name': 'My App', 'version': '2.0.1', 'publisher': 'Me', 'iconData': icon})
        add = t.build_config(app, self.root, options)
        self.assertEqual((add['productName'], add['version'], add['bundle']['publisher']), ('My App', '2.0.1', 'Me'))
        with Image.open(add['bundle']['icon'][0]) as png:
            self.assertEqual(png.size, (256, 256))
        self.assertTrue(add['bundle']['windows']['nsis']['installerIcon'].endswith('.ico'))
        with open(conf, encoding='utf-8') as f:
            self.assertEqual(f.read(), before)

    def test_setup_file_gets_the_apps_own_icon(self):
        app = self.monorepo()
        write(app, 'src-tauri/icons/icon.ico')
        self.assertTrue(t.build_config(app, self.root)['bundle']['windows']['nsis']['installerIcon'].endswith('icon.ico'))

    def test_unusable_name_or_version_is_refused(self):
        for bad in ({'name': 'a/b'}, {'name': '..'}, {'version': '1.0'}):
            with self.assertRaises(ValueError):
                t.clean_options(bad)

    def test_plain_rust_program_but_not_a_library(self):
        write(self.root, 'Cargo.toml', '[package]\nname = "tool"\nversion = "1.2.0"')
        write(self.root, 'src/main.rs', 'fn main() {}')
        write(self.root, 'lib/Cargo.toml', '[package]\nname = "lib"\nversion = "1.0.0"')
        write(self.root, 'lib/src/lib.rs')
        self.assertEqual([(a['kind'], a['name']) for a in s.find_apps(self.root)], [('rust', 'tool')])
        self.assertFalse(s.build(os.path.join(self.root, 'lib'), 'rust')['success'])


if __name__ == '__main__':
    unittest.main()
