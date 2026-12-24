"""Source to EXE: find the real applications inside a project folder and build them with their own tools.

A Tauri app is built by h2e/tauri_builder.py, a plain Rust program here with cargo, and every other kind
(Electron, .NET, Go, a person's own command...) by h2e/command_builder.py.
"""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile

from h2e import command_builder, jobs, secrets, source_copy, tauri_builder, workspace

try:
    import tomllib
except ImportError:  # Python < 3.11
    tomllib = None

SKIP_DIRS = {'node_modules', 'target', 'dist', 'build', 'out', 'release', 'vendor', 'backup', 'backups', 'bin', 'obj', command_builder.OUT}
DEPTH = 4
# folders a plain Rust program commonly reads from disk while it runs
RUN_TIME_DIRS = ('assets', 'resources', 'static', 'templates', 'config')


def _toml(path):
    if tomllib is None:
        return {}
    try:
        with open(path, 'rb') as f:
            return tomllib.load(f)
    except (OSError, ValueError):
        return {}


def _is_rust_program(folder):
    cargo = os.path.join(folder, 'Cargo.toml')
    if not os.path.isfile(cargo) or os.path.basename(folder) == 'src-tauri':
        return False
    data = _toml(cargo)
    if 'package' not in data:
        return False
    src = os.path.join(folder, 'src')
    return bool(data.get('bin')) or os.path.isfile(os.path.join(src, 'main.rs')) or os.path.isdir(os.path.join(src, 'bin'))


def _walk(root):
    base = root.rstrip('\\/').count(os.sep)
    for here, dirs, _files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d.lower() not in SKIP_DIRS and not d.startswith('.'))
        if here.rstrip('\\/').count(os.sep) - base >= DEPTH:
            dirs[:] = []
        yield here


def _app(kind, folder, root):
    rel = os.path.relpath(folder, root)
    if kind == 'tauri':
        name = tauri_builder.product(folder)[0]
    else:
        name = _toml(os.path.join(folder, 'Cargo.toml')).get('package', {}).get('name') or os.path.basename(folder)
    return {'kind': kind, 'dir': folder, 'rel': '' if rel == '.' or rel.startswith('..') else rel.replace('\\', '/'), 'name': name}


def find_apps(folder):
    """Every application inside ``folder``, Tauri apps first. Picking a subfolder of an app also works."""
    root = os.path.abspath(folder)
    tauri, others, rust = [], [], []
    for here in _walk(root):
        if tauri_builder.is_tauri(here):
            tauri.append(_app('tauri', here, root))
            continue
        for kind, name in command_builder.detect(here, here == root):
            others.append({**_app('custom', here, root), 'kind': kind, 'name': name, 'project': name})
        if _is_rust_program(here):
            rust.append(_app('rust', here, root))
    if not tauri:
        parent = root
        for _ in range(3):
            parent = os.path.dirname(parent)
            inside = os.path.relpath(root, parent).split(os.sep)[0]
            if inside in ('src', 'src-tauri') and tauri_builder.is_tauri(parent):
                return [_app('tauri', parent, root)]
    return tauri + others + rust


def custom(folder):
    """The entry for a project of a kind HTML2EXE does not know."""
    root = os.path.abspath(folder)
    name = os.path.basename(root)
    return {'kind': 'custom', 'dir': root, 'rel': '', 'name': name, 'project': name}


def plan(app):
    if app['kind'] in command_builder.LABELS:
        return {**command_builder.plan(app), 'label': command_builder.LABELS[app['kind']]}
    if app['kind'] == 'tauri':
        return {**app, **tauri_builder.plan(app['dir'])}
    folder = app['dir']
    beside = [d for d in RUN_TIME_DIRS if os.path.isdir(os.path.join(folder, d))]
    return {**app, 'version': _version(folder), 'beside': beside,
            'problems': [] if shutil.which('cargo') else ['Rust (cargo) is not installed.']}


def _version(folder):
    value = _toml(os.path.join(folder, 'Cargo.toml')).get('package', {}).get('version', '')
    return value if isinstance(value, str) else ''  # {workspace = true}


def cargo_target_dir(folder):
    """Where cargo builds a plain Rust program: a cache outside the project, kept so that rebuilds are fast."""
    root = os.environ.get('LOCALAPPDATA') or os.path.join(os.path.expanduser('~'), 'AppData', 'Local')
    key = hashlib.sha256(os.path.realpath(folder).lower().encode('utf-8')).hexdigest()[:16]
    return os.path.join(root, 'HTML2EXE', 'cargo', key)


def cargo_metadata(folder, env=None):
    """cargo's own view of the project: where it builds to and which programs it makes."""
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    res = subprocess.run(['cargo', 'metadata', '--no-deps', '--format-version', '1'], cwd=folder, env=env,
                         capture_output=True, text=True, encoding='utf-8', errors='replace', creationflags=flags)
    if res.returncode != 0:
        raise ValueError('cargo could not read the project: ' + (res.stderr or '').strip()[-400:])
    return json.loads(res.stdout)


def _build_rust(folder, out_dir='', options=None):
    if not shutil.which('cargo'):
        return {'success': False, 'error': 'Building a Rust app needs Rust (cargo). Install it, then try again.'}
    raw_options = options
    try:
        options = tauri_builder.clean_options(options)
    except ValueError as exc:
        return {'success': False, 'error': str(exc)}
    env = dict(os.environ)
    env.setdefault('CARGO_TARGET_DIR', cargo_target_dir(folder))
    meta = cargo_metadata(folder, env)
    manifest = os.path.realpath(os.path.join(folder, 'Cargo.toml'))
    package = next((p for p in meta['packages'] if os.path.realpath(p['manifest_path']) == manifest), None)
    bins = [t['name'] for t in package['targets'] if 'bin' in t['kind']] if package else []
    if not bins:
        return {'success': False, 'error': 'This crate is a library. It makes no program to run.'}
    before = env.get('CARGO_ENCODED_RUSTFLAGS')
    tauri_builder.hide_user_paths(env, folder, meta['workspace_root'])
    if before is None and env.get('CARGO_ENCODED_RUSTFLAGS'):    # the project has no flags of its own: put the C++ runtime inside
        env['CARGO_ENCODED_RUSTFLAGS'] += '\x1f-Ctarget-feature=+crt-static'
    res = jobs.run(['cargo', 'build', '--release', '--package', package['name'], '--bins'], cwd=folder, env=env)
    if res.returncode != 0:
        return {'success': False, 'error': 'The Rust build failed. The log shows the reason.'}
    name = (options['name'] or package['name']).replace(' ', '-')
    version = options['version'] or package['version']
    out_dir = out_dir or os.path.join(os.path.expanduser('~'), 'Downloads')
    raw = raw_options or {}
    work = tempfile.mkdtemp(prefix='h2e-rust-')
    try:
        return _pack_rust(folder, meta, bins, name, version, out_dir, work, options, raw)
    except (ValueError, RuntimeError, OSError) as exc:
        return {'success': False, 'error': str(exc)}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _pack_rust(folder, meta, bins, name, version, out_dir, work, options, raw):
    dest = os.path.join(work, 'app')
    os.makedirs(dest)
    made_names = []
    for b in bins:
        made = os.path.join(meta['target_directory'], 'release', b + ('.exe' if os.name == 'nt' else ''))
        if not os.path.isfile(made):  # a bin that needs a feature is not built by default
            print(f'Not built (it needs a cargo feature): {b}')
            continue
        wanted = name if len(bins) == 1 and options['name'] else b
        copy = shutil.copy2(made, os.path.join(dest, wanted + os.path.splitext(made)[1]))
        made_names.append(os.path.basename(copy))
    if not made_names:
        return {'success': False, 'error': 'The build finished but produced no program.'}
    for d in RUN_TIME_DIRS:
        source = os.path.join(folder, d)
        if os.path.isdir(source):
            shutil.copytree(source, os.path.join(dest, d), dirs_exist_ok=True,
                            ignore=lambda _here, names: [n for n in names if secrets.is_env_file_name(n)])
    job = jobs.current_job() or command_builder._Printed()
    icon = command_builder.process_icon(options['iconData'], work, name, job)
    try:
        program = command_builder.main_program(dest, str(raw.get('program') or ''), name)
    except ValueError:                             # several programs: only an installer has to know which one to start
        if (raw.get('outputType') or 'folder') != 'folder' and len(made_names) > 1:
            raise
        program = os.path.join(dest, made_names[0])
    result = command_builder._package(job, dest, program, name, version, options['publisher'], icon, work, out_dir,
                                      raw.get('outputType') or 'folder', source=raw.get('sourceFolder') or folder, options=raw)
    result['needsVcRuntime'] = any(_mentions(os.path.join(dest, n), b'VCRUNTIME140') for n in made_names)
    print(f'App ready: {result["path"]}')
    return result


def _mentions(path, text):
    with open(path, 'rb') as fh:
        return text in fh.read().upper()


def build(folder, kind, excluded=None, out_dir='', options=None):
    folder = os.path.abspath(folder)
    try:
        out_dir = workspace.resolve_output_dir(out_dir or (options or {}).get('outputDir'), folder)
    except ValueError as exc:
        return {'success': False, 'error': str(exc)}
    builders = {'tauri': lambda copy: tauri_builder.build(copy, excluded, out_dir, options), 'rust': lambda copy: _build_rust(copy, out_dir, options)}
    known = tauri_builder.is_tauri(folder) if kind == 'tauri' else _is_rust_program(folder) if kind == 'rust' else \
        kind in command_builder.LABELS and os.path.isdir(folder)
    if not known:
        return {'success': False, 'error': 'No app of that kind in this folder.'}
    options = {**(options or {}), 'sourceFolder': folder}       # the real one: an app folder must never replace it
    run = builders.get(kind) or (lambda copy: command_builder.build(copy, kind, options, out_dir))
    try:
        with source_copy.private_copy(folder) as copy:
            return run(copy)
    except (ValueError, OSError) as exc:
        return {'success': False, 'error': str(exc)}
