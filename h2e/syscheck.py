"""System check: what is installed and what each feature needs."""
import shutil
import subprocess
import sys

from . import tool_installer
from .recipes import FRAMEWORKS

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def _version(cmd):
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=20,
                             creationflags=NO_WINDOW, shell=isinstance(cmd, str))
        text = (out.stdout or out.stderr).strip().splitlines()
        return text[0] if text else ''
    except Exception:
        return ''


def webview2_installed():
    if sys.platform != 'win32':
        return True
    import winreg
    guid = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'
    for hive, sub in (
        (winreg.HKEY_LOCAL_MACHINE, 'SOFTWARE\\WOW6432Node\\Microsoft\\EdgeUpdate\\Clients\\' + guid),
        (winreg.HKEY_LOCAL_MACHINE, 'SOFTWARE\\Microsoft\\EdgeUpdate\\Clients\\' + guid),
        (winreg.HKEY_CURRENT_USER, 'Software\\Microsoft\\EdgeUpdate\\Clients\\' + guid),
    ):
        try:
            with winreg.OpenKey(hive, sub) as key:
                value, _ = winreg.QueryValueEx(key, 'pv')
                if value and value != '0.0.0.0':
                    return value
        except OSError:
            continue
    return False


def _runs(cmd):
    """(does it work, its first line of output)."""
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30,
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    lines = (res.stdout.strip() or res.stderr.strip()).splitlines()
    return res.returncode == 0, lines[0] if lines else 'no answer'


def run_checks(android_check=None):
    """Return a list of check dicts: id, label, ok, detail, neededFor, fix, installable, installId, group."""
    checks = []

    def add(cid, label, ok, detail, needed_for, fix='', install_id=None, group='core'):
        """``install_id``: the tool_installer entry behind the Install button; without one only ``fix`` is offered."""
        tool = tool_installer.describe(install_id, needed_for) if install_id else {}
        checks.append({'id': cid, 'label': label, 'ok': bool(ok), 'detail': detail, 'neededFor': needed_for, 'fix': fix,
                       'installable': tool.get('installable'), 'installId': install_id, 'tool': tool or None, 'group': group})

    def add_tool(cid, needed_for, version_args=None):
        """A build tool that is only needed for one kind of project."""
        path = tool_installer.find(cid)
        tool = tool_installer.TOOLS[cid]
        works, detail = bool(path), 'found' if path else 'not found'
        if path and version_args:
            works, said = _runs([path, *version_args])
            detail = said if works else f'found, but it does not run: {said}'
        add(cid, tool['label'] + ' (optional)', works, detail, needed_for, tool['url'], cid, 'toolchain')

    frozen = getattr(sys, 'frozen', False)
    python = tool_installer.build_python()
    version = _version([python, '--version']).replace('Python ', '') if frozen and python else sys.version.split()[0]
    add('python', 'Python', python and (frozen or sys.version_info >= (3, 8)),
        version if python else 'not found. HTML2EXE packs apps with it', 'Building EXEs', 'https://www.python.org/downloads/', 'python')
    for cid, label, needed, lost in (
            ('pyinstaller', 'PyInstaller', 'Building EXEs', 'missing'),
            ('pywebview', 'pywebview', 'Builder window + generated apps', 'missing'),
            ('pillow', 'Pillow', 'PNG app icons', 'missing (PNG icons will not be converted)'),
            ('cryptography', 'cryptography', 'Encrypting .env values into an app', 'missing')):
        ok = tool_installer.find(cid)
        add(cid, label, ok, 'installed' if ok else lost, needed, f'pip install {label}', cid)

    node = shutil.which('node')
    add('node', 'Node.js', node, _version([node, '--version']) if node else 'not found',
        'React / Vue / Astro / Next.js / Nuxt / Angular projects, Node.js programs, Android APK', 'https://nodejs.org', 'node')
    npm = shutil.which('npm') or shutil.which('npm.cmd')
    add('npm', 'npm', npm, _version([npm, '--version']) if npm else 'not found',
        'Installing and building framework projects', 'https://nodejs.org', 'node')
    composer = shutil.which('composer') or shutil.which('composer.bat')
    add('composer', 'Composer (optional)', composer, 'found' if composer else 'not found',
        'Laravel projects without a vendor/ folder', 'https://getcomposer.org')

    from . import installer
    inno = installer.find_inno()
    add('inno', 'Inno Setup (optional)', inno, 'found' if inno else 'not found (the built-in installer is used)',
        'Installers (Setup.exe) - recommended: they look native and antivirus programs rarely flag them',
        'https://jrsoftware.org/isdl.php', 'inno')

    wv2 = webview2_installed()
    add('webview2', 'WebView2 Runtime', wv2, str(wv2) if wv2 else 'not found',
        'Running the apps you build (end users need it too)',
        'https://developer.microsoft.com/microsoft-edge/webview2/')

    winget = tool_installer.winget()
    add('winget', 'winget (optional)', winget, _version([winget, '--version']) if winget else 'not found (tools are then installed from '
        'their own pages)', 'Installing the tools below with one click', 'https://aka.ms/getwinget')
    add_tool('dotnet', '.NET desktop apps', ['--version'])
    add_tool('rust', 'Tauri apps and Rust programs', ['--version'])
    add_tool('go', 'Go and Wails apps', ['version'])
    add_tool('flutter', 'Flutter desktop apps')
    add_tool('cmake', 'C and C++ projects', ['--version'])
    add_tool('pwsh', 'Trying out scripts made for PowerShell 7', ['--version'])
    add_tool('wix', 'MSI installers', ['--version'])

    if android_check:
        try:
            android = android_check()
            add('java', 'Java JDK 17+', android['java']['ok'], android['java']['message'], 'Android APK',
                'https://adoptium.net', group='android')
            add('androidsdk', 'Android SDK', android['sdk']['ok'], android['sdk']['message'], 'Android APK',
                'https://developer.android.com/studio', group='android')
        except Exception as exc:  # pragma: no cover - defensive
            add('java', 'Java / Android SDK', False, f'check failed: {exc}', 'Android APK', group='android')

    core = ('python', 'pyinstaller', 'pywebview')
    return {
        'checks': checks,
        'canBuildExe': all(c['ok'] for c in checks if c['id'] in core),
        'frameworks': [{'id': k, 'label': v[0], 'support': v[1]} for k, v in FRAMEWORKS.items()],
        'canBuildFrameworks': all(c['ok'] for c in checks if c['id'] in ('node', 'npm')),
    }
