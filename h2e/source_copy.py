"""Build desktop apps in a private copy, so that no tool can write into the source folder.

Cargo, npm, Flutter, a person's own command... all like to write next to the code. They get a copy in
``%LOCALAPPDATA%\\HTML2EXE\\src`` instead. The copy stays there between builds: what the tools made in it
(node_modules, compiled Rust) is their cache, and only changed files are copied again. It is safe to delete.
"""
import contextlib
import hashlib
import json
import os
import re
import shutil

from . import jobs, secrets, tauri_builder, workspace

LIST = '.h2e-files.json'
MANIFESTS = ('.csproj', '.fsproj', '.vbproj', '.sln', '.props', '.targets', 'cargo.toml', 'package.json', 'go.mod', 'cmakelists.txt',
             'pubspec.yaml', 'tauri.conf.json')
OUTSIDE = re.compile(r'''\.\.[\\/][^"'<>|*?;,()\r\n]*''')
ALWAYS_SKIP = {'node_modules', '__pycache__', '.venv', '.dart_tool'}
# folders that are a cache only next to the file that makes them
SKIP_BESIDE = {'target': ('cargo.toml',), 'obj': ('.csproj', '.fsproj', '.vbproj'), 'bin': ('.csproj', '.fsproj', '.vbproj'),
               'build': ('pubspec.yaml',)}
MAX_GIT = 300 * 1024 * 1024


def _is_link(entry):
    return entry.is_symlink() or (hasattr(entry, 'is_junction') and entry.is_junction())


def _is_personal(folder):
    home = os.path.realpath(os.path.expanduser('~'))
    folder = os.path.realpath(folder)
    return os.path.dirname(folder) == folder or folder in {home, *(os.path.join(home, d) for d in ('Desktop', 'Downloads', 'Documents'))}


def _entries(folder):
    with os.scandir(folder) as found:
        return sorted(found, key=lambda e: e.name)


def _files(root):
    """(path relative to root, stat) of everything a build needs. Links are followed once, never in a circle."""
    stack = [(root, '', (os.path.realpath(root),))]
    while stack:
        folder, rel, seen = stack.pop()
        entries = _entries(folder)
        names = [e.name.lower() for e in entries]
        for entry in entries:
            low, here = entry.name.lower(), os.path.join(rel, entry.name)
            if entry.is_dir():
                if low in ALWAYS_SKIP or any(n.endswith(SKIP_BESIDE.get(low, ())) for n in names if low in SKIP_BESIDE):
                    continue
                if low == '.git' and tauri_builder.size(entry.path) > MAX_GIT:
                    print('NOTE: the .git folder is very large, so the build runs without it.')
                    continue
                real = os.path.realpath(entry.path)
                if _is_link(entry) and real in seen:
                    continue
                stack.append((entry.path, here, seen + (real,)))
            elif entry.is_file() and low != '.git':              # a .git file points back into the original repository
                yield here, entry.stat() if not _is_link(entry) else os.stat(entry.path)


DEVELOPER_SETTINGS = re.compile(r'^appsettings\.Development\.json$|^appsettings\..*local\.json$|^local\.settings\.json$', re.I)
DOTNET_SHARED = ('directory.build.props', 'directory.build.targets', 'directory.packages.props', 'nuget.config')


def _solution_root(folder):
    """The folder above a .NET project that holds the solution or the settings its projects share; the project folder when there is none."""
    def names(at):
        try:
            return [n.lower() for n in os.listdir(at)]
        except OSError:
            return []
    best = folder
    if any(n.endswith(('.csproj', '.fsproj', '.vbproj')) for n in names(folder)):
        for here in list(tauri_builder._up(folder))[:6]:
            if _is_personal(here):
                break
            if any(n in DOTNET_SHARED or n.endswith(('.sln', '.slnx')) for n in names(here)):
                best = here
    return best


def _project_root(folder):
    """The app folder, or the workspace or repository it belongs to: its build may read files from there."""
    best = min(tauri_builder.workspace_root(folder), _solution_root(folder), key=len)
    for here in tauri_builder._up(folder):
        if _is_personal(here):
            break
        cargo = os.path.join(here, 'Cargo.toml')
        if os.path.exists(os.path.join(here, '.git')) or '[workspace]' in tauri_builder._read(cargo):
            best = min(best, here, key=len)
        if os.path.exists(os.path.join(here, '.git')):
            break
    return folder if _is_personal(best) else best


def _referenced(root):
    """Folders outside ``root`` that its project files point to, such as a shared library beside the app."""
    out = []
    for rel, _stat in _files(root):
        if not rel.lower().endswith(MANIFESTS):
            continue
        path = os.path.join(root, rel)
        for ref in OUTSIDE.findall(tauri_builder._read(path)):
            target = os.path.normpath(os.path.join(os.path.dirname(path), ref.strip().replace('/', os.sep)))
            target = os.path.dirname(target) if os.path.isfile(target) else target
            if os.path.isdir(target) and not _inside(target, root) and not _inside(root, target) and not _is_personal(target):
                out.append(target)
    return out


def _inside(path, folder):
    try:
        return os.path.normcase(os.path.commonpath([path, folder])) == os.path.normcase(folder)
    except ValueError:                                           # another drive
        return False


def _all_roots(folder):
    roots, todo = [], [_project_root(folder)]
    while todo:
        root = todo.pop()
        if any(_inside(root, r) for r in roots) or roots and os.path.splitdrive(root)[0].lower() != os.path.splitdrive(roots[0])[0].lower():
            continue
        roots.append(root)
        todo += _referenced(root)
    return roots


def store():
    local = os.environ.get('LOCALAPPDATA') or os.path.join(os.path.expanduser('~'), 'AppData', 'Local')
    return os.path.join(local, 'HTML2EXE', 'src')


def _sync(roots, base, dest):
    """Bring the copy in line with the source: copy what changed, delete what is gone, keep what builds made."""
    listing = os.path.join(dest, LIST)
    try:
        with open(listing, encoding='utf-8') as fh:
            earlier = set(json.load(fh))
    except (OSError, ValueError):
        earlier = set()
    wanted = {os.path.join(os.path.relpath(root, base), rel): stat for root in roots for rel, stat in _files(root)}
    stale = []
    for rel, stat in wanted.items():
        try:
            have = os.stat(os.path.join(dest, rel))
            same = have.st_size == stat.st_size and have.st_mtime_ns == stat.st_mtime_ns
        except OSError:
            same = False
        if not same:
            stale.append(rel)
    need = sum(wanted[rel].st_size for rel in stale)
    if need + (500 << 20) > shutil.disk_usage(dest).free:
        raise ValueError(f'Not enough disk space: the build works in a copy of your project, which needs {need / 1048576:.0f} MB more.')
    # written first: after an interrupted copy, the next one still knows which files are its own
    with open(listing, 'w', encoding='utf-8') as fh:
        json.dump(sorted(earlier | set(wanted)), fh)
    job = jobs.current_job()
    for rel in earlier - set(wanted):
        workspace._drop(os.path.join(dest, rel))
    for i, rel in enumerate(stale):
        if job and i % 50 == 0:
            job.check_cancelled()
        target = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if os.path.lexists(target):
            workspace._drop_read_only(target)
        shutil.copy2(os.path.join(base, rel), target)
    with open(listing, 'w', encoding='utf-8') as fh:
        json.dump(sorted(wanted), fh)
    print(f'Building in a private copy, your project is not touched ({len(stale)} of {len(wanted)} files copied).')
    return wanted


@contextlib.contextmanager
def private_copy(folder):
    """The path of ``folder`` inside an up-to-date private copy. Env files are taken out again afterwards."""
    folder = os.path.abspath(folder)
    roots = _all_roots(folder)
    base = os.path.dirname(roots[0]) if len(roots) == 1 else os.path.commonpath([os.path.dirname(r) for r in roots])
    key = hashlib.sha256(os.path.normcase(os.path.realpath(roots[0])).encode('utf-8')).hexdigest()[:10]
    dest = os.path.join(store(), key)
    if _inside(dest, roots[0]):
        raise ValueError('This folder holds the working files of HTML2EXE itself. Pick the project folder.')
    os.makedirs(dest, exist_ok=True)
    wanted = {}
    try:
        wanted = _sync(roots, base, dest)
        copy = os.path.join(dest, os.path.relpath(folder, base))
        os.makedirs(copy, exist_ok=True)                         # an empty project has no files that would create it
        yield copy
    finally:
        for rel in wanted:
            if secrets.is_env_file_name(os.path.basename(rel)) or DEVELOPER_SETTINGS.search(os.path.basename(rel)):
                workspace._drop(os.path.join(dest, rel))


def snapshot(folder, limit=60000, top_only=False):
    """{file: (size, time)} of a project, to prove that a build left it alone. None when it is too big to check."""
    out = {}
    for here, dirs, names in os.walk(folder):
        if top_only:
            dirs.clear()
        for name in names:
            path = os.path.join(here, name)
            try:
                stat = os.stat(path)
            except OSError:
                continue
            out[os.path.relpath(path, folder)] = (stat.st_size, stat.st_mtime_ns)
        if len(out) > limit:
            return None
    return out


def changes(before, after):
    """The files that were added, removed or changed."""
    return sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
