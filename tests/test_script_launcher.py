"""The program around a script, run for real (without PyInstaller) with cmd.exe, Windows PowerShell and Node.js."""
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from h2e import script_launcher, secrets  # noqa: E402


@unittest.skipUnless(sys.platform == 'win32', 'Windows only')
class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.root = os.path.join(tempfile.mkdtemp(prefix='h2e-launch-'), 'with space & co')     # a hostile folder name on purpose
        self.addCleanup(shutil.rmtree, os.path.dirname(self.root), True)
        self.caller = os.path.join(self.root, 'caller')
        os.makedirs(self.caller)

    def write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8', newline='') as fh:
            fh.write(text)

    def run_script(self, runtime, entry, text, *args, env=None, **config):
        self.write('_app/' + entry, text)
        self.write('main.py', script_launcher.render({'title': 'T', 'app_id': 'H2E-test', 'build_id': 'b', 'runtime': runtime, 'entry': entry, **config}))
        return subprocess.run([sys.executable, os.path.join(self.root, 'main.py'), *args], cwd=self.caller, capture_output=True, text=True,
                              encoding='utf-8', errors='replace', timeout=60, env={**os.environ, 'LOCALAPPDATA': self.root, **(env or {})})

    def test_batch_exit_code_output_and_arguments(self):
        res = self.run_script('cmd', 'run me.bat', '@echo off\r\necho [%~1] [%~2]\r\necho "%cd%"\r\nexit /b 7\r\n', 'two words', 'plain')
        self.assertEqual(res.returncode, 7, res.stderr)
        self.assertIn('[two words] [plain]', res.stdout)
        self.assertIn(self.caller.lower(), res.stdout.lower())

    def test_batch_arguments_cannot_become_commands(self):
        marker = os.path.join(self.caller, 'hacked.txt')
        script = '@echo off\r\nsetlocal DisableDelayedExpansion\r\nset "A=%~1"\r\nsetlocal EnableDelayedExpansion\r\necho got !A!\r\n'
        for value in ('x&echo hacked>hacked.txt', '"&echo hacked>hacked.txt&"', '%PATH%', 'a|echo hacked>hacked.txt'):
            res = self.run_script('cmd', 'a.bat', script, value)
            self.assertFalse(os.path.exists(marker), value)
            self.assertNotIn('system32', res.stdout.lower(), value)

    def test_powershell_exit_code_named_arguments_and_companion(self):
        self.write('_app/data.txt', 'companion')
        script = 'param([string]$Name, [switch]$Loud)\nGet-Content "$PSScriptRoot\\data.txt"\nWrite-Output "name=$Name loud=$Loud"\nexit 5\n'
        res = self.run_script('powershell', 'main.ps1', script, '-Name', "O'Brien & co", '-Loud')
        self.assertEqual(res.returncode, 5, res.stderr)
        self.assertIn('companion', res.stdout)
        self.assertIn("name=O'Brien & co loud=True", res.stdout)

    def test_work_folder_choice(self):
        self.write('_app/data.txt', 'beside')
        res = self.run_script('cmd', 'a.cmd', '@type data.txt\r\n', work_dir='app')
        self.assertIn('beside', res.stdout)

    def test_missing_runtime_is_explained(self):
        res = self.run_script('node', 'a.js', '1', missing='Node is gone')       # there is no _node folder here
        self.assertEqual((res.returncode, res.stderr.strip()), (127, 'Node is gone'))

    @unittest.skipUnless(shutil.which('node'), 'Node.js is not installed')
    def test_node_gets_arguments_stdin_and_encrypted_settings(self):
        os.makedirs(os.path.join(self.root, '_node'))
        shutil.copy2(shutil.which('node'), os.path.join(self.root, '_node', 'node.exe'))
        blob, share = secrets.encrypt_env({'KEY': 'välue'}, 'H2E-test:b')
        os.makedirs(os.path.join(self.root, '_secrets'))
        with open(os.path.join(self.root, '_secrets', 'secrets.bin'), 'wb') as fh:
            fh.write(blob)
        res = self.run_script('node', 'src/a.mjs', 'console.log(process.argv[2], process.env.KEY, process.env.NODE_ENV); process.exit(3)', 'a "b" c',
                              has_secrets=True, secret_share=base64.b64encode(share).decode(), user_env=True, env={'NODE_ENV': 'test'})
        self.assertEqual(res.returncode, 3, res.stderr)
        self.assertEqual(res.stdout.strip(), 'a "b" c välue test')

    def test_self_test_does_not_run_the_script(self):
        out = os.path.join(self.root, 'report.json')
        res = self.run_script('cmd', 'a.bat', '@echo ran> ran.txt\r\n', '--h2e-selftest-out=' + out)
        self.assertEqual(res.returncode, 0, res.stderr)
        with open(out, encoding='utf-8') as fh:
            self.assertTrue(json.load(fh)['ok'])
        self.assertFalse(os.path.exists(os.path.join(self.caller, 'ran.txt')))


if __name__ == '__main__':
    unittest.main()
