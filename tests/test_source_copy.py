"""Desktop apps are built in a private copy: the source folder is never written to."""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from h2e import source_builder, source_copy  # noqa: E402


def write(root, rel, text='x'):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as fh:
        fh.write(text)
    return path


class SourceCopyTests(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix='h2e-copy-'))
        self.addCleanup(shutil.rmtree, self.root, True)
        patch = mock.patch.dict(os.environ, {'LOCALAPPDATA': os.path.join(self.root, 'local')})
        patch.start()
        self.addCleanup(patch.stop)
        self.app = os.path.join(self.root, 'my app')
        os.makedirs(self.app)

    def test_a_messy_build_command_cannot_touch_the_source(self):
        write(self.app, 'main.txt', 'original')
        before = source_copy.snapshot(self.app)
        result = source_builder.build(self.app, 'custom', out_dir=os.path.join(self.root, 'dest'), options={
            'command': 'mkdir made && echo MZ> made\\app.exe && echo changed> main.txt && echo x> extra.txt', 'output': 'made', 'outputType': 'folder'})
        self.assertTrue(result['success'], result)
        self.assertEqual(source_copy.snapshot(self.app), before)
        self.assertEqual(os.listdir(self.app), ['main.txt'])
        with open(os.path.join(self.app, 'main.txt'), encoding='utf-8') as fh:
            self.assertEqual(fh.read(), 'original')

    def test_folder_output_still_refuses_to_replace_the_source(self):
        app = os.path.join(self.root, 'dest', 'app-1.0.0')
        write(app, 'SHA256.txt')
        result = source_builder.build(app, 'custom', out_dir=os.path.join(self.root, 'dest'), options={
            'name': 'app', 'command': 'mkdir made && echo MZ> made\\app.exe', 'output': 'made', 'outputType': 'folder'})
        self.assertFalse(result['success'])
        self.assertEqual(os.listdir(app), ['SHA256.txt'])

    def test_second_copy_follows_the_source_and_keeps_build_caches(self):
        write(self.app, 'a.txt', 'one'); write(self.app, 'old.txt'); write(self.app, 'node_modules/x/i.js'); write(self.app, '.env', 'K=v')
        with source_copy.private_copy(self.app) as copy:
            self.assertEqual(os.path.basename(copy), 'my app')
            self.assertEqual(sorted(os.listdir(copy)), ['.env', 'a.txt', 'old.txt'])
            write(copy, 'node_modules/y/i.js'); write(copy, 'a.txt', 'changed by the build')
        self.assertFalse(os.path.exists(os.path.join(copy, '.env')), 'secrets must not stay in the copy')
        os.remove(os.path.join(self.app, 'old.txt')); write(self.app, 'new.txt')
        with source_copy.private_copy(self.app) as again:
            self.assertEqual(again, copy)
            self.assertEqual(sorted(os.listdir(again)), ['.env', 'a.txt', 'new.txt', 'node_modules'])
            with open(os.path.join(again, 'a.txt'), encoding='utf-8') as fh:
                self.assertEqual(fh.read(), 'one')

    def test_only_real_caches_are_left_out(self):
        for rel in ('src-tauri/Cargo.toml', 'src-tauri/target/big.bin', 'docs/target/page.txt', 'App.csproj', 'obj/x', 'dist/index.html', '.git/HEAD'):
            write(self.app, rel)
        with source_copy.private_copy(self.app) as copy:
            have = {os.path.relpath(os.path.join(r, f), copy).replace(os.sep, '/') for r, _d, fs in os.walk(copy) for f in fs}
        self.assertEqual(have, {'src-tauri/Cargo.toml', 'docs/target/page.txt', 'App.csproj', 'dist/index.html', '.git/HEAD'})

    def test_shared_folders_beside_the_app_come_along_but_nothing_else(self):
        write(self.app, 'App.csproj', '<ProjectReference Include="..\\Lib\\Lib.csproj" />')
        write(self.root, 'Lib/Lib.csproj', '<ProjectReference Include="..\\Core\\Core.csproj" />'); write(self.root, 'Core/Core.csproj', ''); write(self.root, 'private/photo.txt')
        with source_copy.private_copy(self.app) as copy:
            parent = os.path.dirname(copy)
            self.assertTrue(os.path.isfile(os.path.join(parent, 'Lib', 'Lib.csproj')))
            self.assertTrue(os.path.isfile(os.path.join(parent, 'Core', 'Core.csproj')))
            self.assertFalse(os.path.exists(os.path.join(parent, 'private')))

    def test_an_app_in_a_monorepo_gets_the_whole_workspace(self):
        write(self.app, 'package.json', '{"workspaces": ["apps/*"]}'); write(self.app, 'apps/desk/package.json', '{}'); write(self.app, 'packages/ui/i.js')
        with source_copy.private_copy(os.path.join(self.app, 'apps', 'desk')) as copy:
            self.assertTrue(os.path.isfile(os.path.join(copy, '..', '..', 'packages', 'ui', 'i.js')))

    def test_changes_are_named(self):
        write(self.app, 'a.txt'); write(self.app, 'b.txt')
        before = source_copy.snapshot(self.app)
        self.assertEqual(source_copy.changes(before, source_copy.snapshot(self.app)), [])
        write(self.app, 'a.txt', 'longer'); os.remove(os.path.join(self.app, 'b.txt')); write(self.app, 'sub/c.txt')
        self.assertEqual(source_copy.changes(before, source_copy.snapshot(self.app)), ['a.txt', 'b.txt', os.path.join('sub', 'c.txt')])


if __name__ == '__main__':
    unittest.main()
