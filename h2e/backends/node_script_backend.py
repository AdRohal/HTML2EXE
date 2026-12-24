"""Node.js programs without a web front end: command-line tools, servers, single scripts.

Normally node.exe travels inside the app. The experimental SEA mode joins the program and node.exe into one file.
"""
import json
import os
import re
import shutil
import subprocess

from .. import node_imports, recipes, script_builder, secrets, tool_installer, workspace
from ..exe_build import prepare_node_runtime
from ..recipes import BuildError
from . import base
from .script_backend import KEY_FILE

EXTENSIONS = ('.js', '.mjs', '.cjs')
STANDARD = ('server', 'app', 'main', 'index', 'cli')
SERVERS = {'express', 'fastify', 'koa', '@hapi/hapi', 'hono', 'restify', 'polka', '@nestjs/core', 'socket.io', 'ws'}
CONFIG_FILE = re.compile(r'(\.config|\.test|\.spec|rc)\.[mc]?js$|^(gulpfile|gruntfile|karma\.conf)', re.I)
BUILT_DIRS = ('dist', 'build', 'out', 'lib')
# whole-line comments only: "//" and "/*" also occur inside addresses and file patterns
COMMENTS = re.compile(r'^[ \t]*(//[^\n]*|/\*.*?\*/)', re.M | re.S)
QUOTED = r'\'([^\'\n]*)\'|"([^"\n]*)"|`([^`$]*)`'
BESIDE_SCRIPT = re.compile(r'(?:__dirname|import\.meta\.dirname)((?:\s*[,+]\s*(?:' + re.sub(r'\((?!\?)', '(?:', QUOTED) + r'))+)')
SEA_FUSE = 'NODE_SEA_FUSE_fce680ab2cc467b6e072b8b5df1996b2'
ESBUILD, POSTJECT = 'esbuild@0.25.12', 'postject@1.0.0-alpha.6'


class NodeScriptBackend(base.Backend):
    id, label, category = 'node', 'Node.js program', 'script'

    def entries(self, folder):
        """Entry points, best first: ``[(relative file, why)]``. A file only the build script makes is allowed."""
        pkg = recipes.read_package_json(folder)
        found = []

        def add(rel, why):
            rel = os.path.normpath(str(rel)).replace('\\', '/')
            if rel.startswith('..') or os.path.isabs(rel) or rel in [r for r, _w in found]:
                return
            for option in (rel, rel + '.js', rel + '/index.js'):
                if os.path.isfile(os.path.join(folder, option)) and option.endswith(EXTENSIONS):
                    return found.append((option, why))
            if 'build' in ((pkg or {}).get('scripts') or {}) and rel.split('/')[0] in BUILT_DIRS and rel.endswith(EXTENSIONS):
                found.append((rel, why + ', made by the build script'))

        if pkg:
            commands = pkg.get('bin')
            for rel in ([commands] if isinstance(commands, str) else list(commands.values()) if isinstance(commands, dict) else []):
                add(rel, 'command in package.json')
            started = re.match(r'^node\s+(?:--?[\w-]+(?:=\S+)?\s+)*([^\s-]\S*)$', str((pkg.get('scripts') or {}).get('start') or '').strip())
            if started:
                add(started.group(1), 'start script')
            if pkg.get('main'):
                add(pkg['main'], 'main in package.json')
        files = [n for n in base.files_with(folder, *EXTENSIONS) if not CONFIG_FILE.search(n)]
        for stem in STANDARD:
            for name in files:
                if os.path.splitext(name)[0].lower() == stem:
                    add(name, 'standard name')
        for name in files[:base.ENTRY_LIMIT]:
            add(name, 'script')
        return found

    def detect(self, folder):
        pkg = recipes.read_package_json(folder)
        if pkg is not None and recipes.detect(folder)['framework'] not in ('static', 'generic'):
            return []
        found = self.entries(folder)
        if not found:
            return []
        page = recipes._has_html(folder) or os.path.isfile(os.path.join(folder, 'src', 'index.html'))
        server = bool(SERVERS & set((pkg or {}).get('dependencies') or {}))
        if page and not server and pkg is None:                  # no package.json: the code says whether it is a server
            server = bool(SERVERS & set(node_imports.scan(folder, found[0][0])['required']))
        command = bool((pkg or {}).get('bin'))
        if page and not server and not command:
            return []                                            # scripts of a web page
        score = 90 if server else 84 if command else 70 if pkg is not None else 58
        name = str((pkg or {}).get('name') or '').split('/')[-1]
        if not name:
            name = os.path.basename(folder) if len(found) > 1 or found[0][1] != 'script' else os.path.splitext(found[0][0])[0]
        return [self.candidate(folder, folder, name, score)]

    def inspect(self, candidate):
        folder = candidate['dir']
        pkg = recipes.read_package_json(folder) or {}
        entries = [{'file': rel, 'why': why} for rel, why in self.entries(folder)]
        entry = candidate.get('entry') or entries[0]['file']
        if entry not in [e['file'] for e in entries]:
            entries.insert(0, {'file': entry, 'why': 'chosen'})
        deps = sorted(pkg.get('dependencies') or {})
        server = bool(SERVERS & set(deps))
        env = secrets.describe(folder)
        notes = ['Your code can be read by anyone who opens the app, like any JavaScript.']
        if server:
            notes.insert(0, 'This is a server: it has no window of its own. Open its address in a browser while it runs.')
        adds = [] if self._needs_build(folder, entry) else [n for n in node_imports.scan(folder, entry)['required'] if n not in deps]
        server = server or bool(SERVERS & set(adds))
        if deps:
            notes.append('Its npm packages are installed into a temporary copy, not into your project.')
        warnings, options = [], []
        work_dir, assets = 'app' if server else 'caller', None
        if self._alone(folder):
            used, plain = self.used_files(folder, entry)
            files = self._expand(folder, used)
            warnings.append('This is a personal folder, so only the script' + (' and the files it names are' if used else ' itself is') +
                            ' packed. If something is missing, move the script and its files to a folder of their own.')
            keys = [f for f in files if KEY_FILE.search(f.split('/')[-1])]
            if keys:
                warnings.append(f'{", ".join(keys[:3])} would be packed and can be read by anyone who gets the app.')
            if used:
                options.append(base.option('leaveOut', 'checklist', 'Files packed with the script', [], 'These are named in the script. '
                                           'Untick to leave one out.', [(f, f) for f in used]))
            work_dir = 'app' if plain else work_dir
            packed = [entry, *files]
            assets = {'items': packed[:12], 'more': max(0, len(packed) - 12), 'count': len(packed), 'truncated': False,
                      'bytes': sum(os.path.getsize(os.path.join(folder, f)) for f in packed if os.path.isfile(os.path.join(folder, f)))}
        return self.report(
            candidate, warnings=warnings, adds=adds, label='Node.js server' if server else 'Node.js program', version=str(pkg.get('version') or '1.0.0'),
            publisher=str((pkg.get('author') or {}).get('name', '') if isinstance(pkg.get('author'), dict) else pkg.get('author') or '').split(' <')[0],
            entryPoints=entries[:base.ENTRY_LIMIT], selectedEntry=entry, dependencies=deps, assets=assets or base.tree_summary(folder),
            icon=self.find_icon(folder), packagingModel=base.BUNDLED_RUNTIME,
            targetRequirements=['None. The Node.js runtime is bundled inside the app.'],
            supportedOutputs=['portable', 'folder', 'installer', 'msi'],
            outputNotes={'folder': 'Starts much faster than one .exe, which unpacks Node.js (about 90 MB) at every start.'},
            missingTools=base.missing('node', 'Its node.exe is packed into the app.') + base.missing('pyinstaller', 'It makes the .exe.'),
            notes=notes, env=env if env['vars'] else None,
            modelsByOption={'nodeMode': {'bundled': base.BUNDLED_RUNTIME, 'sea': base.STANDALONE}},
            options=options + [base.option('nodeMode', 'select', 'Packaging', 'bundled', 'One joined file is experimental: one .exe or installer only, '
                                 'no icon, no .env values, no native add-ons, and data files are not packed. It downloads esbuild and '
                                 'postject from npm.', [('bundled', 'Node.js bundled (recommended)'), ('sea', 'One joined file (experimental)')]),
                     base.option('hideConsole', 'check', 'Hide the console window', False, 'It then runs unseen until it ends or is '
                                 'stopped in Task Manager. Output goes to last-run.log in %LOCALAPPDATA%\\H2E-<app>.'),
                     base.option('workDir', 'select', 'Start in', work_dir, 'Where relative file names point to. Files '
                                 'written to the packed folder of a portable .exe are deleted when it ends.',
                                 [('caller', 'The folder it is started from'), ('app', 'The folder with the packed files')]),
                     base.option('uacAdmin', 'check', 'Ask for administrator rights', False)])

    # ----------------------------------------------------------------------------------------------------- build
    @staticmethod
    def _alone(folder):
        """A loose script in a personal folder is packed with only the files it names."""
        return base.is_personal(folder) and recipes.read_package_json(folder) is None

    @staticmethod
    def used_files(folder, entry):
        """What a loose script uses from its folder: ``(files and folders/ it names, opens files by plain name)``.

        Only names written in the code count, so private files that happen to lie next to the script are never packed. A folder
        counts only when the code clearly points to it (``./public``, ``path.join(__dirname, 'public')``).
        """
        root = os.path.realpath(folder)
        found, plain, todo, seen = set(), False, [entry.replace('\\', '/')], set()

        def locate(start, name):
            """The file or folder a name stands for, relative to ``folder``; '' when there is none we may pack."""
            for option in (name, *(name + e for e in EXTENSIONS), name + '.json', name + '/index.js'):
                full = os.path.normpath(os.path.join(folder, start, option))
                rel = os.path.relpath(full, folder).replace('\\', '/') if os.path.splitdrive(full)[0] == os.path.splitdrive(folder)[0] else '..'
                if rel == '.' or rel.split('/')[0] == '..' or not os.path.realpath(full).startswith(root + os.sep):
                    continue
                if os.path.isfile(full):
                    return '' if secrets.is_env_file_name(os.path.basename(full)) else rel
                if os.path.isdir(full) and not os.path.isfile(os.path.join(full, 'index.js')):
                    return rel + '/'
            return ''

        while todo:
            script = todo.pop()
            if script in seen:
                continue
            seen.add(script)
            try:
                with open(os.path.join(folder, script), encoding='utf-8', errors='replace') as fh:
                    code = COMMENTS.sub('', fh.read(2_000_000))
            except OSError:
                continue
            here, hits = os.path.dirname(script), set()
            for match in BESIDE_SCRIPT.finditer(code):           # path.join(__dirname, 'a', 'b') or __dirname + '/a'
                hits.add(locate(here, '/'.join(s.strip('/\\') for s in re.findall(QUOTED, match.group(1)) for s in s if s)))
            clear = BESIDE_SCRIPT.sub('', code)
            for text in (next(filter(None, groups), '') for groups in re.findall(QUOTED, clear)):
                if not text or len(text) > 200 or '\n' in text:
                    continue
                if text.startswith(('./', '../', '.\\', '..\\')):
                    hits.add(locate(here, text))
                elif os.path.isfile(os.path.join(folder, text)):
                    hit = locate('', text)
                    hits.add(hit)
                    plain = plain or bool(hit) and hit != script
            for hit in filter(None, hits):
                found.add(hit)
                if hit.endswith(EXTENSIONS):
                    todo.append(hit)
        found.discard(entry.replace('\\', '/'))
        return sorted(found), plain

    @staticmethod
    def _expand(folder, used):
        """The files behind :meth:`used_files`, folders opened."""
        out = []
        for name in used:
            if not name.endswith('/'):
                out.append(name)
                continue
            for root, dirs, files in os.walk(os.path.join(folder, name)):
                dirs[:] = sorted(d for d in dirs if d not in script_builder.SKIP)
                out += [os.path.relpath(os.path.join(root, f), folder).replace('\\', '/') for f in sorted(files)
                        if not secrets.is_env_file_name(f)]
        return list(dict.fromkeys(out))

    def _only(self, folder, entry, opts):
        """What is packed for a loose script: itself and the files it names, minus the ones that were unticked."""
        left_out = set(opts.get('leaveOut') or [])
        return list(dict.fromkeys([entry, *self._expand(folder, [f for f in self.used_files(folder, entry)[0] if f not in left_out])]))

    @staticmethod
    def _needs_build(folder, entry):
        if 'build' not in ((recipes.read_package_json(folder) or {}).get('scripts') or {}):
            return False
        path = os.path.join(folder, entry)
        if not os.path.isfile(path):
            return True
        return entry.split('/')[0] in BUILT_DIRS and recipes.newest_mtime(folder) > os.path.getmtime(path)

    @staticmethod
    def _npm(job, folder, args, may_fail=False):
        code = job.run_cmd('npm ' + args, cwd=folder, env=recipes._node_env(job=job), shell=True)
        if code != 0 and not may_fail:
            raise BuildError(f'"npm {args.split(" --")[0]}" failed. See the log above for the reason.')
        return code

    def _prepare(self, build, entry, job):
        """Dependencies and build output, all inside the staged copy."""
        stage, pkg = build.stage_dir, recipes.read_package_json(build.stage_dir) or {}
        must_build = self._needs_build(build.folder, entry)
        cached = os.path.join(build.cache_dir, 'node_modules')
        stamp = os.path.join(build.cache_dir, 'node-stamp.txt')
        build.keep_modules = None
        if not pkg.get('dependencies') and not must_build:
            return
        recipes._require_node()
        locked = os.path.isfile(os.path.join(stage, 'package-lock.json'))
        want = recipes._install_hash(stage)
        flags = '--no-audit --no-fund'
        if must_build:
            job.log('Installing dependencies and running the build script...')
            if not locked or self._npm(job, stage, 'ci ' + flags, True) != 0:
                self._npm(job, stage, 'install ' + flags)
            self._npm(job, stage, 'run build')
            self._npm(job, stage, 'prune --omit=dev ' + flags)
            return
        build.keep_modules = (cached, stamp, want)
        try:
            with open(stamp, encoding='utf-8') as fh:
                current = fh.read()
        except OSError:
            current = ''
        if current == want and os.path.isdir(cached):
            job.log('Dependencies unchanged - reusing them')
            shutil.move(cached, os.path.join(stage, 'node_modules'))
            return
        if 'prepare' in (pkg.get('scripts') or {}):              # npm runs it on install, but its tools are dev dependencies
            del pkg['scripts']['prepare']
            with open(os.path.join(stage, 'package.json'), 'w', encoding='utf-8') as fh:
                json.dump(pkg, fh, indent=2)
        job.log('Installing dependencies (a copy, your project is not changed)...')
        if not locked or self._npm(job, stage, f'ci --omit=dev {flags}', True) != 0:
            self._npm(job, stage, f'install --omit=dev {flags}')

    def _add_missing(self, build, entry, job):
        """Packages the code loads and package.json does not name. Without them the finished app would stop at once."""
        stage = build.stage_dir
        needs = node_imports.scan(stage, entry)
        gone = {k: [n for n in v if not node_imports.installed(stage, n)] for k, v in needs.items()}
        if not gone['required'] and not gone['optional']:
            return [], []
        recipes._require_node()
        if not os.path.isfile(os.path.join(stage, 'package.json')):          # or npm would look for one in the folders above
            with open(os.path.join(stage, 'package.json'), 'w', encoding='utf-8') as fh:
                fh.write('{"private": true}')
        pkg = recipes.read_package_json(build.folder) or {}
        flags = '--no-save --omit=dev --no-audit --no-fund'
        must, maybe = (node_imports.specs(build.folder, gone[k], pkg) for k in ('required', 'optional'))
        quoted = [' '.join(f'"{s}"' for s in group) for group in (must, must + maybe)]
        done = False
        if maybe:
            job.log('Adding the packages your code uses: ' + ', '.join(must + maybe))
            done = self._npm(job, stage, f'install {quoted[1]} {flags}', True) == 0
        if must and not done:
            job.log('Adding the packages your code uses: ' + ', '.join(must))
            if self._npm(job, stage, f'install {quoted[0]} {flags}', self._was_built(build, entry)) != 0:
                return [], []                                    # a built file can hold names that are never loaded
        gone = [n for n in gone['required'] + gone['optional'] if not node_imports.installed(stage, n)]
        added = [n for n in must + maybe if n.rsplit('@', 1)[0] not in gone and n not in gone]
        return added, ['Not in the app: ' + ', '.join(gone) + '. Your code can work without it, but a feature may be missing.'] if gone else []

    def _was_built(self, build, entry):
        return self._needs_build(build.folder, entry) or entry.split('/')[0] in BUILT_DIRS

    def _keep_modules(self, build):
        """Park node_modules for the next build."""
        if not build.keep_modules:
            return
        cached, stamp, want = build.keep_modules
        made = os.path.join(build.stage_dir, 'node_modules')
        workspace._drop(cached)
        workspace._drop(stamp)
        if os.path.isdir(made):
            os.makedirs(build.cache_dir, exist_ok=True)
            shutil.move(made, cached)
            with open(stamp, 'w', encoding='utf-8') as fh:
                fh.write(want)

    def _environment(self, build, config, job):
        """(values to encrypt into the app, warnings)."""
        values, _sources = secrets.load_project_env(build.folder)
        job.add_secrets(secrets.secret_values(values))
        job.build_env = dict(values)
        if not values:
            return {}, []
        warnings = []
        real = {k: v for k, v in values.items() if secrets.classify(k, v)[0] == 'secret'}
        for name, files in sorted(secrets.find_leaks(build.stage_dir, real).items()):
            warnings.append(f'The value of {name} is written in {files[0]} and can be read inside the app.')
        if config.get('envMode') == 'none':
            job.log('Secrets are not packed: the app reads a .env file from its data folder')
            return {}, warnings
        left_out = set(config.get('envExclude') or [])
        keep = {k: v for k, v in values.items() if k not in left_out}
        job.log(f'{len(keep)} variable(s) are encrypted into the app. Values are never shown or logged.')
        return keep, warnings

    # ------------------------------------------------------------------------------------------------------- SEA
    def _sea(self, build, entry, config, job):
        """Join the program and node.exe into one file (Node.js single executable application)."""
        if build.out_type == 'folder':
            raise BuildError('One joined file has no folder. Choose Portable EXE or an installer.')
        if build.engine == 'builtin':
            raise BuildError('An installer for one joined file needs Inno Setup. Install it from System check, or choose Portable EXE.')
        node = shutil.which('node')
        version = subprocess.run([node, '--version'], capture_output=True, text=True, timeout=20).stdout.strip() if node else ''
        if not version or int(version.lstrip('v').split('.')[0]) < 20:
            raise BuildError(f'One joined file needs Node.js 20 or newer (this PC has {version or "none"}).')
        if any(f.endswith('.node') for _r, _d, fs in os.walk(build.stage_dir) for f in fs):
            raise BuildError('The program uses native add-ons (.node files), which cannot be joined into one file. '
                             'Use the bundled Node.js packaging.')
        work = os.path.join(build.build_dir, 'work')
        dist = os.path.join(build.build_dir, 'dist')
        os.makedirs(work, exist_ok=True)
        os.makedirs(dist, exist_ok=True)
        env = recipes._node_env(job=job)
        job.log(f'Joining the program with Node.js {version} (experimental)...')
        source = os.path.join(build.stage_dir, entry.replace('/', os.sep))
        bundle, blob, settings = (os.path.join(work, n) for n in ('bundle.cjs', 'app.blob', 'sea.json'))
        if job.run_cmd(f'npx --yes {ESBUILD} "{source}" --bundle --platform=node --format=cjs --outfile="{bundle}"', cwd=work, env=env,
                       shell=True) != 0:
            raise BuildError('The program could not be joined into one script. Use the bundled Node.js packaging.')
        with open(settings, 'w', encoding='utf-8') as fh:
            json.dump({'main': bundle, 'output': blob, 'disableExperimentalSEAWarning': True}, fh)
        exe = os.path.join(dist, build.exe_name + '.exe')
        shutil.copyfile(node, exe)
        if job.run_cmd([node, '--experimental-sea-config', settings], cwd=work, env=env) != 0 or job.run_cmd(
                f'npx --yes {POSTJECT} "{exe}" NODE_SEA_BLOB "{blob}" --sentinel-fuse {SEA_FUSE}', cwd=work, env=env, shell=True) != 0:
            raise BuildError('Node.js could not make the joined file. Use the bundled Node.js packaging.')
        build.icon_path = build.icon()
        return exe

    # ------------------------------------------------------------------------------------------------- the build
    def build(self, candidate, config, job):
        opts = config.get('options') or {}
        folder = candidate['dir']
        entry = (config.get('entry') or candidate.get('selectedEntry') or self.entries(folder)[0][0]).replace('\\', '/')
        if not entry.endswith(EXTENSIONS) or '..' in entry.split('/'):
            return {'success': False, 'error': f'{entry} is not a script Node.js can start.'}
        if not tool_installer.find('node'):
            return {'success': False, 'error': 'Node.js is needed to build this app. Install it from System check, then try again.'}
        sea = opts.get('nodeMode') == 'sea'
        try:
            build = script_builder.Build(job, folder, {**config, 'uacAdmin': opts.get('uacAdmin') and not sea}, self.id, self.label)
            job.log('Copying the project...')
            script_builder.stage(folder, build.stage_dir, only=self._only(folder, entry, opts) if self._alone(folder) else None)
            values, warnings = self._environment(build, config, job)
            self._prepare(build, entry, job)
            workspace._drop(os.path.join(build.stage_dir, '.npmrc'))        # npm needed it; it can hold a registry token
            if not os.path.isfile(os.path.join(build.stage_dir, entry)):
                raise BuildError(f'{entry} was not made by the build script. Choose another entry point.')
            added, more = self._add_missing(build, entry, job)
            warnings += more
            if sea:
                if values:
                    warnings.append('The .env values are not in the app: one joined file cannot carry them.')
                exe = self._sea(build, entry, config, job)
                check = {'ok': None, 'text': 'Not checked: starting it would run your program. Run it once yourself.'}
                extra = {'packagingModel': base.STANDALONE, 'targetRequirements': [base.NO_REQUIREMENTS]}
            else:
                node_dir, version = prepare_node_runtime(build.build_dir, job)
                job.log(f'Node.js {version} goes into the app')
                exe = build.pack({'runtime': 'node', 'entry': entry, 'hide_console': bool(opts.get('hideConsole')), 'user_env': True,
                                  'work_dir': 'app' if opts.get('workDir') == 'app' else 'caller'}, [(node_dir, '_node')], values)
                check, extra = build.self_test(exe), {'packagingModel': base.BUNDLED_RUNTIME}
            self._keep_modules(build)
            return build.deliver(exe, check, warnings, {**extra, 'added': added})
        except BuildError as exc:
            return {'success': False, 'error': str(exc)}
