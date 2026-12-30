"""Build the public release of HTML2EXE into ``release/``.

    python tools/build_release.py
    python tools/build_release.py --engine inno
    python tools/build_release.py --engine msi --accept-wix-eula
    python tools/build_release.py --engine builtin

What it does
------------
1. Packs HTML2EXE itself with PyInstaller (one-folder: starts fast, avoids %TEMP% self-extraction), leaving out
   ``tests/``, ``docs/``, the design/tooling folders and project notes. Only the app, its UI and LICENSE go in.
2. Verifies the packed folder contains no private/dev files and has ``LICENSE``, ``builder_ui`` and ``webview``.
3. Writes ``release/HTML2EXE-Portable-V<version>.zip`` + ``.sha256`` (unless ``--no-portable-zip``), so users who
   prefer not to run an unsigned installer can unzip and launch ``HTML2EXE.exe`` directly.
4. Wraps that folder in a Windows installer (preferring Inno Setup 6, then WiX MSI when available, falling back to
   the built-in branded wizard) and writes its ``.sha256``.
5. Authenticode-signs the app and installer automatically when ``H2E_SIGN_*`` environment variables are configured.

The build runs against a throw-away home folder, so nothing is added to your own HTML2EXE project list or Downloads.
"""
import argparse
import base64
import hashlib
import io
import os
import re
import shutil
import sys
import tempfile
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

PUBLISHER = 'AdRohal'
EMAIL = 'Rohal.dev@hotmail.com'
KOFI = 'https://ko-fi.com/adrohal'
TAGLINE = 'Turn websites, desktop app source code and Python programs into Windows apps and installers.'
POINTS = (
    'Portable .exe or Setup installer, with your own icon',
    'React, Vue, Astro, Next.js, PHP, Laravel, ASP.NET and plain HTML',
    'Python, Node.js, .NET, Tauri, Electron, Rust and more',
    'Encrypted .env secrets, tested builds, everything stays on your PC',
)
# nothing here is shipped: tests, docs, project notes and tooling folders (dot-folders are skipped automatically)
EXCLUDE = ('tests', 'docs', 'projects', 'tools', 'release', 'PRODUCT.md', 'DESIGN.md', 'README.md', 'requirements.txt')


def logo_png_b64(size=96):
    from PIL import Image
    with Image.open(os.path.join(ROOT, 'builder_ui', 'assets', 'logo.png')) as img:
        img = img.convert('RGBA')
        img.thumbnail((size, size), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format='PNG', optimize=True)
    return base64.b64encode(buf.getvalue()).decode('ascii')


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def write_sha256(path):
    digest = sha256(path)
    with open(path + '.sha256', 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(f'{digest} *{os.path.basename(path)}\n')
    return digest


SECRET_EXTS = ('.pfx', '.p12', '.key', '.pem')


def check_folder_contents(app_dir):
    """What must never be published, or is missing. '' when the folder holds exactly the app."""
    internal = os.path.join(app_dir, '_internal')
    if not os.path.isdir(internal):
        return 'missing _internal folder in one-folder build'
    tops = set(os.listdir(internal))
    exclude_lower = {e.lower() for e in EXCLUDE}
    private = sorted({n for n in tops if n.lower() in exclude_lower or n.startswith('.')})
    missing = sorted({'LICENSE', 'builder_ui', 'webview'} - tops)
    leaked = []
    for dirpath, _dirs, files in os.walk(app_dir):
        for fname in files:
            low = fname.lower()
            if low == '.env' or low.startswith('.env.') or low.endswith(SECRET_EXTS):
                leaked.append(os.path.relpath(os.path.join(dirpath, fname), app_dir))
    parts = []
    if private:
        parts.append('these do not belong in it: ' + ', '.join(private))
    if missing:
        parts.append('these are missing: ' + ', '.join(missing))
    if leaked:
        parts.append('sensitive files found: ' + ', '.join(sorted(leaked)[:5]))
    return '; '.join(parts)


def zip_folder(app_dir, zip_path, root_name):
    """Pack ``app_dir`` into ``zip_path`` under top-level folder ``root_name``."""
    with zipfile.ZipFile(zip_path, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for dirpath, _dirs, files in os.walk(app_dir):
            for name in sorted(files):
                full = os.path.join(dirpath, name)
                rel = os.path.relpath(full, app_dir)
                zf.write(full, os.path.join(root_name, rel))


def pick_engine(requested, installer_mod, accept_wix_eula):
    """Choose the release installer engine: prefer Inno Setup, then WiX MSI, then built-in."""
    if requested != 'auto':
        return installer_mod.resolve_engine(requested)
    if installer_mod.find_inno():
        return 'inno'
    if installer_mod.find_wix() and (accept_wix_eula or not installer_mod.wix_eula_id()):
        return 'msi'
    return 'builtin'


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description='Build public HTML2EXE release artifacts.')
    parser.add_argument('--engine', choices=('auto', 'inno', 'msi', 'builtin'), default='auto',
                        help='Installer engine (default: auto -> Inno Setup, then WiX MSI, then built-in).')
    parser.add_argument('--msi-scope', choices=('user', 'machine'), default='user',
                        help='Install scope when building an MSI installer (default: user).')
    parser.add_argument('--accept-wix-eula', action='store_true',
                        help='Accept WiX v7+ Open Source Maintenance Fee licence when building an MSI.')
    parser.add_argument('--no-portable-zip', action='store_true',
                        help='Skip creating the portable .zip archive.')
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    home = tempfile.mkdtemp(prefix='h2e-release-')
    try:
        return _run_release(args, home)
    finally:
        shutil.rmtree(home, ignore_errors=True)


def _run_release(args, home):
    os.environ['USERPROFILE'] = os.environ['HOME'] = home          # keep the builder's own folders out of your profile
    from h2e import dashboard, installer, jobs, python_builder
    version = dashboard.APP_VERSION
    try:
        engine = pick_engine(args.engine, installer, args.accept_wix_eula)
    except RuntimeError as exc:
        print('RELEASE FAILED:', exc)
        shutil.rmtree(home, ignore_errors=True)
        return 1
    if engine == 'builtin':
        print('NOTE: Building with the built-in PyInstaller installer (Inno Setup not found). '
              'For fewer antivirus false positives, install Inno Setup 6 or run with --engine msi --accept-wix-eula.', flush=True)
    with open(os.path.join(ROOT, 'LICENSE'), encoding='utf-8') as fh:
        license_text = fh.read().strip()
    license_text = ('\n\n').join(' '.join(block.split()) for block in re.split(r'\n\s*\n', license_text))   # reflow paragraphs
    brand = {'logo_b64': logo_png_b64(), 'email': EMAIL, 'kofi': KOFI, 'tagline': TAGLINE, 'points': list(POINTS),
             'license': license_text}
    out_dir = os.path.join(ROOT, 'release')
    os.makedirs(out_dir, exist_ok=True)
    setup_name = f'HTML2EXE-Installer-V{version}'
    zip_name = f'HTML2EXE-Portable-V{version}.zip'
    for stale in (setup_name + '.exe', setup_name + '.exe.sha256',
                  setup_name + '.msi', setup_name + '.msi.sha256',
                  zip_name, zip_name + '.sha256'):
        try:
            os.remove(os.path.join(out_dir, stale))
        except OSError:
            pass

    app_stage = os.path.join(home, 'out')
    payload = {
        'pythonPath': ROOT, 'entry': 'builder.py', 'exeName': 'HTML2EXE', 'hideConsole': True, 'singleFile': False,
        'isolated': False, 'outputType': 'folder', 'appVersion': version,
        'publisher': PUBLISHER, 'outputDir': app_stage, 'excludeData': list(EXCLUDE), 'extraData': ['LICENSE'],
        'includeUninstallHook': engine == 'builtin',
        # Pillow can use numpy, HTML2EXE never does: left in, it adds 27 MB when it happens to be installed
        'excludeModules': ['numpy'],
    }
    started = time.time()
    job = jobs.start_job('release', lambda j: python_builder.convert(payload)[0])
    shown = 0
    while job.status == 'running':
        time.sleep(1)
        while shown < len(job.lines):
            print(job.lines[shown], flush=True)
            shown += 1
    while shown < len(job.lines):
        print(job.lines[shown], flush=True)
        shown += 1
    result = job.result or {}
    if job.status != 'done':
        print('RELEASE FAILED:', result.get('error'))
        shutil.rmtree(home, ignore_errors=True)
        return 1

    app_exe = result['exePath']
    app_dir = os.path.dirname(app_exe)
    wrong = check_folder_contents(app_dir)
    if wrong:
        print('RELEASE FAILED:', wrong)
        shutil.rmtree(home, ignore_errors=True)
        return 1

    artifacts = []
    if not args.no_portable_zip:
        zip_path = os.path.join(out_dir, zip_name)
        print(f'Creating portable zip: {zip_name}...', flush=True)
        zip_folder(app_dir, zip_path, f'HTML2EXE-V{version}')
        artifacts.append((zip_path, write_sha256(zip_path)))

    inst_build_dir = os.path.join(home, 'inst_build')
    os.makedirs(inst_build_dir, exist_ok=True)
    icon_ico = os.path.join(ROOT, 'builder_ui', 'assets', 'icon.ico')
    if not os.path.isfile(icon_ico):
        icon_ico = python_builder._prepare_icon(
            'data:image/png;base64,' + logo_png_b64(256), inst_build_dir, 'HTML2EXE')
    inst_job = jobs.Job('release-installer')
    try:
        setup = installer.build_installer(
            inst_job, inst_build_dir, app_exe, 'HTML2EXE', 'HTML2EXE', version, PUBLISHER,
            icon_ico, out_dir, engine=engine, payload_dir=app_dir, uninstall_arg='--uninstall',
            brand=brand, setup_name=setup_name, msi_scope=args.msi_scope,
            accept_wix_eula=args.accept_wix_eula,
        )
    except RuntimeError as exc:
        print('RELEASE FAILED:', exc)
        shutil.rmtree(home, ignore_errors=True)
        return 1
    artifacts.append((setup, write_sha256(setup)))

    shutil.rmtree(home, ignore_errors=True)
    print(f'\nRELEASE READY ({time.time() - started:.0f}s, engine={engine}):')
    for path, digest in artifacts:
        print(f'  {os.path.basename(path)}  ({os.path.getsize(path) / (1024 * 1024):.1f} MB)')
        print(f'    sha256 {digest}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
