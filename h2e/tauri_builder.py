"""Tauri desktop apps (a React/web front end in src/ plus a Rust back end in src-tauri/).

Packing only the web files would drop the back end, so these projects are built with the project's own
Tauri CLI, in the project folder (that also reuses the compiled Rust cache). Only what the app compiles
in is shipped: the built front end, the Rust program and the files listed in bundle.resources.
"""
import hashlib
import json
import os
import shutil
import tempfile

from h2e import jobs

NEVER_SHIPPED = 'not part of the app'
SKIP_SIZE = {'node_modules', 'target', '.git'}
BIG = 20 * 1024 * 1024


def _conf_path(folder):
    return os.path.join(folder, 'src-tauri', 'tauri.conf.json')


def is_tauri(folder):
    return os.path.isfile(_conf_path(folder))


def _conf(folder):
    with open(_conf_path(folder), encoding='utf-8') as f:
        return json.load(f)


def _size(path):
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
    conf = _conf(folder)
    bundle = conf.get('bundle', {})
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
            if os.path.isdir(path) and _size(path) >= BIG:
                entries = [(f'{name}/{n}', os.path.join(path, n)) for n in sorted(os.listdir(path))]
            for rel, full in entries:
                optional.append({'path': 'public/' + rel, 'bytes': _size(full)})
    never = [n for n in sorted(os.listdir(folder))
             if os.path.isdir(os.path.join(folder, n)) and n not in ('src', 'src-tauri', 'public', 'node_modules')]
    resources = bundle.get('resources', [])
    return {
        'name': conf.get('productName') or os.path.basename(folder),
        'version': conf.get('version', ''),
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


def brand_colour(folder):
    """The strongest saturated colour of the app icon, or None."""
    try:
        from PIL import Image
        for rel in ('src-tauri/icons/icon.png', 'src-tauri/icons/128x128.png', 'public/logo.png'):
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


def _artwork(folder, work):
    """Installer header and side images: dark ground, the logo, a bar in the logo's colour."""
    colour = brand_colour(folder)
    icon = os.path.join(folder, 'src-tauri', 'icons', 'icon.png')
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


def build_config(folder, work):
    """Settings added on top of the project's own; the project's installer choices always win."""
    bundle = _conf(folder).get('bundle', {})
    add = {}
    lic = license_file(folder)
    if lic and not bundle.get('licenseFile'):
        add['licenseFile'] = lic
    if not bundle.get('windows', {}).get('nsis'):
        art = _artwork(folder, work)
        if art:
            add['windows'] = {'nsis': art}
    return {'bundle': add} if add else {}


def build(folder, excluded=None, out_dir=''):
    """Build the NSIS installer and copy it (with its SHA-256) to out_dir, replacing the old one."""
    folder = os.path.abspath(folder)
    npx = shutil.which('npx.cmd') or shutil.which('npx')
    if not npx or not shutil.which('cargo'):
        return {'success': False, 'error': 'A Tauri build needs Node.js and Rust (cargo). Install both, then try again.'}
    if not os.path.isdir(os.path.join(folder, 'node_modules')):
        return {'success': False, 'error': 'Run "npm install" in the project first.'}
    # a bridge compiled before its source was changed would downgrade the expert on the user's PC
    experts = os.path.join(folder, 'mt5', 'Experts')
    if os.path.isdir(experts):
        for name in os.listdir(experts):
            if name.endswith('.mq5'):
                ex5 = os.path.join(experts, name[:-4] + '.ex5')
                if os.path.isfile(ex5) and os.path.getmtime(ex5) < os.path.getmtime(os.path.join(experts, name)) - 1800:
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
        cmd = [npx, 'tauri', 'build', '--bundles', 'nsis']
        extra = build_config(folder, work)
        if extra:
            path = os.path.join(work, 'h2e.conf.json')
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(extra, f)
            cmd += ['--config', path]
        env = dict(os.environ)
        home = os.path.expanduser('~')
        # keep this PC's user name out of the shipped program
        env.setdefault('RUSTFLAGS', f'--remap-path-prefix={home}=~ --remap-path-prefix={folder}=src')
        trim = ' '.join(f'/d1trimfile:{p}\\' for p in dict.fromkeys((home, _short(home))))
        env.setdefault('CFLAGS', trim)
        env.setdefault('CXXFLAGS', trim)
        print('$ npx tauri build (a first build can take 15 minutes or more)')
        nsis = os.path.join(folder, 'src-tauri', 'target', 'release', 'bundle', 'nsis')
        before = {n: os.path.getmtime(os.path.join(nsis, n)) for n in os.listdir(nsis)} if os.path.isdir(nsis) else {}
        res = jobs.run(cmd, cwd=folder, env=env)
        if res.returncode != 0:
            return {'success': False, 'error': 'The Tauri build failed. The log shows the reason.'}
        made = [os.path.join(nsis, n) for n in os.listdir(nsis)
                if n.endswith('.exe') and os.path.getmtime(os.path.join(nsis, n)) != before.get(n)] if os.path.isdir(nsis) else []
        if not made:
            return {'success': False, 'error': 'The build finished but produced no new installer.'}
        setup = max(made, key=os.path.getmtime)
        conf = _conf(folder)
        name = f"{conf.get('productName', 'App').replace(' ', '-')}-{conf.get('version', '1.0.0')}-setup.exe"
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
        return {'success': True, 'path': dest, 'folder': out_dir, 'bytes': os.path.getsize(dest)}
    finally:
        for hold, full in aside:
            shutil.move(hold, full)
            print(f'Put back: {os.path.relpath(full, folder)}')
        shutil.rmtree(work, ignore_errors=True)
