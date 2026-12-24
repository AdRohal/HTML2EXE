"""Install missing build tools from the GUI, from a fixed list and only after the person agreed.

The page sends a tool id, never a command: anything that is not in ``TOOLS`` is refused. Python packages come from PyPI
through pip, the .NET SDK from Microsoft's own download, everything else from the official winget package of its vendor.
"""
import http.client
import importlib.util
import os
import shutil
import subprocess
import sys
import threading
import zipfile

from . import dotnet_sdk, jobs, own_tools

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def _tool(label, method, package, vendor, licence, url, note='', mb=0, admin=False, extra=()):
    """``mb``: about how much is downloaded. ``admin``: Windows asks for permission. ``extra``: fixed arguments for winget."""
    return {'label': label, 'method': method, 'package': package, 'vendor': vendor, 'license': licence, 'url': url, 'note': note,
            'mb': mb, 'admin': admin, 'extra': extra}


PRIVATE = 'It is only for this builder: no administrator rights are needed and your other programs do not notice it. The apps you build do not need it.'


_PYPI = 'https://pypi.org/project/'
TOOLS = {
    'pyinstaller': _tool('PyInstaller', 'pip', 'pyinstaller', 'PyInstaller team (PyPI)', 'GPL 2.0 with an exception for the apps you build', _PYPI + 'pyinstaller/'),
    'pywebview': _tool('pywebview', 'pip', 'pywebview', 'Roman Sirokov (PyPI)', 'BSD 3-Clause', _PYPI + 'pywebview/'),
    'pillow': _tool('Pillow', 'pip', 'pillow', 'Pillow contributors (PyPI)', 'MIT-CMU', _PYPI + 'pillow/'),
    'cryptography': _tool('cryptography', 'pip', 'cryptography', 'Python Cryptographic Authority (PyPI)', 'Apache 2.0 or BSD', _PYPI + 'cryptography/'),
    'node': _tool('Node.js LTS', 'download', 'node-win-x64.zip', 'OpenJS Foundation', 'MIT', 'https://nodejs.org', PRIVATE, 36),
    'inno': _tool('Inno Setup 6', 'winget', 'JRSoftware.InnoSetup', 'Jordan Russell and Martijn Laan', 'Inno Setup License', 'https://jrsoftware.org/isdl.php', mb=6),
    'python': _tool('Python with PyInstaller', 'download', 'python-amd64.zip, and PyInstaller, pywebview, Pillow and cryptography from PyPI', 'Python Software Foundation and the makers of the packages',
                    'PSF 2.0. PyInstaller: GPL 2.0 with an exception for the apps you build', 'https://www.python.org/downloads/', PRIVATE, 65),
    'cpp': _tool('C++ Build Tools', 'winget', 'Microsoft.VisualStudio.2022.BuildTools', 'Microsoft', 'Microsoft Software License (Visual Studio Build Tools)',
                 'https://visualstudio.microsoft.com/visual-cpp-build-tools/', 'This is a big download and takes about 7 GB on the disk.', 2500, True,
                 ('--override', '--quiet --wait --norestart --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended')),
    'dotnet': _tool('.NET SDK 10', 'download', 'dotnet-sdk-win.zip', 'Microsoft', 'MIT', 'https://dotnet.microsoft.com/download', PRIVATE, 300),
    'dotnet11': _tool('.NET SDK 11', 'download', 'dotnet-sdk-win.zip', 'Microsoft', 'MIT', 'https://dotnet.microsoft.com/download', PRIVATE, 300),
    'rust': _tool('Rust (rustup)', 'winget', 'Rustlang.Rustup', 'Rust Project', 'Apache 2.0 or MIT', 'https://rustup.rs', mb=250),
    'go': _tool('Go', 'winget', 'GoLang.Go', 'Google', 'BSD 3-Clause', 'https://go.dev/dl/', mb=65, admin=True),
    'pwsh': _tool('PowerShell 7', 'winget', 'Microsoft.PowerShell', 'Microsoft', 'MIT', 'https://aka.ms/powershell', mb=110, admin=True),
    'wix': _tool('WiX Toolset', 'winget', 'WiXToolset.WiXCLI', 'WiX Toolset (FireGiant)', 'MS-RL, plus the Open Source Maintenance Fee licence from v6 on',
                 'https://wixtoolset.org/', 'Organisations that earn money with it may have to pay the maintenance fee: https://wixtoolset.org/osmf/. '
                 'Version 7 asks you to accept that licence before the first MSI is built.', 10, True),
    'cmake': _tool('CMake', 'winget', 'Kitware.CMake', 'Kitware', 'BSD 3-Clause', 'https://cmake.org/download/', mb=40, admin=True),
    # known, but not installed from here
    'flutter': _tool('Flutter', None, '', 'Google', 'BSD 3-Clause', 'https://docs.flutter.dev/get-started/install/windows/desktop'),
    'wails': _tool('Wails', None, '', 'Wails project', 'MIT', 'https://wails.io/docs/gettingstarted/installation'),
}
MODULES = {'pyinstaller': 'PyInstaller', 'pywebview': 'webview', 'pillow': 'PIL', 'cryptography': 'cryptography'}
PROGRAMS = {'rust': 'cargo', 'go': 'go', 'pwsh': 'pwsh', 'flutter': 'flutter', 'cmake': 'cmake',
            'wails': 'wails'}
SDKS = {'dotnet': dotnet_sdk.NEEDED, 'dotnet11': dotnet_sdk.NEWEST}

_LOOKING = threading.Lock()


def build_python():
    """The Python that packs apps: this one, or the one on PATH when HTML2EXE itself is a packaged app. '' when missing."""
    if not getattr(sys, 'frozen', False):
        return sys.executable
    return own_tools.python()


def has_module(name):
    if not getattr(sys, 'frozen', False):
        with _LOOKING:                                       # System check and a folder inspection can ask at the same moment
            importlib.invalidate_caches()
            return importlib.util.find_spec(name) is not None
    python = build_python()                                  # the packaged app cannot see that Python's packages
    if not python:
        return False
    code = f'import importlib.util, sys; sys.exit(importlib.util.find_spec({name!r}) is None)'
    try:
        return subprocess.run([python, '-c', code], capture_output=True, timeout=30, creationflags=NO_WINDOW).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def find(tool_id):
    """Where the tool is (or True for a Python package); a false value when it is missing."""
    if tool_id in MODULES:
        return has_module(MODULES[tool_id])
    if tool_id == 'python':
        return build_python()
    if tool_id in ('inno', 'wix'):
        from . import installer
        return installer.find_inno() if tool_id == 'inno' else installer.find_wix()
    if tool_id == 'node':
        return own_tools.use_node()
    if tool_id == 'cpp':
        return own_tools.cpp_tools()
    if tool_id in SDKS:
        return dotnet_sdk.find(SDKS[tool_id])
    return shutil.which(PROGRAMS[tool_id])


def winget():
    return shutil.which('winget')


def can_install(tool_id):
    """'pip', 'winget', 'download' or None: how the Install button would get this tool on this PC."""
    method = TOOLS[tool_id]['method']
    return None if method == 'winget' and not winget() or method == 'pip' and not build_python() else method


def describe(tool_id, reason=''):
    if tool_id in MODULES and getattr(sys, 'frozen', False):
        tool_id = 'python'                                   # a packaged HTML2EXE gets its own Python with all of them at once
    tool = TOOLS[tool_id]
    return {'id': tool_id, 'label': tool['label'], 'installable': can_install(tool_id), 'url': tool['url'], 'reason': reason,
            'package': tool['package'], 'vendor': tool['vendor'], 'license': tool['license'], 'note': tool['note'], 'mb': tool['mb'], 'admin': tool['admin']}


def command(tool_id):
    """The exact install command. Raises ValueError for anything that is not on the list."""
    tool = TOOLS.get(tool_id) if isinstance(tool_id, str) else None
    if not tool or tool['method'] not in ('pip', 'winget'):
        raise ValueError('This tool cannot be installed from here.')
    if tool['method'] == 'pip':
        python = build_python()
        if not python:
            raise ValueError('Python is needed first. Install Python, then try again.')
        return [python, '-m', 'pip', 'install', '--disable-pip-version-check', '--no-input', tool['package']]
    program = winget()
    if not program:
        raise ValueError(f'The Windows package manager (winget) is not on this PC. Get {tool["label"]} from {tool["url"]}.')
    return [program, 'install', '--id', tool['package'], '--exact', '--source', 'winget', '--accept-package-agreements',
            '--accept-source-agreements', '--disable-interactivity', *tool['extra']]


def _registry_paths():
    """The PATH values Windows gives to new programs: the PC's, then the user's."""
    if sys.platform != 'win32':
        return []
    import winreg
    out = []
    for hive, sub in ((winreg.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Control\Session Manager\Environment'),
                      (winreg.HKEY_CURRENT_USER, 'Environment')):
        try:
            with winreg.OpenKey(hive, sub) as key:
                out.append(os.path.expandvars(str(winreg.QueryValueEx(key, 'Path')[0])))
        except OSError:
            continue
    return out


def refresh_path():
    """Add folders that installers put on PATH after this app was started. Nothing already there is removed or reordered."""
    current = [p for p in os.environ.get('PATH', '').split(os.pathsep) if p]
    known = {os.path.normcase(p.rstrip('\\/')) for p in current}
    for value in _registry_paths():
        for part in value.split(os.pathsep):
            key = os.path.normcase(part.strip().rstrip('\\/'))
            if key and key not in known:
                known.add(key)
                current.append(part.strip())
    os.environ['PATH'] = os.pathsep.join(current)


def install(tool_id, accepted, job=None):
    """Install one tool. Returns a result dict; success means the tool was found afterwards."""
    job = job or jobs.current_job() or jobs.Job('install-tool')
    own = isinstance(tool_id, str) and TOOLS.get(tool_id, {}).get('method') == 'download'         # unpacked by the builder itself
    try:
        cmd = None if own else command(tool_id)
    except ValueError as exc:
        return {'success': False, 'error': str(exc)}
    if accepted is not True:
        return {'success': False, 'error': 'Nothing was installed: the package and its licence have to be accepted first.'}
    tool = TOOLS[tool_id]
    job.log(f'Installing {tool["label"]} ({tool["package"]}) from {tool["vendor"]}.' + ('' if own else ' Windows may ask for permission.'))
    if own:
        try:
            if tool_id in SDKS:
                dotnet_sdk.install(job, SDKS[tool_id])
            else:
                {'python': own_tools.install_python, 'node': own_tools.install_node}[tool_id](job)
            code = 0
        except (OSError, ValueError, KeyError, http.client.HTTPException, zipfile.BadZipFile) as exc:
            job.log(f'Not installed: {exc}')
            code = 1
    else:
        code = job.run_cmd(cmd)
        refresh_path()
    if find(tool_id):                                        # winget also ends with an error when it is already installed
        job.log(f'{tool["label"]} is ready.')
        return {'success': True, 'toolId': tool_id, 'label': tool['label']}
    if code == 0:
        return {'success': False, 'error': f'{tool["label"]} was installed, but it is not visible to this app yet. Restart HTML2EXE.'}
    return {'success': False, 'error': f'{tool["label"]} could not be installed. The log shows the reason. You can also get it from {tool["url"]}.'}
