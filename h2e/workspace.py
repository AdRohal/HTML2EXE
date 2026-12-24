"""Working copies of projects.

Every build works on a temporary copy of your project in ``Downloads\\<name>`` (so your original folder is never
touched by ``npm install``, config wrapping or build output). The copy is deleted when the build ends. Expensive
build caches (``node_modules``, ``.next`` ...) are parked in ``Documents\\HTML2EXE\\<name>\\cache`` between builds so
rebuilds stay fast and Downloads only ever contains what you asked for: the .exe or the installer.

Safety rules for deleting: only a folder that carries the builder's own marker file, is not the original source
folder, and sits directly inside the Downloads folder is ever removed.
"""
import os
import shutil
import stat
import tempfile
import time

from . import secrets

MARKER = '.h2e-workspace'

# Never copied: dependencies (reinstalled during the build) and caches that can hold tens of thousands of files.
COPY_SKIP = ('node_modules', '.git', '.vscode', '.idea', '__pycache__', '.next', '.nuxt', '.svelte-kit',
             '.output', '.cache', '.turbo', '.parcel-cache', '.vercel', '.expo', 'coverage')
# Parked between builds (when the build created them in the working copy).
CACHE_DIRS = ('node_modules', '.next', '.nuxt', '.output', '.svelte-kit', '.astro', 'dist', 'build', 'out')
CACHE_FILES = ('.h2e-stamp.json',)


def downloads_root():
    return os.path.join(os.path.expanduser('~'), 'Downloads')


def resolve_output_dir(output_dir='', source_folder=''):
    """Validate and return the destination folder for build outputs (defaults to Downloads).

    Refuses to write directly into or inside the source project folder so source files stay unchanged.
    """
    raw = str(output_dir or '').strip()
    if not raw:
        return downloads_root()
    if not os.path.isabs(raw):
        raise ValueError('Give the whole path of the output folder, such as D:\\Apps.')
    dest = os.path.abspath(raw)
    if os.path.isfile(dest):
        raise ValueError('The output path is a file, not a folder.')
    if source_folder:
        real_src = os.path.realpath(os.path.abspath(source_folder))
        real_dest = os.path.realpath(dest)
        try:
            inside = os.path.commonpath([real_src, real_dest]) == real_src
        except ValueError:
            inside = False
        if inside:
            raise ValueError('Choose an output folder outside your source project folder so source files stay unchanged.')
    new = not os.path.isdir(dest)
    try:                                                         # found out now, not after a long build
        os.makedirs(dest, exist_ok=True)
        with tempfile.TemporaryFile(dir=dest):
            pass
        if new:                                                  # a refused build leaves no empty folder
            os.rmdir(dest)
    except OSError as exc:
        raise ValueError(f'The builder cannot save in {dest}. Choose another output folder.') from exc
    return dest


def deliver_file(built, dest):
    """Move a checked program to where the person wants it. The old one stays until the new one is complete."""
    part = dest + '.part'
    shutil.copy2(built, part)
    for left in range(15, -1, -1):
        try:
            os.replace(part, dest)
            break
        except PermissionError:
            if not left:
                os.remove(part)
                raise RuntimeError(f'The old version of {os.path.basename(dest)} is still open. Close it, then build again.') from None
            time.sleep(0.2)
    os.remove(built)
    return dest


def check_app_folder(dest, source_folder, signs):
    """Refuse to replace ``dest`` with an application folder unless that is safe. Raises ``ValueError``.

    A build replaces the whole folder, so it must not be the source project (or hold it), and when it already exists
    it must be an earlier build: ``signs`` are the names every such build contains.
    """
    real = os.path.realpath(dest)
    if source_folder:
        source = os.path.realpath(source_folder)
        if source == real or source.startswith(real.rstrip(os.sep) + os.sep):
            raise ValueError(f'The app folder would replace your source folder ({dest}). Choose another destination '
                             'folder or another app name.')
    if os.path.isfile(dest):
        raise ValueError(f'{dest} is a file. Choose another destination folder or another app name.')
    if os.path.isdir(dest) and os.listdir(dest) and not os.path.isfile(os.path.join(dest, MARKER)) \
            and not all(os.path.exists(os.path.join(dest, name)) for name in signs):
        raise ValueError(f'{dest} already exists and is not an earlier build of this app, so it is left alone. '
                         'Choose another destination folder or another app name.')


def deliver_app_folder(built, dest):
    """Move a finished application folder to ``dest``; the earlier build is deleted only once the new one is there."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    old = ''
    if os.path.isdir(dest):
        old = dest + '.h2e-old'
        if os.path.isdir(old):
            _rmtree(old)
        try:
            os.rename(dest, old)
        except OSError as exc:
            raise RuntimeError(f'{dest} is in use. Close the app (and any window showing that folder), '
                               'then build again.') from exc
    try:
        shutil.move(built, dest)
    except OSError as exc:
        if os.path.isdir(dest):
            _rmtree(dest)
        if old:
            os.rename(old, dest)
        raise RuntimeError(f'The app folder could not be written to {dest}: {exc}') from exc
    if old:
        _rmtree(old)
    return dest


def folder_size(folder):
    return sum(os.path.getsize(os.path.join(r, f)) for r, _d, fs in os.walk(folder) for f in fs)


def working_copy_path(name, source, root=None):
    """Where the temporary copy of a project goes: ``Downloads\\<name>``, unless that folder is somebody else's.

    Syncing deletes everything the source does not have, so an existing folder without our marker is never used.
    """
    path = os.path.join(root or downloads_root(), name)
    if source and os.path.realpath(source) == os.path.realpath(path):
        return path
    if os.path.isdir(path) and os.listdir(path) and not os.path.isfile(os.path.join(path, MARKER)):
        return path + '.h2e-work'
    return path


def _ignore(folder, names):
    skipped = set(shutil.ignore_patterns(*COPY_SKIP)(folder, names))
    skipped.update(n for n in names if secrets.is_env_file_name(n))        # env files are read from the original
    return skipped


def _rmtree(path):
    def fix(func, target, _exc):                                           # read-only files on Windows
        try:
            os.chmod(target, stat.S_IWRITE)
            func(target)
        except OSError:
            pass
    shutil.rmtree(path, onerror=fix)


def sync_working_copy(source, dest, log=None):
    """Copy ``source`` into ``dest`` (replacing what is there) and mark ``dest`` as ours. Returns the item count."""
    os.makedirs(dest, exist_ok=True)
    count = 0
    for item in os.listdir(source):
        src, dst = os.path.join(source, item), os.path.join(dest, item)
        if item in COPY_SKIP or (os.path.isfile(src) and secrets.is_env_file_name(item)):
            if log and secrets.is_env_file_name(item):
                log(f'  Skipping {item} (environment files are read from the original folder)')
            continue
        if os.path.lexists(dst):
            if os.path.isdir(dst) and not os.path.islink(dst):
                _rmtree(dst)
            else:
                os.remove(dst)
        if os.path.isdir(src):
            shutil.copytree(src, dst, ignore=_ignore)
        else:
            shutil.copy2(src, dst)
        count += 1
    # Things deleted from the source must not survive in the copy (they would be bundled). The build caches stay.
    keep = set(os.listdir(source)) | set(CACHE_DIRS) | set(CACHE_FILES) | {MARKER}
    for item in os.listdir(dest):
        if item not in keep:
            _drop(os.path.join(dest, item))
    with open(os.path.join(dest, MARKER), 'w', encoding='utf-8') as fh:
        fh.write('Temporary working copy created by HTML2EXE. It is deleted after the build.\n')
    return count


def restore_cache(cache_dir, working):
    """Move parked caches back into the working copy (a rename, so it is instant on the same drive)."""
    if not cache_dir or not os.path.isdir(cache_dir):
        return
    for name in CACHE_DIRS + CACHE_FILES:
        parked, target = os.path.join(cache_dir, name), os.path.join(working, name)
        if os.path.lexists(parked) and not os.path.lexists(target):
            try:
                os.replace(parked, target)
            except OSError:                                               # different drive etc.: not worth copying
                _drop(parked)


def stash_cache(working, cache_dir):
    """Park the caches the build created outside Downloads."""
    if not cache_dir or not os.path.isdir(working):
        return
    os.makedirs(cache_dir, exist_ok=True)
    for name in CACHE_DIRS + CACHE_FILES:
        built, parked = os.path.join(working, name), os.path.join(cache_dir, name)
        if not os.path.lexists(built):
            continue
        _drop(parked)
        try:
            os.replace(built, parked)
        except OSError:
            pass                                                           # stays in the copy and is deleted with it


def _drop(path):
    if os.path.isdir(path) and not os.path.islink(path):
        _rmtree(path)
    elif os.path.lexists(path):
        try:
            os.remove(path)
        except OSError:
            pass


def _drop_read_only(path):
    """Delete a file even when it is read-only, as git's own files are."""
    try:
        os.remove(path)
    except PermissionError:
        os.chmod(path, 0o666)
        os.remove(path)


def can_remove(working, source, root=None):
    """The guards, separately so they can be tested."""
    if not working or not os.path.isdir(working):
        return False
    real = os.path.realpath(working)
    if source and os.path.realpath(source) == real:
        return False                                                       # never the user's own folder
    if os.path.realpath(os.path.dirname(real)) != os.path.realpath(root or downloads_root()):
        return False                                                       # only directly inside Downloads
    return os.path.isfile(os.path.join(working, MARKER))                    # only copies we made


def remove_working_copy(working, source, root=None):
    """Delete the temporary working copy. Returns True when it was removed."""
    if not can_remove(working, source, root):
        return False
    _rmtree(working)
    return not os.path.isdir(working)


def clean_build_files(build_dir):
    """Delete the bulky intermediate folders of a finished build (staged bundle, PyInstaller work folder)."""
    for name in ('stage', 'work', 'dist', 'installer'):
        path = os.path.join(build_dir, name)
        if os.path.isdir(path):
            _rmtree(path)
