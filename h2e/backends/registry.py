"""All build backends, and the one place that decides what a folder is."""
import json
import os

from .. import command_builder, installer, projects, source_copy, tauri_builder
from . import base
from .batch_backend import BatchBackend
from .dotnet_site_backend import DotnetSiteBackend
from .node_script_backend import NodeScriptBackend
from .powershell_backend import PowerShellBackend
from .python_backend import PythonBackend
from .source_backend import CustomBackend, SourceBackend
from .web_backend import WebBackend

BACKENDS = {b.id: b for b in (SourceBackend(), DotnetSiteBackend(), WebBackend(), PythonBackend(), NodeScriptBackend(), PowerShellBackend(),
                              BatchBackend(), CustomBackend())}
SCRIPT_TYPES = {'.py': 'python', '.js': 'node', '.mjs': 'node', '.cjs': 'node', '.ps1': 'powershell', '.bat': 'batch', '.cmd': 'batch'}
# apps whose web part must not be offered as a website of its own: that would drop the back end
OWNS_ITS_FOLDER = {'tauri', 'electron', 'wails'}
OTHER_LANGUAGES = {'.java': 'Java', '.kt': 'Kotlin', '.rb': 'Ruby', '.pl': 'Perl', '.lua': 'Lua', '.ahk': 'AutoHotkey', '.vbs': 'VBScript',
                   '.sh': 'shell script (Linux)', '.c': 'C', '.cpp': 'C++', '.swift': 'Swift', '.ts': 'TypeScript', '.r': 'R', '.jl': 'Julia',
                   '.pas': 'Pascal', '.zig': 'Zig', '.nim': 'Nim', '.dart': 'Dart', '.cs': 'C#', '.rs': 'Rust', '.go': 'Go', '.vb': 'Visual Basic'}
MAX_CANDIDATES = 12


def get(backend_id):
    backend = BACKENDS.get(str(backend_id))
    if backend is None:
        raise ValueError('Unknown project type.')
    return backend


def _resolve(path):
    """(folder, script name or '', backend id or '') for a folder or a single script."""
    path = os.path.abspath(str(path or '').strip().strip('"'))
    if os.path.isdir(path):
        if os.path.dirname(path) == path:
            raise ValueError('This is a whole drive. Choose the folder of your project.')
        return path, '', ''
    if not os.path.isfile(path):
        raise FileNotFoundError('That folder does not exist. Check the path and try again.')
    backend_id = SCRIPT_TYPES.get(os.path.splitext(path)[1].lower())
    if not backend_id:
        raise ValueError('Pick a folder, or a script of type ' + ', '.join(SCRIPT_TYPES) + '.')
    return os.path.dirname(path), os.path.basename(path), backend_id


def detect(folder):
    """Ranked candidates, the custom command always last."""
    found, problems = [], []
    for backend in BACKENDS.values():
        try:
            found += backend.detect(folder)
        except Exception as exc:  # noqa: BLE001 - one unreadable project file must not hide the other backends
            problems.append(f'{backend.label}: could not be checked ({exc}).')
    typo = {c['dir']: broken_file(c['dir']) for c in found if c['backendId'] in ('source', 'web', 'node')}
    typo[folder] = broken_file(folder)
    problems = [text for text in dict.fromkeys(typo.values()) if text] or problems      # better words than the ones of a backend
    broken = tuple(d.rstrip(os.sep) + os.sep for d, text in typo.items() if text)          # and nothing inside it as an app of its own
    found = [c for c in found if c['backendId'] not in ('source', 'web', 'node') or not broken or not (c['dir'] + os.sep).startswith(broken)]
    owned = [c['dir'] for c in found if c.get('kind') in OWNS_ITS_FOLDER]
    found = [c for c in found if c['backendId'] in ('source', 'custom') or c['dir'] not in owned]
    if any(c['backendId'] != 'custom' and not c.get('fallback') for c in found):
        real = [c for c in found if c['backendId'] != 'custom' and not c.get('fallback')]
        if any(not c['rel'] for c in real):                      # the folder is one project: a page in it belongs to that project
            found = [c for c in found if not c.get('fallback')]
        else:                                                    # several things side by side: offer the website too
            inside = tuple(c['dir'].rstrip(os.sep) + os.sep for c in real)
            found = [c for c in found if not c.get('fallback') or not (c['dir'] + os.sep).startswith(inside)]
    found.sort(key=lambda c: (-c['score'], c['rel'], c['name'].lower()))
    custom = [c for c in found if c['backendId'] == 'custom']
    return [c for c in found if c['backendId'] != 'custom'][:MAX_CANDIDATES] + custom, problems


def broken_file(folder):
    """Plain words about a project file with a typing mistake, or ''. Tools that skip it would take the project for something else."""
    for rel in ('package.json', 'tauri.conf.json', 'src-tauri/tauri.conf.json', 'wails.json'):
        try:
            with open(os.path.join(folder, rel), encoding='utf-8-sig') as fh:
                json.load(fh)
        except json.JSONDecodeError as exc:
            return f'{rel} has a mistake in line {exc.lineno}: {exc.msg}. Often it is a comma too many or too few. Correct it, then try again.'
        except (OSError, ValueError):
            continue
    return ''


def _dotnet_roles(folder):
    """``{role: name of the first project}`` for the .NET projects in and below ``folder``."""
    roles, seen = {}, 0
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d not in base.SKIP_DIRS and d not in ('bin', 'obj'))
        seen += len(files) + 1
        for name in sorted(files):
            if name.lower().endswith(('.csproj', '.fsproj', '.vbproj')):
                roles.setdefault(command_builder.dotnet_role(root, name), os.path.splitext(name)[0])
        if seen > 5000:
            break
    return roles


def _unsupported(folder):
    """Plain words about a folder no backend recognises."""
    for here in [folder] + [os.path.join(folder, n) for n in base.names_in(folder)[:200] if os.path.isdir(os.path.join(folder, n))]:
        for name in base.files_with(here, '.csproj', '.vbproj', '.fsproj'):
            if command_builder.is_old_dotnet(tauri_builder._read(os.path.join(here, name))):
                return (f'{name} is a project for the old .NET Framework. Only Visual Studio can build it. Build it there and use your own build '
                        'command, or convert the project to a current .NET version first.')
    roles = _dotnet_roles(folder)
    if 'tests' in roles:
        return (f'{roles["tests"]} only holds automatic tests, not the app itself. Pick the folder of the whole project, or the one with the app.')
    if 'library' in roles:
        return f'{roles["library"]} is a library: code that other programs use. There is no program in this folder to build.'
    counts = {}
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in base.SKIP_DIRS]
        for name in files:
            ext = os.path.splitext(name)[1].lower()
            counts[ext] = counts.get(ext, 0) + 1
        if sum(counts.values()) > 5000:
            break
    if not counts:
        return 'This folder is empty.'
    if counts.get('.ipynb'):
        return ('There is only a Jupyter notebook here, and a notebook is not a program. Save it as a script first (in Jupyter: File, Save and '
                'Export Notebook As, Executable Script), then pick this folder again.')
    known = sorted((e for e in counts if e in OTHER_LANGUAGES), key=lambda e: -counts[e])
    if known:
        return (f'This looks like {OTHER_LANGUAGES[known[0]]} ({counts[known[0]]} {known[0]} file{"" if counts[known[0]] == 1 else "s"}), which HTML2EXE cannot build by itself. '
                'If you know the command that builds it, use your own build command.')
    return ('No program was found here: no website, script or project file that HTML2EXE knows. Pick the folder that holds the '
            'project itself, or use your own build command.')


def _check_entry(folder, entry):
    if entry and (os.path.isabs(entry) or '..' in entry.replace('\\', '/').split('/') or not os.path.isfile(os.path.join(folder, entry))):
        raise ValueError(f'{entry} was not found in the project.')


def _again(folder, only):
    backend, entry = get(only.get('backendId')), str(only.get('entry') or '')
    found = [c for c in backend.detect(folder) if not c['rel'] and c.get('kind') == only.get('kind')]
    found = [c for c in found if c['name'] == only.get('name')] or found
    if not found and backend.category == 'script':               # a script that was picked by itself
        found = [backend.candidate(folder, folder, str(only.get('name') or 'MyApp'), 0)]
    if entry and found:
        if backend.id != 'node':
            _check_entry(folder, entry)
        found[0]['entry'] = entry
    return found[:1], []


def inspect_folder(path, only=None):
    """``{'success', 'folder', 'candidates', 'diagnostics'}``. Reads only.

    ``only`` = ``{'backendId', 'kind', 'name', 'entry'}`` looks at one candidate again, for example with another entry.
    """
    folder, script, backend_id = _resolve(path)
    if script:
        backend = get(backend_id)
        found, problems = [backend.candidate(folder, folder, os.path.splitext(script)[0], 100, entry=script)], []
    else:
        found, problems = _again(folder, only) if only else detect(folder)
    reports = []
    for candidate in found:
        try:
            reports.append(get(candidate['backendId']).inspect(candidate))
        except Exception as exc:  # noqa: BLE001
            problems.append(f'{candidate["name"]}: could not be read ({exc}).')
    native = [r for r in reports if r['backendId'] != 'custom']
    return {'success': True, 'folder': folder, 'candidates': reports,
            'diagnostics': {'problems': problems, 'unsupportedReason': '' if native else broken_file(folder) or _unsupported(folder)}}


def build(backend_id, candidate, config, job):
    """Run a build. The result always says what was made, what it is, and what the target PC needs."""
    backend = get(backend_id)
    folder = os.path.abspath(str((candidate or {}).get('dir') or ''))
    if not (candidate or {}).get('dir') or not os.path.isdir(folder):
        raise ValueError('That folder does not exist. Check the path and try again.')
    config = dict(config or {})
    if backend_id != 'node':                                    # a Node.js entry may be a file its build script still has to make
        _check_entry(folder, str(config.get('entry') or ''))
    tauri_builder.clean_options({'name': config.get('name'), 'publisher': config.get('publisher')})
    if config.get('outputType') == 'msi':                        # said before the build, not after it
        try:
            installer.msi_version(config.get('version') or '1.0.0')
        except RuntimeError as exc:
            raise ValueError(str(exc)) from exc
    candidate = {**candidate, 'dir': folder}
    loose = base.is_personal(folder)                             # other things happen in Downloads or on the Desktop too
    before = source_copy.snapshot(folder, top_only=loose)
    result = backend.build(candidate, config, job)
    after = source_copy.snapshot(folder, top_only=loose) if before is not None else None
    if before is not None and after is not None:
        changed = source_copy.changes(before, after)
        if loose:
            made = os.path.basename(str(result.get('exePath') or result.get('path') or ''))
            changed = [name for name in changed if name in before and name not in (made, made + '.sha256')]
        result['sourceUnchanged'] = not changed
        if changed:
            result['warnings'] = [*(result.get('warnings') or []), 'Files in your project folder changed during the build: '
                                  + ', '.join(changed[:5]) + (f' and {len(changed) - 5} more' if len(changed) > 5 else '')
                                  + '. Did you edit them yourself? The builder does not write there.']
        job.log('Your project folder is unchanged.' if not changed else result['warnings'][-1])
    if not result.get('success'):
        return {**result, 'success': False, 'error': result.get('error') or 'The build failed. The log shows the reason.'}
    path = result.get('exePath') or result.get('path') or ''
    size = result.get('sizeMb')
    model = result.get('packagingModel') or candidate.get('packagingModel')
    model = model if model in base.PACKAGING_MODELS else base.UNKNOWN
    out = {**result, 'exePath': path, 'exeName': result.get('exeName') or os.path.basename(path),
            'folder': result.get('folder') or os.path.dirname(path),
            'sizeMb': size if size is not None else round(result.get('bytes', 0) / 1048576, 1), 'packagingModel': model,
            'packagingLabel': base.PACKAGING_MODELS[model],
            'targetRequirements': result.get('targetRequirements') or candidate.get('targetRequirements') or []}
    if backend.category in ('desktop', 'custom'):               # the other backends do this themselves
        projects.remember_app(str(config.get('name') or candidate.get('name') or os.path.basename(folder)), folder, backend.id,
                              str(candidate.get('label') or backend.label), config, out,
                              {'kind': str(candidate.get('kind') or ''), 'project': str(candidate.get('project') or '')})
    return out
