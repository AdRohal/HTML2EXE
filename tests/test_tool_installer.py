"""Installing tools from the GUI: only listed ids, only after consent, and PATH is refreshed afterwards."""
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from h2e import jobs, syscheck, tool_installer as t  # noqa: E402
from h2e import command_builder, dotnet_sdk as sdk, own_tools as own  # noqa: E402


class ToolInstallerTests(unittest.TestCase):
    def job(self, code=0):
        job = jobs.Job('t')
        job.run_cmd = mock.Mock(return_value=code)
        return job

    def test_only_listed_tools_are_accepted(self):
        for bad in ('', None, 'calc', 'node & calc', '../node', ['node'], {'id': 'node'}, 'OpenJS.NodeJS.LTS', 'flutter'):
            job = self.job()
            self.assertFalse(t.install(bad, True, job)['success'], bad)
            job.run_cmd.assert_not_called()

    def test_nothing_runs_without_consent(self):
        for answer in (False, None, 'true', 1):
            job = self.job()
            with mock.patch.object(t, 'winget', return_value='winget'):
                result = t.install('node', answer, job)
            self.assertFalse(result['success'])
            self.assertIn('accepted', result['error'])
            job.run_cmd.assert_not_called()

    def test_commands_are_argument_lists_with_the_official_id(self):
        with mock.patch.object(t, 'winget', return_value='W'):
            for tool_id, tool in t.TOOLS.items():
                if tool['method'] == 'winget':
                    cmd = t.command(tool_id)
                    self.assertEqual(cmd[:5], ['W', 'install', '--id', tool['package'], '--exact'])
                    self.assertIn('--accept-package-agreements', cmd)
                    self.assertIn('--accept-source-agreements', cmd)
                elif tool['method'] == 'pip':
                    self.assertEqual(t.command(tool_id)[:4], [sys.executable, '-m', 'pip', 'install'])
                    self.assertEqual(t.command(tool_id)[-1], tool['package'])

    def test_without_winget_the_page_offers_the_download_link(self):
        with mock.patch.object(t, 'winget', return_value=None):
            self.assertEqual(t.describe('node')['installable'], 'download')            # needs no winget
            self.assertIsNone(t.describe('go')['installable'])
            self.assertTrue(t.describe('go')['url'].startswith('https://'))
            result = t.install('go', True, self.job())
        self.assertFalse(result['success'])
        self.assertIn('winget', result['error'])

    def test_success_means_the_tool_is_really_there(self):
        with mock.patch.object(t, 'winget', return_value='W'), mock.patch.object(t, 'refresh_path') as refresh:
            with mock.patch.object(t, 'find', return_value='C:/go.exe'):
                self.assertTrue(t.install('go', True, self.job(1))['success'])        # winget: "already installed" is an error code
            with mock.patch.object(t, 'find', return_value=None):
                self.assertIn('Restart', t.install('go', True, self.job(0))['error'])
                self.assertIn('could not be installed', t.install('go', True, self.job(1))['error'])
            self.assertEqual(refresh.call_count, 3)

    def test_path_refresh_adds_new_folders_and_keeps_the_rest(self):
        with mock.patch.dict(os.environ, {'PATH': os.pathsep.join([r'C:\venv', r'C:\Windows'])}), \
                mock.patch.object(t, '_registry_paths', return_value=[r'C:\Windows\;C:\Go\bin', r'c:\go\BIN;;C:\Users\x\bin']):
            t.refresh_path()
            self.assertEqual(os.environ['PATH'].split(os.pathsep), [r'C:\venv', r'C:\Windows', r'C:\Go\bin', r'C:\Users\x\bin'])

    def test_system_check_tells_the_page_how_to_get_each_tool(self):
        with mock.patch.object(syscheck, '_version', return_value='1.0'), mock.patch.object(t, 'winget', return_value='W'):
            checks = {c['id']: c for c in syscheck.run_checks()['checks']}
        for tool_id in ('winget', 'rust', 'dotnet', 'go', 'flutter', 'cmake', 'pwsh', 'wix', 'cryptography'):
            self.assertIn(tool_id, checks)
        self.assertEqual((checks['go']['installable'], checks['go']['installId']), ('winget', 'go'))
        self.assertEqual(checks['pyinstaller']['installable'], 'pip')
        self.assertIsNone(checks['flutter']['installable'])


class DotnetSdkTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        for patch in (mock.patch.dict(os.environ, {'LOCALAPPDATA': self.root, 'PATH': os.path.join(self.root, 'pc')}),
                      mock.patch.object(t, '_registry_paths', return_value=[]),
                      mock.patch.object(shutil, 'disk_usage', return_value=mock.Mock(free=2**40))):
            patch.start()
            self.addCleanup(patch.stop)
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, 'w') as z:
            z.writestr('dotnet.exe', 'x')
            z.writestr('sdk/10.0.1/dotnet.dll', 'x')
        self.zip = packed.getvalue()

    def web(self, digest, moved=''):
        url = sdk.HOST + 'Sdk/x.zip'
        files = [{'name': f'dotnet-sdk-{rid}.zip', 'url': url, 'hash': digest} for rid in ('win-x64', 'win-arm64')]
        index = json.dumps({'latest-sdk': '10.0.1', 'releases': [{'sdk': {'version': '10.0.1', 'files': files}}]}).encode()

        def urlopen(address, timeout):
            answer = io.BytesIO(index if address == sdk.INDEX % 10 else self.zip)
            answer.geturl, answer.headers = (lambda: moved or address), {}
            return answer
        return mock.patch.object(own.urllib.request, 'urlopen', urlopen)

    def install(self, digest, moved=''):
        with self.web(digest, moved):
            return t.install('dotnet', True, mock.Mock(cancel_requested=False))

    def test_the_private_copy_is_used_when_the_pc_has_none(self):
        self.assertFalse(t.find('dotnet'))
        self.assertEqual(self.install(hashlib.sha512(self.zip).hexdigest())['success'], True)
        own = os.path.join(self.root, 'HTML2EXE', 'dotnet')
        self.assertEqual(os.path.normcase(t.find('dotnet')), os.path.normcase(os.path.join(own, 'dotnet.exe')))
        self.assertEqual(os.environ['PATH'].split(os.pathsep)[0], own)
        self.assertEqual(os.listdir(os.path.dirname(own)), ['dotnet'])

    def test_a_project_for_a_newer_dotnet_asks_for_the_newer_sdk(self):
        def tool(text, shared=''):
            for name, body in (('A.csproj', text), ('Directory.Build.props', shared)):
                with open(os.path.join(self.root, name), 'w') as fh:
                    fh.write(body)
            return sdk.tool_for(self.root, 'A.csproj')[0]
        self.assertEqual(tool('<TargetFramework>net8.0-windows</TargetFramework>'), 'dotnet')
        self.assertEqual(tool('<TargetFramework>net48</TargetFramework>'), 'dotnet')
        self.assertEqual(tool('<TargetFrameworks>net8.0;net11.0-windows</TargetFrameworks>'), 'dotnet11')
        self.assertEqual(tool('<Project/>', '<TargetFramework>net11.0</TargetFramework>'), 'dotnet11')
        self.install(hashlib.sha512(self.zip).hexdigest())       # version 10
        self.assertTrue(t.find('dotnet'))
        self.assertFalse(t.find('dotnet11'))
        os.rename(os.path.join(sdk.folder(), 'sdk', '10.0.1'), os.path.join(sdk.folder(), 'sdk', '11.0.101'))
        self.assertTrue(t.find('dotnet') and t.find('dotnet11'))

    def test_a_changed_or_moved_download_is_refused(self):
        self.assertFalse(self.install('0' * 128)['success'])
        self.assertFalse(self.install(hashlib.sha512(self.zip).hexdigest(), 'https://example.com/x.zip')['success'])
        self.assertEqual(os.listdir(os.path.join(self.root, 'HTML2EXE')), [])

    def test_a_pc_that_can_only_run_dotnet_programs_cannot_build(self):
        os.makedirs(os.path.join(self.root, 'pc'))
        with open(os.path.join(self.root, 'pc', 'dotnet.exe'), 'w') as fh:
            fh.write('x')
        self.assertFalse(t.find('dotnet'))
        old = os.path.join(self.root, 'pc', 'sdk', '8.0.100')
        os.makedirs(old)
        with open(os.path.join(old, 'dotnet.dll'), 'w') as fh:
            fh.write('x')
        self.assertFalse(t.find('dotnet'))                       # too old for projects of today

    def test_the_old_copy_comes_back_when_the_new_one_cannot_be_put_there(self):
        good = hashlib.sha512(self.zip).hexdigest()
        self.install(good)
        real = os.replace

        def replace(a, b):
            if os.path.basename(a) == 'dotnet' and os.path.basename(os.path.dirname(a)).startswith('dotnet-'):
                raise PermissionError('in use')
            return real(a, b)
        with mock.patch.object(sdk.os, 'replace', replace), mock.patch.object(own.time, 'sleep'):
            self.install(good)
        self.assertTrue(t.find('dotnet'))

    def test_a_refusal_that_lists_other_versions_is_not_an_answer(self):
        for code, major in ((0, 10), (155, 0)):
            with mock.patch.object(command_builder.subprocess, 'run', return_value=mock.Mock(returncode=code, stdout='10.0.405 [C:/x/sdk]')):
                self.assertEqual(command_builder._dotnet_major(self.root), major)

    def test_a_fixed_sdk_version_is_loosened_in_the_private_copy_only(self):
        mine, copy = os.path.join(self.root, 'mine'), os.path.join(self.root, 'HTML2EXE', 'src', 'k', 'app')
        for folder in (mine, copy):
            os.makedirs(folder)
            with open(os.path.join(folder, 'global.json'), 'w') as fh:
                fh.write('{ // ours\n "sdk": {"version": "8.0.100"}, "msbuild-sdks": {"A": "1"}}')
            command_builder._any_sdk(folder)
        with open(os.path.join(mine, 'global.json')) as a, open(os.path.join(copy, 'global.json')) as b:
            self.assertIn('// ours', a.read())
            self.assertEqual(json.load(b), {'msbuild-sdks': {'A': '1'}})


class LookingTests(unittest.TestCase):
    def test_looking_for_packages_at_the_same_moment(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(12) as pool:                     # an exception in one of them ends the test
            self.assertFalse(any(pool.map(lambda _n: t.has_module('h2e_no_such_package'), range(400))))


class CleanPcTests(unittest.TestCase):
    """A packaged HTML2EXE on a Windows without any developer tool."""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = os.path.join(self.root, 'Microsoft', 'WindowsApps')
        os.makedirs(self.store)
        with open(os.path.join(self.store, 'python.exe'), 'w') as fh:
            fh.write('only opens the Microsoft Store')
        for patch in (mock.patch.dict(os.environ, {'LOCALAPPDATA': self.root, 'PATH': self.store}), mock.patch.object(sys, 'frozen', True, create=True),
                      mock.patch.object(shutil, 'disk_usage', return_value=mock.Mock(free=2**40))):
            patch.start()
            self.addCleanup(patch.stop)
        own._ready.cache_clear()

    def web(self, files):
        def urlopen(address, timeout):
            answer = io.BytesIO(files[address])
            answer.geturl, answer.headers = (lambda: address), {}
            return answer
        return mock.patch.object(own.urllib.request, 'urlopen', urlopen)

    @staticmethod
    def zip(*names):
        out = io.BytesIO()
        with zipfile.ZipFile(out, 'w') as z:
            for name in names:
                z.writestr(name, 'x')
        return out.getvalue()

    def test_the_store_link_is_not_a_python(self):
        with mock.patch.object(own, 'can_pack', return_value=True):
            self.assertEqual(t.build_python(), '')

    def test_all_packing_tools_are_one_download(self):
        from h2e.backends import base
        need = base.missing('pyinstaller', 'It makes the .exe.')
        self.assertEqual([(n['id'], n['installable'], n['admin']) for n in need], [('python', 'download', False)])

    def test_python_gets_its_packages_before_it_is_put_in_place(self):
        data = self.zip('python.exe', 'Lib/os.py')
        job = mock.Mock(cancel_requested=False)
        job.run_cmd.return_value = 1                             # no internet for the packages
        with self.web({own.PYTHON_ZIP: data}), mock.patch.object(own, 'PYTHON_SHA256', hashlib.sha256(data).hexdigest()):
            self.assertFalse(t.install('python', True, job)['success'])
            self.assertEqual(os.listdir(own.base()), [])
            job.run_cmd.return_value = 0
            with mock.patch.object(own, '_ready', mock.Mock(return_value=True)):
                self.assertTrue(t.install('python', True, job)['success'])
        self.assertTrue(set(own.PACKAGES) < set(job.run_cmd.call_args[0][0]))
        self.assertEqual(os.listdir(own.base()), ['python'])

    def test_node_is_checked_against_the_published_list(self):
        data = self.zip('node-v26.1.0-win-x64/node.exe', 'node-v26.1.0-win-x64/npm.cmd')
        at = own.NODE_HOST + 'v26.1.0/'
        files = {own.NODE_HOST + 'index.json': json.dumps([{'version': 'v27.0.0', 'lts': False, 'files': ['win-x64-zip']},
                                                           {'version': 'v26.1.0', 'lts': 'X', 'files': ['win-x64-zip']}]).encode(),
                 at + 'node-v26.1.0-win-x64.zip': data, at + 'SHASUMS256.txt': b'0' * 64 + b'  node-v26.1.0-win-x64.zip\n'}
        with self.web(files):
            self.assertFalse(t.install('node', True, mock.Mock(cancel_requested=False))['success'])
            files[at + 'SHASUMS256.txt'] = f'{hashlib.sha256(data).hexdigest()}  node-v26.1.0-win-x64.zip\n'.encode()
            self.assertTrue(t.install('node', True, mock.Mock(cancel_requested=False))['success'])
        self.assertTrue(shutil.which('npm'))
        self.assertEqual(os.environ['PATH'].split(os.pathsep), [own.node_folder(), self.store])

    def test_our_own_tcl_does_not_reach_another_python(self):
        with mock.patch.object(sys, '_MEIPASS', r'C:\App', create=True):
            env = own.clean_env({'TCL_LIBRARY': r'C:\App\_tcl_data', 'TK_LIBRARY': r'C:\Tk', 'A': '1'})
        self.assertEqual(env, {'TK_LIBRARY': r'C:\Tk', 'A': '1'})

    def test_every_download_says_how_big_it_is(self):
        for tool_id, tool in t.TOOLS.items():
            if tool['method'] in ('download', 'winget'):
                self.assertGreater(tool['mb'], 0, tool_id)


if __name__ == '__main__':
    unittest.main()
