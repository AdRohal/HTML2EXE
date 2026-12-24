"""Python script / project -> Windows program (portable .exe or installer) with PyInstaller.

``analyze(path)``  looks at a script or folder without changing anything: entry point candidates, GUI or console,
                   requirements, third-party packages and which of them this PC cannot import.
``convert(data)``  runs the whole build and returns ``(result_dict, http_status)``. It is meant to run inside a job:
                   output goes through ``print`` (live log) and every subprocess is streamed and cancellable.

What a build does, in order
---------------------------
1. analyse the project (entry point, imports, data files, requirements)
2. pick the Python to build with: a clean virtual environment with the project's own requirements installed
   (cached between builds, rebuilt only when the requirements change) or the builder's Python
3. write a PyInstaller spec (+ Windows version info, optional administrator manifest, icon)
4. run PyInstaller and scan its warnings for modules the program needs but could not find
5. portable output: ``Downloads\\<App>.exe`` (or a folder).  Installer output: ``<App>-Setup.exe`` (Inno Setup or the
   built-in installer), per user, with shortcuts and an Apps & features entry
6. register the project (so it shows up under Projects and can be rebuilt) and delete the bulky build folders
"""
import ast
import base64
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import uuid
import zlib

from . import dashboard, iconfinder, installer, jobs, python_imports, python_start, workspace
from .exe_build import python_for_pyinstaller
from .recipes import BuildError
from .security import is_safe_project_id, project_dir_for

try:
    from PIL import Image
    HAS_PILLOW = True
except ImportError:  # pragma: no cover - Pillow is in requirements.txt
    HAS_PILLOW = False

ENTRY_NAMES = ('main.py', 'app.py', 'run.py', '__main__.py')
DATA_EXTENSIONS = {'.json', '.yaml', '.yml', '.txt', '.config', '.conf', '.cfg', '.ini', '.xml',
                   '.csv', '.db', '.html', '.css', '.js', '.png', '.jpg', '.jpeg', '.gif', '.ico',
                   '.svg', '.md', '.sqlite', '.sqlite3', '.ttf', '.otf', '.wav', '.mp3',
                   '.qss', '.qml', '.qm', '.qrc', '.ui', '.kv', '.tcss', '.toml', '.webp', '.bmp', '.tif', '.tiff', '.cur', '.pkl', '.pickle',
                   '.joblib', '.npy', '.npz', '.parquet', '.h5', '.onnx', '.pt', '.pth', '.tflite', '.mp4', '.webm', '.avi', '.mov', '.ogg', '.flac',
                   '.m4a', '.mid', '.midi', '.woff', '.woff2', '.tsv', '.xlsx', '.xls', '.docx', '.pptx', '.pdf', '.jsonl', '.geojson', '.po', '.mo',
                   '.tmx', '.tsx', '.glsl', '.vert', '.frag', '.obj', '.mtl', '.glb', '.gltf', '.tcl', '.j2', '.tpl', '.sql', '.dat', '.bin', '.dll'}
SKIP_DIRS = {'venv', '.venv', 'env', '__pycache__', '.git', 'build', 'dist', 'node_modules',
             '.idea', '.vscode', '.mypy_cache', '.pytest_cache', '.tox', 'site-packages'}
NOT_DATA = re.compile(r'^(requirements.*\.txt|readme.*|license.*|changelog.*|\.gitignore)$', re.I)
MAX_PY_FILES = 1500
MAX_PY_SIZE = 8_000_000
NOT_PACKED_DIRS = SKIP_DIRS - {'build', 'dist', 'env'} | {'.svn', '.hg'}          # inside a folder of data
KEY_FILE = re.compile(r'(\.(pem|pfx|p12|key|kdbx)|^id_(rsa|ed25519|ecdsa))$', re.I)

# Modules PyInstaller often misses because they are loaded dynamically.
HIDDEN_IMPORT_CANDIDATES = (
    'webview', 'flask', 'django', 'requests', 'numpy', 'pandas', 'PIL', 'cv2', 'tkinter',
    'PyQt5', 'PyQt6', 'PySide6', 'pygame', 'sqlalchemy', 'sqlite3', 'cryptography',
    'matplotlib', 'scipy', 'sklearn',
)
# Programs that open windows of their own: no console is wanted.
GUI_LIBS = {'tkinter', 'customtkinter', 'ttkbootstrap', 'PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'wx', 'kivy',
            'pygame', 'webview', 'flet', 'dearpygui', 'toga', 'pyglet', 'arcade'}


# =============================================================================================== small helpers
def safe_exe_name(name):
    """A file-system safe EXE name ('..', slashes and odd characters removed)."""
    name = str(name or '').strip()
    plain = unicodedata.normalize('NFKD', name).encode('ascii', 'ignore').decode()                   # Zoé -> Zoe
    cleaned = re.sub(r'[^A-Za-z0-9_. -]+', '_', plain).strip(' ._')
    if not cleaned and any(c.isalnum() for c in name):         # a name in another alphabet: two apps must not become the same file
        return f'App-{zlib.crc32(name.encode("utf-8")):08x}'
    return cleaned or 'MyApp'


def _skip_dir(root, name):
    if name in SKIP_DIRS or name.startswith('.'):
        return True
    return os.path.isfile(os.path.join(root, name, 'pyvenv.cfg'))              # someone's virtual environment


def walk_py(folder, limit=MAX_PY_FILES):
    """Relative paths (posix) of the project's .py files; bounded, skipping environments and caches."""
    found = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not _skip_dir(root, d))
        for name in sorted(files):
            if name.endswith(('.py', '.pyw')):
                found.append(os.path.relpath(os.path.join(root, name), folder).replace(os.sep, '/'))
                if len(found) >= limit:
                    return found
    return found


def _parse(path):
    try:
        if os.path.getsize(path) > MAX_PY_SIZE:
            return None
        with open(path, 'rb') as fh:                             # bytes: Python itself then reads a byte order mark or "coding:" line
            return ast.parse(fh.read())
    except (SyntaxError, ValueError, OSError, RecursionError, MemoryError):
        return None


def mistakes(python, folder, files):
    """``[(file, line, message)]`` for scripts this Python cannot read. They are compiled, never run."""
    code = ('import sys, json, warnings\nwarnings.simplefilter("ignore")\nbad = []\nfor name in sys.argv[1:]:\n    try:\n'
            '        compile(open(name, "rb").read(), name, "exec")\n    except SyntaxError as e:\n        bad.append([name, e.lineno or 0, e.msg or ""])\n'
            '    except ValueError as e:\n        bad.append([name, 0, str(e)])\nprint("H2E" + json.dumps(bad))')
    if not files:
        return []
    res = subprocess.run([*python, '-c', code, *(os.path.join(folder, f) for f in files)], capture_output=True, text=True, encoding='utf-8',
                         errors='replace', timeout=120, cwd=tempfile.gettempdir(), creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                         env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
    line = next((x for x in res.stdout.splitlines() if x.startswith('H2E')), 'H2E[]')
    return [(os.path.relpath(name, folder).replace(os.sep, '/'), at, text) for name, at, text in json.loads(line[3:])]


def _mistake_words(found):
    name, line, text = found
    if "call to 'print'" in text or "call to 'exec'" in text:
        return f'{name} was written for Python 2, which no longer exists{f" (line {line})" if line else ""}.', 'It has to be updated to Python 3 first.'
    return f'{name} has a mistake{f" in line {line}" if line else ""}: {text}.', 'Correct it, then build again.'


def _imports(tree):
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name.split('.')[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module.split('.')[0])
    return found


def _has_main_guard(tree):
    for node in tree.body:
        if isinstance(node, ast.If) and isinstance(node.test, ast.Compare) and isinstance(node.test.left, ast.Name) \
                and node.test.left.id == '__name__':
            return True
    return False


def find_entry_point(folder):
    """The entry script (file name) and the list of .py files directly in ``folder``."""
    py_files = sorted(f for f in os.listdir(folder) if f.endswith(('.py', '.pyw')))
    for name in ENTRY_NAMES:
        if name in py_files:
            return name, py_files
    return (py_files[0] if py_files else None), py_files


def detect_imports(folder, py_files):
    """Top-level module names imported by the given scripts (via ``ast``)."""
    found = set()
    for name in py_files:
        tree = _parse(os.path.join(folder, name))
        if tree is not None:
            found |= _imports(tree)
    return found


def entry_candidates(folder, py_files, trees=None):
    """Possible entry scripts, best first: ``[(relative path, why)]``."""
    ranked = []
    for rel in py_files:
        tree = (trees or {}).get(rel) or _parse(os.path.join(folder, rel))
        guard = tree is not None and _has_main_guard(tree)
        base = os.path.basename(rel).replace('.pyw', '.py')
        score = 0
        reasons = []
        if base in ENTRY_NAMES:
            score += 60 - 10 * ENTRY_NAMES.index(base)
            reasons.append('standard name')
        if guard:
            score += 30
            reasons.append("has an if __name__ == '__main__' block")
        if '/' not in rel:
            score += 20
        else:
            score -= 5 * rel.count('/')
        if score > 0:
            ranked.append((score, rel, ', '.join(reasons) or 'top-level script'))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    return [(rel, why) for _score, rel, why in ranked[:12]]


DEFAULT_EXCLUDES = ('tests', 'test', '__tests__', 'node_modules')     # never bundled as data, whatever the project


def _packable(name):
    return not name.lower().startswith('.env') and not name.endswith(('.pyc', '.pyo')) and name not in ('.git', '.gitignore', '.DS_Store', 'Thumbs.db')


def _inside(folder):
    """``(folders, files, all of it?)`` below a folder of data, without secrets, repositories, environments and caches."""
    everything = True
    found = []
    for root, dirs, files in os.walk(folder):
        keep = [d for d in dirs if d not in NOT_PACKED_DIRS and not os.path.isfile(os.path.join(root, d, 'pyvenv.cfg'))]
        good = [f for f in files if _packable(f)]
        everything = everything and len(keep) == len(dirs) and len(good) == len(files)
        dirs[:] = sorted(keep)
        found += [os.path.relpath(os.path.join(root, f), folder) for f in sorted(good)]
    return found, everything


def hidden_files(folder, wanted):
    """Files such as ``.env`` or private keys anywhere in the project (relative names, a few are enough)."""
    found = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in NOT_PACKED_DIRS and not _skip_dir(root, d)]
        found += [os.path.relpath(os.path.join(root, f), folder).replace(os.sep, '/') for f in files if wanted(f)]
        if len(found) > 5:
            break
    return found[:5]


def find_data_entries(folder, exclude=(), only=None):
    """PyInstaller ``datas`` as (source, dest) pairs: root data files + folders with assets.

    ``exclude``: extra top-level file or folder names to leave out (case-insensitive), on top of ``DEFAULT_EXCLUDES``.
    ``only``: nothing but these names (a script in a personal folder). ``.env`` files are never in the list.
    """
    skip = {str(x).lower() for x in list(DEFAULT_EXCLUDES) + list(exclude or ())}
    entries = []
    for name in sorted(os.listdir(folder)):
        if name.lower() in skip or (only is not None and name not in only):
            continue
        full = os.path.join(folder, name)
        if os.path.isfile(full):
            if os.path.splitext(name)[1].lower() in DATA_EXTENSIONS and not NOT_DATA.match(name) \
                    and _packable(name):
                entries.append((full, '.'))
        elif not _skip_dir(folder, name):
            files, everything = _inside(full)
            if not any(not f.endswith(('.py', '.pyw')) for f in files):
                continue
            if everything:
                entries.append((full, name))
            else:
                entries += [(os.path.join(full, f), os.path.normpath(os.path.join(name, os.path.dirname(f))).replace(os.sep, '/')) for f in files]
    return entries


def _text(path):
    """A text file as Windows programs write it: PowerShell saves ``pip freeze > requirements.txt`` as UTF-16."""
    with open(path, 'rb') as fh:
        raw = fh.read()
    if raw[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return raw.decode('utf-16', 'replace')
    return raw.decode('utf-8-sig', 'replace')


def _requirement_lines(path, seen=()):
    """The lines of a requirements file, with the files it names by ``-r`` put in their place."""
    lines = []
    for raw in _text(path).splitlines():
        line = raw.split(' #')[0].strip()
        if not line or line.startswith('#'):
            continue
        more = re.match(r'^(-r|--requirement|-c|--constraint)[ =]*(.+)$', line)
        target = os.path.abspath(os.path.join(os.path.dirname(path), more.group(2).strip())) if more else ''
        if more and os.path.isfile(target):
            if more.group(1) in ('-c', '--constraint'):
                lines.append('-c "' + target.replace(os.sep, '/') + '"')
            elif target not in seen and len(seen) < 20:
                lines += _requirement_lines(target, (*seen, os.path.abspath(path), target))
            continue
        lines.append(line)
    return lines


def _poetry_line(name, value):
    """A dependency as Poetry writes it (``^1.2``) as a pip requirement; '' for one pip should not install."""
    if name.lower() == 'python':
        return ''
    extras = ''
    if isinstance(value, dict):
        if value.get('optional') or value.get('path'):
            return ''
        extras = f'[{",".join(value["extras"])}]' if value.get('extras') else ''
        if value.get('git'):
            return f'{name}{extras} @ git+{value["git"]}' + (f'@{value.get("rev") or value.get("tag") or value.get("branch")}' if
                                                             value.get('rev') or value.get('tag') or value.get('branch') else '')
        value = value.get('version', '*')
    value = str(value).strip()
    match = re.fullmatch(r'([\^~])\s*(\d+(?:\.\d+)*)', value)
    if match:
        nums = [int(n) for n in match.group(2).split('.')]
        at = min(1, len(nums) - 1) if match.group(1) == '~' else next((i for i, n in enumerate(nums) if n), len(nums) - 1)
        return f'{name}{extras}>={match.group(2)},<{".".join(str(n) for n in [*nums[:at], nums[at] + 1])}'
    if re.fullmatch(r'[\d.]+(\.\*)?', value):
        return f'{name}{extras}=={value}'
    return f'{name}{extras}{value}' if re.fullmatch(r'\s*[<>=!~][^|]*', value) else f'{name}{extras}'


def _setup_lines(folder):
    """``install_requires`` of setup.cfg or setup.py. setup.py is read, never run."""
    import configparser
    path = os.path.join(folder, 'setup.cfg')
    if os.path.isfile(path):
        config = configparser.ConfigParser(interpolation=None)
        try:
            config.read_string(_text(path))
            lines = [x.strip() for x in config.get('options', 'install_requires', fallback='').splitlines() if x.strip() and not x.strip().startswith('#')]
            if lines:
                return 'setup.cfg', lines
        except configparser.Error:
            pass
    tree = _parse(os.path.join(folder, 'setup.py'))
    lists = {t.id: n.value for n in ast.walk(tree) if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)} if tree else {}
    for node in ast.walk(tree) if tree else ():
        if isinstance(node, ast.keyword) and node.arg == 'install_requires':
            value = lists.get(node.value.id) if isinstance(node.value, ast.Name) else node.value
            try:
                return 'setup.py', [str(x) for x in ast.literal_eval(value)]
            except (ValueError, TypeError, SyntaxError):
                return None, []
    return None, []


def parse_requirements(folder):
    """``{'file': name or None, 'packages': [names], 'lines': [pip requirement lines]}``."""
    result = {'file': None, 'packages': [], 'lines': []}
    path = os.path.join(folder, 'requirements.txt')
    lines = []
    if os.path.isfile(path):
        result['file'] = 'requirements.txt'
        lines = _requirement_lines(path)
    elif os.path.isfile(os.path.join(folder, 'pyproject.toml')) and sys.version_info >= (3, 11):
        import tomllib
        try:
            with open(os.path.join(folder, 'pyproject.toml'), 'rb') as fh:
                config = tomllib.load(fh)
            deps = (config.get('project') or {}).get('dependencies') or []
            poetry = ((config.get('tool') or {}).get('poetry') or {}).get('dependencies') or {}
            deps = deps or [x for x in (_poetry_line(n, v) for n, v in poetry.items()) if x]
        except (OSError, ValueError, AttributeError, TypeError):
            deps = []
        if deps:
            result['file'] = 'pyproject.toml'
            lines = [str(d) for d in deps]
    if not lines and not result['file']:
        result['file'], lines = _setup_lines(folder)
    result['lines'] = lines
    for line in lines:
        match = re.match(r'^([A-Za-z0-9][A-Za-z0-9_.-]*)', line)
        if match and not line.startswith(('-', '.', '/', 'http')):
            result['packages'].append(match.group(1))
    return result


def _importable(name):
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError, AttributeError):
        return False


# =================================================================================================== analysis
PYTHON2_WORDS = 'This program was written for Python 2, which no longer exists. It has to be updated to Python 3 first.'


class NotReady(RuntimeError):
    """The program would not start, so nothing is delivered. ``what`` is wrong, ``fix`` says what to do."""

    def __init__(self, what, fix):
        super().__init__(f'{what} {fix}')
        self.what, self.fix = what, fix


def _unknown_words(modules):
    many = len(modules) > 1
    return (f'Your code uses {", ".join(modules)}, and I do not know which package{"s" if many else ""} that is.',
            f'Write the package name{"s" if many else ""} in a requirements.txt file in your project, or in Build App under More settings, '
            '"Extra Python packages".')


def resolve_target(path):
    """``(project folder, entry hint or None)`` for a script or folder path; raises ValueError with a message."""
    path = os.path.abspath(str(path or ''))
    if not os.path.exists(path):
        raise FileNotFoundError(f'Python project path not found: {path}')
    if os.path.isfile(path):
        if not path.endswith(('.py', '.pyw')):
            raise ValueError('Pick a .py file or a folder that contains one.')
        return os.path.dirname(path), os.path.basename(path)
    return path, None


def _not_an_app(entry, trees):
    """Websites that only run through a command of their framework. ``(what, fix)`` or None."""
    names = {name for t in trees for module, _names, level, maybe in python_imports._found(t) if not level and not maybe for name in [module.split('.')[0]]}
    runs = {n.id if isinstance(n, ast.Name) else getattr(n, 'attr', '') for t in trees for n in ast.walk(t) if isinstance(n, (ast.Name, ast.Attribute))}
    if 'execute_from_command_line' in runs:
        return ('This is a Django website. It is started with commands such as "manage.py runserver", so an .exe made from it would only print a help text.',
                'Add a small script that starts the site itself (for example with the waitress package) and choose it as the start file.')
    if 'streamlit' in names and not runs & {'bootstrap', 'cli'}:
        return (f'{entry} is a Streamlit app. It only runs through the command "streamlit run", so an .exe made from it would close at once.',
                'HTML2EXE cannot build Streamlit apps yet.')
    return None


def folder_of_names(folder, entry, trees):
    """``(names, folder)``: files the code opens by a short name, and the folder of the project where they are found."""
    for base in dict.fromkeys(['', entry.rpartition('/')[0]]):
        def there(name, base=base):
            full = os.path.join(folder, base, name)
            top = (f'{base}/{name}' if base else name).split('/')[0]
            if _skip_dir(folder, top) or top.lower() in DEFAULT_EXCLUDES or not _packable(os.path.basename(name)) or name.endswith(('.py', '.pyw')):
                return ''
            return 'file' if os.path.isfile(full) else 'folder' if os.path.isdir(full) else ''
        names = python_start.short_names(trees, there)
        if names:
            return names, base
    return [], ''


def analyze(path, chosen=''):
    """Describe a Python project. Fast, bounded, changes nothing."""
    folder, hint = resolve_target(path)
    py_files = walk_py(folder)
    if not py_files:
        raise ValueError('No Python (.py) files found in the project folder. Please ensure your project has a '
                         'main.py, app.py, or other Python file.')
    trees = {rel: _parse(os.path.join(folder, rel)) for rel in py_files}
    candidates = entry_candidates(folder, py_files, trees)
    entry = chosen if chosen in py_files else hint if hint in py_files else (candidates[0][0] if candidates else py_files[0])
    needs = python_imports.scan(folder, entry, lambda _f: py_files, lambda p: trees.get(os.path.relpath(p, folder).replace(os.sep, '/')))
    reached = [trees[rel] for rel in needs['files'] if trees.get(rel) is not None]      # what the entry script reaches, not its neighbours
    found = [(module.split('.')[0], maybe) for t in reached for module, _n, level, maybe in python_imports._found(t) if not level]
    imports = {name for name, _maybe in found}
    asks, arguments = python_start.uses_input(reached), python_start.takes_arguments(reached)
    third_party = sorted({**needs['required'], **needs['optional']})
    sure = {name for name, maybe in found if not maybe}
    gui_libs = sorted(m for m in imports if m in GUI_LIBS and (m in sure or not (asks or arguments)))
    window = (bool(gui_libs) and not asks) or entry.endswith('.pyw')           # a hidden console cannot ask anything
    short, start = folder_of_names(folder, entry, reached)
    reqs = parse_requirements(folder)
    wanted = python_imports.plan(needs, reqs['packages'], _importable)
    missing = [] if reqs['file'] else wanted['unknown']          # a listed package may well have another import name
    data = find_data_entries(folder)
    warnings = []
    stop = _not_an_app(entry, reached)
    if stop:
        warnings.append(' '.join(stop))
    unread = [rel for rel in needs['files'] if trees.get(rel) is None]
    try:
        for bad in mistakes(python_for_pyinstaller(), folder, unread) if unread else []:
            warnings.append(' '.join(_mistake_words(bad)))
    except BuildError:                                           # no Python yet: the page offers it, the build looks again
        pass
    if missing:
        what, fix = _unknown_words(missing)
        warnings.append(f'{what} {fix}')
    if wanted['python2']:
        warnings.append(PYTHON2_WORDS)
    env = hidden_files(folder, lambda n: n.lower() == '.env' or n.lower().startswith('.env.') and not n.lower().endswith(('.example', '.sample', '.template')))
    if env:
        warnings.append(f'{env[0]} is not packed, because anyone could read it inside the app. '
                        + ('Without it, the program has to get these values in another way.' if '/' in env[0] else
                           'Put a .env file next to the finished app if it needs one.'))
    keys = hidden_files(folder, KEY_FILE.search)
    if keys:
        warnings.append(f'{", ".join(keys[:3])} looks like a private key. It would be packed and anyone who gets the app could read it.')
    if short:
        warnings.append(f'Your code opens {", ".join(short[:3])} by a short name' + (
            ', but it also takes file names from the command line, so it starts in the folder it is called from and may not find its own files. '
            'Join such names to the folder of __file__, or change "Start in".' if arguments else
            '. So the app starts in a folder of its own with your files. Files it saves by a short name land there too, in %LOCALAPPDATA%\\H2E-<app>\\files.'))
    return {
        'success': True, 'folder': folder, 'folderName': os.path.basename(folder), 'entry': entry,
        'candidates': [{'file': rel, 'why': why} for rel, why in candidates],
        'pyFiles': len(py_files), 'gui': window, 'shortNames': short, 'startFolder': start,
        'workDir': 'app' if short and not arguments else 'caller', 'stop': list(stop) if stop else None, 'guiLibs': gui_libs, 'thirdParty': third_party,
        'missing': missing, 'adds': wanted['add'], 'requirements': {'file': reqs['file'], 'packages': reqs['packages']},
        'dataItems': len(data), 'warnings': warnings, 'python': sys.version.split()[0],
        'projectType': 'Python (window app)' if window else 'Python (command-line)',
    }


# ================================================================================================ build pieces
def _prepare_icon(icon_data, build_dir, exe_name):
    """Write the data-URI icon to disk (PNG -> ICO when Pillow is available)."""
    if not icon_data or not icon_data.startswith('data:') or ',' not in icon_data:
        return None
    header, payload = icon_data.split(',', 1)
    try:
        binary = base64.b64decode(payload)
    except ValueError:
        print('Warning: icon data was not valid base64 - building without an icon')
        return None
    ext = 'png' if 'png' in header else 'ico'
    raw = os.path.join(build_dir, f'temp_icon.{ext}')
    with open(raw, 'wb') as fh:
        fh.write(binary)
    if ext != 'png':
        return raw
    if not HAS_PILLOW:
        print('Warning: Pillow is not installed - PNG icons cannot be converted to ICO')
        return None
    ico = os.path.join(build_dir, f'{exe_name}.ico')
    try:
        img = Image.open(raw).convert('RGBA')
        img.save(ico, format='ICO', sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
        os.remove(raw)
        return ico
    except Exception as exc:  # noqa: BLE001
        print(f'Warning: icon conversion failed ({exc}) - building without an icon')
        return None


def version_info_text(name, version, publisher, exe_name):
    """PyInstaller ``--version-file`` text: what Windows shows in the file's Details tab."""
    nums = [int(x) for x in (installer.normalize_version(version).split('.') + ['0', '0', '0', '0'])[:4]]
    ver = '.'.join(str(n) for n in nums)
    strings = [('CompanyName', installer.clean_publisher(publisher)), ('FileDescription', name),
               ('FileVersion', ver), ('InternalName', exe_name), ('OriginalFilename', exe_name + '.exe'),
               ('ProductName', name), ('ProductVersion', ver)]
    body = ', '.join(f'StringStruct({k!r}, {v!r})' for k, v in strings)
    return (f"VSVersionInfo(\n  ffi=FixedFileInfo(filevers={tuple(nums)!r}, prodvers={tuple(nums)!r}, mask=0x3f, flags=0x0,"
            f" OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),\n  kids=[\n    StringFileInfo([StringTable('040904B0', "
            f"[{body}])]),\n    VarFileInfo([VarStruct('Translation', [1033, 1200])])\n  ]\n)\n")


# Runs inside the spec. A package that opens its own data files (fonts, templates, lists) fails later, in the middle of its work, when
# they are not packed. PyInstaller has hooks for the best known packages; this covers the others.
DATA_HELPER = '''import importlib.util, os
from PyInstaller.utils.hooks import collect_data_files, collect_submodules


def own_files(package):
    for hooks in ('PyInstaller.hooks', '_pyinstaller_hooks_contrib.stdhooks'):
        spec = importlib.util.find_spec(hooks)
        for folder in (spec.submodule_search_locations or []) if spec else []:
            if os.path.isfile(os.path.join(folder, 'hook-' + package + '.py')):
                return [], []
    try:
        data = [(s, d) for s, d in collect_data_files(package, excludes=['**/tests/**', '**/test/**', '**/*.pyi', '**/py.typed'])]
        if not data:
            return [], []
        return data, collect_submodules(package, filter=lambda n: '.test' not in n, on_error='ignore')
    except Exception as exc:
        print('Data files of', package, 'could not be read:', exc)
        return [], []


'''


def build_spec(entry_path, project_dir, exe_name, datas, hidden_imports, console, icon, single_file, optimize,
               uac_admin=False, version_file=None, runtime_hooks=(),
               excluded_modules=(), extra_paths=(), check_script='', collect=(), packages=(), started=False):
    """Return the text of a PyInstaller .spec file (all values go through ``repr``).

    ``started``: ``check_script`` runs the program itself (:mod:`h2e.python_start`), so the program is packed as a module.
    """
    as_module = '' if not started else (
        f"mine = os.path.normcase(os.path.abspath({entry_path!r}))\n"
        "a.scripts = [s for s in a.scripts if os.path.normcase(os.path.abspath(s[1])) != mine]\n"
        f"a.pure.append(({python_start.ENTRY_MODULE!r}, {entry_path!r}, {'PYMODULE-2' if optimize else 'PYMODULE'!r}))\n")
    scripts = [check_script, entry_path] if check_script else [entry_path]
    everything = ''.join(f"for part, more in zip((datas, binaries, hidden), collect_all({name!r})):\n    part += more\n" for name in collect)
    common = (
        ("import os\n" if started else '') + ("from PyInstaller.utils.hooks import collect_all\n" if collect else '') + (DATA_HELPER if packages else '') +
        f"datas = {[(s, d) for s, d in datas]!r}\nbinaries = []\nhidden = {list(hidden_imports)!r}\n{everything}\n"
        + (f"for package in {sorted(packages)!r}:\n    found = own_files(package)\n    datas += found[0]\n    hidden += found[1]\n\n" if packages else '') +
       
        f"a = Analysis(\n    {scripts!r},\n    pathex={[project_dir, *extra_paths]!r},\n    binaries=binaries,\n"
        f"    datas=datas,\n    hiddenimports=hidden,\n"
        f"    hookspath=[],\n    hooksconfig={{}},\n    runtime_hooks={list(runtime_hooks)!r},\n    excludes={list(excluded_modules)!r},\n"
        f"    noarchive=False,\n    optimize={2 if optimize else -1},\n)\n{as_module}pyz = PYZ(a.pure)\n"
    )
    extras = ''
    if icon:
        extras += f"    icon={icon!r},\n"
    if version_file:
        extras += f"    version={version_file!r},\n"
    if uac_admin:
        extras += "    uac_admin=True,\n"
    if single_file:
        exe = (f"exe = EXE(\n    pyz,\n    a.scripts,\n    a.binaries,\n    a.datas,\n    [],\n"
               f"    name={exe_name!r},\n    debug=False,\n    strip=False,\n    upx=False,\n"
               f"    runtime_tmpdir=None,\n    console={bool(console)},\n{extras})\n")
    else:
        exe = (f"exe = EXE(\n    pyz,\n    a.scripts,\n    [],\n    exclude_binaries=True,\n"
               f"    name={exe_name!r},\n    debug=False,\n    strip=False,\n    upx=False,\n"
               f"    console={bool(console)},\n{extras})\n"
               f"coll = COLLECT(\n    exe,\n    a.binaries,\n    a.datas,\n    strip=False,\n"
               f"    upx=False,\n    name={exe_name!r},\n)\n")
    return "# -*- mode: python ; coding: utf-8 -*-\n\n" + common + "\n" + exe


def uninstall_hook_source(title, app_key):
    """PyInstaller runtime hook: lets an installed program remove itself (``App.exe --uninstall``).

    It only acts when it runs from the folder Windows has registered for the app; anywhere else the program's own
    command line is left alone.
    """
    from .winshell import SNIPPET, UNINSTALL_SNIPPET
    config = json.dumps({'title': title, 'app_key': app_key, 'app_id': 'H2E-' + app_key, 'installer': True})
    return ("# Generated by HTML2EXE (runtime hook)\n"
            f"import json as _json\nCONFIG = _json.loads({config!r})\n\n\n"
            "def fatal(message):\n"
            "    try:\n        import ctypes\n        ctypes.windll.user32.MessageBoxW(0, message, CONFIG['title'], 0x10)\n"
            "    except Exception:\n        pass\n\n"
            + SNIPPET + UNINSTALL_SNIPPET +
            "\n\nif '--uninstall' in sys.argv[1:]:\n"
            "    _where = _registered_location()\n"
            "    if _where and os.path.normcase(os.path.abspath(_where)) == os.path.normcase(os.path.dirname(os.path.abspath(sys.executable))):\n"
            "        sys.exit(uninstall('--quiet' in sys.argv))\n")


def read_warnings(work_dir, exe_name, local_modules):
    """Top-level modules PyInstaller could not find that the project's own code imports."""
    path = os.path.join(work_dir, exe_name, f'warn-{exe_name}.txt')
    missing = []
    try:
        with open(path, encoding='utf-8', errors='replace') as fh:
            for line in fh:
                match = re.match(r'^(?:missing|invalid) module named (\S+) - imported by (.*)$', line.strip())
                if not match or 'top-level' not in match.group(2):
                    continue
                name = match.group(1).strip("'")
                importers = [re.split(r'[\\/]', part.strip().split(' (')[0])[-1].strip("'") for part in match.group(2).split(',')]     # the start file by its path
                if '.' not in name and any(i.split('.')[0] in local_modules or i == '__main__' for i in importers) \
                        and name not in missing:
                    missing.append(name)
    except OSError:
        pass
    return missing[:10]


# ============================================================================================ environment
def _pyinstaller_version():
    try:
        from importlib.metadata import version
        return version('pyinstaller')
    except Exception:  # noqa: BLE001
        return ''


def _installs_itself(lines):
    """True when the requirements install code from this PC (the project itself, a folder beside it)."""
    return any(re.search(r'^\s*(-e\b|--editable\b|\.|file:)|@\s*file:', line) for line in lines)


def _install_requirements(job, pip, req_file, folder):
    """pip install -r. Lines such as ``-e .`` or ``-r more.txt`` need the project beside them, so those run in a private copy."""
    with open(req_file, encoding='utf-8', errors='replace') as fh:
        lines = fh.read().splitlines()
    if not any(line.lstrip().startswith('-') for line in lines) and not _installs_itself(lines):
        return job.run_cmd(pip + ['-r', req_file], cwd=os.path.dirname(req_file))
    from . import source_copy
    with source_copy.private_copy(folder) as copy:
        return job.run_cmd(pip + ['-r', req_file], cwd=copy)


def not_installed(python, modules):
    """Which of these modules this Python cannot find. It looks for them without running them."""
    if not modules:
        return []
    code = ('import sys, json, importlib.util as u\n'
            'def there(n):\n    try:\n        return u.find_spec(n) is not None\n    except Exception:\n        return n in sys.modules\n'
            'print("H2E" + json.dumps([n for n in sys.argv[1:] if not there(n)]))')
    res = subprocess.run([*python, '-c', code, *modules], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120,
                         cwd=tempfile.gettempdir(), creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    line = next((x for x in res.stdout.splitlines() if x.startswith('H2E')), None)
    if line is None:
        raise RuntimeError('Python could not be started: ' + (res.stderr or '').strip()[-300:])
    return json.loads(line[3:])


def _refuse_missing(needs, gone, fix=''):
    """Stop when the program would break without these modules."""
    must = [m for m in gone if m in needs['required']]
    if must:
        what, usual = _unknown_words(must)
        raise NotReady(f'Your code uses {", ".join(must)}, which is not installed.' if fix else what, fix or usual)


def _add_missing(job, py, pip, needs, wanted, work):
    """Install the well-known packages the code uses and nobody listed. Returns ``(packages, modules still missing)``."""
    gone = not_installed([py], wanted)
    names = {**needs['optional'], **needs['required']}

    def packages(modules):
        return sorted({p for m in modules for n in names[m] for p in [python_imports.package_for(n)] if p})
    must = packages(m for m in gone if m in needs['required'])
    maybe = [p for p in packages(m for m in gone if m in needs['optional']) if p not in must]
    _refuse_missing(needs, [m for m in gone if not packages([m])])     # before a long download
    if must:
        job.log('Adding the packages your code uses: ' + ', '.join(must))
        if job.run_cmd(pip + must, cwd=work) != 0:
            raise RuntimeError('A package your code uses could not be installed. The log shows the reason.')
    done = list(must)
    for package in maybe:                                        # the code can do without these
        job.log(f'Adding an optional package your code can use: {package}')
        if job.run_cmd(pip + [package], cwd=work) == 0:
            done.append(package)
    gone = not_installed([py], gone)
    _refuse_missing(needs, gone)
    return done, gone


def prepare_python(job, folder, cache_dir, reqs, isolated, needs=None, typed=()):
    """The Python command to build with. Returns ``(command list, info dict)``.

    ``needs`` is what the code imports (:func:`python_imports.scan`), ``typed`` are packages the person added. Raises
    :class:`NotReady` when the program would not start.

    With requirements or packages of its own (and ``isolated``) the project gets its own cached virtual environment holding exactly
    its requirements plus PyInstaller, so the program is built from the packages it really uses and not from
    whatever this PC's Python happens to have installed.
    """
    base = python_for_pyinstaller()
    needs = needs or {'required': {}, 'optional': {}}
    old = sorted(k for k in needs['required'] if k in python_imports.PYTHON2)
    if old:
        raise NotReady(PYTHON2_WORDS, f'It uses {", ".join(old)}.')
    wanted = sorted(k for k in {**needs['required'], **needs['optional']} if k not in python_imports.PYTHON2)
    reqs = {**reqs, 'lines': [*reqs['lines'], *typed], 'packages': [*reqs['packages'], *typed]}
    if not isolated or not reqs['lines']:
        gone = not_installed(base, wanted)
        known = [m for m in gone if any(python_imports.package_for(n) for n in {**needs['optional'], **needs['required']}[m])]
        if isolated:
            _refuse_missing(needs, [m for m in gone if m not in known])        # say so now, not after the downloads
        if not known or not isolated:
            _refuse_missing(needs, gone, 'Turn "Clean environment" on, then the build installs what is missing.' if not isolated else '')
            return base, {'isolated': False, 'packages': 0, 'added': [], 'left_out': gone}
    venv = os.path.join(cache_dir, 'venv')
    py = os.path.join(venv, 'Scripts', 'python.exe')
    stamp_path = os.path.join(venv, '.h2e-env-stamp')
    digest = hashlib.sha256()
    digest.update('\n'.join([*reqs['lines'], '|needs', *wanted]).encode('utf-8'))
    digest.update(f'|py{sys.version_info[:2]}|pyi{_pyinstaller_version()}'.encode())
    stamp = digest.hexdigest()
    try:
        with open(stamp_path, encoding='utf-8') as fh:
            current = fh.read().strip()
    except OSError:
        current = ''
    if os.path.isfile(py) and current == stamp and not _installs_itself(reqs['lines']):    # that code may have changed
        gone = not_installed([py], wanted)
        if not [m for m in gone if m in needs['required']]:
            job.log('Requirements unchanged - reusing the project environment')
            return [py], {'isolated': True, 'packages': len(reqs['packages']), 'added': _read_added(venv), 'left_out': gone}

    job.log('Creating a clean environment for the project (first time, or the requirements changed)...')
    shutil.rmtree(venv, ignore_errors=True)
    os.makedirs(cache_dir, exist_ok=True)
    if job.run_cmd(base + ['-m', 'venv', venv]) != 0 or not os.path.isfile(py):
        raise RuntimeError('Could not create the virtual environment. See the log for the reason.')
    pip = [py, '-m', 'pip', 'install', '--disable-pip-version-check', '--no-input']
    pyi = _pyinstaller_version()
    get = pip + [f'pyinstaller=={pyi}' if pyi else 'pyinstaller']
    if job.run_cmd(get, cwd=cache_dir) != 0 and job.run_cmd(get, cwd=cache_dir) != 0:      # a download can fail once
        raise RuntimeError('Could not install PyInstaller into the project environment (no internet?).')
    req_file = os.path.join(cache_dir, 'requirements.h2e.txt')
    with open(req_file, 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(reqs['lines']) + '\n')
    if reqs['lines']:
        job.log(f'Installing {len(reqs["packages"])} requirement(s)...')
    if reqs['lines'] and _install_requirements(job, pip, req_file, folder) != 0:
        shutil.rmtree(venv, ignore_errors=True)
        raise RuntimeError('pip could not install the project requirements. See the log above: a package may not '
                           'exist, may need a compiler, or there is no internet connection.')
    added, gone = _add_missing(job, py, pip, needs, wanted, cache_dir)
    with open(os.path.join(venv, ADDED_FILE), 'w', encoding='utf-8') as fh:
        json.dump(added, fh)
    with open(stamp_path, 'w', encoding='utf-8') as fh:
        fh.write(stamp)
    return [py], {'isolated': True, 'packages': len(reqs['packages']) + len(added), 'added': added, 'left_out': gone}


ADDED_FILE = 'h2e-added.json'


def _read_added(venv):
    try:
        with open(os.path.join(venv, ADDED_FILE), encoding='utf-8') as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return []


# ============================================================================================ does it start?
def check_imports(exe_path, work_dir):
    """Open the finished program in its check mode: it loads its packages and ends before the person's own code starts.

    Returns ``{module: [error, message, missing name]}`` or None when the check gave no answer.
    """
    answer = os.path.join(work_dir, 'import-check.json')
    if os.path.isfile(answer):
        os.remove(answer)
    env = {**os.environ, python_imports.CHECK_VARIABLE: answer, 'PYINSTALLER_RESET_ENVIRONMENT': '1',
           '__COMPAT_LAYER': 'RunAsInvoker'}                     # an app that asks for administrator rights must not ask now
    start = subprocess.STARTUPINFO()
    start.dwFlags |= subprocess.STARTF_USESHOWWINDOW             # hidden, should a package open a window
    proc = subprocess.Popen([exe_path], cwd=work_dir, env=env, startupinfo=start, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    end = time.time() + 180
    while proc.poll() is None and time.time() < end:
        job = jobs.current_job()
        if job and job.cancel_requested:
            break
        time.sleep(0.2)
    if proc.poll() is None:
        subprocess.run(['taskkill', '/F', '/T', '/PID', str(proc.pid)], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        proc.wait()
    try:
        with open(answer, encoding='utf-8') as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _deliver_program(built, dest):
    """Move a checked .exe to where the person wants it. The old one stays until the new one is complete."""
    part = dest + '.part'
    shutil.copy2(built, part)
    end = time.time() + 3
    while True:
        try:
            os.replace(part, dest)
            break
        except PermissionError:
            if time.time() >= end:
                os.remove(part)
                raise NotReady(f'The old version of {os.path.basename(dest)} is still open.', 'Close it, then build again.') from None
            time.sleep(0.2)
    os.remove(built)
    return dest


def _data_beside_modules(folder, entry, needs, package_base, exclude):
    """Data of ``src/app/data`` once more as ``app/data``: that is where a module of the finished program looks from its ``__file__``."""
    out = []
    bases = [package_base, *needs['paths']] if package_base else [entry.rpartition('/')[0], *needs['paths']]
    for base in dict.fromkeys(b for b in bases if b):
        inside = [f for f in needs['files'] if f.startswith(base + '/') and f != entry]
        trees = [t for t in (_parse(os.path.join(folder, f)) for f in inside) if t is not None]
        words = {getattr(n, 'id', getattr(n, 'attr', '')) for t in trees for n in ast.walk(t) if isinstance(n, (ast.Name, ast.Attribute))}
        if words & {'__file__', '__path__', 'get_data', 'files', 'Flask', 'Blueprint', 'PackageLoader'}:
            out += find_data_entries(os.path.join(folder, base), exclude)
    return out


# ================================================================================================== the build
def _fail(message, status=500):
    return {'error': message}, status


def convert(data):
    """Run the whole conversion. Returns ``(result, status)``."""
    job = jobs.current_job() or jobs.Job('python')
    name = str(data.get('exeName') or 'MyApp').strip() or 'MyApp'
    exe_name = safe_exe_name(name)
    out_type = data.get('outputType') or 'portable'
    as_installer = out_type in ('installer', 'msi')
    single_file = False if out_type == 'folder' else bool(data.get('singleFile', True))
    optimize = bool(data.get('optimize', False))
    uac_admin = bool(data.get('uacAdmin', False))
    isolated = data.get('isolated', True) is not False
    version = data.get('appVersion') or '1.0.0'
    publisher = data.get('publisher') or ''
    keep = bool(data.get('keepWorkFiles'))

    try:
        info = analyze(data.get('pythonPath', ''), str(data.get('entry') or '').replace('\\', '/'))
        typed = python_imports.typed_packages(data.get('extraPackages'))
    except FileNotFoundError as exc:
        return _fail(str(exc), 404)
    except ValueError as exc:
        return _fail(str(exc), 400)
    folder = info['folder']
    entry = str(data.get('entry') or info['entry']).replace('\\', '/')
    if info['stop']:
        what, fix = info['stop']
        return {**_fail(f'{what} {fix}')[0], 'explain': {'what': what, 'fix': fix, 'tool': None}}, 400
    if not os.path.isfile(os.path.join(folder, entry)) or '..' in entry.split('/'):
        return _fail(f'The entry script {entry} was not found in the project.', 400)
    gui = info['gui']
    hide_console = gui if data.get('hideConsole') is None else bool(data.get('hideConsole'))
    print(f'Python project: {folder}')
    print(f'Entry point: {entry}   |   {info["projectType"]}   |   console window: {"hidden" if hide_console else "shown"}')

    project_id = name if is_safe_project_id(name) else exe_name
    metadata_dir = project_dir_for(project_id)
    if metadata_dir is None:
        return _fail('The app name cannot contain any of: / \\ : * ? " < > |', 400)
    build_dir = os.path.join(metadata_dir, 'build')
    cache_dir = os.path.join(metadata_dir, 'cache')
    try:
        output_dir = workspace.resolve_output_dir(data.get('outputDir'), folder)
        if not single_file and not as_installer:
            workspace.check_app_folder(os.path.join(output_dir, exe_name), folder, (exe_name + '.exe', '_internal'))
    except ValueError as exc:
        return _fail(str(exc), 400)
    os.makedirs(build_dir, exist_ok=True)

    engine = 'builtin'
    if as_installer:
        try:
            engine = installer.resolve_engine('msi' if out_type == 'msi' else data.get('installerEngine') or 'auto')
        except RuntimeError as exc:
            return _fail(str(exc), 400)
        print(f'Installer engine: {installer.ENGINE_LABELS[engine]}')

    warnings_more = []
    try:
        reqs = parse_requirements(folder)
        needs = python_imports.scan(folder, entry, walk_py, _parse)
        wrong = mistakes(python_for_pyinstaller(), folder, [f for f in needs['files'] if _parse(os.path.join(folder, f)) is None])
        if wrong:
            raise NotReady(*_mistake_words(wrong[0]))
        os.makedirs(output_dir, exist_ok=True)
        py_cmd, env_info = prepare_python(job, folder, cache_dir, reqs, isolated, needs, typed)
        job.check_cancelled()

        imports = detect_imports(folder, needs['files'])
        hidden = [m for m in HIDDEN_IMPORT_CANDIDATES if m in imports]
        extra_hidden = data.get('hiddenImports') or []
        if isinstance(extra_hidden, str):
            extra_hidden = [x.strip() for x in re.split(r'[,\s]+', extra_hidden) if x.strip()]
        hidden += [m for m in extra_hidden if re.match(r'^[A-Za-z_][\w.]*$', m) and m not in hidden]
        tree = _parse(os.path.join(folder, entry))
        package, package_base = python_start.package_of(folder, entry, tree)
        own = needs['named'] + needs['implied']
        if package:                                              # "from . import x" in the start file is not followed by PyInstaller
            under = package_base + '/' if package_base else ''
            own += [re.sub(r'(/__init__)?\.pyw?$', '', f[len(under):]).replace('/', '.') for f in needs['files'] if f.startswith(under) and f != entry]
        hidden += [m for m in dict.fromkeys(own) if m not in hidden and m not in env_info['left_out']]
        for module in hidden:
            print(f'  Detected import: {module}')
        exclude, only = data.get('excludeData') or (), None
        from .backends.base import is_personal
        if is_personal(folder):                                  # the other files on a Desktop are private
            only = {n.split('/')[0] for n in info['shortNames']}
            warnings_more.append('This is a personal folder, so only the script and the files it names are packed. If something is missing, move '
                                 'the script and its files to a folder of their own.')
        datas = find_data_entries(folder, exclude, only)
        work_dir = data.get('workDir') if data.get('workDir') in ('app', 'caller') else info['workDir']
        files = sorted({d.split('/')[0] if d != '.' else os.path.basename(s) for s, d in datas}) if work_dir == 'app' else []
        datas += _data_beside_modules(folder, entry, needs, package_base, exclude) if only is None else []
        for rel in data.get('extraData') or ():
            full = os.path.join(folder, rel)
            if os.path.isfile(full) and '..' not in str(rel).replace(chr(92), '/').split('/'):
                datas.append((full, '.'))
        for src, dest in datas:
            print(f'  Bundling data: {os.path.basename(src)} -> {dest}')

        # icon: a new one from the page, or the one saved with the project
        icon_data = data.get('iconData', '')
        if not icon_data and data.get('autoIcon', True) is not False:
            icon_data, why = iconfinder.auto_icon_data(folder)
            print(f'No icon chosen - using the one found in your project: {why}' if icon_data
                  else 'No icon chosen and none found in the project - the program gets the default icon')
        icon = _prepare_icon(icon_data or '', build_dir, exe_name)
        saved = [os.path.join(metadata_dir, n) for n in ('icon.ico',) if os.path.isfile(os.path.join(metadata_dir, n))]
        if icon:
            shutil.copyfile(icon, os.path.join(metadata_dir, 'icon.ico'))
        elif saved and data.get('reuseIcon'):
            icon = saved[0]
            print('Using the icon saved with this project')

        version_file = os.path.join(build_dir, 'version-info.txt')
        with open(version_file, 'w', encoding='utf-8') as fh:
            fh.write(version_info_text(name, version, publisher, exe_name))
        hooks = []
        if as_installer and engine == 'builtin':
            hook = os.path.join(build_dir, 'h2e_uninstall_hook.py')
            with open(hook, 'w', encoding='utf-8') as fh:
                fh.write(uninstall_hook_source(name, exe_name))
            hooks.append(hook)

        spec_path = os.path.join(build_dir, f'{exe_name}.spec')
        to_check = [m for m in python_imports.modules_to_check(needs) if m.split('.')[0] not in {g.split('.')[0] for g in env_info['left_out']}]
        check_script = os.path.join(build_dir, 'h2e_start.py')
        with open(check_script, 'w', encoding='utf-8') as fh:
            fh.write(python_start.start_source(python_imports.check_source(to_check), entry, package, 'H2E-' + exe_name.replace(' ', '_'),
                                               uuid.uuid4().hex, files, info['startFolder'] if files else ''))
        paths = [os.path.join(folder, p) for p in [*needs['paths'], *([package_base] if package else [entry.rpartition('/')[0]])] if p]

        app_out = os.path.join(build_dir, 'dist')                # it goes to the chosen folder once it is checked
        os.makedirs(app_out, exist_ok=True)
        work = os.path.join(build_dir, 'work')
        cmd = py_cmd + ['-m', 'PyInstaller', f'--distpath={app_out}', f'--workpath={work}', '--noconfirm', '-y', spec_path]
        t0 = time.time()
        exe_path = (os.path.join(app_out, f'{exe_name}.exe') if single_file
                    else os.path.join(app_out, exe_name, f'{exe_name}.exe'))
        collect = []
        for attempt in (1, 2, 3):
            with open(spec_path, 'w', encoding='utf-8') as fh:
                fh.write(build_spec(os.path.join(folder, entry), folder, exe_name, datas, hidden, not hide_console,
                                    icon, single_file, optimize, uac_admin, version_file, hooks,
                                    data.get('excludeModules') or (), paths,
                                    check_script, collect, sorted({m.split('.')[0] for m in to_check} - python_imports.NAMESPACES), started=True))
            print(f'Spec file: {spec_path}')
            shutil.rmtree(work, ignore_errors=True)
            print('Running PyInstaller...')
            # reading a module must not leave a __pycache__ folder in the person's project
            result = jobs.run(cmd, cwd=build_dir, env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
            if result.returncode != 0:
                tail = '\n'.join((result.stdout or '').strip().splitlines()[-10:])
                return _fail(f'PyInstaller build failed:\n{tail}')
            if not os.path.isfile(exe_path):
                return _fail(f'The EXE was not created at {exe_path}. See the log for details.')
            job.check_cancelled()
            print('Verifying the new program: it loads its packages, your own code is not run...')
            broken = check_imports(exe_path, build_dir)
            job.check_cancelled()
            if not broken:
                break
            for module, (kind, text, _name) in broken.items():
                print(f'  {module} does not load in the program: {kind}: {text}')
            known = sorted({p for _k, _t, n in broken.values() if n for p in [python_imports.package_for(n)]
                            if p and not_installed(py_cmd, [n.split('.')[0]])}) if env_info['isolated'] else []
            if known and attempt < 3:                            # one package needs another it does not name itself
                print('Adding a package that is missing: ' + ', '.join(known))
                job.run_cmd([*py_cmd, '-m', 'pip', 'install', '--disable-pip-version-check', '--no-input', *known], cwd=cache_dir)
            # pack these packages completely: PyInstaller missed something they load or read while starting
            more = [m.split('.')[0] for m in broken if python_imports._key(m) == m.split('.')[0]]
            extra = [n for _k, _t, n in broken.values() if n and n not in hidden and re.match(r'^[A-Za-z_][\w.]*$', n)
                     and not not_installed(py_cmd, [n.split('.')[0]])]
            if attempt == 3 or not (set(more) - set(collect) or extra):
                break
            collect = sorted({*collect, *more})
            hidden += extra
            print('Building again with everything these packages contain...')
        must = [m for m in broken or {} if python_imports._key(m) in needs['required']]
        if must:
            kind, text, name_ = broken[must[0]]
            raise NotReady(f'The package {must[0].split(".")[0]} does not work inside the finished program ({kind}: {text[:160]}).',
                           'Nothing was delivered, because the app would not start.' + (f' Try adding {name_.split(".")[0]} to requirements.txt.' if name_ else ''))

        local_modules = {rel.split('/')[0][:-3] if '/' not in rel else rel.split('/')[0] for rel in walk_py(folder)}
        missing_modules = read_warnings(work, exe_name, local_modules)
        warnings = warnings_more + [w for w in info['warnings'] if 'I do not know which package' not in w]    # settled by now
        idle = sorted({*env_info['left_out'], *(m.split('.')[0] for m in broken or {})})
        if idle:
            warnings.append('Not in the app: ' + ', '.join(idle) + '. Your code can work without it, but a feature may be missing.')
        if broken is None:
            warnings.append('The program could not be checked automatically. Start it once before you share it.')
        missing_modules = [m for m in missing_modules if m not in idle]
        if missing_modules:
            warnings.append('PyInstaller could not find: ' + ', '.join(missing_modules)
                            + '. If the program needs them, add them to requirements.txt (or list them under hidden imports).')
        size_mb = (os.path.getsize(exe_path) if single_file
                   else workspace.folder_size(os.path.dirname(exe_path))) / (1024 * 1024)
        if not single_file and not as_installer:
            exe_path = os.path.join(workspace.deliver_app_folder(os.path.dirname(exe_path), os.path.join(output_dir, exe_name)),
                                    f'{exe_name}.exe')
        if single_file and not as_installer:
            exe_path = _deliver_program(exe_path, os.path.join(output_dir, f'{exe_name}.exe'))
        print(f'Program built in {time.time() - t0:.0f}s ({size_mb:.1f} MB): {exe_path}')

        final_path, final_name, final_mb = exe_path, f'{exe_name}.exe', size_mb
        installer_info = None
        if as_installer:
            payload_dir = None if single_file else os.path.dirname(exe_path)
            try:
                setup_path = installer.build_installer(job, build_dir, exe_path, exe_name, name, version, publisher, icon,
                                                       output_dir, engine, payload_dir, '--uninstall',
                                                       data.get('brand') or None, data.get('setupName') or None,
                                                       **installer.msi_options(data))
            except RuntimeError as exc:
                return _fail(str(exc))
            check = installer.self_test(setup_path, build_dir, job) if engine == 'builtin' else {'ok': True}
            final_path, final_name = setup_path, os.path.basename(setup_path)
            final_mb = os.path.getsize(setup_path) / (1024 * 1024)
            installer_info = {'engine': engine, 'verified': check['ok'], 'version': installer.normalize_version(version),
                              'publisher': installer.clean_publisher(publisher),
                              'silent': installer.silent_command(setup_path, engine)}
            print(f'Installer ready ({final_mb:.1f} MB): {setup_path}')

        _register_project(metadata_dir, name, folder, data, entry, info, hide_console, single_file, version, publisher)
        if not keep:
            workspace.clean_build_files(build_dir)
    except NotReady as exc:
        return {**_fail(str(exc))[0], 'explain': {'what': exc.what, 'fix': exc.fix, 'tool': None}}, 500
    except RuntimeError as exc:
        return _fail(str(exc))

    out_kind = out_type if as_installer else ('folder' if not single_file else 'portable')
    dashboard.record_build(metadata_dir, {'exePath': final_path, 'sizeMb': round(final_mb, 1),
                                          'kind': out_kind})
    print(f'BUILD SUCCESSFUL: {final_path} ({final_mb:.2f} MB)')
    where = os.path.dirname(final_path)
    return {'success': True, 'kind': out_kind,
            'message': f'Python build successful! The result is in {where}',
            'exePath': final_path, 'folder': where, 'exeName': final_name, 'size': f'{final_mb:.2f} MB', 'sizeMb': round(final_mb, 1),
            'appSizeMb': round(size_mb, 1), 'entry': entry, 'console': not hide_console, 'gui': gui,
            'isolated': env_info['isolated'], 'packages': env_info['packages'], 'warnings': warnings,
            'added': env_info['added'], 'checked': broken is not None, 'missingModules': missing_modules, 'installer': installer_info}, 200


def _register_project(metadata_dir, name, folder, data, entry, info, hide_console, single_file, version, publisher):
    """Save what is needed to rebuild: it shows up under Projects like a web project."""
    meta_path = os.path.join(metadata_dir, 'project.json')
    created = time.strftime('%Y-%m-%dT%H:%M:%S')
    try:
        with open(meta_path, encoding='utf-8') as fh:
            created = json.load(fh).get('created', created)
    except (OSError, ValueError):
        pass
    meta = {
        'name': name, 'kind': 'python', 'sourceFolder': folder, 'downloadFolder': '', 'pythonPath': str(data.get('pythonPath', '')),
        'entry': entry, 'version': installer.normalize_version(version), 'author': installer.clean_publisher(publisher),
        'description': '', 'created': created,
        'options': {'hideConsole': hide_console, 'singleFile': single_file, 'optimize': bool(data.get('optimize', False)),
                    'uacAdmin': bool(data.get('uacAdmin', False)), 'isolated': data.get('isolated', True) is not False,
                    'outputType': data['outputType'] if data.get('outputType') in ('installer', 'msi') else ('folder' if not single_file else 'portable'),
                    'outputDir': str(data.get('outputDir') or ''),
                    'workDir': data['workDir'] if data.get('workDir') in ('app', 'caller') else '',
                    'hiddenImports': data.get('hiddenImports') or '', 'extraPackages': data.get('extraPackages') or ''},
        'hasIcon': os.path.isfile(os.path.join(metadata_dir, 'icon.ico')),
        'analysis': {'framework': 'python', 'frameworkLabel': 'Python app', 'projectType': info['projectType'],
                     'support': 'supported', 'notes': [], 'frameworks': [], 'technologies': info['guiLibs']},
    }
    with open(meta_path, 'w', encoding='utf-8') as fh:
        json.dump(meta, fh, indent=2, ensure_ascii=False)
