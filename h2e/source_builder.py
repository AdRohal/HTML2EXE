"""Source to EXE: find the real applications inside a project folder and build them with their own tools.

A Tauri app is built by h2e/tauri_builder.py, a plain Rust program here with cargo, and every other kind
(Electron, .NET, Go, a person's own command...) by h2e/command_builder.py.
"""
import hashlib
import json
import os
import shutil
import subprocess

from h2e import command_builder, jobs, tauri_builder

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


def cargo_metadata(folder):
    """cargo's own view of the project: where it builds to and which programs it makes."""
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    res = subprocess.run(['cargo', 'metadata', '--no-deps', '--format-version', '1'], cwd=folder,
                         capture_output=True, text=True, encoding='utf-8', errors='replace', creationflags=flags)
    if res.returncode != 0:
        raise ValueError('cargo could not read the project: ' + (res.stderr or '').strip()[-400:])
    return json.loads(res.stdout)


def _build_rust(folder, out_dir='', options=None):
    if not shutil.which('cargo'):
        return {'success': False, 'error': 'Building a Rust app needs Rust (cargo). Install it, then try again.'}
    try:
        options = tauri_builder.clean_options(options)
    except ValueError as exc:
        return {'success': False, 'error': str(exc)}
    meta = cargo_metadata(folder)
    manifest = os.path.realpath(os.path.join(folder, 'Cargo.toml'))
    package = next((p for p in meta['packages'] if os.path.realpath(p['manifest_path']) == manifest), None)
    bins = [t['name'] for t in package['targets'] if 'bin' in t['kind']] if package else []
    if not bins:
        return {'success': False, 'error': 'This crate is a library. It makes no program to run.'}
    env = dict(os.environ)
    tauri_builder.hide_user_paths(env, folder, meta['workspace_root'])
    res = jobs.run(['cargo', 'build', '--release', '--package', package['name'], '--bins'], cwd=folder, env=env)
    if res.returncode != 0:
        return {'success': False, 'error': 'The Rust build failed. The log shows the reason.'}
    name = (options['name'] or package['name']).replace(' ', '-')
    version = options['version'] or package['version']
    dest = os.path.join(out_dir or os.path.join(os.path.expanduser('~'), 'Downloads'), f'{name}-{version}')
    os.makedirs(dest, exist_ok=True)
    total = 0
    sums = []
    for b in bins:
        made = os.path.join(meta['target_directory'], 'release', b + ('.exe' if os.name == 'nt' else ''))
        if not os.path.isfile(made):  # a bin that needs a feature is not built by default
            print(f'Not built (it needs a cargo feature): {b}')
            continue
        wanted = name if len(bins) == 1 and options['name'] else b
        copy = shutil.copy2(made, os.path.join(dest, wanted + os.path.splitext(made)[1]))
        total += os.path.getsize(copy)
        with open(copy, 'rb') as f:
            sums.append(f'{hashlib.sha256(f.read()).hexdigest()}  {os.path.basename(copy)}\n')
    if not sums:
        return {'success': False, 'error': 'The build finished but produced no program.'}
    for d in RUN_TIME_DIRS:
        source = os.path.join(folder, d)
        if os.path.isdir(source):
            shutil.copytree(source, os.path.join(dest, d), dirs_exist_ok=True)
            total += tauri_builder.size(source)
    with open(os.path.join(dest, 'SHA256.txt'), 'w', newline='\n') as f:
        f.writelines(sums)
    print(f'App ready: {dest}')
    return {'success': True, 'path': dest, 'folder': dest, 'bytes': total}


def build(folder, kind, excluded=None, out_dir='', options=None):
    folder = os.path.abspath(folder)
    if kind == 'tauri' and tauri_builder.is_tauri(folder):
        return tauri_builder.build(folder, excluded, out_dir, options)
    if kind == 'rust' and _is_rust_program(folder):
        return _build_rust(folder, out_dir, options)
    if kind in command_builder.LABELS and os.path.isdir(folder):
        return command_builder.build(folder, kind, options, out_dir)
    return {'success': False, 'error': 'No app of that kind in this folder.'}
