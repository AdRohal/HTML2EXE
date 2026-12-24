"""ASP.NET Core and Blazor websites as apps (h2e/dotnet_site.py)."""
import json
import os
import re
import shutil

from .. import dotnet_sdk, dotnet_site, exe_build, projects, tauri_builder
from ..recipes import BuildError
from ..security import project_dir_for
from . import base


EXAMPLES = {'PostgreSQL': 'Host=server;Database=name;Username=user;Password=...', 'SQL Server': 'Server=server;Database=name;User ID=user;Password=...',
            'MySQL': 'Server=server;Database=name;User=user;Password=...'}


class DotnetSiteBackend(base.Backend):
    id, label, category = 'aspnet', '.NET website', 'web'

    def detect(self, folder):
        return [self.candidate(where, folder, os.path.splitext(project)[0], 90 if role == 'wasm' or dotnet_site.has_pages(where) else 88, kind=role, project=project)
                for where, project, role in dotnet_site.find(folder)]

    def inspect(self, candidate):
        folder, project, role = candidate['dir'], candidate['project'], candidate['kind']
        text = tauri_builder._read(os.path.join(folder, project))
        found = dotnet_site.settings(folder, project) if role == 'web' else {'values': {}, 'sources': {}, 'developer': set()}
        servers = dotnet_site.databases(folder, project) if role == 'web' else []
        version = re.search(r'<Version(?:Prefix)?>\s*(\d+\.\d+\.\d+)', text)
        company = re.search(r'<Company>\s*([^<$]+?)\s*<', text)
        notes = ['Your project folder is not changed: the site is built in a private copy.']
        warnings, data = [], '%LOCALAPPDATA%\\H2E-<app>'
        if role == 'web':
            notes.append(f'The site runs hidden on the PC of the person who opens the app. Its files and what it saves are kept in {data}\\site.')
        if servers:
            warnings.append(f'Its settings name a {servers[0]} database on your own PC. Another PC cannot reach that one: there, the app asks for its own database.' if found.get('local')
                            else f'This site uses a {servers[0]} database, which is not inside the app. Every PC that opens the app must be able to reach it.')
        only = sorted(found['developer'])
        if only:
            warnings.append(f'{", ".join(only[:3])}{f" and {len(only) - 3} more" if len(only) > 3 else ""}: set only in your own developer files, so the app '
                            f'does not get {"it" if len(only) == 1 else "them"}. Tick what it needs below. For anything else that is missing, the app asks the person who opens it.')
        return self.report(
            candidate, label=dotnet_site.LABELS[role], maturity='ready', version=version.group(1) if version else '1.0.0',
            publisher=company.group(1) if company else '', dependencies=re.findall(r'<PackageReference[^>]*Include\s*=\s*"([^"]+)"', text),
            assets=base.tree_summary(folder), icon=self.find_icon(folder), packagingModel=base.BUNDLED_RUNTIME,
            targetRequirements=[base.WEBVIEW2] + [f'A {s} database it can reach' for s in servers],
            supportedOutputs=['portable', 'folder', 'installer', 'msi'],
            outputNotes={'folder': 'Starts faster than one .exe.'} if role == 'web' else {},
            missingTools=base.missing(dotnet_sdk.tool_for(folder, project)[0], 'It builds the site.') + base.missing('pyinstaller', 'It makes the .exe.'),
            notes=notes, warnings=warnings, env=dotnet_site.describe(found),
            needs=[{'name': n, 'label': ('Database: ' if n.startswith('ConnectionStrings__') else '') + n.split('__', 1)[-1].replace('__', ' '), 'example': EXAMPLES.get(servers[0] if servers else '', '')
                    if n.startswith('ConnectionStrings__') else ''} for n in (dotnet_site.needs(folder, project, found) if role == 'web' else [])],
            options=[base.option('windowWidth', 'number', 'Window width', 1100, min=320, max=7680),
                     base.option('windowHeight', 'number', 'Window height', 760, min=240, max=4320),
                     base.option('resizable', 'check', 'User can resize the window', True),
                     base.option('fullscreen', 'check', 'Start full screen', False)])

    def build(self, candidate, config, job):
        name, folder = config.get('name') or candidate['name'], candidate['dir']
        metadata = project_dir_for(name)
        if metadata is None:
            return {'success': False, 'error': 'The app name cannot contain any of: / \\ : * ? " < > |'}
        found = next(((w, p, r) for w, p, r in dotnet_site.find(folder) if os.path.samefile(w, folder) and p == candidate.get('project')), None)
        if not found:
            return {'success': False, 'error': f'{candidate.get("project") or "The project file"} was not found in the project.'}
        record = os.path.join(metadata, 'project.json')
        before = tauri_builder._read(record) if os.path.isfile(record) else ''
        work = os.path.join(metadata, 'build', 'dotnet')
        os.makedirs(work, exist_ok=True)
        result = {'success': False}
        try:
            settings = dotnet_site.settings(folder, found[1]) if found[2] == 'web' else {'values': {}}
            asked = dotnet_site.needs(folder, found[1], settings) if found[2] == 'web' else []
            given = {n: str(v).strip() for n, v in (config.get('envAdd') or {}).items() if n in asked and str(v).strip()}      # typed in the builder
            job.add_secrets({v for v in given.values() if len(v) >= 6})
            settings['values'].update(given)
            dotnet_site.hide(job, settings['values'])
            left_out, known = config.get('envExclude'), config.get('envKnown')
            developer = set(settings.get('developer') or ())
            left_out = developer if left_out is None else set(left_out) | (developer - set(known) if known is not None else set())
            plan = dotnet_site.publish(*found, work, job)
            packed = config.get('envMode') != 'none'
            plan.update(needs=[n for n in asked if n not in given or not packed], servers=dotnet_site.databases(folder, found[1]) if found[2] == 'web' else [])
            if plan['servers']:                                  # without a password: they stay in the settings file of the site, and can be changed
                plan['known'] = settings.get('connections') or {}
            old = projects._read(metadata)
            with open(record, 'w', encoding='utf-8') as fh:
                json.dump({**old, 'name': name, 'author': config.get('publisher') or '', 'version': config.get('version') or '1.0.0', 'description': '',
                           'sourceFolder': folder, 'downloadFolder': '', 'created': old.get('created') or projects.now(), 'builds': old.get('builds', []),
                           'analysis': {'framework': self.id, 'frameworkLabel': candidate.get('label') or self.label, 'projectType': self.label,
                                        'support': 'supported', 'notes': [], 'frameworks': [], 'technologies': []}}, fh, indent=2, ensure_ascii=False)
            opts = config.get('options') or {}
            result = exe_build.build_exe({
                'projectName': name, 'projectId': name, 'iconData': config.get('iconData') or None, 'autoIcon': config.get('autoIcon', True),
                'plan': plan, 'envValues': settings['values'],
                'options': {**{k: opts[k] for k in ('windowWidth', 'windowHeight', 'resizable', 'fullscreen') if k in opts},
                            'outputType': config.get('outputType'), 'outputDir': config.get('outputDir'), 'appVersion': config.get('version'),
                            'publisher': config.get('publisher'), 'envMode': config.get('envMode'), 'envExclude': sorted(left_out),
                            'msiScope': config.get('msiScope'), 'acceptWixEula': config.get('acceptWixEula')}}, job)
        except (BuildError, ValueError, OSError) as exc:
            result = {'success': False, 'error': str(exc)}
        finally:
            shutil.rmtree(work, ignore_errors=True)
            if not result.get('success'):                        # Projects lists apps that were built, with their settings
                if before:
                    with open(record, 'w', encoding='utf-8') as fh:
                        fh.write(before)
                elif os.path.isfile(record):
                    os.remove(record)
        if not result.get('success') and 'has no page to show' in str(result.get('error')):
            what = 'This .NET project has no page for a window: the address "/" shows nothing. It is probably an API that other programs use.'
            result.update(error=what, explain={'what': what, 'fix': 'If the site has pages, add one for the address "/". An API belongs on a server.',
                                               'tool': None})
        if result.get('success'):
            projects.remember_web(name, self.id, candidate, config, result)
            test = result.get('selfTest') or {}
            result['check'] = {'ok': bool(test.get('ok')), 'text': test.get('text') or 'Built, but it was not tested. Open it once yourself.'}
            wanted = ['the database' if n.startswith('ConnectionStrings__') else n.replace('__', ' ') for n in plan.get('needs') or []]
            if wanted and not test.get('ok'):
                result['check'] = {'ok': True, 'text': f'Built, and the program starts. The first time, it asks for {", ".join(dict.fromkeys(wanted))}. Its pages were '
                                                       'not tested, because that is not filled in here.'}
            elif any((r.get('status') or 0) >= 500 for r in test.get('results') or []):
                result['check']['text'] += ' When this happens on another PC, the app shows a screen where the person can correct its settings.'
            result['warnings'] = [f'{leak["name"]} is readable as plain text inside the built app (for example in {leak["files"][0]}).'
                                  for leak in result.get('leaks') or []]
            lost = [n for n in plan.get('taken_out') or [] if n not in settings['values']]
            if lost:
                result['warnings'].append(f'{", ".join(lost[:3])}: taken out of the settings files, because anyone could read it there. If the app needs it, '
                                          'it asks for it.')
            if plan.get('readable'):
                result['warnings'].append(f'{", ".join(plan["readable"][:3])} seems to hold a password or a key, and anyone who has the app can read it.')
            if plan.get('databases'):
                result['warnings'].append(f'{", ".join(plan["databases"][:3])} is packed with the data that is in it now. Everyone who gets the app gets that data.')
        return result
