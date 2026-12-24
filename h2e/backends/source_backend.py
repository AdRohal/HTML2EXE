"""Desktop apps built with their own tools, and any other project through a person's own command."""
import os

from .. import command_builder, installer, source_builder, tauri_builder, tool_installer
from . import base

TOOLS = {'tauri': 'rust', 'rust': 'rust', 'electron': 'node', 'dotnet': 'dotnet', 'wails': 'wails', 'flutter': 'flutter',
         'go': 'go', 'cmake': 'cmake'}
SCORES = {'tauri': 100, 'electron': 99, 'wails': 98, 'flutter': 97, 'dotnet': 96, 'rust': 95, 'go': 94, 'cmake': 82}
MODELS = {
    'tauri': (base.BUNDLED_RUNTIME, [base.WEBVIEW2 + '; the installer adds it when it is missing']),
    'wails': (base.BUNDLED_RUNTIME, [base.WEBVIEW2]),
    'electron': (base.BUNDLED_RUNTIME, [base.NO_REQUIREMENTS]),
    'dotnet': (base.STANDALONE, [base.NO_REQUIREMENTS]),
    'go': (base.STANDALONE, [base.NO_REQUIREMENTS]),
    'rust': (base.STANDALONE, [base.NO_REQUIREMENTS]),
    'flutter': (base.STANDALONE, [base.VCRUNTIME]),
    'cmake': (base.STANDALONE, [base.VCRUNTIME]),
    'custom': (base.UNKNOWN, ['the same things your program needs on this PC, because the builder cannot check that']),
}
TAURI_PLAIN = [base.WEBVIEW2 + '. Only the Setup installer adds it when it is missing']
EXPERIMENTAL = {'wails', 'flutter', 'go', 'cmake'}
LABELS = {'tauri': 'Tauri desktop app', 'rust': 'Rust program', **command_builder.LABELS}


class SourceBackend(base.Backend):
    id, label, category = 'source', 'Desktop app', 'desktop'

    def detect(self, folder):
        found = []
        for app in source_builder.find_apps(folder):
            hit = self.candidate(app['dir'], folder, app['name'], SCORES[app['kind']], kind=app['kind'], project=app.get('project', ''))
            if app['kind'] == 'dotnet' and any(command_builder.dotnet_role(app['dir'], n) == 'console' for n in command_builder._project_files(app['dir'])
                                               if os.path.splitext(n)[0] == app.get('project')):
                hit['score'] -= 12                               # a helper tool beside a desktop program or a website is not the app
            if app['kind'] == 'tauri':
                hit['score'] = SCORES['tauri'] - (5 if hit['rel'] else 0)     # its front end must never win from it
            found.append(hit)
        return found

    def inspect(self, candidate):
        kind, folder = candidate['kind'], candidate['dir']
        plan = source_builder.plan({**candidate, 'project': candidate.get('project') or candidate['name']})
        command = kind in command_builder.LABELS
        inno = installer.resolve_engine('auto') == 'inno'
        outputs = ['folder', 'installer', 'msi']
        if kind in ('rust', 'go', 'dotnet', 'tauri', 'wails'):
            outputs.insert(0, 'portable')
        notes, options, warnings = [], [], []
        notes.append('Your project folder is not changed: the build runs in a private copy. The first build takes longer, because '
                     'dependencies are installed and compiled there.')
        output_notes = {}
        if kind != 'tauri' and not inno:
            output_notes['installer'] = 'A zip with the app. For a real Setup installer, get Inno Setup first.'
        if kind == 'tauri':
            notes.append("The Setup installer is made by the project's own Tauri setup.")
            beside = tauri_builder.beside_program(folder)
            if beside:
                outputs.remove('portable')
                output_notes['portable'] = 'Not possible: this app needs files next to it (' + ', '.join(sorted({p.split(os.sep)[0] for _s, p in beside})[:3]) + ').'
            if plan.get('optional'):
                options.append(base.option('exclude', 'checklist', 'Packed into the app', [], 'Untick to leave out of this build. '
                                           'Nothing is deleted.', [(e['path'], e['path']) for e in plan['optional']]))
        if kind == 'rust' and plan.get('beside'):
            notes.append('Copied next to the program: ' + ', '.join(plan['beside']) + '.')
            output_notes['portable'] = 'Not possible: the program has data folders next to it.'
            outputs.remove('portable')
        if kind == 'dotnet' and plan.get('filesBeside'):
            output_notes['portable'] = 'Not possible: the project puts files next to the program.'
            outputs.remove('portable')
        if kind == 'dotnet':
            name = next((n for n in command_builder._project_files(folder) if os.path.splitext(n)[0] == (candidate.get('project') or candidate['name'])), '')
        if kind == 'dotnet' and name and command_builder.dotnet_role(folder, name) == 'console' or kind == 'go' and not command_builder.go_has_window(folder):
            warnings.append('This is a console program: it has no window of its own. Opened with a double click, it shows a black window that '
                            'closes as soon as the program is done.')
        if command:
            options += [base.option('command', 'text', 'Build command', plan['command'], 'Runs in a private copy of '
                                    'your project. h2e-out is a temporary folder: keep that word.', required=True),
                        base.option('output', 'text', 'Folder the build makes', plan['output'], required=True),
                        base.option('program', 'text', 'Program to start', '', 'Only needed when the folder has several .exe files.')]
        model, needs = MODELS[kind]
        tools = base.missing(command_builder._sdk_for(folder, candidate.get('project') or candidate['name'])[0] if kind == 'dotnet' else TOOLS[kind], 'This project is built with it.') if kind in TOOLS else []
        if kind in ('tauri', 'rust', 'cmake', 'flutter') and not tauri_builder.uses_gnu():
            tools += base.missing('cpp', 'It has the compiler that this project needs.')
        gone = [p for p in plan.get('problems', []) if 'not installed' not in p]      # those are in missingTools
        pkg = tauri_builder._json(os.path.join(folder, 'package.json'))
        icon = plan.get('appIcon') or plan.get('favicon')
        return self.report(
            candidate, label=LABELS[kind], maturity='experimental' if kind in EXPERIMENTAL else 'ready', name=plan['name'],
            version=plan.get('version') or '1.0.0', publisher=plan.get('publisher') or '',
            dependencies=sorted({**pkg.get('dependencies', {}), **pkg.get('devDependencies', {})}), icon=icon,
            ownIcon=bool(plan.get('appIcon')), packagingModel=model, targetRequirements=needs, supportedOutputs=outputs,
            requirementsByOutput={o: TAURI_PLAIN for o in ('portable', 'folder', 'msi')} if kind == 'tauri' else {},
            outputNotes=output_notes, missingTools=tools, warnings=gone + warnings, notes=notes, options=options,
            zipInstead='installer' in output_notes,
            setupTool=tool_installer.describe('inno', 'It makes the Setup installer.') if 'installer' in output_notes else None)

    def build(self, candidate, config, job):
        opts = config.get('options') or {}
        icon = config.get('iconData') or ''
        if not icon and config.get('autoIcon', True) and not candidate.get('ownIcon'):
            icon = (candidate.get('icon') or {}).get('dataUri') or ''
        result = source_builder.build(candidate['dir'], candidate['kind'], opts.get('exclude') or [], config.get('outputDir') or '', {
            'name': config.get('name') or candidate['name'], 'version': config.get('version') or '1.0.0',
            'publisher': config.get('publisher') or '', 'iconData': icon, 'project': candidate.get('project') or '',
            'command': opts.get('command') or '', 'output': opts.get('output') or '', 'program': opts.get('program') or '',
            'outputType': config.get('outputType') or 'installer', 'msiScope': config.get('msiScope'),
            'acceptWixEula': config.get('acceptWixEula')})
        if result.get('success'):
            result.setdefault('kind', 'installer')               # Tauri's own Setup
            if candidate['kind'] == 'tauri' and result['kind'] != 'installer':
                result['targetRequirements'] = TAURI_PLAIN
            if result.pop('needsVcRuntime', False):
                result['targetRequirements'] = [base.VCRUNTIME]
            elif candidate['kind'] in ('cmake', 'flutter'):      # the files are next to the program
                result['targetRequirements'] = [base.NO_REQUIREMENTS]
            result['check'] = {'ok': None, 'text': 'Built with the tools of the project. Start it once yourself.'}
        return result


class CustomBackend(SourceBackend):
    id, label, category = 'custom', 'Your own build command', 'custom'

    def detect(self, folder):
        app = source_builder.custom(folder)
        return [self.candidate(folder, folder, app['name'], 0, kind='custom', project=app['project'])]
