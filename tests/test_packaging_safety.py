"""Tests for PE version info, --onedir installer payloads, Authenticode signing and release packaging."""
import importlib.util
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from h2e import installer, jobs, python_builder, signing  # noqa: E402


def load_build_release():
    path = os.path.join(ROOT, 'tools', 'build_release.py')
    spec = importlib.util.spec_from_file_location('build_release_under_test', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class SigningTests(unittest.TestCase):
    def setUp(self):
        self.saved_env = {k: os.environ.pop(k, None) for k in (
            'H2E_SIGN_PFX', 'H2E_SIGN_PASSWORD', 'H2E_SIGN_THUMBPRINT', 'H2E_SIGN_SUBJECT', 'H2E_SIGN_TIMESTAMP')}
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        for k, v in self.saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_unconfigured_signing_is_a_noop(self):
        self.assertIsNone(signing.signing_config())
        res = signing.sign_file(r'C:\fake\app.exe')
        self.assertEqual(res, {'signed': False, 'skipped': True, 'path': r'C:\fake\app.exe'})

    def test_build_command_variants(self):
        pfx_cmd = signing.build_command('signtool.exe', 'app.exe', {
            'pfx': 'cert.pfx', 'password': 'secret', 'timestamp': 'http://ts.example'
        }, description='My App')
        self.assertEqual(pfx_cmd, [
            'signtool.exe', 'sign', '/fd', 'SHA256', '/f', 'cert.pfx', '/p', 'secret',
            '/d', 'My App', '/tr', 'http://ts.example', '/td', 'SHA256', 'app.exe',
        ])
        sha_cmd = signing.build_command('signtool.exe', 'app.msi', {
            'thumbprint': 'ABCDEF1234', 'timestamp': ''
        })
        self.assertEqual(sha_cmd, ['signtool.exe', 'sign', '/fd', 'SHA256', '/sha1', 'ABCDEF1234', 'app.msi'])
        subj_cmd = signing.build_command('signtool.exe', 'app.exe', {
            'subject': 'AdRohal', 'timestamp': ''
        })
        self.assertEqual(subj_cmd, ['signtool.exe', 'sign', '/fd', 'SHA256', '/n', 'AdRohal', 'app.exe'])

    def test_missing_pfx_or_signtool_raises_clearly(self):
        os.environ['H2E_SIGN_PFX'] = r'C:\definitely\not\here.pfx'
        with self.assertRaisesRegex(RuntimeError, 'certificate file not found'):
            signing.sign_file('app.exe')

        os.environ.pop('H2E_SIGN_PFX')
        os.environ['H2E_SIGN_THUMBPRINT'] = 'DEADBEEF'
        with mock.patch.object(signing, 'find_signtool', return_value=None):
            with self.assertRaisesRegex(RuntimeError, 'signtool.exe'):
                signing.sign_file('app.exe')

    def test_sign_failure_redacts_password_and_success_logs(self):
        d = tempfile.mkdtemp(prefix='h2e-sign-')
        self.addCleanup(shutil.rmtree, d, True)
        pfx = os.path.join(d, 'dev.pfx')
        open(pfx, 'wb').close()
        os.environ['H2E_SIGN_PFX'] = pfx
        os.environ['H2E_SIGN_PASSWORD'] = 's3cr3t-pass'

        fail_proc = mock.Mock(returncode=1, stderr='bad password s3cr3t-pass', stdout='')
        with mock.patch.object(signing, 'find_signtool', return_value='signtool.exe'), \
             mock.patch.object(signing.subprocess, 'run', return_value=fail_proc):
            with self.assertRaises(RuntimeError) as ctx:
                signing.sign_file('app.exe')
            self.assertNotIn('s3cr3t-pass', str(ctx.exception))
            self.assertIn('***', str(ctx.exception))

        ok_proc = mock.Mock(returncode=0, stderr='', stdout='Successfully signed')
        logs = []
        with mock.patch.object(signing, 'find_signtool', return_value='signtool.exe'), \
             mock.patch.object(signing.subprocess, 'run', return_value=ok_proc):
            res = signing.sign_file('app.exe', description='My App', log=logs.append)
            self.assertTrue(res['signed'])
            self.assertFalse(res['skipped'])
            self.assertTrue(any('Authenticode' in line for line in logs))

    def test_sign_timeout_does_not_leak_password(self):
        d = tempfile.mkdtemp(prefix='h2e-sign-to-')
        self.addCleanup(shutil.rmtree, d, True)
        pfx = os.path.join(d, 'dev.pfx')
        open(pfx, 'wb').close()
        os.environ['H2E_SIGN_PFX'] = pfx
        os.environ['H2E_SIGN_PASSWORD'] = 'ultra-secret-pfx-pass'

        timeout_exc = signing.subprocess.TimeoutExpired(
            cmd=['signtool.exe', 'sign', '/p', 'ultra-secret-pfx-pass', 'app.exe'], timeout=120
        )
        with mock.patch.object(signing, 'find_signtool', return_value='signtool.exe'), \
             mock.patch.object(signing.subprocess, 'run', side_effect=timeout_exc):
            with self.assertRaises(RuntimeError) as ctx:
                signing.sign_file('app.exe')
            self.assertIn('timed out', str(ctx.exception))
            self.assertNotIn('ultra-secret-pfx-pass', str(ctx.exception))


class InstallerMetadataTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='h2e-meta-')
        self.addCleanup(shutil.rmtree, self.root, True)

    def test_version_info_shared_and_formatted(self):
        self.assertIs(python_builder.version_info_text, installer.version_info_text)
        text = installer.version_info_text('My App', '2.8', 'AdRohal', 'MyApp')
        self.assertIn('filevers=(2, 8, 0, 0)', text)
        self.assertIn("StringStruct('CompanyName', 'AdRohal')", text)
        self.assertIn("StringStruct('OriginalFilename', 'MyApp.exe')", text)

    def test_render_iss_optional_license_and_all_users(self):
        lic = os.path.join(self.root, 'LICENSE.txt')
        with open(lic, 'w', encoding='utf-8') as fh:
            fh.write('MIT')
        text = installer.render_iss(
            'HTML2EXE', 'HTML2EXE', r'C:\b\HTML2EXE.exe', '2.8.0', 'AdRohal', None,
            r'C:\out', 'HTML2EXE-Installer-V2.8.0', 'HTML2EXE', 'H2E-HTML2EXE',
            payload_dir=r'C:\b', license_file=lic, allow_all_users=True,
        )
        self.assertIn(f'LicenseFile={lic}', text)
        self.assertIn('PrivilegesRequiredOverridesAllowed=dialog commandline', text)
        self.assertIn('OutputBaseFilename=HTML2EXE-Installer-V2.8.0', text)

    def test_render_iss_strips_newlines_and_sanitizes_setup_name(self):
        text = installer.render_iss(
            'My\r\n#expr Exec("calc")\nApp', 'MyApp', r'C:\b\MyApp.exe', '1.0.0', 'Pub\nLine2', None,
            r'C:\out', '../../evil\nname', 'MyApp', 'H2E-MyApp',
        )
        self.assertNotIn('\n#expr', text)
        self.assertIn('AppName=My #expr Exec(""calc"") App', text)
        self.assertIn('OutputBaseFilename=evilname', text)
        self.assertNotIn('..', text)

    def test_builtin_installer_passes_version_file_and_calls_sign(self):
        app = os.path.join(self.root, 'App.exe')
        with open(app, 'wb') as fh:
            fh.write(b'MZ' + b'\x00' * 128)
        out = os.path.join(self.root, 'out')
        os.makedirs(out)
        job = jobs.Job('test')
        captured = {}

        def fake_run(cmd, cwd=None):
            captured['cmd'] = cmd
            with open(os.path.join(out, 'Custom-Setup.exe'), 'wb') as fh:
                fh.write(b'SETUP')
            return 0

        job.run_cmd = fake_run
        with mock.patch.object(installer.signing, 'sign_file') as sign_mock:
            setup = installer.build_installer(
                job, self.root, app, 'App', 'My App', '2.8.0', 'AdRohal', None, out,
                engine='builtin', setup_name='Custom-Setup',
            )
        self.assertEqual(os.path.basename(setup), 'Custom-Setup.exe')
        self.assertTrue(any(arg.startswith('--version-file=') for arg in captured['cmd']))
        sign_mock.assert_called_once()

    def test_msi_respects_custom_setup_name(self):
        app = os.path.join(self.root, 'App.exe')
        open(app, 'wb').close()
        out = os.path.join(self.root, 'out')
        os.makedirs(out)
        job = jobs.Job('test')

        def fake_run(cmd, cwd=None):
            dest = cmd[cmd.index('-out') + 1]
            with open(dest, 'wb') as fh:
                fh.write(b'MSI')
            return 0

        job.run_cmd = fake_run
        with mock.patch.object(installer, 'find_wix', return_value='wix.exe'), \
             mock.patch.object(installer, 'wix_version', return_value=(6, '6.0.0')), \
             mock.patch.object(installer.signing, 'sign_file') as sign_mock:
            dest = installer.build_msi(
                job, self.root, app, 'HTML2EXE', 'HTML2EXE', '2.8.0', 'AdRohal', None, out,
                setup_name='HTML2EXE-Installer-V2.8.0',
            )
        self.assertEqual(os.path.basename(dest), 'HTML2EXE-Installer-V2.8.0.msi')
        self.assertTrue(os.path.isfile(dest + '.sha256'))
        sign_mock.assert_called_once()


class ReleaseToolTests(unittest.TestCase):
    def setUp(self):
        self.mod = load_build_release()
        self.root = tempfile.mkdtemp(prefix='h2e-rel-')
        self.addCleanup(shutil.rmtree, self.root, True)

    def test_pick_engine_prefers_inno_then_msi_then_builtin(self):
        fake = mock.Mock()
        fake.find_inno.return_value = 'ISCC.exe'
        fake.find_wix.return_value = 'wix.exe'
        fake.wix_eula_id.return_value = 'wix7'
        self.assertEqual(self.mod.pick_engine('auto', fake, False), 'inno')

        fake.find_inno.return_value = None
        self.assertEqual(self.mod.pick_engine('auto', fake, False), 'builtin')
        self.assertEqual(self.mod.pick_engine('auto', fake, True), 'msi')

        fake.wix_eula_id.return_value = ''
        self.assertEqual(self.mod.pick_engine('auto', fake, False), 'msi')

    def test_check_folder_contents_and_zip_folder(self):
        app = os.path.join(self.root, 'HTML2EXE')
        internal = os.path.join(app, '_internal')
        for item in ('LICENSE', 'builder_ui', 'webview'):
            os.makedirs(os.path.join(internal, item), exist_ok=True)
        with open(os.path.join(app, 'HTML2EXE.exe'), 'wb') as fh:
            fh.write(b'EXE')
        self.assertEqual(self.mod.check_folder_contents(app), '')

        zpath = os.path.join(self.root, 'portable.zip')
        self.mod.zip_folder(app, zpath, 'HTML2EXE-V2.8.0')
        with zipfile.ZipFile(zpath) as zf:
            self.assertIn('HTML2EXE-V2.8.0/HTML2EXE.exe', zf.namelist())

        os.makedirs(os.path.join(internal, 'tests'))
        self.assertIn('tests', self.mod.check_folder_contents(app))

        shutil.rmtree(os.path.join(internal, 'tests'))
        open(os.path.join(internal, 'cert.pfx'), 'wb').close()
        self.assertIn('sensitive files', self.mod.check_folder_contents(app))


if __name__ == '__main__':
    unittest.main()
