import json
import os
import tempfile
import unittest

from h2e import command_builder as c
from h2e import source_builder as s


def write(root, rel, text=''):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


class CommandBuilderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_each_kind_is_detected_with_a_command(self):
        write(self.root, 'e/package.json', json.dumps({'name': 'shell', 'devDependencies': {'electron': '30'}}))
        write(self.root, 'n/Desk.csproj', '<Project Sdk="Microsoft.NET.Sdk"><OutputType>WinExe</OutputType></Project>')
        write(self.root, 'lib/Lib.csproj', '<Project Sdk="Microsoft.NET.Sdk"></Project>')
        write(self.root, 'g/go.mod')
        write(self.root, 'g/main.go')
        write(self.root, 'f/pubspec.yaml')
        write(self.root, 'f/windows/x')
        found = {a['kind']: a['name'] for a in s.find_apps(self.root)}
        self.assertEqual(found, {'electron': 'shell', 'dotnet': 'Desk', 'go': 'g', 'flutter': 'f'})
        for app in s.find_apps(self.root):
            self.assertTrue(all(c.recipe(app['kind'], app['dir'], app['name'])), app['kind'])

    def test_chosen_details_reach_the_dotnet_build(self):
        cmd, out = c.recipe('dotnet', self.root, 'Desk', {'version': '2.0.0', 'publisher': 'A & B "x"'})
        self.assertIn('-p:Version="2.0.0"', cmd)
        self.assertIn('-p:Company="A & B x"', cmd)
        self.assertEqual(out, c.OUT)

    def test_the_project_folder_and_secrets_are_never_packed(self):
        write(self.root, 'app/out/.env', 'KEY=1')
        app = os.path.join(self.root, 'app')
        for bad in ('.', '..', '', 'missing', 'out'):
            with self.assertRaises(ValueError):
                c.output_folder(app, bad)

    def test_program_to_start(self):
        for name in ('My-App.exe', 'createdump.exe', 'tool.exe'):
            write(self.root, name)
        self.assertEqual(os.path.basename(c.main_program(self.root, '', 'My App')), 'My-App.exe')
        self.assertEqual(os.path.basename(c.main_program(self.root, 'tool', 'x')), 'tool.exe')
        with self.assertRaisesRegex(ValueError, 'My-App.exe, tool.exe'):
            c.main_program(self.root, '', 'other')

    def test_a_failing_command_is_reported(self):
        result = c.build(self.root, 'custom', {'command': 'exit 3', 'output': 'out'}, self.root)
        self.assertEqual(result['error'], 'The build command failed. The log shows the reason.')
        self.assertFalse(c.build(self.root, 'custom', {}, self.root)['success'])


if __name__ == '__main__':
    unittest.main()
