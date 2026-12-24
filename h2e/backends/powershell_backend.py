"""PowerShell scripts: a launcher that starts Windows PowerShell or PowerShell 7 with the packed script."""
import re

from . import base
from .script_backend import ScriptBackend

RUNTIMES = {'powershell': 'Windows PowerShell 5.1 (built into Windows)', 'pwsh': 'PowerShell 7 (pwsh.exe) installed on the target PC'}
GUI = re.compile(r'System\.Windows\.Forms|PresentationFramework|PresentationCore', re.I)
NEEDS_7 = re.compile(r'^\s*#Requires\s+.*-(Version\s+[67]|PSEdition\s+Core)', re.I | re.M)
NEEDS_ADMIN = re.compile(r'^\s*#Requires\s+.*-RunAsAdministrator', re.I | re.M)
NEEDS_MODULES = re.compile(r'^\s*#Requires\s+-Modules?\s+(.+)$', re.I | re.M)
LOADS_MODULE = re.compile(r'''^\s*(?:Import-Module|ipmo)\s+(?:-Name\s+)?['"]?([A-Za-z][\w.-]*)['"]?(?=\s|;|$)(?![\\/])''', re.I | re.M)
PART_OF_WINDOWS = re.compile(r'^(Microsoft\.PowerShell\.|CimCmdlets$|BitsTransfer$|Net|Dns|Storage$|ScheduledTasks$|Defender$|Appx$|Dism$|PKI$|'
                             r'PrintManagement$|SmbShare$|PackageManagement$|PowerShellGet$|PSReadline$|International$|Pester$)', re.I)
ASKS = re.compile(r'\bRead-Host\b|\bpause\b', re.I)


class PowerShellBackend(ScriptBackend):
    id, label = 'powershell', 'PowerShell script'
    extensions, score = ('.ps1',), 50
    own_folder = re.compile(r'\$PSScriptRoot|\$PSCommandPath|\$MyInvocation', re.I)
    comment = re.compile(r'^\s*#(?!Requires)', re.I)

    def inspect(self, candidate):
        entries, entry, code, assets, options, warnings = self.common(candidate)
        runtime = 'pwsh' if NEEDS_7.search(code) else 'powershell'
        gui, admin = bool(GUI.search(code)), bool(NEEDS_ADMIN.search(code))
        for item in options:
            if item['id'] == 'uacAdmin':
                item['default'] = admin
        options = [
            base.option('runtime', 'select', 'Runs with', runtime, choices=[('powershell', 'Windows PowerShell 5.1 (on every Windows PC)'),
                                                                          ('pwsh', 'PowerShell 7 (must be installed there)')]),
            base.option('hideConsole', 'check', 'Hide the console window', gui, 'For scripts that show their own window. Output goes to '
                        'last-run.log in %LOCALAPPDATA%\\H2E-<app>.'),
            base.option('policy', 'select', 'Execution policy', 'Bypass', 'Applies to this script only. A company policy still wins.',
                        [('Bypass', 'Bypass (runs everywhere)'), ('RemoteSigned', 'RemoteSigned'), ('AllSigned', 'AllSigned')]),
            *options]
        if ASKS.search(code):
            warnings.append('The script waits for the keyboard. Keep the console window visible.')
        return self.report(
            candidate, entryPoints=entries, selectedEntry=entry, assets=assets, icon=self.find_icon(candidate['dir']),
            dependencies=self.modules(code), packagingModel=base.SYSTEM_RUNTIME_LAUNCHER,
            targetRequirements=self.requirements({'runtime': runtime}, code), supportedOutputs=['portable', 'folder', 'installer', 'msi'],
            missingTools=base.missing('pyinstaller', 'It makes the .exe.'), warnings=warnings, options=options,
            requirementsByOption={'runtime': {k: self.requirements({'runtime': k}, code) for k in RUNTIMES}},
            notes=['The .exe starts PowerShell with your script inside. The script can be read by anyone who opens the .exe.'])

    @staticmethod
    def modules(code):
        found = [m for line in NEEDS_MODULES.findall(code) for m in re.findall(r"[A-Za-z][\w.]+", re.sub(r'@\{.*?\}', '', line))]
        found += re.findall(r"@\{\s*ModuleName\s*=\s*['\"]([\w.]+)", code, re.I)
        found += [m for m in LOADS_MODULE.findall(code) if not m.lower().endswith(('.psm1', '.psd1', '.dll'))]
        return sorted(m for m in set(found) if not PART_OF_WINDOWS.match(m))

    def requirements(self, opts, code):
        runtime = opts.get('runtime') if opts.get('runtime') in RUNTIMES else 'powershell'
        return [RUNTIMES[runtime]] + [f'PowerShell module {m}' for m in self.modules(code)]

    def launcher(self, opts):
        runtime = opts.get('runtime') if opts.get('runtime') in RUNTIMES else 'powershell'
        policy = opts.get('policy') if opts.get('policy') in ('Bypass', 'RemoteSigned', 'AllSigned') else 'Bypass'
        return {'runtime': runtime, 'policy': policy, 'missing': 'This app needs PowerShell 7. Get it from https://aka.ms/powershell'
                if runtime == 'pwsh' else 'Windows PowerShell was not found on this PC.'}
