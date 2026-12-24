"""Batch files (.bat, .cmd): a launcher that runs the packed script with the Windows command prompt."""
import re

from . import base
from .script_backend import ScriptBackend

CMD = 'Windows Command Prompt (cmd.exe, built into Windows)'
OTHER_PROGRAMS = {'python': 'Python', 'py': 'Python', 'node': 'Node.js', 'npm': 'Node.js', 'java': 'Java', 'git': 'Git', 'pwsh': 'PowerShell 7',
                  'dotnet': '.NET', 'docker': 'Docker', 'ffmpeg': 'FFmpeg', 'php': 'PHP', 'ruby': 'Ruby', 'perl': 'Perl', 'cargo': 'Rust'}
STARTS = re.compile(r'(?:^|[&|(]|\bcall\s|\bstart\s+(?:""\s+)?)\s*@?\s*(' + '|'.join(OTHER_PROGRAMS) + r')(?:\.exe|\.cmd)?(?=\s|$)', re.I | re.M)
ASKS = re.compile(r'(?:^|[&|(])\s*@?\s*(pause\b|set\s+/p|choice\b)', re.I | re.M)


class BatchBackend(ScriptBackend):
    id, label = 'batch', 'Batch script'
    extensions, score, runtime = ('.bat', '.cmd'), 45, 'cmd'
    own_folder = re.compile(r'%~d?p0|%~dp0', re.I)
    comment = re.compile(r'^\s*@?\s*(rem\b|::)', re.I)

    def programs(self, code):
        return sorted({OTHER_PROGRAMS[m.lower()] for m in STARTS.findall(code)})

    def requirements(self, opts, code):
        return [CMD] + [f'{p} installed on the target PC (the script starts it)' for p in self.programs(code)]

    def inspect(self, candidate):
        entries, entry, code, assets, options, warnings = self.common(candidate)
        asks = bool(ASKS.search(code))
        if asks:
            warnings.append('The script waits for the keyboard (pause, set /p or choice). Keep the console window visible.')
        options = [base.option('hideConsole', 'check', 'Hide the console window', False, 'Output goes to last-run.log in '
                               '%LOCALAPPDATA%\\H2E-<app>.'), *options]
        return self.report(
            candidate, entryPoints=entries, selectedEntry=entry, assets=assets, icon=self.find_icon(candidate['dir']),
            dependencies=self.programs(code), packagingModel=base.SYSTEM_RUNTIME_LAUNCHER, targetRequirements=self.requirements({}, code),
            supportedOutputs=['portable', 'folder', 'installer', 'msi'], missingTools=base.missing('pyinstaller', 'It makes the .exe.'),
            warnings=warnings, options=options,
            notes=['The .exe starts cmd.exe with your script inside. The script can be read by anyone who opens the .exe.'])
