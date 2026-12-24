"""Python and Node.js for this builder alone, for PCs that do not have them.

Both are the official zip files, checked and unpacked into the folder of HTML2EXE, like the .NET SDK in dotnet_sdk.py.
No administrator rights, nothing is registered in Windows and no other program sees them. Deleting the folder removes them.
"""
import functools
import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
PYTHON_HOST = 'https://www.python.org/ftp/python/'
PYTHON = '3.12.10'                                               # the last 3.12 that python.org offers as a ready-made file
PYTHON_ZIP = f'{PYTHON_HOST}{PYTHON}/python-{PYTHON}-amd64.zip'
PYTHON_SHA256 = '8649692de846c56a7189d6dae5c322ab20deb1b5908b6f39426b62a36f39415d'
PACKAGES = {'pyinstaller': 'PyInstaller', 'pywebview': 'webview', 'pillow': 'PIL', 'cryptography': 'cryptography'}      # what packing an app takes
NODE_HOST = 'https://nodejs.org/dist/'


def base():
    local = os.environ.get('LOCALAPPDATA') or os.path.join(os.path.expanduser('~'), 'AppData', 'Local')
    return os.path.join(local, 'HTML2EXE')


# ------------------------------------------------------------------------------------------------ download and unpack
def fetch(url, host):
    """Open an address of ``host`` and of no other place."""
    if not url.startswith(host):
        raise ValueError('The download address is not the official one.')
    try:
        answer = urllib.request.urlopen(url, timeout=60)
    except urllib.error.URLError as exc:
        if not isinstance(exc.reason, ssl.SSLError):
            raise
        # Python does not know certificates that a fresh Windows has not fetched yet. Windows' own curl gets and checks them.
        curl = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'curl.exe')
        return subprocess.Popen([curl, '--fail', '--silent', '--proto', '=https', '--max-redirs', '0', '--connect-timeout', '60', url],
                                stdout=subprocess.PIPE, creationflags=NO_WINDOW).stdout
    if not answer.geturl().startswith(host):
        answer.close()
        raise ValueError('The download was sent to another address.')
    return answer


def _move(old, new):
    """Rename a folder. An antivirus program that still looks at new files makes that fail for some seconds."""
    for left in range(20, -1, -1):
        try:
            return os.replace(old, new)
        except PermissionError:
            if not left:
                raise
            time.sleep(1)


def _forget_leftovers(where):
    """What stayed when the builder was closed in the middle of a download."""
    for name in os.listdir(where):
        path = os.path.join(where, name)
        if re.match(r'(dotnet|python|node)-', name) and os.path.isdir(path) and time.time() - os.path.getmtime(path) > 86400:
            shutil.rmtree(path, ignore_errors=True)


def unpack(job, name, label, space, megabytes, source, complete, prepare=None, inner=''):
    """Download, check and unpack one tool into its folder. Raises OSError or ValueError with the reason; an older copy stays until
    the new one is ready.

    ``source()`` gives ``(version, address, host, hash name, hash)``. ``inner`` matches the folder inside the zip that holds everything.
    ``prepare(folder)`` finishes the tool before it is put in place.
    """
    target, where = os.path.join(base(), name), base()
    os.makedirs(where, exist_ok=True)
    _forget_leftovers(where)
    if shutil.disk_usage(where).free < space:
        raise OSError(f'There is not enough free disk space. {label} needs about {space / 2**30:.1f} GB while it is installed.')
    version, url, host, kind, wanted = source()
    work = tempfile.mkdtemp(prefix=name + '-', dir=where)
    try:
        packed, digest = os.path.join(work, 'tool.zip'), hashlib.new(kind)
        with fetch(url, host) as answer, open(packed, 'wb') as out:
            size = int(getattr(answer, 'headers', {}).get('Content-Length') or 0)
            job.log(f'Downloading {label} {version} ({size // 2**20 or megabytes} MB)...')
            done = told = 0
            while True:
                job.check_cancelled()
                block = answer.read(2**20)
                if not block:
                    break
                digest.update(block)
                out.write(block)
                done += len(block)
                if size and done * 20 // size > told:
                    told = done * 20 // size
                    job.log(f'{told * 5}%')
        if digest.hexdigest() != wanted.lower():
            raise ValueError('The download is damaged or was changed on the way, so it was thrown away. Try again.')
        job.log('The checksum is right. Unpacking...')
        fresh = os.path.join(work, 'tool')
        with zipfile.ZipFile(packed) as archive:
            for item in archive.infolist():
                job.check_cancelled()
                archive.extract(item, fresh)
        if inner:
            fresh = os.path.join(fresh, next((n for n in os.listdir(fresh) if re.fullmatch(inner, n)), ''))
        if not complete(fresh):
            raise ValueError('The download is not complete.')
        if prepare:
            prepare(fresh)
        old = os.path.join(work, 'old')
        if os.path.isdir(target):
            _move(target, old)
        try:
            _move(fresh, target)
        except OSError:
            if os.path.isdir(old):
                _move(old, target)
            raise
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ------------------------------------------------------------------------------------------------ Python
def python_folder():
    return os.path.join(base(), 'python')


@functools.lru_cache(maxsize=None)
def _ready(python, _changed):
    code = f'import importlib.util as u, sys; sys.exit(sys.version_info < (3, 9) or not all(u.find_spec(n) for n in {list(PACKAGES.values())!r}))'
    try:
        return subprocess.run([python, '-c', code], capture_output=True, timeout=30, creationflags=NO_WINDOW).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def can_pack(python):
    """Whether this Python has what packing an app takes. Remembered as long as its packages do not change."""
    try:
        packages = os.path.join(os.path.dirname(python), 'Lib', 'site-packages')
        return _ready(python, os.path.getmtime(packages if os.path.isdir(packages) else python))
    except OSError:
        return False


def python():
    """The Python that packs apps when HTML2EXE itself is a packaged app: one on this PC that has everything, or our own. '' when there is none."""
    for folder in os.environ.get('PATH', '').split(os.pathsep):
        path = os.path.join(folder.strip('"'), 'python.exe')
        # in WindowsApps a fresh Windows has a "python.exe" that only opens the Microsoft Store
        if folder and 'windowsapps' not in folder.lower() and os.path.isfile(path) and can_pack(path):
            return path
    own = os.path.join(python_folder(), 'python.exe')
    return own if os.path.isfile(own) and can_pack(own) else ''


def install_python(job):
    def prepare(folder):
        program = os.path.join(folder, 'python.exe')
        for args in (['ensurepip', '--upgrade'], ['pip', 'install', '--disable-pip-version-check', '--no-input', '--no-warn-script-location', *PACKAGES]):
            if job.run_cmd([program, '-m', *args], cwd=folder) != 0:
                raise ValueError('The packing tools could not be downloaded. Check the internet connection, then try again.')
    unpack(job, 'python', 'Python', 600 * 2**20, 31, lambda: (PYTHON, PYTHON_ZIP, PYTHON_HOST, 'sha256', PYTHON_SHA256),
           lambda folder: os.path.isfile(os.path.join(folder, 'python.exe')), prepare)
    _ready.cache_clear()


# ------------------------------------------------------------------------------------------------ Node.js
def node_folder():
    return os.path.join(base(), 'node')


def use_node():
    """node.exe, or ''. The private copy is put on this program's own PATH when the PC has none."""
    found = shutil.which('node')
    if found or not os.path.isfile(os.path.join(node_folder(), 'node.exe')):
        return found or ''
    os.environ['PATH'] = node_folder() + os.pathsep + os.environ.get('PATH', '')
    return os.path.join(node_folder(), 'node.exe')


def _latest_node():
    with fetch(NODE_HOST + 'index.json', NODE_HOST) as answer:
        version = next(v['version'] for v in json.load(answer) if v['lts'] and 'win-x64-zip' in v['files'])
    if not re.fullmatch(r'v\d+\.\d+\.\d+', version):
        raise ValueError('nodejs.org gave no usable version.')
    name = f'node-{version}-win-x64.zip'
    with fetch(f'{NODE_HOST}{version}/SHASUMS256.txt', NODE_HOST) as answer:
        found = re.search(rf'^([0-9a-f]{{64}})  {re.escape(name)}$', answer.read().decode('ascii', 'replace'), re.M)
    if not found:
        raise ValueError('nodejs.org lists no checksum for this version.')
    return version, f'{NODE_HOST}{version}/{name}', NODE_HOST, 'sha256', found.group(1)


def install_node(job):
    unpack(job, 'node', 'Node.js', 500 * 2**20, 36, _latest_node, lambda folder: os.path.isfile(os.path.join(folder, 'npm.cmd')), inner=r'node-v.+')


# ------------------------------------------------------------------------------------------------ C++ Build Tools
def cpp_tools():
    """The folder of a Visual Studio with the C++ compiler, or ''. Rust, C++ and Flutter need it."""
    where = os.path.join(os.environ.get('ProgramFiles(x86)', ''), 'Microsoft Visual Studio', 'Installer', 'vswhere.exe')
    try:
        said = subprocess.run([where, '-products', '*', '-requires', 'Microsoft.VisualStudio.Component.VC.Tools.x86.x64', '-latest', '-property', 'installationPath'],
                              capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30, creationflags=NO_WINDOW)
        return said.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ''


def clean_env(env=None):
    """The variables for programs we start. A packaged HTML2EXE carries its own Tcl/Tk, which must not reach another Python."""
    env = dict(os.environ if env is None else env)
    inside = getattr(sys, '_MEIPASS', '')
    if inside:
        for name in ('TCL_LIBRARY', 'TK_LIBRARY', 'TIX_LIBRARY', 'PYTHONHOME', 'PYTHONPATH'):
            if env.get(name, '').lower().startswith(inside.lower()):
                del env[name]
    return env
