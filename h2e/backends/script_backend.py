"""What the PowerShell and Batch backends share: a launcher .exe around a script that Windows itself runs."""
import os
import re

from .. import script_builder, secrets
from ..recipes import BuildError
from . import base

PREFERRED = ('main', 'run', 'start', 'app', 'launch', 'index')
HELPERS = re.compile(r'^(build|compile|test|tests|setup-dev|deploy|publish|release|clean|lint|ci|gradlew|mvnw|install-deps)$', re.I)
KEY_FILE = re.compile(r'(\.(pem|pfx|p12|key|kdbx)|^id_(rsa|ed25519|ecdsa))$', re.I)


class ScriptBackend(base.Backend):
    category = 'script'
    extensions = ()
    score = 50
    runtime = ''
    own_folder = re.compile('$^')              # how a script of this kind finds the folder it is in
    comment = re.compile('$^')

    def scripts(self, folder):
        """The scripts directly in ``folder``, best entry point first: ``[(file, why)]``."""
        ranked = []
        for name in base.files_with(folder, *self.extensions):
            stem = os.path.splitext(name)[0].lower()
            if stem.endswith('.tests'):
                continue
            points, why = 10, 'script'
            if stem in PREFERRED:
                points, why = 60 - PREFERRED.index(stem), 'standard name'
            elif stem == os.path.basename(folder).lower():
                points, why = 40, 'named like the folder'
            elif HELPERS.match(stem):
                points, why = 1, 'looks like a helper script'
            ranked.append((-points, name.lower(), name, why))
        return [(name, why) for _p, _l, name, why in sorted(ranked)]

    def detect(self, folder):
        found = self.scripts(folder)
        if not found:
            return []
        name = os.path.basename(folder) if len(found) > 1 or found[0][1] == 'standard name' else os.path.splitext(found[0][0])[0]
        return [self.candidate(folder, folder, name or 'MyApp', self.score)]

    def read(self, path):
        try:
            with open(path, 'rb') as fh:
                raw = fh.read(400_000)
        except OSError:
            return ''
        return raw.decode('utf-16' if raw[:2] in (b'\xff\xfe', b'\xfe\xff') else 'utf-8-sig', errors='replace')

    def code(self, path):
        """The script without its comment lines."""
        return '\n'.join(line for line in self.read(path).splitlines() if not self.comment.match(line))

    def common(self, candidate):
        """(entry points, chosen entry, its code, assets, shared options, warnings)."""
        folder = candidate['dir']
        entries = [{'file': f, 'why': why} for f, why in self.scripts(folder)[:base.ENTRY_LIMIT]]
        entry = candidate.get('entry') or entries[0]['file']
        code = self.code(os.path.join(folder, entry))
        assets = base.tree_summary(folder)
        personal = base.is_personal(folder)
        others = [n.rstrip('/') for n in assets['items'] if n != entry]
        uses = [n for n in others if len(n) > 3 and n.lower() in code.lower()]
        work_dir = 'app' if uses and not self.own_folder.search(code) else 'caller'
        warnings = []
        if re.fullmatch(r'(build|compile|make|publish|package|dist|release)[\w .-]*\.(bat|cmd|ps1)', entry, re.I):
            warnings.append(f'{entry} looks like a script that builds your app. To pack what it builds, open Details and use your own build command.')
        if personal:
            warnings.append('This is a personal folder, so only the script itself is packed. Move the script and its files to a folder of '
                            'their own to pack them together.')
        elif assets['truncated'] or assets['bytes'] > 200 * 1048576:
            warnings.append(f'The folder is large ({assets["bytes"] / 1048576:.0f} MB or more). Everything in it goes into the app.')
        if any(secrets.is_env_file_name(n) for n in base.names_in(folder)):
            warnings.append('A .env file was found. It is never packed. Give it to the person separately.')
        keys = [n for n in base.names_in(folder) if KEY_FILE.search(n)]
        if keys and not personal:
            warnings.append(f'{", ".join(keys[:3])} would be packed and can be read by anyone who gets the app.')
        options = [
            base.option('bundleAssets', 'check', 'Pack the other files of the folder too', bool(others) and not personal,
                        'Turn off when the script needs nothing but itself.'),
            base.option('workDir', 'select', 'Start in', work_dir, 'Where relative file names point to. Files written to the packed '
                        'folder of a portable .exe are deleted when it ends.',
                        [('caller', 'The folder it is started from'), ('app', 'The folder with the packed files')]),
            base.option('uacAdmin', 'check', 'Ask for administrator rights', False, 'Shows the Windows permission prompt at every start.')]
        return entries, entry, code, assets, options, warnings

    def launcher(self, opts):
        """The launcher settings of this kind of script."""
        return {'runtime': self.runtime}

    def build(self, candidate, config, job):
        opts = config.get('options') or {}
        folder = candidate['dir']
        entry = config.get('entry') or candidate.get('selectedEntry') or self.scripts(folder)[0][0]
        if not entry.lower().endswith(self.extensions) or not os.path.isfile(os.path.join(folder, entry)):
            return {'success': False, 'error': f'{entry} is not a script this kind of build can start.'}
        try:
            build = script_builder.Build(job, folder, {**config, 'uacAdmin': opts.get('uacAdmin')}, self.id, self.label)
            job.log(f'Collecting {entry}' + (' and the files next to it' if opts.get('bundleAssets') else ''))
            script_builder.stage(folder, build.stage_dir, only=None if opts.get('bundleAssets') else [entry])
            exe = build.pack({**self.launcher(opts), 'entry': entry.replace('\\', '/'), 'hide_console': bool(opts.get('hideConsole')),
                              'work_dir': 'app' if opts.get('workDir') == 'app' else 'caller'})
            check = build.self_test(exe)
            return build.deliver(exe, check, extra={'packagingModel': base.SYSTEM_RUNTIME_LAUNCHER,
                                                    'targetRequirements': self.requirements(opts, self.code(os.path.join(folder, entry)))})
        except BuildError as exc:
            return {'success': False, 'error': str(exc)}

    def requirements(self, opts, code):
        raise NotImplementedError
