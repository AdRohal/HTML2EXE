"""Failed builds are explained from the real output of the tools."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from h2e import tool_installer  # noqa: E402
from h2e.explain import RULES, TOOLS, explain  # noqa: E402

CASES = {
    'ERROR: Could not find a version that satisfies the requirement nope-pkg==9 (from versions: none)\nERROR: No matching distribution found for nope-pkg==9': '"nope-pkg==9"',
    "npm error code E404\nnpm error 404 Not Found - GET https://registry.npmjs.org/nope\nnpm error 404  'nope-zz@^1.0.0' is not in this registry.": '"nope-zz"',
    "npm error 404  '@me/private@1.0.0' is not in this registry.": '"@me/private"',
    "npm error 404  The requested resource 'zz-new@*' could not be found or you do not have permission to access it.": '"zz-new"',
    'npm error Missing script: "build"': '"build"',
    'npm ERR! code ERESOLVE\nnpm ERR! ERESOLVE unable to resolve dependency tree': 'do not fit together',
    '[vite]: Rollup failed to resolve import "lodash" from "src/a.js".': '"lodash"',
    "src/App.tsx(12,5): error TS2322: Type 'string' is not assignable to type 'number'.": 'src/App.tsx, line 12',
    'error: linker `link.exe` not found': 'C++ build tools',
    '   Compiling app v0.1.0\n\x1b[1m\x1b[38;5;9merror[E0425]\x1b[0m: cannot find value `x` in this scope\n --> src/main.rs:2:5\nerror: could not compile `app`': 'cannot find value `x`',
    r'C:\p\Program.cs(3,9): error CS1002: ; expected [C:\p\App.csproj]': 'Program.cs, line 3',
    r"C:\x\sdk\Microsoft.NET.TargetFrameworkInference.targets(166,5): error NETSDK1045: The current .NET SDK does not support targeting .NET 11.0.": 'newer .NET SDK',
    "'go' is not recognized as an internal or external command,\noperable program or batch file.": '"go" is not installed',
    r"PermissionError: [WinError 5] Access is denied: 'C:\\Users\\me\\Downloads\\App.exe'": 'still open',
    "  File \"main.py\", line 1\nSyntaxError: '(' was never closed": 'mistake in your code',
    'npm error code ENOTFOUND\nnpm error network request to https://registry.npmjs.org/vite failed': 'internet',
}


class ExplainTests(unittest.TestCase):
    def test_the_real_cause_is_named(self):
        for log, wanted in CASES.items():
            found = explain(log.splitlines())
            self.assertIsNotNone(found, log)
            self.assertIn(wanted, found['what'], log)
            self.assertTrue(found['fix'], log)

    def test_no_internet_is_not_called_a_missing_package(self):
        log = ["WARNING: Retrying ... NewConnectionError('<pip...>: Failed to establish a new connection: [Errno 11001] getaddrinfo failed')",
               'ERROR: No matching distribution found for requests']
        self.assertIn('internet', explain(log)['what'])

    def test_nothing_is_claimed_without_evidence(self):
        self.assertIsNone(explain(['Compiling', 'all fine', '$ npm install missing-script'], 'The build command failed.'))

    def test_every_offered_tool_can_be_installed(self):
        for tool in [rule[3] for rule in RULES if rule[3]] + list(TOOLS.values()):
            self.assertIn(tool, tool_installer.TOOLS)
        self.assertEqual(explain(["'dotnet' is not recognized as an internal or external command,"])['tool'], 'dotnet')

    def test_the_page_knows_the_webview2_sentence(self):
        from h2e.backends import base
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'builder_ui', 'app.js'), encoding='utf-8') as fh:
            self.assertIn(f"const WEBVIEW2 = '{base.WEBVIEW2}'", fh.read())


if __name__ == '__main__':
    unittest.main()
