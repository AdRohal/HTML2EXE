import json
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from h2e import command_builder as c
from h2e import jobs
from h2e import source_builder as s
from h2e.backends import registry


def write(root, rel, text=''):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


class CommandBuilderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        env = mock.patch.dict(os.environ, {'LOCALAPPDATA': self.root + '-local'})       # build copies go there
        env.start()
        self.addCleanup(shutil.rmtree, self.root + '-local', True)
        self.addCleanup(env.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def test_each_kind_is_detected_with_a_command(self):
        write(self.root, 'e/package.json', json.dumps({'name': 'shell', 'devDependencies': {'electron': '30'}}))
        write(self.root, 'n/Desk.csproj', '<Project Sdk="Microsoft.NET.Sdk"><OutputType>WinExe</OutputType></Project>')
        write(self.root, 'lib/Lib.csproj', '<Project Sdk="Microsoft.NET.Sdk"></Project>')
        write(self.root, 'g/go.mod')
        write(self.root, 'g/app.go', 'package main\n')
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

    def test_go_programs_keep_their_console_unless_they_have_a_window(self):
        write(self.root, 'go.mod', 'module x')
        write(self.root, 'cmd/server/main.go', '// hi\npackage main\n')
        write(self.root, 'cmd/shared/x.go', 'package shared\n')
        self.assertEqual(c.detect(self.root), [('go', 'server')])
        command = c.recipe('go', self.root, 'server')[0]
        self.assertIn('"./cmd/server"', command)
        self.assertNotIn('windowsgui', command)
        write(self.root, 'go.mod', 'module x\nrequire fyne.io/fyne/v2 v2.5.0')
        self.assertIn('windowsgui', c.recipe('go', self.root, 'server')[0])

    def test_versions_are_read_from_the_project(self):
        write(self.root, 'CMakeLists.txt', 'project(Demo\n  VERSION 1.2 LANGUAGES CXX)')
        write(self.root, 'pubspec.yaml', 'name: x\nversion: 3.4.5+6\n')
        self.assertEqual((c._own_version('cmake', self.root), c._own_version('flutter', self.root), c._own_version('go', self.root)), ('1.2.0', '3.4.5', ''))

    def test_the_visual_c_files_go_next_to_a_program_that_asks_for_them(self):
        app, vs = os.path.join(self.root, 'app'), 'pf/Microsoft Visual Studio/2022/X/VC/Redist/MSVC/%s/x64/Microsoft.VC143.CRT/'
        head = b'MZ' + bytes(58) + (64).to_bytes(4, 'little') + b'PE\0\0'
        write(self.root, 'app/a.exe')
        def program(machine, text):
            with open(os.path.join(app, 'a.exe'), 'wb') as fh:
                fh.write(head + machine + text)
        with mock.patch.dict(os.environ, {'ProgramFiles': os.path.join(self.root, 'pf'), 'ProgramFiles(x86)': os.path.join(self.root, 'none')}):
            program(b'\x64\x86', b'KERNEL32.dll')
            self.assertTrue(c.add_vc_runtime(app))
            program(b'\x64\x86', b'VCRUNTIME140.dll')
            self.assertFalse(c.add_vc_runtime(app))              # not on this PC
            for version in ('14.9.1', '14.44.1'):
                for name in c.VC_FILES:
                    write(self.root, vs % version + name, version)
            program(b'\x4c\x01', b'VCRUNTIME140.dll')
            self.assertFalse(c.add_vc_runtime(app))              # a 32-bit program cannot use them
            self.assertEqual(os.listdir(app), ['a.exe'])
            program(b'\x64\x86', b'VCRUNTIME140.dll')
            self.assertTrue(c.add_vc_runtime(app))
        self.assertEqual(sorted(os.listdir(app)), ['a.exe', *c.VC_FILES])
        with open(os.path.join(app, 'msvcp140.dll')) as fh:
            self.assertEqual(fh.read(), '14.44.1')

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

    def test_folder_output_mode_copies_payload_with_sha256(self):
        payload = os.path.join(self.root, 'built')
        write(payload, 'MyApp.exe', 'binary')
        write(payload, 'data.txt', 'hello')
        dest_root = os.path.join(self.root, 'dest')
        res = c._package(c._Printed(), payload, os.path.join(payload, 'MyApp.exe'),
                         'MyApp', '1.2.0', '', None, self.root, dest_root, 'folder')
        self.assertTrue(res['success'])
        self.assertEqual(res['kind'], 'folder')
        self.assertTrue(os.path.isfile(os.path.join(res['path'], 'MyApp.exe')))
        self.assertTrue(os.path.isfile(os.path.join(res['path'], 'data.txt')))
        self.assertTrue(os.path.isfile(os.path.join(res['path'], 'SHA256.txt')))

    def test_source_build_rejects_output_dir_inside_source(self):
        app = os.path.join(self.root, 'app')
        os.makedirs(app)
        res = s.build(app, 'custom', out_dir=os.path.join(app, 'out'), options={'command': 'echo hi', 'output': 'dist'})
        self.assertFalse(res['success'])
        self.assertIn('outside your source project folder', res['error'])

    def test_build_output_goes_outside_the_project(self):
        temp = os.path.join('C:' + os.sep, 'Temp Dir', 'out')
        for kind in ('electron', 'dotnet', 'go', 'cmake'):
            command, output = c.redirect_output(*c.recipe(kind, self.root, 'My App'), temp)
            self.assertNotIn(c.OUT, command.replace(temp, ''), kind)
            self.assertIn('"' + temp, command, kind)
            self.assertTrue(output.startswith(temp), kind)
        self.assertEqual(c.redirect_output('make "h2e-out/a b" ./my-h2e-out h2e-out-old', 'dist', temp),
                         ('make "' + os.path.join(temp, 'a b') + '" ./my-h2e-out h2e-out-old', 'dist'))

    def test_a_command_build_leaves_the_project_as_it_was(self):
        app, dest = os.path.join(self.root, 'app'), os.path.join(self.root, 'dest')
        write(app, 'tool.txt', 'MZ')
        command = 'mkdir h2e-out && copy tool.txt h2e-out\\app.exe'
        for out_type, made in (('folder', os.path.join('app-1.0.0', 'app.exe')), ('portable', 'app.exe')):
            result = s.build(app, 'custom', out_dir=dest, options={'command': command, 'output': 'h2e-out', 'outputType': out_type})
            self.assertTrue(result['success'], result)
            self.assertTrue(os.path.isfile(os.path.join(dest, made)))
            self.assertEqual(os.listdir(app), ['tool.txt'])

    def own(self, command, output='dist'):
        return s.build(os.path.join(self.root, 'app'), 'custom', out_dir=os.path.join(self.root, 'dest'),
                       options={'command': command, 'output': output, 'outputType': 'folder'})

    def test_an_old_program_never_passes_for_a_new_one(self):
        write(os.path.join(self.root, 'app'), 'a.txt', 'x')
        self.assertTrue(self.own('mkdir dist && echo MZ> dist\\app.exe')['success'])
        self.assertIn('made no folder', self.own('echo nothing built')['error'])
        write(os.path.join(self.root, 'app'), 'dist/app.exe', 'MZ')           # the person's own folder is packed as it is
        self.assertTrue(self.own('echo nothing built')['success'])

    def test_a_text_file_is_not_a_program(self):
        write(os.path.join(self.root, 'app'), 'a.txt', 'x')
        self.assertIn('not a Windows program', self.own('mkdir dist && echo hello> dist\\app.exe')['error'])

    def test_a_failing_command_says_its_last_line(self):
        write(os.path.join(self.root, 'app'), 'a.txt', 'x')
        job = jobs.start_job('t', lambda _job: self.own('echo The licence is missing && exit 3'))
        while job.status == 'running':
            time.sleep(0.05)
        self.assertIn('error 3', job.result['error'])
        self.assertIn('The licence is missing', job.result['error'])

    def test_dotnet_details_come_from_the_project_file(self):
        app = os.path.join(self.root, 'app')
        write(app, 'Shop.csproj', '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>WinExe</OutputType><Version>3.4.5</Version>'
                                  '<Company>Me Ltd</Company></PropertyGroup><None Update="a.txt"><CopyToOutputDirectory>Always</CopyToOutputDirectory></None></Project>')
        plan = c.plan({'kind': 'dotnet', 'dir': app, 'name': 'Shop'})
        self.assertEqual((plan['version'], plan['publisher'], plan['filesBeside']), ('3.4.5', 'Me Ltd', True))

    def test_old_dotnet_projects_are_not_offered(self):
        app = os.path.join(self.root, 'app')
        write(app, 'Old.csproj', '<Project ToolsVersion="15.0"><PropertyGroup><OutputType>WinExe</OutputType></PropertyGroup></Project>')
        got = registry.inspect_folder(app)
        self.assertEqual([x['backendId'] for x in got['candidates']], ['custom'])
        self.assertIn('old .NET Framework', got['diagnostics']['unsupportedReason'])

    def test_electron_from_the_workspace_root(self):
        write(self.root, 'node_modules/electron/package.json', '{"version": "40.1.2"}')
        app = os.path.join(self.root, 'apps', 'chat')
        os.makedirs(app)
        self.assertEqual(c._electron_version(app, self.root), '40.1.2')
        write(app, 'node_modules/electron/package.json', '{"version": "39.0.0"}')
        self.assertEqual(c._electron_version(app, self.root), '')

    def test_a_typing_mistake_never_turns_an_app_into_a_website(self):
        app = os.path.join(self.root, 'app')
        write(app, 'package.json', '{\n "name": "x",\n "devDependencies": {"electron": "40",}\n}')
        write(app, 'index.html', 'x')
        write(app, 'src/index.html', 'x')
        got = registry.inspect_folder(app)
        self.assertEqual([x['backendId'] for x in got['candidates']], ['custom'])
        self.assertIn('package.json has a mistake in line 3', got['diagnostics']['unsupportedReason'])

    def test_portable_needs_a_program_that_is_one_file(self):
        app = os.path.join(self.root, 'app')
        os.makedirs(app)
        result = s.build(app, 'custom', out_dir=os.path.join(self.root, 'dest'), options={
            'command': 'mkdir h2e-out && echo MZ> h2e-out\\app.exe && echo x> h2e-out\\need.dll', 'output': 'h2e-out', 'outputType': 'portable'})
        self.assertIn('need.dll', result['error'])

    def test_folder_output_never_replaces_a_folder_it_did_not_make(self):
        app, dest = os.path.join(self.root, 'app'), os.path.join(self.root, 'dest')
        os.makedirs(app)
        write(dest, 'app-1.0.0/photo.txt', 'mine')
        result = s.build(app, 'custom', out_dir=dest, options={'command': 'mkdir h2e-out && echo MZ> h2e-out\\app.exe', 'output': 'h2e-out', 'outputType': 'folder'})
        self.assertIn('already exists', result['error'])
        self.assertTrue(os.path.isfile(os.path.join(dest, 'app-1.0.0', 'photo.txt')))


if __name__ == '__main__':
    unittest.main()
