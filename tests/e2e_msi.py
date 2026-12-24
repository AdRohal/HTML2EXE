"""Real MSI build with the WiX Toolset, unpacked by Windows Installer itself (slow; needs wix.exe v4 or newer).

    python tests/e2e_msi.py [--install] [--accept-wix-eula]

Builds a one-file app into an .msi and runs the program that Windows unpacks from it. With --install it is also
installed for the current user, upgraded to a newer version, started, and removed again.
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, ROOT)


def main():
    from h2e import installer, jobs
    from h2e.backends import registry
    if not installer.find_wix():
        print('SKIP: the WiX Toolset is not installed')
        return 0
    real_local = os.environ['LOCALAPPDATA']
    home = tempfile.mkdtemp(prefix='h2e-msi-')
    os.environ['USERPROFILE'] = os.environ['HOME'] = home
    source, name = os.path.join(home, 'src'), 'E2E Msi ' + uuid.uuid4().hex[:6]
    os.makedirs(source)
    with open(os.path.join(source, 'main.ps1'), 'w', encoding='utf-8') as fh:
        fh.write('Write-Output "MSI-OK $args"\nexit 5\n')

    def check(ok, text):
        print(('ok   ' if ok else 'FAIL ') + text, flush=True)
        if not ok:
            raise SystemExit(1)

    def msiexec(*args):
        return subprocess.run(['msiexec', *args, '/qn', '/norestart'], timeout=180).returncode

    def runs(exe):
        res = subprocess.run([exe, 'hi'], capture_output=True, text=True, timeout=60)
        return res.returncode == 5 and 'MSI-OK hi' in res.stdout

    def build(version):
        candidate = registry.inspect_folder(source)['candidates'][0]
        result = registry.build('powershell', candidate, {'name': name, 'version': version, 'publisher': 'Test & Co', 'outputType': 'msi',
                                'outputDir': os.path.join(home, 'out'), 'acceptWixEula': '--accept-wix-eula' in sys.argv}, jobs.Job('msi'))
        check(result['success'], f'{version} built: {result.get("exePath") or result.get("error")}')
        return result['exePath']

    exe_name = name.replace(' ', '_') + '.exe'
    msi = build('1.0.0')
    with open(msi, 'rb') as fh, open(msi + '.sha256', encoding='utf-8') as sums:
        check(hashlib.sha256(fh.read()).hexdigest() in sums.read().lower(), 'the .sha256 file matches')
    unpacked = os.path.join(home, 'unpacked')
    check(msiexec('/a', msi, 'TARGETDIR=' + unpacked) == 0, 'Windows Installer unpacks it')
    found = [os.path.join(r, f) for r, _d, fs in os.walk(unpacked) for f in fs if f == exe_name]
    check(len(found) == 1 and runs(found[0]), 'the unpacked program runs')
    if '--install' in sys.argv:
        installed = os.path.join(real_local, 'Programs', name, exe_name)
        current = msi
        try:
            check(msiexec('/i', msi, 'DESKTOPSHORTCUT=0') == 0 and runs(installed), 'installs for the current user and runs')
            newer = build('1.1.0')
            check(msiexec('/i', newer, 'DESKTOPSHORTCUT=0') == 0 and runs(installed), 'a newer version replaces it')
            current = newer
        finally:
            code = msiexec('/x', current)
        check(code == 0 and not os.path.exists(installed), 'uninstalls completely')
    shutil.rmtree(home, ignore_errors=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
