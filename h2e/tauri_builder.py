"""Tauri desktop apps (a React/web front end in src/ plus a Rust back end in src-tauri/).

Packing only the web files would drop the back end, so these projects are built with the project's own
Tauri CLI, in a private copy of the project (h2e/source_copy.py) that keeps the compiled Rust cache. Only what the app compiles
in is shipped: the built front end, the Rust program and the files listed in bundle.resources.
"""
import base64
import glob
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile

from h2e import iconfinder, jobs

NEVER_SHIPPED = 'not part of the app'
SKIP_SIZE = {'node_modules', 'target', '.git'}
BIG = 20 * 1024 * 1024


def _conf_path(folder):
    return os.path.join(folder, 'src-tauri', 'tauri.conf.json')


def uses_gnu():
    """Rust can also be set up with the GNU compiler, which needs no Visual Studio."""
    try:
        return 'host: x86_64-pc-windows-gnu' in subprocess.run(['rustc', '-vV'], capture_output=True, text=True, timeout=30,
                                                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return False


def is_tauri(folder):
    return os.path.isfile(_conf_path(folder))


def _conf(folder):
    with open(_conf_path(folder), encoding='utf-8-sig') as f:
        return json.load(f)


def _bundle(conf):
    """Tauri 2 keeps these at the top level, Tauri 1 under "tauri"."""
    return conf.get('bundle') or conf.get('tauri', {}).get('bundle') or {}


def _json(path):
    try:
        with open(path, encoding='utf-8-sig') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _read(path):
    try:
        with open(path, 'rb') as f:
            data = f.read()
    except OSError:
        return ''
    text = data.decode('utf-16' if data[:2] in (b'\xff\xfe', b'\xfe\xff') else 'utf-8', errors='replace')     # Visual Studio can save UTF-16
    return text.replace('\r\n', '\n').replace('\r', '\n')


def product(folder):
    """(name, version) of the app; a broken config still gives a usable name."""
    conf = _json(_conf_path(folder))
    package = conf.get('package', {})
    version = str(conf.get('version') or package.get('version') or '')
    if version.endswith('.json'):
        version = str(_json(os.path.join(folder, 'src-tauri', version)).get('version', ''))
    return conf.get('productName') or package.get('productName') or os.path.basename(folder), version


def _up(folder):
    """The folder and its parents, nearest first."""
    while True:
        yield folder
        parent = os.path.dirname(folder)
        if parent == folder:
            return
        folder = parent


def workspace_root(folder):
    """Where the dependencies are installed: the monorepo root, or the app folder itself."""
    for here in _up(os.path.abspath(folder)):
        if os.path.isfile(os.path.join(here, 'pnpm-workspace.yaml')) or _json(os.path.join(here, 'package.json')).get('workspaces'):
            return here
        if os.path.isdir(os.path.join(here, '.git')):
            break
    return os.path.abspath(folder)


def install_command(root):
    """The project's own package manager, so its lock file is respected."""
    declared = str(_json(os.path.join(root, 'package.json')).get('packageManager', ''))
    for name, lock in (('pnpm', 'pnpm-lock.yaml'), ('yarn', 'yarn.lock'), ('bun', 'bun.lockb'), ('bun', 'bun.lock')):
        if declared.startswith(name) or os.path.isfile(os.path.join(root, lock)):
            return [name, 'install'] if name == 'bun' or shutil.which(name) else ['corepack', name, 'install']
    return ['npm', 'install']


def missing_resources(folder):
    """Files the app says it installs beside itself that are not there (patterns are left to Tauri)."""
    resources = _bundle(_json(_conf_path(folder))).get('resources') or []
    base = os.path.join(folder, 'src-tauri')
    return [r for r in resources if not any(c in r for c in '*?[') and not os.path.exists(os.path.join(base, r))]


def beside_program(folder):
    """What a Tauri app expects next to its .exe: ``[(source, place)]``, by the same rules as Tauri itself.

    Resources keep their path (``..`` becomes ``_up_``); extra programs (externalBin) lose the target name they are stored with.
    """
    base, out = os.path.join(folder, 'src-tauri'), []
    plain = _bundle(_json(_conf_path(folder)))
    windows = _bundle(_json(os.path.join(base, 'tauri.windows.conf.json')))   # Tauri puts this one on top
    resources = windows.get('resources', plain.get('resources')) or []
    pairs = resources.items() if isinstance(resources, dict) else [(r, None) for r in resources]

    def keep(path):
        return '/'.join('_up_' if part == '..' else part for part in os.path.normpath(path).split(os.sep) if part != '.')

    for pattern, place in pairs:
        full = os.path.join(base, pattern)
        if os.path.isdir(full):
            for root, _dirs, files in os.walk(full):
                for name in files:
                    path = os.path.join(root, name)
                    out.append((path, keep(os.path.relpath(path, base)) if place is None else f'{place}/{os.path.relpath(path, full)}'))
        elif os.path.isfile(full):
            out.append((full, keep(pattern) if place is None else place if place.strip('./') else os.path.basename(full)))
        else:
            for path in sorted(p for p in glob.glob(full, recursive=True) if os.path.isfile(p)):
                out.append((path, keep(os.path.relpath(path, base)) if place is None else f'{place}/{os.path.basename(path)}'))
    for name in windows.get('externalBin', plain.get('externalBin')) or []:
        for path in glob.glob(glob.escape(os.path.join(base, name)) + '-*-windows-*.exe')[:1]:
            out.append((path, os.path.basename(name) + '.exe'))
    return [(source, os.path.normpath(place)) for source, place in out]


def front_end(folder):
    deps = {}
    pkg = _json(os.path.join(folder, 'package.json'))
    for key in ('dependencies', 'devDependencies'):
        deps.update(pkg.get(key, {}))
    for dep, label in (('next', 'Next.js'), ('nuxt', 'Nuxt'), ('@sveltejs/kit', 'SvelteKit'), ('svelte', 'Svelte'),
                       ('@angular/core', 'Angular'), ('solid-js', 'Solid'), ('vue', 'Vue'), ('react', 'React')):
        if dep in deps:
            return label
    return 'Web'


def hide_user_paths(env, folder, root):
    """Keep this PC's user name out of the shipped program, unless the project sets its own flags."""
    own = any('rustflags' in _read(os.path.join(here, '.cargo', name))
              for here in _up(folder) if here != os.path.expanduser('~') for name in ('config', 'config.toml'))
    home = os.path.expanduser('~')
    if not own and 'RUSTFLAGS' not in env:                    # the encoded form, because RUSTFLAGS breaks on a space in a path
        env.setdefault('CARGO_ENCODED_RUSTFLAGS', f'--remap-path-prefix={home}=~\x1f--remap-path-prefix={root}=src')
    trim = ' '.join(f'/d1trimfile:{p}\\' for p in dict.fromkeys((home, _short(home))) if ' ' not in p)
    env.setdefault('CFLAGS', trim)
    env.setdefault('CXXFLAGS', trim)


def mismatch_warning(log):
    """The project's Rust and JavaScript Tauri packages differ: say which, and what would line them up."""
    pairs = re.findall(r'^\s*(\S+) \(v([\d.]+)\) : (\S+) \(v([\d.]+)\)', log, re.M)
    wanted = dict.fromkeys(f'{js}@~{".".join(rust_v.split(".")[:2])}' for _, rust_v, js, _ in pairs)
    return ('Built although the Rust and JavaScript Tauri packages are on different versions. Test the app; '
            'if a feature fails, update: ' + ' '.join(wanted))


FAVICONS = ('public/favicon.png', 'public/favicon.ico', 'public/apple-touch-icon.png', 'favicon.png', 'favicon.ico',
            'public/logo.png')


def _picture(folder, names):
    """The first of ``names`` that opens as an image, as {relative, dataUri}."""
    for rel in names:
        path = os.path.normpath(os.path.join(folder, rel))
        if os.path.isfile(path):
            try:
                return {'relative': os.path.relpath(path, folder).replace('\\', '/'), 'dataUri': iconfinder._preview(path)}
            except Exception:  # noqa: BLE001 - not an image Pillow can read
                pass
    return None


def app_icon(folder):
    """The icon the app already builds with."""
    listed = _bundle(_json(_conf_path(folder))).get('icon') or []
    listed = sorted((n for n in listed if n.lower().endswith(('.png', '.ico'))), key=lambda n: ('128x128@2x' not in n, n))
    return _picture(folder, ['src-tauri/' + n for n in ['icons/icon.png'] + listed + ['icons/icon.ico']])


def clean_options(options):
    """Name, version, publisher and icon chosen for this build; raises ValueError when one cannot be used."""
    out = {k: str((options or {}).get(k) or '').strip() for k in ('name', 'version', 'publisher', 'iconData')}
    if out['name'] and (len(out['name']) > 60 or re.search(r'[\\/:*?"<>|]', out['name']) or not out['name'].strip('. ')):
        raise ValueError('The name cannot contain / \\ : * ? " < > | and is at most 60 characters.')
    if out['version'] and not re.fullmatch(r'\d+\.\d+\.\d+([-+][0-9A-Za-z.-]+)?', out['version']):
        raise ValueError('The version needs three numbers, like 1.0.0.')
    if len(out['publisher']) > 80:
        raise ValueError('The publisher name is at most 80 characters.')
    return out


def write_icon(data_uri, work):
    """The chosen picture as the .ico and .png files Tauri needs."""
    from PIL import Image
    try:
        raw = base64.b64decode(data_uri.split(',', 1)[1])
        with Image.open(io.BytesIO(raw)) as img:
            if img.format == 'ICO':
                img.size = max(img.info.get('sizes') or {img.size}, key=lambda size: size[0])
                img.load()
            picture = img.convert('RGBA')
    except Exception as exc:  # noqa: BLE001
        raise ValueError('The icon file could not be read. Use a PNG or ICO image.') from exc
    side = min(max(max(picture.size), 256), 512)
    picture.thumbnail((side, side), Image.LANCZOS)
    scale = side / max(picture.size)
    picture = picture.resize((round(picture.width * scale), round(picture.height * scale)), Image.LANCZOS)
    square = Image.new('RGBA', (side, side), (0, 0, 0, 0))
    square.paste(picture, ((side - picture.width) // 2, (side - picture.height) // 2))
    ico, png = os.path.join(work, 'icon.ico'), os.path.join(work, 'icon.png')
    square.save(ico, format='ICO', sizes=[(n, n) for n in (256, 128, 64, 48, 32, 16)])
    square.save(png, format='PNG')
    return ico, png


def tauri_cli(folder):
    """The project's own Tauri CLI, else a globally installed cargo-tauri."""
    npx = shutil.which('npx.cmd') or shutil.which('npx')
    local = any(os.path.isfile(os.path.join(here, 'node_modules', '.bin', 'tauri' + ('.cmd' if os.name == 'nt' else '')))
                for here in _up(folder))
    if npx and local:
        return [npx, 'tauri']
    return ['cargo', 'tauri'] if shutil.which('cargo-tauri') else []


def size(path):
    if os.path.isfile(path):
        return os.path.getsize(path)
    total = 0
    for root, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if d not in SKIP_SIZE]
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def license_file(folder):
    for name in ('LICENSE', 'LICENSE.txt', 'LICENSE.md', 'LICENCE', 'license.txt'):
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            return path
    return ''


def plan(folder):
    """What would be shipped, what the owner may leave out, and what never goes in."""
    bundle = _bundle(_conf(folder))
    app_name, version = product(folder)
    root = workspace_root(folder)
    problems = []
    if not shutil.which('cargo'):
        problems.append('Rust (cargo) is not installed.')
    missing = missing_resources(folder)
    if missing:
        problems.append('Files the app installs are missing: ' + ', '.join(missing) + '. Build or restore them first.')
    install = ''
    if os.path.isfile(os.path.join(folder, 'package.json')) and not os.path.isdir(os.path.join(root, 'node_modules')):
        install = ' '.join(install_command(root))
    public = os.path.join(folder, 'public')
    optional, dropped = [], []
    trims = ''
    for cfg in ('vite.config.ts', 'vite.config.js'):
        if os.path.isfile(os.path.join(folder, cfg)):
            with open(os.path.join(folder, cfg), encoding='utf-8', errors='replace') as f:
                trims = f.read()
    if os.path.isdir(public):
        for name in sorted(os.listdir(public)):
            path = os.path.join(public, name)
            # a file the project's own build deletes from its output never reaches the app
            if f'"{name}"' in trims:
                dropped.append('public/' + name)
                continue
            entries = [(name, path)]
            # one level deeper for large folders, so one heavy model can be left out on its own
            if os.path.isdir(path) and size(path) >= BIG:
                entries = [(f'{name}/{n}', os.path.join(path, n)) for n in sorted(os.listdir(path))]
            for rel, full in entries:
                optional.append({'path': 'public/' + rel, 'bytes': size(full)})
    never = [n for n in sorted(os.listdir(folder))
             if os.path.isdir(os.path.join(folder, n)) and n not in ('src', 'src-tauri', 'public', 'node_modules')]
    resources = bundle.get('resources', [])
    return {
        'name': app_name,
        'publisher': bundle.get('publisher', ''),
        'appIcon': app_icon(folder),
        'favicon': _picture(folder, FAVICONS),
        'version': version,
        'frontEnd': front_end(folder),
        'problems': problems,
        'install': install,
        'license': os.path.basename(license_file(folder)) or ('set in tauri.conf.json' if bundle.get('licenseFile') else ''),
        'ownBranding': bool(bundle.get('windows', {}).get('nsis')),
        'optional': sorted(optional, key=lambda e: -e['bytes']),
        'neverShipped': never,
        'droppedByBuild': dropped,
        'resources': list(resources),
    }


def _short(path):
    """The 8.3 form of a path (C compilers run by cmake see this one)."""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(512)
        return buf.value if ctypes.windll.kernel32.GetShortPathNameW(path, buf, 512) else path
    except Exception:
        return path


def safe_excludes(folder, excluded):
    """Only paths inside public/ may be moved aside."""
    root = os.path.realpath(os.path.join(folder, 'public'))
    out = []
    for rel in excluded or []:
        full = os.path.realpath(os.path.join(folder, str(rel)))
        if full != root and full.startswith(root + os.sep) and os.path.exists(full):
            out.append(full)
    return out


def brand_colour(folder, chosen=''):
    """The strongest saturated colour of the app icon, or None."""
    try:
        from PIL import Image
        for rel in ([chosen] if chosen else ['src-tauri/icons/icon.png', 'src-tauri/icons/128x128.png', 'public/logo.png']):
            path = os.path.join(folder, rel)
            if os.path.isfile(path):
                with Image.open(path) as img:
                    px = img.convert('RGBA').resize((48, 48)).getdata()
                    good = [(r, g, b) for r, g, b, a in px
                            if a > 200 and max(r, g, b) - min(r, g, b) > 60]
                if good:
                    keys = [(r // 32, g // 32, b // 32) for r, g, b in good]
                    top = max(set(keys), key=keys.count)
                    same = [c for c, k in zip(good, keys) if k == top]
                    return tuple(sum(c[i] for c in same) // len(same) for i in range(3))
    except Exception:
        pass
    return None


def _artwork(folder, work, chosen=''):
    """Installer header and side images: dark ground, the logo, a bar in the logo's colour."""
    colour = brand_colour(folder, chosen)
    icon = chosen or os.path.join(folder, 'src-tauri', 'icons', 'icon.png')
    if not colour or not os.path.isfile(icon):
        return {}
    from PIL import Image, ImageDraw
    out = {}
    with Image.open(icon) as src:
        logo = src.convert('RGBA')
    for key, size, side, pos, bar in (('sidebarImage', (164, 314), 96, (34, 56), (0, 306, 164, 314)),
                                      ('headerImage', (150, 57), 40, (102, 8), (0, 53, 150, 57))):
        img = Image.new('RGB', size, (14, 17, 24))
        small = logo.resize((side, side))
        img.paste(small, pos, small)
        ImageDraw.Draw(img).rectangle(bar, fill=colour)
        out[key] = os.path.join(work, key + '.bmp')
        img.save(out[key], 'BMP')
    return out


def build_config(folder, work, options=None):
    """Settings added on top of the project's own for this build; the project's files are not edited."""
    options = options or {}
    conf = _conf(folder)
    old = 'package' in conf or 'tauri' in conf  # Tauri 1 layout
    bundle = _bundle(conf)
    add, top, nsis = {}, {}, {}
    lic = license_file(folder)
    if lic and not bundle.get('licenseFile'):
        add['licenseFile'] = lic
    if options.get('publisher'):
        add['publisher'] = options['publisher']
    png = ''
    if options.get('iconData'):
        ico, png = write_icon(options['iconData'], work)
        add['icon'] = [png, ico]
        nsis['installerIcon'] = ico
    elif not bundle.get('windows', {}).get('nsis', {}).get('installerIcon'):
        # without this the Setup file gets the generic installer icon, not the app's
        own = os.path.join(folder, 'src-tauri', 'icons', 'icon.ico')
        if os.path.isfile(own):
            nsis['installerIcon'] = own
    if not bundle.get('windows', {}).get('nsis'):
        nsis.update(_artwork(folder, work, png))
    if nsis:
        add['windows'] = {'nsis': nsis}
    if options.get('name'):
        top['productName'] = options['name']
    if options.get('version'):
        top['version'] = options['version']
    out = {'package': top} if old and top else dict(top)
    if add:
        out.update({'tauri': {'bundle': add}} if old else {'bundle': add})
    return out


def expert_is_stale(source, compiled):
    """True when a MetaTrader .ex5 was compiled well before its .mq5 last changed.

    The half hour of slack covers a checkout or copy that writes the two files at slightly different times.
    """
    return os.path.getmtime(compiled) < os.path.getmtime(source) - 30 * 60


def _deliver_program(folder, log, options, raw, out_type, out_dir, work, warnings):
    """Portable .exe, app folder or MSI: the program itself plus the files it expects next to it."""
    from h2e import command_builder, source_builder
    from h2e.exe_build import safe_exe_name
    found = re.findall(r'Built application at:\s*(.+?\.exe)', re.sub(r'\x1b\[[0-9;]*m', '', log))
    if not found:                                                # older Tauri versions do not print it
        release = os.path.join(source_builder.cargo_metadata(os.path.join(folder, 'src-tauri'))['target_directory'], 'release')
        found = sorted(glob.glob(os.path.join(glob.escape(release), '*.exe')), key=os.path.getmtime)[-1:]
    if not found or not os.path.isfile(found[-1]):
        return {'success': False, 'error': 'The build finished but the program was not found.'}
    name, version = product(folder)
    name, version = options['name'] or name, options['version'] or version or '1.0.0'
    payload = os.path.join(work, 'app')
    os.makedirs(payload)
    program = shutil.copy2(found[-1], os.path.join(payload, safe_exe_name(name) + '.exe'))
    beside = beside_program(folder)
    loader = os.path.join(os.path.dirname(found[-1]), 'WebView2Loader.dll')
    if os.path.isfile(loader):                                   # only made by the GNU version of Rust
        beside.append((loader, 'WebView2Loader.dll'))
    for source, place in beside:
        target = os.path.join(payload, place)
        if not os.path.abspath(target).startswith(payload + os.sep):
            raise ValueError(f'The app installs a file outside its own folder ({place}). Choose Setup installer.')
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copy2(source, target)
    icons = (os.path.join(work, 'icon.ico'), os.path.join(folder, 'src-tauri', 'icons', 'icon.ico'))
    icon = next((i for i in icons if os.path.isfile(i)), None)
    os.makedirs(out_dir, exist_ok=True)
    try:
        result = command_builder._package(jobs.current_job() or command_builder._Printed(), payload, program, name, version,
                                          options['publisher'], icon, work, out_dir, out_type, source=raw.get('sourceFolder') or folder, options=raw)
    except (ValueError, RuntimeError, OSError) as exc:
        return {'success': False, 'error': str(exc)}
    result['warnings'] = warnings + result['warnings']
    print(f'App ready: {result["path"]}')
    return result


def build(folder, excluded=None, out_dir='', options=None):
    """Build the app and put it (with its SHA-256) in out_dir, replacing the old one.

    ``options['outputType']``: ``installer`` (Tauri's own Setup, the default), ``portable``, ``folder`` or ``msi``.
    """
    folder = os.path.abspath(folder)
    raw = dict(options or {})
    out_type = raw.get('outputType') or 'installer'
    if out_type == 'portable' and beside_program(folder):
        return {'success': False, 'error': 'This app needs files next to it, so it cannot be one portable .exe. Choose Application folder or Setup installer.'}
    if not shutil.which('cargo'):
        return {'success': False, 'error': 'A Tauri build needs Rust (cargo). Install it, then try again.'}
    try:
        options = clean_options(options)
    except ValueError as exc:
        return {'success': False, 'error': str(exc)}
    missing = missing_resources(folder)
    if missing:
        return {'success': False, 'error': 'Files the app installs are missing: ' + ', '.join(missing) + '.'}
    root = workspace_root(folder)
    manager = install_command(root)
    if os.path.isfile(os.path.join(folder, 'package.json')) and not os.path.isdir(os.path.join(root, 'node_modules')):
        exe = shutil.which(manager[0])
        if not exe:
            return {'success': False, 'error': f'This project needs {manager[0]}, which is not installed. Install Node.js first.'}
        print('Installing the project dependencies first...')
        if jobs.run([exe] + manager[1:], cwd=root, env={**os.environ, 'COREPACK_ENABLE_DOWNLOAD_PROMPT': '0'}).returncode != 0:
            return {'success': False, 'error': 'Installing the dependencies failed. The log shows the reason.'}
    cli = tauri_cli(folder)
    if not cli:
        return {'success': False, 'error': 'No Tauri CLI found. Add @tauri-apps/cli to the project, or run "cargo install tauri-cli".'}
    # a bridge compiled before its source was changed would downgrade the expert on the user's PC
    experts = os.path.join(folder, 'mt5', 'Experts')
    if os.path.isdir(experts):
        for name in os.listdir(experts):
            if name.endswith('.mq5'):
                ex5 = os.path.join(experts, name[:-4] + '.ex5')
                if os.path.isfile(ex5) and expert_is_stale(os.path.join(experts, name), ex5):
                    return {'success': False, 'error': f'{name[:-4]}.ex5 is older than {name}. Compile it in MetaEditor first.'}
    out_dir = out_dir or os.path.join(os.path.expanduser('~'), 'Downloads')
    work = tempfile.mkdtemp(prefix='h2e-tauri-')
    aside = []
    try:
        for i, full in enumerate(safe_excludes(folder, excluded)):
            hold = os.path.join(work, f'aside{i}')
            shutil.move(full, hold)
            aside.append((hold, full))
            print(f'Left out of this build: {os.path.relpath(full, folder)}')
        old = 'package' in _conf(folder) or 'tauri' in _conf(folder)           # Tauri 1
        bundles = ['--bundles', 'nsis'] if out_type == 'installer' else ['--bundles', 'none'] if old else ['--no-bundle']
        cmd = cli + ['build'] + bundles
        try:
            extra = build_config(folder, work, options)
        except ValueError as exc:
            return {'success': False, 'error': str(exc)}
        if extra:
            path = os.path.join(work, 'h2e.conf.json')
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(extra, f)
            cmd += ['--config', path]
        env = dict(os.environ)
        env['COREPACK_ENABLE_DOWNLOAD_PROMPT'] = '0'
        hide_user_paths(env, folder, root)
        # a project may call "pnpm" or "yarn" in its build step without having it on PATH
        corepack = shutil.which('corepack')
        if corepack and manager[0] == 'corepack':
            shims = os.path.join(work, 'shims')
            os.makedirs(shims)
            jobs.run([corepack, 'enable', '--install-directory', shims, manager[1]], env=env)
            env['PATH'] = shims + os.pathsep + env.get('PATH', '')
        print('A first build can take 15 minutes or more.')
        # a Cargo workspace builds into its own root, not into src-tauri
        from h2e.source_builder import cargo_metadata
        target = cargo_metadata(os.path.join(folder, 'src-tauri'))['target_directory']
        nsis = os.path.join(target, 'release', 'bundle', 'nsis')
        before = {n: os.path.getmtime(os.path.join(nsis, n)) for n in os.listdir(nsis)} if os.path.isdir(nsis) else {}
        res = jobs.run(cmd, cwd=folder, env=env)
        warnings = []
        if res.returncode != 0 and 'version mismatched Tauri packages' in res.stdout:
            warnings.append(mismatch_warning(res.stdout))
            print(warnings[0])
            print('Building anyway. Tauri prints the same list again, marked Error; that is expected here.')
            res = jobs.run(cmd + ['--ignore-version-mismatches'], cwd=folder, env=env)
        if res.returncode != 0:
            return {'success': False, 'error': 'The Tauri build failed. The log shows the reason.'}
        if out_type != 'installer':
            return _deliver_program(folder, res.stdout, options, raw, out_type, out_dir, work, warnings)
        made = [os.path.join(nsis, n) for n in os.listdir(nsis)
                if n.endswith('.exe') and os.path.getmtime(os.path.join(nsis, n)) != before.get(n)] if os.path.isdir(nsis) else []
        if not made:
            return {'success': False, 'error': 'The build finished but produced no new installer.'}
        setup = max(made, key=os.path.getmtime)
        product_name, version = product(folder)
        product_name, version = options['name'] or product_name, options['version'] or version
        name = f"{product_name.replace(' ', '-')}-{version or '1.0.0'}-setup.exe"
        os.makedirs(out_dir, exist_ok=True)
        dest = os.path.join(out_dir, name)
        shutil.copy2(setup, dest)
        digest = hashlib.sha256()
        with open(dest, 'rb') as f:
            for chunk in iter(lambda: f.read(1 << 20), b''):
                digest.update(chunk)
        with open(dest + '.sha256', 'w', newline='\n') as f:
            f.write(f'{digest.hexdigest()}  {name}\n')
        print(f'Installer ready: {dest}')
        return {'success': True, 'path': dest, 'folder': out_dir, 'bytes': os.path.getsize(dest), 'warnings': warnings}
    finally:
        for hold, full in aside:
            shutil.move(hold, full)
            print(f'Put back: {os.path.relpath(full, folder)}')
        shutil.rmtree(work, ignore_errors=True)
