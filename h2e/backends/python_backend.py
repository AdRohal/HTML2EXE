"""Python scripts and projects (h2e/python_builder.py)."""
import os

from .. import python_builder
from . import base


class PythonBackend(base.Backend):
    id, label, category = 'python', 'Python program', 'script'

    def detect(self, folder):
        at_root = base.files_with(folder, '.py', '.pyw')
        files = python_builder.walk_py(folder, 400)
        ranked = [rel for rel, _why in python_builder.entry_candidates(folder, files)]
        if not ranked:
            return []
        declared = any(os.path.isfile(os.path.join(folder, n)) for n in ('requirements.txt', 'pyproject.toml', 'setup.py'))
        standard = os.path.basename(ranked[0]) in python_builder.ENTRY_NAMES
        if not at_root and not standard:
            return []                                            # helper scripts somewhere inside another project
        score = 80 if at_root and (declared or standard) else 60
        return [self.candidate(folder, folder, os.path.basename(folder), score, fallback=not at_root)]

    def inspect(self, candidate):
        folder = candidate['dir']
        info = python_builder.analyze(folder, candidate.get('entry') or '')
        entries = info['candidates'] or [{'file': info['entry'], 'why': 'only script'}]
        if info['entry'] not in [e['file'] for e in entries]:
            entries = [{'file': info['entry'], 'why': 'chosen'}] + entries
        reqs = info['requirements']
        return self.report(
            candidate, label=info['projectType'], entryPoints=entries, selectedEntry=info['entry'],
            dependencies=reqs['packages'] or info['thirdParty'], assets=base.tree_summary(folder), icon=self.find_icon(folder),
            blocked=' '.join(info['stop'] or []), packagingModel=base.STANDALONE, targetRequirements=[base.NO_REQUIREMENTS],
            supportedOutputs=['portable', 'folder', 'installer', 'msi'], missingTools=base.missing('pyinstaller', 'It makes the .exe.'),
            warnings=info['warnings'], adds=info['adds'],
            notes=[f'Packages are installed from {reqs["file"]} into a clean environment.'] if reqs['file'] else [],
            options=[base.option('hideConsole', 'check', 'Hide the console window', info['gui'],
                                 'Turn off for command-line programs that print output.'),
                     base.option('workDir', 'select', 'Start in', info['workDir'], 'Where short file names such as "config.json" point to.',
                                 [('caller', 'The folder it is started from'), ('app', 'A folder of its own with your files')]),
                     base.option('uacAdmin', 'check', 'Ask for administrator rights', False),
                     base.option('isolated', 'check', 'Clean environment', True,
                                 'Builds with only the packages the project needs. Keep this on.'),
                     base.option('extraPackages', 'text', 'Extra Python packages', '',
                                 'Only when a package is not found by itself. Names from PyPI, separated by commas.'),
                     base.option('optimize', 'check', 'Optimise bytecode', False, 'Removes asserts and docstrings.'),
                     base.option('hiddenImports', 'text', 'Extra modules to include', '',
                                 'For modules the program loads by name while it runs, separated by commas.')])

    def build(self, candidate, config, job):
        opts = config.get('options') or {}
        result, _status = python_builder.convert({
            **{k: opts[k] for k in ('hideConsole', 'workDir', 'uacAdmin', 'isolated', 'optimize', 'hiddenImports', 'extraPackages') if k in opts},
            'pythonPath': candidate['dir'], 'entry': config.get('entry') or candidate.get('selectedEntry') or None,
            'exeName': config.get('name') or candidate['name'], 'outputType': config.get('outputType') or 'portable',
            'outputDir': config.get('outputDir'), 'appVersion': config.get('version'), 'publisher': config.get('publisher'),
            'iconData': config.get('iconData') or '', 'autoIcon': config.get('autoIcon', True),
            'msiScope': config.get('msiScope'), 'acceptWixEula': config.get('acceptWixEula')})
        if result.get('success'):
            result['check'] = {'ok': True, 'text': 'Checked: all the packages it needs load inside the program. Open it once to see your app itself.'} if result.get('checked') else \
                {'ok': None, 'text': 'Built. Start it once yourself to check it.'}
        return result
