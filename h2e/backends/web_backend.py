"""Websites and web apps: HTML, framework projects, PHP and Laravel (h2e/exe_build.py)."""
import os
import re

from .. import exe_build, projects, recipes, secrets
from ..security import project_dir_for
from . import base

NODE_FRAMEWORKS = {'vite', 'cra', 'astro', 'nextjs', 'nuxt', 'angular', 'gatsby', 'sveltekit', 'generic'}
NESTED = ('apps', 'packages', 'web', 'www', 'site', 'website', 'frontend', 'client', 'app', 'public', 'html')
NOT_A_SITE = {'docs', 'doc', 'static', 'templates', 'assets', 'test', 'tests', 'examples', 'example', 'htmlcov', 'reports'}   # part of something else


def _has_page(folder):
    return any(recipes._has_html(os.path.join(folder, d)) for d in ('', 'public', 'src'))


class WebBackend(base.Backend):
    id, label, category = 'web', 'Website or web app', 'web'

    def _look(self, folder, root):
        """A candidate for one folder, or None when it is no website."""
        info = recipes.detect(folder)
        kind = info['framework']
        pkg = recipes.read_package_json(folder)
        if kind == 'static':
            if not recipes._is_site_dir(folder) and not recipes.find_output(folder):
                return None
            score = 75
        elif kind == 'generic':                                  # a build script alone does not make a website
            if not _has_page(folder):
                return None
            score = 78
        else:
            score = 85
        name = str((pkg or {}).get('name') or '').split('/')[-1] or os.path.basename(folder)
        return self.candidate(folder, root, name, score, kind=kind)

    def detect(self, folder):
        found = [c for c in [self._look(folder, folder)] if c]
        monorepo = os.path.isfile(os.path.join(folder, 'pnpm-workspace.yaml')) or \
            bool((recipes.read_package_json(folder) or {}).get('workspaces'))
        if found and not monorepo:
            return found
        for name in NESTED:
            sub = os.path.join(folder, name)
            if not os.path.isdir(sub):
                continue
            inner = [os.path.join(sub, n) for n in base.names_in(sub)] if name in ('apps', 'packages') else [sub]
            for here in inner[:40]:
                if os.path.isdir(here):
                    hit = self._look(here, folder)
                    if hit and not (found and hit['kind'] in ('static', 'generic')):
                        found.append({**hit, 'fallback': hit['kind'] == 'static'})
        if not found:                                            # a site in a folder with any other name
            for name in base.names_in(folder)[:200]:
                sub = os.path.join(folder, name)
                if name.lower() in NOT_A_SITE | base.SKIP_DIRS | set(NESTED) or name.startswith('.') or not os.path.isdir(sub):
                    continue
                hit = self._look(sub, folder)
                if hit and (hit['kind'] != 'static' or os.path.isfile(os.path.join(sub, 'index.html'))):
                    found.append({**hit, 'fallback': True})
        return found

    @staticmethod
    def _opens_env_file(folder):
        """Does the site's own PHP code read the .env file by itself? It finds no values there: they are in memory."""
        for root, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if d not in base.SKIP_DIRS]
            for name in files:
                if name.lower().endswith('.php') and re.search(r'''\.env['"]''', recipes._read_text(os.path.join(root, name))):
                    return os.path.relpath(os.path.join(root, name), folder)
        return ''

    def inspect(self, candidate):
        folder = candidate['dir']
        info = recipes.detect(folder)
        kind = info['framework']
        pkg = recipes.read_package_json(folder) or {}
        php = kind in ('php', 'laravel')
        needs_node = kind in NODE_FRAMEWORKS
        server = info.get('server', False)
        options = [base.option('windowWidth', 'number', 'Window width', 1100, min=320, max=7680),
                   base.option('windowHeight', 'number', 'Window height', 760, min=240, max=4320),
                   base.option('resizable', 'check', 'User can resize the window', True),
                   base.option('fullscreen', 'check', 'Start full screen', False)]
        if kind == 'nextjs':
            options.append(base.option('nextMode', 'select', 'Next.js build', 'auto', 'Automatic uses a server only when the app has '
                                       'API routes, route handlers or middleware.',
                                       [('auto', 'Automatic (recommended)'), ('static', 'Static export, no server'),
                                        ('server', 'Server app, Node.js bundled')]))
        if kind == 'static':
            site = folder if recipes._is_site_dir(folder) else recipes.find_output(folder) or folder
            pages = exe_build.html_pages(site)
            if len(pages) > 1 and 'index.html' not in [p.lower() for p in pages]:
                options.insert(0, base.option('startPage', 'select', 'First page', exe_build.start_page(site),
                                              'There is no index.html. Choose the page the app opens with.', [(p, p) for p in pages]))
        found_env = secrets.describe(folder)
        notes, warnings = list(info['notes']), []
        needs_env = bool(found_env['vars']) and (server or kind == 'php')
        if needs_env and kind == 'php':
            reader = self._opens_env_file(folder)
            if reader:
                warnings.append(f'{reader} opens the .env file by itself. In the app that file is empty, because the values are kept in memory. '
                                'Read them with getenv() instead.')
        driver = exe_build.laravel_driver(folder) if kind == 'laravel' else ''
        laravel_page = kind == 'laravel' and 'build' in (pkg.get('scripts') or {}) and not os.path.isdir(os.path.join(folder, 'public', 'build'))
        server_db = exe_build.LARAVEL_SERVERS.get(driver, '')
        if found_env['vars'] and kind == 'laravel':             # its real values stay home
            warnings.append('The values in .env are not packed. The app starts with .env.example' + ('.' if server_db else ' and a database file of its own.'))
        if server_db:
            warnings.append(f'This project uses a {server_db} database, which is not inside the app. The first time it opens, the app asks which database to use '
                            'and makes its tables there.')
        elif driver == 'sqlsrv':
            warnings.append('This project uses SQL Server. The PHP inside the app has no driver for it, so its pages will show an error.')
        if kind == 'laravel' and any(os.path.getsize(os.path.join(folder, f)) for f in exe_build.laravel_private(folder)[0]):
            options.append(base.option('packData', 'check', 'Pack my database and uploaded files', False,
                                       'Off: the app starts with an empty database. On: everyone who gets the app can read all that data.'))
        if kind == 'php':
            data = [n for n in base.names_in(folder) if n.lower().endswith(('.db', '.db3', '.sqlite', '.sqlite3'))]
            if data:
                warnings.append(f'{", ".join(data[:3])} is packed with the data that is in it now. Everyone who gets the app gets that data.')
        if found_env['vars'] and kind != 'laravel' and not needs_env and needs_node:
            notes.append(f'{len(found_env["vars"])} variable(s) in {", ".join(found_env["files"])} are used while building only.')
        return self.report(
            candidate, label=info['label'], maturity='ready' if info['support'] == 'supported' else info['support'],
            version=str(pkg.get('version') or '1.0.0'), dependencies=sorted(recipes._deps(pkg)),
            assets=base.tree_summary(folder), icon=self.find_icon(folder), packagingModel=base.BUNDLED_RUNTIME,
            targetRequirements=[base.WEBVIEW2] + ([f'A {server_db} database it can reach'] if server_db else []), supportedOutputs=['portable', 'folder', 'installer', 'msi'],
            outputNotes={'folder': 'Starts faster than one .exe, most of all for server apps.'} if server or php else {},
            missingTools=(base.missing('node', 'Building this project runs npm.') if needs_node or server or laravel_page else [])
            + base.missing('pyinstaller', 'It makes the .exe.'),
            notes=notes, warnings=warnings, options=options, env=found_env if needs_env else None)

    def build(self, candidate, config, job):
        opts = config.get('options') or {}
        name = config.get('name') or candidate['name']
        record = os.path.join(project_dir_for(name) or '', 'project.json')
        before = recipes._read_text(record) if os.path.isfile(record) else ''
        made, status = projects.create({'name': name, 'folderPath': candidate['dir'], 'author': config.get('publisher') or '',
                                        'version': config.get('version') or '1.0.0', 'description': ''})
        if status != 200:
            return {'success': False, **made}
        result = {'success': False}
        try:
            result = exe_build.build_exe({'projectName': name, 'projectId': name, 'iconData': config.get('iconData') or None,
                            'autoIcon': config.get('autoIcon', True),
                            'options': {**opts, 'outputType': config.get('outputType'), 'outputDir': config.get('outputDir'),
                                        'appVersion': config.get('version'), 'publisher': config.get('publisher'),
                                        'envMode': config.get('envMode'), 'envExclude': config.get('envExclude'),
                                        'msiScope': config.get('msiScope'), 'acceptWixEula': config.get('acceptWixEula')}}, job)
        finally:                                                 # also when it was cancelled
            if not result.get('success'):                        # Projects lists apps that were built, with their settings
                if before:
                    with open(record, 'w', encoding='utf-8') as fh:
                        fh.write(before)
                elif os.path.isfile(record):
                    os.remove(record)
        if result.get('success'):
            projects.remember_web(name, self.id, candidate, config, result)
            test = result.get('selfTest') or {}
            result['check'] = {'ok': bool(test.get('ok')), 'text': test.get('text') or 'Built, but it was not tested. Open it once yourself.'}
            result['warnings'] = [f'{leak["name"]} is readable as plain text inside the built app (for example in {leak["files"][0]}).'
                                  for leak in result.get('leaks') or []]
        return result
