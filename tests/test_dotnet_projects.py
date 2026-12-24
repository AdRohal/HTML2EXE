"""Which .NET project of a solution is the app, and what is said when there is none."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from h2e import command_builder as cb, source_copy  # noqa: E402
from h2e.backends import registry  # noqa: E402
from test_missing_packages import Folder  # noqa: E402


def project(kind='', extra='', sdk='Microsoft.NET.Sdk'):
    return f'<Project Sdk="{sdk}"><PropertyGroup>{f"<OutputType>{kind}</OutputType>" if kind else ""}</PropertyGroup>{extra}</Project>'


XUNIT3 = '<ItemGroup><PackageReference Include="xunit.v3" /></ItemGroup>'


class DotnetProjects(Folder):
    def test_roles(self):
        for name, text, role in (('A.csproj', project('Exe'), 'console'), ('A.csproj', project('WinExe'), 'program'), ('A.csproj', project(), 'library'),
                                 ('A.csproj', project('Exe', '<PropertyGroup><UseWPF>true</UseWPF></PropertyGroup>'), 'program'),
                                 ('A.Tests.csproj', project('Exe', XUNIT3), 'tests'), ('A.csproj', project('Exe', '<X Include="MSTest" />'), 'tests'),
                                 ('A.csproj', project('Exe', '<X Include="NUnit" />'), 'tests'), ('A.csproj', project('Exe', sdk='MSTest.Sdk/3.6'), 'tests'),
                                 ('A.csproj', project('Exe', '<X Include="TUnit" />'), 'tests'), ('SpeedTest.csproj', project('Exe'), 'console'),
                                 ('A.csproj', project(sdk='Microsoft.NET.Sdk.Web'), 'web'), ('A.csproj', '<Project ToolsVersion="4.0">', 'old')):
            self.write({name: text})
            self.assertEqual(cb.dotnet_role(self.root, name), role, text)

    def test_tests_that_share_their_settings(self):
        self.write({'Directory.Build.props': f'<Project>{XUNIT3}</Project>', 'tests/A.Tests/A.Tests.csproj': project('Exe'), 'src/A/A.csproj': project('WinExe')})
        self.assertEqual([c['name'] for c in registry.inspect_folder(self.root)['candidates'] if c['backendId'] == 'source'], ['A'])

    def test_shared_settings_above_the_project_are_copied(self):
        self.write({'shop/Directory.Packages.props': '<Project />', 'shop/src/Web/Web.csproj': project(sdk='Microsoft.NET.Sdk.Web')})
        root = os.path.join(self.root, 'shop')
        self.assertEqual(source_copy._project_root(os.path.join(root, 'src', 'Web')), root)
        self.assertEqual(source_copy._project_root(os.path.join(root, 'src')), os.path.join(root, 'src'))

    def test_a_helper_tool_never_comes_first(self):
        self.write({'src/A.Tool/A.Tool.csproj': project('Exe'), 'src/Web/Web.csproj': project(sdk='Microsoft.NET.Sdk.Web'), 'src/Z/Z.csproj': project('WinExe')})
        self.assertEqual([c['name'] for c in registry.inspect_folder(self.root)['candidates']][:3], ['Z', 'Web', 'A.Tool'])

    def test_what_is_said_when_there_is_no_program(self):
        self.write({'src/My.Data/My.Data.csproj': project(),
                    'tests/My.Tests/My.Tests.csproj': project('Exe', XUNIT3)})
        for folder, words in ((self.root, 'only holds automatic tests'), (os.path.join(self.root, 'tests'), 'only holds automatic tests'),
                              (os.path.join(self.root, 'tests', 'My.Tests'), 'only holds automatic tests'), (os.path.join(self.root, 'src', 'My.Data'), 'is a library')):
            seen = registry.inspect_folder(folder)
            self.assertEqual([c['backendId'] for c in seen['candidates']], ['custom'], folder)
            self.assertIn(words, seen['diagnostics']['unsupportedReason'])

    def test_console_programs_are_named_as_such(self):
        for kind, told in (('Exe', True), ('WinExe', False)):
            self.write({'Tool.csproj': project(kind)})
            self.assertEqual('console program' in ' '.join(registry.inspect_folder(self.root)['candidates'][0]['warnings']), told)


class Page(unittest.TestCase):
    def test_every_part_of_the_page_has_its_own_id(self):
        import re
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'builder_ui', 'index.html'), encoding='utf-8') as fh:
            ids = re.findall(r'\sid="([^"]+)"', fh.read())
        self.assertEqual(sorted(i for i in set(ids) if ids.count(i) > 1), [])


if __name__ == '__main__':
    unittest.main()
