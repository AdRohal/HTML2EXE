"""The MSI engine: the WiX source, version limits, and the licence question. Real builds: tests/e2e_msi.py."""
import os
import shutil
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from h2e import installer, jobs  # noqa: E402

NS = '{http://wixtoolset.org/schemas/v4/wxs}'


class MsiTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='h2e-msi-')
        self.addCleanup(shutil.rmtree, self.root, True)
        for rel in ('App.exe', '_internal/a.dll', '_internal/sub/a.dll'):
            path = os.path.join(self.root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            open(path, 'w').close()
        self.exe = os.path.join(self.root, 'App.exe')

    def wxs(self, **kw):
        args = {'display_name': 'R&D "Tool"', 'exe_name': 'R_D_Tool', 'app_exe': self.exe, 'version': '1.2.3', 'publisher': 'A & B', 'icon_path': None,
                'app_key': 'R_D_Tool', 'payload_dir': self.root, **kw}
        return ET.fromstring(installer.render_wxs(**args).encode('utf-8'))

    def test_every_file_is_installed_once_and_names_are_escaped(self):
        doc = self.wxs()
        self.assertEqual(len(doc.findall(f'.//{NS}File')), 3)
        refs = [r.get('Id') for r in doc.findall(f'.//{NS}ComponentRef')]
        self.assertEqual(sorted(refs), sorted(c.get('Id') for c in doc.findall(f'.//{NS}Component')))
        self.assertEqual(len(set(refs)), len(refs))
        self.assertEqual(doc.find(f'{NS}Package').get('Name'), 'R&D "Tool"')
        main = next(f for f in doc.findall(f'.//{NS}File') if f.get('Source') == self.exe)
        self.assertEqual({s.get('Target') for s in doc.findall(f'.//{NS}Shortcut')}, {f'[#{main.get("Id")}]'})

    def test_a_newer_version_replaces_the_older_one(self):
        code = lambda **kw: self.wxs(**kw).find(f'{NS}Package').get('UpgradeCode')
        self.assertEqual(code(version='1.0.0'), code(version='2.0.0'))
        self.assertNotEqual(code(), code(app_key='Other'))

    def test_scope(self):
        self.assertEqual(self.wxs().find(f'{NS}Package').get('Scope'), 'perUser')
        machine = self.wxs(scope='machine')
        self.assertEqual(machine.find(f'{NS}Package').get('Scope'), 'perMachine')
        self.assertIn('ProgramFiles6432Folder', [d.get('Id') for d in machine.findall(f'.//{NS}StandardDirectory')])

    def test_versions_windows_installer_cannot_compare_are_refused(self):
        self.assertEqual(installer.msi_version('2.1'), '2.1.0')
        self.assertEqual(installer.msi_version('1.2.3.4'), '1.2.3')
        with self.assertRaisesRegex(RuntimeError, '255.255.65535'):
            installer.msi_version('2026.12.1')

    def test_missing_wix_and_unaccepted_licence_stop_the_build(self):
        with mock.patch.object(installer, 'find_wix', return_value=None), self.assertRaisesRegex(RuntimeError, 'WiX Toolset v4'):
            installer.resolve_engine('msi')
        job = jobs.Job('t')
        job.run_cmd = mock.Mock(return_value=1)
        args = (job, self.root, self.exe, 'App', 'App', '1.0.0', '', None, self.root)
        with mock.patch.object(installer, 'find_wix', return_value='wix.exe'), mock.patch.object(installer, 'wix_version', return_value=(7, '7.0.1')):
            with self.assertRaisesRegex(RuntimeError, 'licence'):
                installer.build_msi(*args)
            job.run_cmd.assert_not_called()
            with self.assertRaisesRegex(RuntimeError, 'could not build'):
                installer.build_msi(*args, accept_eula=True)
            self.assertIn('-acceptEula', job.run_cmd.call_args[0][0])


if __name__ == '__main__':
    unittest.main()
