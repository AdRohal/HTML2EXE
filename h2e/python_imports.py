"""Which packages does a Python program need? Read from its code, so a project without requirements.txt works too.

Only code the entry script can reach counts: another script in the same folder does not add its packages. Nothing is run.
Import names and package names differ (``import cv2`` is ``opencv-python``) and anyone can register a free name on PyPI, so only
well-known packages are chosen automatically; for any other name the person is asked.
"""
import ast
import os
import re
import sys

STDLIB = set(getattr(sys, 'stdlib_module_names', ())) | {'__future__', '__main__'}
PYTHON2 = {'Tkinter', 'tkMessageBox', 'tkFileDialog', 'ttk', 'urllib2', 'urlparse', 'ConfigParser', 'Queue', 'StringIO', 'cStringIO',
           'cPickle', 'httplib', 'HTMLParser', 'commands', '__builtin__', 'thread', 'SocketServer', 'BaseHTTPServer', 'cookielib', 'raw_input'}
# import name -> name on PyPI, where they differ
IMPORT_TO_PACKAGE = {
    'PIL': 'Pillow', 'cv2': 'opencv-python', 'yaml': 'PyYAML', 'sklearn': 'scikit-learn', 'bs4': 'beautifulsoup4',
    'dotenv': 'python-dotenv', 'serial': 'pyserial', 'Crypto': 'pycryptodome', 'Cryptodome': 'pycryptodomex', 'docx': 'python-docx',
    'pptx': 'python-pptx', 'dateutil': 'python-dateutil', 'jwt': 'PyJWT', 'git': 'GitPython', 'OpenSSL': 'pyOpenSSL', 'attr': 'attrs',
    'skimage': 'scikit-image', 'usb': 'pyusb', 'zmq': 'pyzmq', 'fitz': 'PyMuPDF', 'pymupdf': 'PyMuPDF', 'magic': 'python-magic', 'wx': 'wxPython',
    'telegram': 'python-telegram-bot', 'discord': 'discord.py', 'socketio': 'python-socketio', 'engineio': 'python-engineio',
    'flask_cors': 'Flask-Cors', 'flask_sqlalchemy': 'Flask-SQLAlchemy', 'flask_login': 'Flask-Login', 'flask_wtf': 'Flask-WTF',
    'flask_socketio': 'Flask-SocketIO', 'webview': 'pywebview', 'speech_recognition': 'SpeechRecognition', 'pyttsx3': 'pyttsx3',
    'MySQLdb': 'mysqlclient', 'mysql': 'mysql-connector-python', 'psycopg2': 'psycopg2-binary', 'bson': 'pymongo', 'ldap3': 'ldap3',
    'vlc': 'python-vlc', 'mpl_toolkits': 'matplotlib', 'pylab': 'matplotlib', 'OpenGL': 'PyOpenGL', 'Xlib': 'python-xlib', 'comtypes': 'comtypes',
    'nacl': 'PyNaCl', 'markdown': 'Markdown', 'slugify': 'python-slugify', 'Levenshtein': 'python-Levenshtein', 'pkg_resources': 'setuptools<81',
    'distutils': 'setuptools', 'moviepy': 'moviepy', 'pywinusb': 'pywinusb', 'multipart': 'python-multipart', 'jose': 'python-jose',
    'googleapiclient': 'google-api-python-client', 'google_auth_oauthlib': 'google-auth-oauthlib', 'youtube_dl': 'youtube-dl',
    'yt_dlp': 'yt-dlp', 'pystray': 'pystray', 'win10toast': 'win10toast', 'PyPDF2': 'PyPDF2', 'fpdf': 'fpdf2', 'gi': '', 'machine': '',
    'dearpygui': 'dearpygui', 'ruamel': 'ruamel.yaml', 'win32comext': 'pywin32', 'tksheet': 'tksheet', 'playsound': 'playsound==1.2.2', 'websocket': 'websocket-client', 'pdfminer': 'pdfminer.six',
    'python_multipart': 'python-multipart', 'freetype': 'freetype-py', 'fontTools': 'fonttools',
    'google.protobuf': 'protobuf', 'google.auth': 'google-auth', 'google.oauth2': 'google-auth', 'google.generativeai': 'google-generativeai',
    'google.genai': 'google-genai', 'google.cloud.storage': 'google-cloud-storage', 'google.cloud.firestore': 'google-cloud-firestore',
    'google.cloud.bigquery': 'google-cloud-bigquery', 'google.cloud.vision': 'google-cloud-vision',
    'azure.identity': 'azure-identity', 'azure.storage.blob': 'azure-storage-blob',
    **{name: 'pywin32' for name in ('win32com', 'win32api', 'win32gui', 'win32con', 'win32file', 'win32process', 'win32event', 'win32service',
                                    'win32serviceutil', 'win32clipboard', 'win32print', 'win32ui', 'win32security', 'win32pipe', 'win32pdh',
                                    'pythoncom', 'pywintypes', 'winerror', 'win32timezone', 'servicemanager', 'win32evtlog')},
}
# import name and package name are the same ("_" and "-" are equal on PyPI)
SAME_NAME = set('''
aiofiles aiohttp aiosqlite altair anthropic anyio apscheduler arcade arrow asyncpg attrs babel bcrypt bleach bokeh boto3 botocore bottle
cachetools cairosvg celery certifi chardet charset_normalizer cherrypy click cloudscraper colorama coloredlogs colorlog cryptography
ctkmessagebox customtkinter CTkMessagebox cycler darkdetect email_validator dash dask deepdiff diskcache distro django docopt duckdb ebooklib einops emoji
Eel eel et_xmlfile exifread ezdxf faker Faker falcon fastapi feedparser filelock flask flet folium fsspec
ftfy geopandas geopy gevent greenlet gradio gspread gtts gTTS gunicorn h5py html5lib httpx humanize idna imageio imageio_ffmpeg
imutils inquirer itsdangerous jinja2 joblib jsonschema keyboard kivy kivymd langdetect librosa litellm loguru lxml mako markupsafe
matplotlib mido mouse mpmath msgpack mss multidict mutagen mypy_extensions natsort networkx nltk numba numpy oauthlib ollama onnxruntime openai
openpyxl orjson packaging pandas paramiko passlib patsy pdf2image pdfkit pdfplumber peewee pendulum pexpect pillow_heif
pikepdf platformdirs plotly plyer polars pooch prettytable prompt_toolkit psutil psycopg pyarrow pyaudio pyautogui PyAudio PyInstaller
pycountry pydantic pydantic_settings pydub pyecharts pyfiglet pygame pygame_gui pygetwindow pyglet pygments pyinstaller pymongo pymsgbox pymysql pynput
pyodbc pyparsing pypdf pyperclip pyproj PyQt5 PyQt6 pyqtgraph pyscreeze PySide2 PySide6 PySimpleGUI pytesseract pytube pytz pywinauto
pywinstyles qrcode qtawesome qtpy rapidfuzz redis regex reportlab requests requests_oauthlib requests_toolbelt rich schedule scapy scipy
screeninfo seaborn selenium send2trash setproctitle shapely simplejson six sounddevice soundfile soupsieve sqlalchemy sqlmodel starlette
statsmodels streamlit sv_ttk svgwrite sympy tabulate tenacity termcolor textual tiktoken tinydb tkcalendar tkinterdnd2 tkinterweb toga toml tomli
tomli_w torch torchaudio torchvision tornado tqdm transformers trio ttkbootstrap ttkthemes tweepy twilio typer typing_extensions
tzdata tzlocal ujson undetected_chromedriver unidecode urllib3 uvicorn validators watchdog wcwidth webcolors webdriver_manager
websockets werkzeug win11toast winotify winsdk wordcloud wrapt xlrd xlsxwriter xlwings xlwt xmltodict yarl yfinance zstandard
pygetwindow pyscreeze pytweening mouseinfo pyrect pynvml GPUtil wmi pycaw tkintermapview hypothesis pytest
'''.split())
# packages another package only asks for when a certain part of it is used: nothing in the code names them
IMPLIED_BY_MODULE = {'fastapi.templating': 'jinja2', 'starlette.templating': 'jinja2', 'fastapi.testclient': 'httpx', 'starlette.testclient': 'httpx'}
IMPLIED_BY_NAME = {('fastapi', 'Form'): 'python_multipart', ('fastapi', 'File'): 'python_multipart', ('fastapi', 'UploadFile'): 'python_multipart',
                   ('fastapi.security', 'OAuth2PasswordRequestForm'): 'python_multipart', ('pydantic', 'EmailStr'): 'email_validator'}
IMPLIED_BY_PANDAS = {'to_excel': 'openpyxl', 'read_excel': 'openpyxl', 'ExcelWriter': 'openpyxl', 'ExcelFile': 'openpyxl', 'read_html': 'lxml',
                     'read_xml': 'lxml', 'to_xml': 'lxml', 'to_markdown': 'tabulate', 'to_parquet': 'pyarrow', 'read_parquet': 'pyarrow',
                     'to_feather': 'pyarrow', 'read_feather': 'pyarrow'}
LOADED_BY_NAME = re.compile(r'([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)(:[A-Za-z_][\w.]*)?')
ADD_REFERENCE = re.compile(r'AddReference\w*')
NAMESPACES = {'google', 'azure', 'ruamel'}
IMPORT_ERRORS = {'ImportError', 'ModuleNotFoundError', 'Exception', 'BaseException'}
PACKAGE_LINE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9,._-]+\])?\s*((==|>=|<=|~=|!=|<|>)\s*[A-Za-z0-9.*+!_-]+\s*(,\s*(?=[=<>~!])|$))*$')


def normal(name):
    """A package name as PyPI compares it."""
    return re.sub(r'[-_.]+', '-', re.split(r'[\[<>=!~; ]', name.strip())[0]).lower()


def package_for(module):
    """The well-known PyPI package behind ``import module``; '' when it is not known."""
    parts = module.split('.')
    for size in range(len(parts), 0, -1):
        name = '.'.join(parts[:size])
        if name in IMPORT_TO_PACKAGE:
            return IMPORT_TO_PACKAGE[name]
    return parts[0] if parts[0] in SAME_NAME else ''


def typed_packages(text):
    """Package names typed by a person, as pip requirements. ValueError for anything that is not a plain name with a version."""
    parts = [p.strip() for p in re.split(r'[;\n]|,(?!\s*[=<>~!])|\s+(?=[A-Za-z])', str(text or '')) if p.strip()]
    for part in parts:
        if not PACKAGE_LINE.match(part):
            raise ValueError(f'"{part}" is not a package name. Use names like requests or requests==2.32.0.')
    return parts


def _key(module):
    """What is looked up: the top-level name, or two levels for shared names such as ``google``."""
    parts = module.split('.')
    return '.'.join(parts[:2]) if parts[0] in NAMESPACES else parts[0]


def _catches_import_error(handler):
    kinds = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(kind is None or getattr(kind, 'id', getattr(kind, 'attr', '')) in IMPORT_ERRORS for kind in kinds)


def _found(tree):
    """``[(module, names, level, optional)]`` for every import that can run on Windows."""
    out = []

    def visit(node, optional):
        if isinstance(node, ast.Import):
            out.extend((alias.name, (), 0, optional) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            out.append((node.module or '', tuple(a.name for a in node.names), node.level, optional))
        elif isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str) \
                and getattr(node.func, 'attr', getattr(node.func, 'id', '')) in ('import_module', '__import__') \
                and re.fullmatch(r'[A-Za-z_][\w.]*', node.args[0].value):
            out.append((node.args[0].value, (), 0, True))
        if isinstance(node, ast.Try) and any(_catches_import_error(h) for h in node.handlers):
            before = len(out)
            for child in node.body:
                visit(child, True)
            if len(out) == before:                               # "try" around something else: its handler may import normally
                for handler in node.handlers:
                    visit(handler, optional)
            for child in node.orelse + node.finalbody:
                visit(child, optional)
            return
        if isinstance(node, ast.If):
            test = ast.unparse(node.test)
            if 'TYPE_CHECKING' in test:
                for child in node.orelse:
                    visit(child, optional)
                return
            optional = optional or bool(re.search(r'platform|os\.name|version_info', test))
        for child in ast.iter_child_nodes(node):
            visit(child, optional)

    visit(tree, False)
    return out


def _implied(tree):
    """Packages the used parts of FastAPI, pandas and others need, though the code never imports them."""
    found, pandas, attrs, engine = set(), False, set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and not node.level:
            found |= {IMPLIED_BY_MODULE[node.module]} if node.module in IMPLIED_BY_MODULE else set()
            found |= {IMPLIED_BY_NAME[node.module, a.name] for a in node.names if (node.module, a.name) in IMPLIED_BY_NAME}
            pandas = pandas or node.module == 'pandas'
            attrs |= {a.name for a in node.names} if node.module == 'pandas' else set()
        elif isinstance(node, ast.Import):
            found |= {IMPLIED_BY_MODULE[a.name] for a in node.names if a.name in IMPLIED_BY_MODULE}
            pandas = pandas or any(a.name == 'pandas' for a in node.names)
        elif isinstance(node, ast.Attribute):
            attrs.add(node.attr)
        elif isinstance(node, ast.keyword) and node.arg == 'engine' and isinstance(node.value, ast.Constant):
            engine.add(node.value.value)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.lower().endswith('.xls'):
            engine.add('xlrd')
    if pandas:
        found |= {IMPLIED_BY_PANDAS[a] for a in attrs if a in IMPLIED_BY_PANDAS} | engine & {'xlsxwriter', 'xlrd'}
    return found


def scan(folder, entry, walk, parse):
    """What the program starting at ``entry`` imports.

    ``{'required': {module: full names}, 'optional': {...}, 'paths': [folders], 'files': [reached scripts], 'named': [modules],
    'implied': [modules]}``. ``optional`` is imported inside try/except or only on some systems. ``paths`` are folders of the project the
    program adds to ``sys.path`` itself. ``named`` are modules of the project loaded by name (``uvicorn.run("main:app")``), ``implied`` other
    packages load by themselves.
    """
    files = set(walk(folder))
    folders = {''}
    for rel in files:
        while '/' in rel:
            rel = rel.rsplit('/', 1)[0]
            folders.add(rel)
    required, optional, paths, seen, todo, named, implied = {}, {}, [], set(), [entry.replace('\\', '/')], set(), set()
    dotnet = {'System', 'Microsoft'}                             # parts of Windows' .NET, reached through pythonnet: nothing to install

    def native(at):
        full = os.path.join(folder, os.path.dirname(at))
        return os.path.isdir(full) and any(n.split('.')[0] == os.path.basename(at) and n.endswith(('.pyd', '.pyw')) for n in os.listdir(full))

    def local(base, module, names):
        """The project files behind an import below ``base``; None when it is not there."""
        at = '/'.join(p for p in (base, module.replace('.', '/')) if p)
        first = '/'.join(p for p in (base, module.split('.')[0]) if p)
        if first + '.py' not in files and first not in folders and not native(first):
            return None
        hits, parts = [], module.split('.') if module else []
        for i in range(1, len(parts)):                           # every package on the way runs its __init__
            hits.append('/'.join(p for p in (base, *parts[:i], '__init__.py') if p))
        hits += [at + '.py', at + '/__init__.py' if at else '__init__.py']
        hits += [f'{at}/{n}.py'.lstrip('/') for n in names] + [f'{at}/{n}/__init__.py'.lstrip('/') for n in names]
        return [h for h in hits if h in files]

    while todo:
        script = todo.pop()
        if script in seen:
            continue
        seen.add(script)
        tree = parse(os.path.join(folder, script))
        if tree is None:
            continue
        here = script.rpartition('/')[0]
        implied |= _implied(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str) \
                    and ADD_REFERENCE.fullmatch(getattr(node.func, 'attr', '')):
                dotnet.add(re.split(r'[\\/]', node.args[0].value)[-1].split('.')[0])
            match = LOADED_BY_NAME.fullmatch(node.value) if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                and len(node.value) < 200 and ('.' in node.value or ':' in node.value) else None
            parts = match.group(1).split('.') if match else []
            for size in {len(parts), len(parts) - 1 if len(parts) > 2 and not match.group(2) else len(parts)} if parts else ():
                at = '/'.join(parts[:size])
                for base in dict.fromkeys([os.path.dirname(entry.replace('\\', '/')), '', *paths]):
                    hit = [f for f in (f'{base}/{at}.py'.lstrip('/'), f'{base}/{at}/__init__.py'.lstrip('/')) if f in files]
                    if hit:
                        todo += hit + [f for i in range(1, size) for f in [f'{base}/{"/".join(parts[:i])}/__init__.py'.lstrip('/')] if f in files]
                        named.add('.'.join(parts[:size]))
        for module, names, level, maybe in _found(tree):
            if level:
                base = '/'.join(here.split('/')[:len(here.split('/')) - level + 1]) if here else ''
                at = '/'.join(p for p in (base, module.replace('.', '/')) if p)
                options = [at + '.py', (at + '/__init__.py').lstrip('/'), *(f'{at}/{n}{end}'.lstrip('/') for n in names for end in ('.py', '/__init__.py'))]
                todo += [o for o in options if o in files]
                continue
            top = module.split('.')[0]
            if top in STDLIB:
                continue
            hit = None
            for base in dict.fromkeys([os.path.dirname(entry.replace('\\', '/')), '', here, *paths]):
                hit = local(base, module, names)
                if hit is not None:
                    if base == here and base not in ('', os.path.dirname(entry.replace('\\', '/'))) and base not in paths:
                        paths.append(base)
                    break
            if hit is None and not package_for(module):          # a folder the program puts on sys.path itself
                base = next((d for d in sorted(folders, key=lambda d: (d.count('/'), d)) if f'{d}/{top}.py'.lstrip('/') in files
                             or f'{d}/{top}/__init__.py'.lstrip('/') in files), None)
                if base is not None:
                    paths.append(base)
                    hit = local(base, module, names)
            if hit is not None:
                todo += hit
                continue
            (optional if maybe else required).setdefault(_key(module), set()).add(module)
    for name in implied:
        required.setdefault(name, set()).add(name)
    for key in [k for k in optional if k in required]:
        required[key] |= optional.pop(key)
    for name in dotnet:
        required.pop(name, None)
        optional.pop(name, None)
    return {'required': required, 'optional': optional, 'paths': paths, 'files': sorted(seen), 'named': sorted(named),
            'implied': sorted(implied)}


def plan(needs, requirement_names, importable=lambda name: False):
    """``{'add': [packages], 'unknown': [modules], 'python2': [...]}``: what the requirements file does not name."""
    listed = {normal(n) for n in requirement_names}
    add, unknown, old = [], [], []
    for key, names in sorted({**needs['optional'], **needs['required']}.items()):
        packages = {package_for(n) for n in names}
        if key in PYTHON2:
            old += [key] if key in needs['required'] else []
        elif '' in packages:
            if key in needs['required'] and normal(key) not in listed and not importable(key):
                unknown.append(key)
        else:
            add += [p for p in sorted(packages) if normal(p) not in listed and p not in add]
    return {'add': add, 'unknown': unknown, 'python2': old}


CHECK_VARIABLE = 'HTML2EXE_IMPORT_CHECK'


def check_source(modules):
    """A script packed in front of the program. It does nothing, unless the builder asks for a check: then it loads the packages,
    writes what went wrong to a file and ends before the program itself starts."""
    return ('def _h2e_check():\n    import os\n'
            f'    target = os.environ.get({CHECK_VARIABLE!r})\n    if not target:\n        return\n'
            '    import importlib, json\n    bad = {}\n'
            f'    for name in {sorted(modules)!r}:\n'
            '        try:\n            importlib.import_module(name)\n'
            '        except BaseException as exc:\n'
            "            bad[name] = [type(exc).__name__, str(exc), getattr(exc, 'name', None) or '']\n"
            "    with open(target, 'w', encoding='utf-8') as fh:\n        json.dump(bad, fh)\n    os._exit(0)\n\n\n"
            '_h2e_check()\ndel _h2e_check\n')


def modules_to_check(needs):
    """Full names worth loading. Parts of Kivy open a window as soon as they are loaded."""
    found = {**needs['optional'], **needs['required']}
    return sorted({name if key != 'kivy' else key for key, names in found.items() for name in names if key not in PYTHON2})
