"""Build a Windows EXE from a web / PHP project."""
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
import uuid
import zlib
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote

from . import iconfinder, installer, jobs, recipes, secrets, signing, workspace
from .launcher import render_launcher
from .recipes import BuildError
from .security import project_dir_for

try:
    from PIL import Image
    HAS_PILLOW = True
except ImportError:  # pragma: no cover
    HAS_PILLOW = False

def _ignore_with_env(*patterns):
    """shutil ignore function: the given patterns plus every real env file (.env, .env.local ...)."""
    base = shutil.ignore_patterns(*patterns)

    def ignore(folder, names):
        skipped = set(base(folder, names))
        skipped.update(n for n in names if secrets.is_env_file_name(n))
        return skipped
    return ignore


STAGE_IGNORE = _ignore_with_env(workspace.MARKER, 'node_modules', '.git', '.github', '__pycache__', '.vscode', '.idea', '*.log')
PHP_STAGE_IGNORE = _ignore_with_env(workspace.MARKER, 'node_modules', '.git', '.github', '__pycache__', '.vscode', '.idea', '*.log',
                                    'tests', '.phpunit.cache')


LARAVEL_SERVERS = {'mysql': 'MySQL', 'mariadb': 'MySQL', 'pgsql': 'PostgreSQL'}


def laravel_driver(root):
    """The kind of database a Laravel project is set up for: 'mysql', 'pgsql', 'sqlite'... '' when it does not say."""
    for name in ('.env', '.env.example'):
        found = re.search(r'^\s*DB_CONNECTION\s*=\s*["\']?(\w+)', recipes._read_text(os.path.join(root, name)) or '', re.M)
        if found:
            return found.group(1).lower()
    return ''


def laravel_private(root):
    """The developer's own rows, uploads, sessions and caches: (data files, everything else that stays home), relative to ``root``."""
    data, rest = [], []
    for top, found in (('database', data), ('storage/app', data), ('storage/framework', rest), ('storage/debugbar', rest)):
        for here, _dirs, files in os.walk(os.path.join(root, top)):
            for name in files:
                if name != '.gitignore' and (top != 'database' or re.search(r'\.(sqlite3?|db3?)(-wal|-shm|-journal)?$', name, re.I)):
                    found.append(os.path.relpath(os.path.join(here, name), root).replace(os.sep, '/'))
    if os.path.isfile(os.path.join(root, 'bootstrap', 'cache', 'config.php')):
        rest.append('bootstrap/cache/config.php')                # "artisan config:cache" writes every value of .env in it
    return data, rest


def _laravel_ignore(root, with_data):
    data, rest = laravel_private(root)
    private = {os.path.normcase(os.path.join(root, *rel.split('/'))) for rel in rest + ([] if with_data else data)}

    def ignore(folder, names):
        skipped = PHP_STAGE_IGNORE(folder, names)
        skipped.update(n for n in names if os.path.normcase(os.path.join(folder, n)) in private)
        if not with_data and os.path.normcase(folder) == os.path.normcase(os.path.join(root, 'public')):
            shared = os.path.join(folder, 'storage')             # a link to the uploads, made by "artisan storage:link"
            if os.path.normcase(os.path.realpath(shared)) == os.path.normcase(os.path.realpath(os.path.join(root, 'storage', 'app', 'public'))):
                skipped.add('storage')
        return skipped
    return ignore


def write_sums(folder):
    """Checksums of all files, made here once, so that the first start of the app only has to copy."""
    def crc(path):
        value = 0
        with open(path, 'rb') as fh:
            for part in iter(lambda: fh.read(1 << 20), b''):
                value = zlib.crc32(part, value)
        return value
    paths = [os.path.join(root, name) for root, _dirs, files in os.walk(folder) for name in files]
    with ThreadPoolExecutor(12) as pool:                         # Windows scans a new file when it is first read: one by one takes minutes
        sums = {os.path.relpath(path, folder): value for path, value in zip(paths, pool.map(crc, paths))}
    with open(os.path.join(folder, '.h2e-sums.json'), 'w', encoding='utf-8') as fh:
        json.dump(sums, fh)


# A standalone Next.js server needs its own (trimmed) node_modules.
NODE_STAGE_IGNORE = _ignore_with_env(workspace.MARKER, '.git', '.github', '__pycache__', '.vscode', '.idea', '*.log')


def prepare_node_runtime(build_dir, job):
    """Copy the node.exe that built the project next to the build; returns (folder, version)."""
    node = shutil.which('node')
    if not node:
        raise BuildError('Node.js is required to pack a server app, but it was not found. '
                         'Install the LTS version from https://nodejs.org and try again.')
    target = os.path.join(build_dir, '_node')
    os.makedirs(target, exist_ok=True)
    dst = os.path.join(target, 'node.exe')
    if not (os.path.isfile(dst) and os.path.getsize(dst) == os.path.getsize(node)):
        job.log(f'Copying the Node.js runtime ({os.path.getsize(node) / (1024 * 1024):.0f} MB)...')
        shutil.copy2(node, dst)
    try:
        version = subprocess.run([node, '--version'], capture_output=True, text=True, timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        version = ''
    return target, version


def safe_exe_name(name):
    plain = unicodedata.normalize('NFKD', name.strip()).encode('ascii', 'ignore').decode()          # Zoé -> Zoe
    cleaned = re.sub(r'[^A-Za-z0-9_.-]+', '_', plain).strip('._')
    if not cleaned and name.strip():                           # a name in another alphabet: apps must not share their data
        return f'App-{zlib.crc32(name.strip().encode("utf-8")):08x}'
    return cleaned or 'App'


def python_for_pyinstaller():
    """Return the python command that has PyInstaller (never the frozen builder)."""
    if not getattr(sys, 'frozen', False):
        return [sys.executable]
    from . import own_tools
    path = own_tools.python()
    if path:
        return [path]
    raise BuildError('Python with PyInstaller is not on this PC. Pick your project again and install it from there.')


def process_icon(icon_data, build_dir, exe_name, job):
    """Turn a data-URI (.ico/.png) into an .ico file; returns its path or None."""
    if not icon_data or not icon_data.startswith('data:'):
        return None
    try:
        header, b64 = icon_data.split(',', 1)
        raw = base64.b64decode(b64)
        is_png = 'png' in header
        tmp = os.path.join(build_dir, 'temp_icon.' + ('png' if is_png else 'ico'))
        with open(tmp, 'wb') as fh:
            fh.write(raw)
        if is_png:
            if not HAS_PILLOW:
                job.log('WARNING: Pillow is missing, so the PNG icon cannot be converted. Use an .ico file.')
                return None
            img = Image.open(tmp).convert('RGBA')
            side = max(img.size)
            square = Image.new('RGBA', (side, side), (0, 0, 0, 0))
            square.paste(img, ((side - img.size[0]) // 2, (side - img.size[1]) // 2))
            ico = os.path.join(build_dir, exe_name + '.ico')
            square.save(ico, format='ICO', sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
            os.remove(tmp)
            job.log('Icon converted to .ico')
            return ico
        return tmp
    except Exception as exc:
        job.log(f'WARNING: could not use the icon ({exc}); building without it')
        return None


START_PAGES = ('index.html', '200.html', 'index.htm', 'home.html', 'main.html', 'start.html', 'default.html', 'app.html')


def html_pages(folder):
    return sorted((n for n in os.listdir(folder) if n.lower().endswith(('.html', '.htm')) and os.path.isfile(os.path.join(folder, n))),
                  key=str.lower)


def start_page(folder, wanted=''):
    """The page a site opens with: the chosen one, index.html, or the most likely other page. '' when there is none."""
    pages = html_pages(folder)
    if wanted in pages:
        return wanted
    by_name = {n.lower(): n for n in pages}
    return next((by_name[n] for n in START_PAGES if n in by_name), pages[0] if pages else '')


def base_path(folder, page):
    """``/my-repo/`` for a site that was built to live in a subfolder of a web server (GitHub Pages), else ''."""
    try:
        with open(os.path.join(folder, page), encoding='utf-8', errors='replace') as fh:
            text = fh.read()
    except OSError:
        return ''
    for ref in re.findall(r'<(?:script|link)\b[^>]*?\s(?:src|href)\s*=\s*["\']?(/[^/"\'\s>?#][^"\'\s>?#]*)', text, re.I):
        parts = unquote(ref).strip('/').split('/')
        for n in range(len(parts)):
            if os.path.isfile(os.path.join(folder, *parts[n:])):
                if n:
                    return '/' + '/'.join(parts[:n]) + '/'
                break
    return ''


def stage_copy(src, dst, ignore):
    if os.path.isdir(dst):
        shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst, ignore=ignore)
    return dst


def _build_exe(data, job):
    """Run the whole HTML/framework/PHP -> EXE pipeline. Returns a result dict."""
    project_name = (data.get('projectName') or '').strip()
    project_id = data.get('projectId') or ''
    options = data.get('options') or {}
    if not project_name or not project_id:
        return {'success': False, 'error': 'Project name and ID are required'}

    metadata_dir = project_dir_for(project_id)
    if metadata_dir is None:
        return {'success': False, 'error': 'Invalid project ID'}
    meta_path = os.path.join(metadata_dir, 'project.json')
    if not os.path.isfile(meta_path):
        return {'success': False, 'error': 'Project metadata not found'}
    with open(meta_path, 'r', encoding='utf-8') as fh:
        meta = json.load(fh)

    project_folder = meta.get('downloadFolder', '')
    if not os.path.isdir(project_folder):
        alt = meta.get('sourceFolder', '')
        if alt and os.path.isdir(alt):
            if not data.get('plan'):
                job.log(f'Working copy missing, using the original folder: {alt}')
            project_folder = alt
        else:
            return {'success': False, 'error': f'Project folder not found: {project_folder}'}

    job.log(f'Building "{project_name}" from {project_folder}')

    # -- environment files ------------------------------------------------------------------------------
    # Read from the ORIGINAL folder and handed to the build through its environment. They are never copied
    # into the working copy, the staged bundle or the log (values are redacted).
    source_folder = meta.get('sourceFolder') or ''
    ready = data.get('plan')                                   # a .NET site: published already, with settings of its own
    env_values, env_sources = (dict(data.get('envValues') or {}), {}) if ready else secrets.load_project_env(source_folder)
    source_exists = bool(source_folder) and os.path.isdir(source_folder)
    working_is_source = source_exists and os.path.realpath(source_folder) == os.path.realpath(project_folder)
    if source_exists and not working_is_source:
        for name in os.listdir(project_folder):               # copies left by older versions
            full = os.path.join(project_folder, name)
            if secrets.is_env_file_name(name) and os.path.isfile(full):
                os.remove(full)
    elif not env_values and not ready:
        env_values, env_sources = secrets.load_project_env(project_folder)
    job.build_env = dict(env_values)
    job.add_secrets(secrets.secret_values(env_values))
    if env_values and not ready:
        files = ', '.join(sorted(set(env_sources.values())))
        job.log(f'Found {len(env_values)} environment variable(s) in {files}. Values are never shown or logged.')

    try:
        plan = ready or recipes.prepare(project_folder, job, options.get('nextMode') or 'auto')
    except BuildError as exc:
        return {'success': False, 'error': str(exc)}
    job.check_cancelled()

    build_dir = os.path.join(metadata_dir, 'build')
    os.makedirs(build_dir, exist_ok=True)
    exe_name = safe_exe_name(project_name)
    try:
        output_dir = workspace.resolve_output_dir(options.get('outputDir') or data.get('outputDir'),
                                                  source_folder if source_exists else project_folder)
    except ValueError as exc:
        return {'success': False, 'error': str(exc)}
    os.makedirs(output_dir, exist_ok=True)

    app_folder = os.path.join(output_dir, exe_name)
    if options.get('outputType') == 'folder':
        try:
            workspace.check_app_folder(app_folder, source_folder if source_exists else project_folder,
                                       (exe_name + '.exe', '_internal'))
        except ValueError as exc:
            return {'success': False, 'error': str(exc)}

    # -- decide what to bundle ----------------------------------------------
    source_dir = plan['source_dir']
    needs_stage = not ready and plan['kind'] in ('php', 'node') or any(
        os.path.isdir(os.path.join(source_dir, name)) for name in ('node_modules', '.git')) or os.path.isfile(os.path.join(source_dir, workspace.MARKER))
    if needs_stage:
        job.log('Preparing a clean copy of the project to bundle...')
        ignore = {'php': PHP_STAGE_IGNORE, 'node': NODE_STAGE_IGNORE}.get(plan['kind'], STAGE_IGNORE)
        if plan.get('php_framework') == 'laravel':
            ignore = _laravel_ignore(source_dir, options.get('packData') is True)
            if options.get('packData') is not True and any(os.path.getsize(os.path.join(source_dir, f)) for f in laravel_private(source_dir)[0]):
                job.log('Your own database and uploaded files are not packed. The app starts with an empty database.')
        source_dir = stage_copy(source_dir, os.path.join(build_dir, 'stage'), ignore)
        if plan['kind'] == 'php':
            job.log('Checking the copied files...')
            write_sums(source_dir)
    if not os.path.isdir(source_dir):
        return {'success': False, 'error': f'Nothing to bundle: {source_dir}'}

    start, base = '', ''
    if plan['kind'] == 'static':
        start = start_page(source_dir, str(options.get('startPage') or ''))
        if not start:
            return {'success': False, 'error': 'No .html page was found in the site, so there is nothing to show.'}
        if start.lower() != 'index.html':
            job.log(f'There is no index.html: the app opens with {start}')
        base = base_path(source_dir, start)
        if base:
            job.log(f'The site was made for the address {base}, so the app serves it there')

    # -- secrets must not be sitting in plain text inside the files we are about to bundle --------------------
    leaks = []
    if env_values:
        real_secrets = {k: v for k, v in env_values.items() if secrets.classify(k, v)[0] == 'secret'
                        and not secrets.is_example(source_folder if source_exists else project_folder, k, v)}
        for name, files in sorted(secrets.find_leaks(source_dir, real_secrets).items()):
            leaks.append({'name': name, 'files': files[:3], 'count': len(files)})
            job.log(f'WARNING: the value of {name} appears as plain text in {len(files)} built file(s), '
                    f'for example {files[0]}. It will be readable inside the .exe.')

    php_dir = None
    if plan['kind'] == 'php':
        from .php_runtime import ensure_php
        try:
            php_dir = ensure_php(job)
        except BuildError as exc:
            return {'success': False, 'error': str(exc)}

    node_dir = None
    if plan['kind'] == 'node':
        try:
            node_dir, node_version = prepare_node_runtime(build_dir, job)
        except BuildError as exc:
            return {'success': False, 'error': str(exc)}
        job.log(f'Server app: Node.js {node_version} will run inside the .exe')

    # -- launcher ------------------------------------------------------------
    app_id = 'H2E-' + exe_name
    build_id = uuid.uuid4().hex
    out_type = options.get('outputType') or 'portable'
    as_installer = out_type in ('installer', 'msi')
    as_folder = out_type == 'folder'
    engine = 'builtin'
    if as_installer:
        try:
            engine = installer.resolve_engine('msi' if out_type == 'msi' else options.get('installerEngine') or 'auto')
        except RuntimeError as exc:
            return {'success': False, 'error': str(exc)}
        job.log(f'Installer engine: {installer.ENGINE_LABELS[engine]}')
    driver = laravel_driver(source_folder if source_exists else project_folder) if plan['php_framework'] == 'laravel' else ''
    if driver in LARAVEL_SERVERS:                              # the app asks for the database when it opens for the first time
        plan = {**plan, 'laravel_driver': driver, 'servers': [LARAVEL_SERVERS[driver]], 'needs': ['ConnectionStrings__Database']}
    config = {
        'title': project_name,
        'mode': plan['kind'],
        'app_id': app_id,
        'build_id': build_id,
        'width': int(options.get('windowWidth') or 1100),
        'height': int(options.get('windowHeight') or 760),
        'resizable': options.get('resizable', True) is not False,
        'fullscreen': bool(options.get('fullscreen', False)),
        'php_framework': plan['php_framework'],
        'php_docroot': plan['php_docroot'],
        'node_entry': (plan.get('node_entry') or '').replace('/', os.sep),
        'dotnet_entry': plan.get('dotnet_entry') or '',
        'own_address': bool(plan.get('own_address')),
        'needs': plan.get('needs') or [],
        'servers': plan.get('servers') or [],
        'known': plan.get('known') or {},
        'laravel_driver': plan.get('laravel_driver') or '',
        'user_env': plan['kind'] in ('node', 'dotnet') or plan['php_framework'] == 'php',
        'env_file': plan['php_framework'] == 'php' and bool(env_values),
        'start': start,
        'base': base,
        'installer': as_installer and engine == 'builtin',     # the built-in installer's app can uninstall itself
        'app_key': exe_name,
    }

    # -- secrets: encrypted at build time, decrypted in memory by the launcher ------------------------------
    secrets_blob = os.path.join(build_dir, 'secrets.bin')
    if os.path.isfile(secrets_blob):
        os.remove(secrets_blob)                                # never reuse a blob from an earlier build
    secret_report = {'bundled': 0, 'excluded': 0, 'encrypted': False, 'mode': options.get('envMode') or 'bundle'}
    if (plan['kind'] in ('node', 'dotnet') or plan['php_framework'] == 'php') and env_values:
        exclude = set(options.get('envExclude') or [])
        runtime = {k: v for k, v in env_values.items() if k not in exclude}
        secret_report['excluded'] = len(env_values) - len(runtime)
        if secret_report['mode'] != 'none' and runtime:
            blob, share = secrets.encrypt_env(runtime, f'{app_id}:{build_id}')
            with open(secrets_blob, 'wb') as fh:
                fh.write(blob)
            config['has_secrets'] = True
            config['secret_share'] = base64.b64encode(share).decode('ascii')
            secret_report.update(bundled=len(runtime), encrypted=True)
            job.log(f'{len(runtime)} variable(s) encrypted (AES-256-GCM) and bundled into the app')
        elif secret_report['mode'] == 'none':
            job.log('Secrets are NOT bundled: the app reads its own .env file from its data folder')
        config['settings'] = sorted(k for k in env_values if k not in runtime or secret_report['mode'] == 'none')      # names only
    launcher_path = os.path.join(build_dir, 'main.py')
    with open(launcher_path, 'w', encoding='utf-8') as fh:
        fh.write(render_launcher(config))

    icon_data = data.get('iconData')
    if not icon_data and data.get('autoIcon', True) is not False:
        icon_data, why = iconfinder.auto_icon_data(source_folder if source_exists else project_folder)
        if icon_data:
            job.log(f'No icon chosen - using the one found in your project: {why}')
        else:
            job.log('No icon chosen and none found in the project - the app gets the default icon')
    icon_path = process_icon(icon_data, build_dir, exe_name, job)

    # -- PyInstaller -----------------------------------------------------------
    version = options.get('appVersion') or meta.get('version') or '1.0.0'
    publisher = options.get('publisher') or meta.get('author') or ''
    version_file = os.path.join(build_dir, 'version-info.txt')
    with open(version_file, 'w', encoding='utf-8') as fh:
        fh.write(installer.version_info_text(project_name, version, publisher, exe_name))
    work = os.path.join(build_dir, 'work')
    os.makedirs(work, exist_ok=True)
    app_out = os.path.join(build_dir, 'dist')                  # delivered only after the self-test
    os.makedirs(app_out, exist_ok=True)
    use_dir = as_folder or as_installer                        # installers wrap a folder: faster startup, fewer AV false positives
    bundle_flag = '--onedir' if use_dir else '--onefile'
    cmd = python_for_pyinstaller() + [
        '-m', 'PyInstaller', bundle_flag, '--windowed', '--noupx', '-y',
        f'--name={exe_name}', f'--distpath={app_out}', f'--workpath={work}', f'--specpath={build_dir}',
        f'--version-file={version_file}',
        '--hidden-import=webview', '--hidden-import=webview.js', '--hidden-import=winreg',
        f'--add-data={source_dir}{os.pathsep}_project',
    ]
    if php_dir:
        cmd.append(f'--add-data={php_dir}{os.pathsep}_php')
    if node_dir:
        cmd.append(f'--add-data={node_dir}{os.pathsep}_node')
    if secret_report['encrypted']:
        cmd += [f'--add-data={secrets_blob}{os.pathsep}_secrets',
                '--hidden-import=cryptography.hazmat.primitives.ciphers.aead']
    if icon_path and os.path.exists(icon_path):
        cmd.append(f'--icon={os.path.abspath(icon_path)}')
    cmd.append(launcher_path)

    job.log('Packaging with PyInstaller (this takes 1-3 minutes)...')
    t0 = time.time()
    code = job.run_cmd(cmd, cwd=build_dir)
    if code != 0:
        return {'success': False, 'error': 'PyInstaller failed. See the log for details. '
                                           '(Is it installed? Run: pip install pyinstaller pywebview)'}

    exe_path = (os.path.join(app_out, exe_name, exe_name + '.exe') if use_dir
                else os.path.join(app_out, exe_name + '.exe'))
    if not os.path.isfile(exe_path):
        return {'success': False, 'error': 'PyInstaller finished but the EXE was not created.'}
    try:
        signing.sign_file(exe_path, description=project_name, log=job.log)
    except RuntimeError as exc:
        return {'success': False, 'error': str(exc)}
    if use_dir:
        folder_path = os.path.dirname(exe_path)
        size_mb = workspace.folder_size(folder_path) / (1024 * 1024)
        job.log(f'Application folder built in {time.time() - t0:.0f}s ({size_mb:.1f} MB)')
    else:
        folder_path = output_dir
        size_mb = os.path.getsize(exe_path) / (1024 * 1024)
        job.log(f'EXE built in {time.time() - t0:.0f}s ({size_mb:.1f} MB)')

    result = {'success': True,
              'message': 'Application folder created successfully!' if as_folder else 'EXE created successfully!',
              'exePath': exe_path, 'folder': folder_path,
              'exeName': exe_name + '.exe', 'framework': plan['framework'], 'sizeMb': round(size_mb, 1),
              'notes': plan['notes'], 'server': plan['kind'] in ('node', 'dotnet'), 'secrets': secret_report, 'leaks': leaks}
    result['selfTest'] = self_test(exe_path, build_dir, job,
                                   timeout=300 if plan['kind'] in ('php', 'node', 'dotnet') else 90, servers=plan.get('servers') or ())
    if result['selfTest'].get('broken'):
        return {'success': False, 'error': result['selfTest']['broken'], 'explain': {
            'what': result['selfTest']['broken'], 'fix': result['selfTest'].get('fix', ''), 'tool': None}}
    if not as_installer and not as_folder:
        try:
            exe_path = workspace.deliver_file(exe_path, os.path.join(output_dir, exe_name + '.exe'))
        except RuntimeError as exc:
            return {'success': False, 'error': str(exc)}
        result['exePath'] = exe_path
        job.log(f'EXE ready: {exe_path}')
    result['kind'] = out_type if as_installer else ('folder' if as_folder else 'portable')
    if as_folder:
        result['_deliver'] = (folder_path, app_folder)         # moved by build_exe, after the working copy is gone
    if as_installer:
        try:
            setup_path = installer.build_installer(job, build_dir, exe_path, exe_name, project_name, version,
                                                   publisher, icon_path, output_dir, engine,
                                                   payload_dir=os.path.dirname(exe_path),
                                                   settings_link=bool(config['needs'] or config['servers'] or config.get('settings')),
                                                   **installer.msi_options(options))
        except RuntimeError as exc:
            return {'success': False, 'error': str(exc)}
        setup_mb = os.path.getsize(setup_path) / (1024 * 1024)
        check = installer.self_test(setup_path, build_dir, job) if engine == 'builtin' else {'ok': True}
        job.log(f'Installer ready ({setup_mb:.1f} MB): {setup_path}')
        result.update({'message': 'Installer created successfully!', 'exePath': setup_path, 'folder': output_dir,
                       'exeName': os.path.basename(setup_path), 'sizeMb': round(setup_mb, 1),
                       'appSizeMb': round(size_mb, 1),
                       'installer': {'verified': check['ok'], 'version': installer.normalize_version(version),
                                     'publisher': installer.clean_publisher(publisher),
                                     'engine': engine,
                                     'silent': installer.silent_command(setup_path, engine)}})
    return result


def build_exe(data, job):
    """Build the EXE (or installer) for a project. Returns a result dict.

    The working copy in Downloads is temporary: it is (re)created here, build caches are restored from
    ``Documents\\HTML2EXE\\<name>\\cache`` and parked there again afterwards, and the copy is deleted.
    """
    options = data.get('options') or {}
    metadata_dir = project_dir_for(data.get('projectId') or '')
    meta, working, source, cache_dir = {}, '', '', ''
    if metadata_dir and os.path.isfile(os.path.join(metadata_dir, 'project.json')):
        try:
            with open(os.path.join(metadata_dir, 'project.json'), 'r', encoding='utf-8') as fh:
                meta = json.load(fh)
        except (OSError, ValueError):
            meta = {}
        working, source = meta.get('downloadFolder') or '', meta.get('sourceFolder') or ''
        cache_dir = os.path.join(metadata_dir, 'cache')
    separate = bool(working and source and os.path.isdir(source)
                    and os.path.realpath(working) != os.path.realpath(source))
    try:
        if separate:
            if not os.path.isdir(working):
                job.log('Preparing a fresh working copy of your project...')
                workspace.sync_working_copy(source, working, log=job.log)
            workspace.restore_cache(cache_dir, working)
        result = _build_exe(data, job)
    finally:
        if separate:
            workspace.stash_cache(working, cache_dir)
            if workspace.remove_working_copy(working, source):
                job.log('Temporary working copy removed from Downloads')
    if result.get('_deliver'):
        built, dest = result.pop('_deliver')
        try:
            workspace.deliver_app_folder(built, dest)
        except RuntimeError as exc:
            return {'success': False, 'error': str(exc)}
        result.update(exePath=os.path.join(dest, os.path.basename(result['exePath'])), folder=dest)
        job.log(f'Application folder ready: {dest}')
    if result.get('success') and metadata_dir and not options.get('keepWorkFiles'):
        workspace.clean_build_files(os.path.join(metadata_dir, 'build'))
    return result


NO_DATABASE = re.compile(r'database|sql|login|log in|connect|network-related|timed? ?out|refused|host', re.I)


def self_test(exe_path, build_dir, job, probes=('/',), timeout=90, servers=()):
    """Start the built EXE in self-test mode and verify it serves the app: the page, and the scripts and styles it loads.

    ``{'ok', 'text', 'results'}``, and ``'broken'`` (with ``'fix'``) for a program that can only show an error or an empty window.
    ``servers``: the database servers it uses. One that cannot be reached from this PC does not stop the build: the app asks for another.
    """
    out_file = os.path.join(build_dir, 'selftest.json')
    if os.path.exists(out_file):
        os.remove(out_file)
    job.log('Verifying the new EXE starts and serves your app...')
    try:
        proc = subprocess.Popen([exe_path, f'--selftest-out={out_file}', '--selftest-probe=' + ','.join(probes)],
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            jobs._kill_tree(proc)        # also stops a php.exe child, not just the launcher
            proc.wait()
            raise
        with open(out_file, 'r', encoding='utf-8') as fh:
            report = json.load(fh)
    except Exception as exc:
        job.log(f'WARNING: self-test could not run ({exc}).')
        return {'ok': False, 'error': str(exc), 'text': 'Built, but the automatic start-up test could not run. Open it once yourself.'}
    if report.get('serverSays'):
        report['serverSays'] = job.redact(report['serverSays'])
    if report.get('startError'):
        job.log('ERROR: ' + report['startError'])
        if servers and NO_DATABASE.search(report.get('serverSays') or ''):
            return {'ok': False, 'noDatabase': True, 'results': report['results'], 'text': f'Built, but its {servers[0]} database could not be reached from this PC, so its '
                    f'pages were not tested. When that happens on another PC, the app asks for the database. The site says: {report["serverSays"]}'}
        said = f' It says: {report["serverSays"]}' if report.get('serverSays') else ''
        return {'ok': False, 'results': report['results'], 'broken': 'The app was built, but its server does not start.' + said,
                'fix': 'Start the project the normal way first and check that it runs. The technical details show the reason.'}
    bad = [r for r in report['results'] if r.get('status') != 200]
    assets = report.get('assets') or []
    gone = [{**a, 'path': unquote(a['path'])} for a in assets if a.get('status', 0) >= 400]
    scripts = [a for a in assets if a.get('script')]
    ok = not bad
    if any(r.get('status') in (0, 404) for r in bad):
        job.log(f'ERROR: the start page was not found: {bad}')
        return {'ok': False, 'results': report['results'], 'broken': 'The app was built, but it has no page to show when it starts.',
                'fix': 'Check that the project has a start page (index.html, or a page for the address "/").'}
    if ok and scripts and len(gone) == len(assets):
        job.log('ERROR: none of the files of the start page were found: ' + ', '.join(a['path'] for a in gone[:5]))
        return {'ok': False, 'results': report['results'], 'broken': 'The app was built, but its window would stay empty: the files of its page '
                'were not found (' + ', '.join(a['path'] for a in gone[:2]) + ').',
                'fix': 'If this is a React, Vue or similar project, choose the project folder itself. Otherwise check the paths in your page.'}
    if bad and 300 <= (bad[0].get('status') or 0) < 400:
        job.log(f'WARNING: self-test: the start page goes on to another address: {bad}')
        return {'ok': False, 'results': report['results'], 'text': 'Built and it starts. Its first page sends people on to another address, which was not '
                'tested. Open the app once yourself.'}
    if bad or gone:
        names = ', '.join(a['path'] for a in gone[:3])
        job.log(f'WARNING: self-test: {bad or "files not found: " + names}')
        return {'ok': False, 'results': report['results'], 'text': f'Built, but your page asks for files that do not exist: {names}. Open the app and '
                'check it.' if gone else f'Built, but the start page answered with error {bad[0].get("status")}. If it needs a database or another '
                'server, that must be running on the other PC too.' + (f' The site says: {report["serverSays"]}' if report.get('serverSays') else '')}
    job.log('Self-test passed: the EXE serves your app.')
    return {'ok': True, 'results': report['results'], 'text': 'Tested: the program starts and serves your app.'}
