"""Source code of the generated desktop launcher (the ``main.py`` inside every EXE).

The launcher is kept as a template string so it can be (a) written next to a
build, (b) tested by running it with ``--selftest`` and (c) bundled into the
builder itself without extra data files.

Modes
-----
static : serve the bundled web build over a local HTTP server (with SPA and
         ``page.html`` fallbacks) and show it in a WebView2 window.
php    : start a bundled portable PHP built-in server (PHP / Laravel) and show
         it in the same kind of window.
node   : start a bundled Node.js server (Next.js standalone output with API routes), give it the
         secrets decrypted in memory, and show it in the same kind of window.
dotnet : the same for a published ASP.NET Core site. It runs in a folder of its own that stays, so databases and uploads are kept.
"""
import base64
import json

# Reading the encrypted settings of an app; shared with h2e/script_launcher.py.
# Needs CONFIG, BASE_DIR, base64, importlib, json and os in the program it is placed in.
ENV_SNIPPET = r'''
def _parse_env(text):
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:]
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key.strip():
            values[key.strip()] = value
    return values


def _bundled_env():
    """Decrypt the secrets bundled at build time. They only ever exist in memory and in the server's environment."""
    if not CONFIG.get("has_secrets"):
        return {}
    with open(os.path.join(BASE_DIR, "_secrets", "secrets.bin"), "rb") as fh:
        blob = fh.read()
    if blob[:4] != b"H2ES" or blob[4] != 1:
        raise ValueError("unknown format")
    share = base64.b64decode(CONFIG["secret_share"])
    other, nonce, ciphertext = blob[5:37], blob[37:49], blob[49:]
    key = bytes(a ^ b for a, b in zip(other, share))
    aead = importlib.import_module("cryptography.hazmat.primitives.ciphers.aead")
    aad = (CONFIG["app_id"] + ":" + CONFIG["build_id"]).encode("utf-8")
    try:
        data = aead.AESGCM(key).decrypt(nonce, ciphertext, aad)
    except Exception:
        raise ValueError("the data was modified or does not belong to this build")
    return json.loads(data.decode("utf-8"))


def _user_env(data_dir):
    """Optional .env the user keeps in the app's data folder; it overrides the bundled values."""
    path = os.path.join(data_dir, ".env")
    if CONFIG.get("user_env") and os.path.isfile(path):
        with open(path, "rb") as fh:
            data = fh.read()
        wide = data[:2] in (b"\xff\xfe", b"\xfe\xff")           # what ">" writes in PowerShell
        return _parse_env(data.decode("utf-16" if wide else "utf-8-sig", "replace").replace(chr(0), ""))
    return {}
'''

LAUNCHER_SOURCE = r'''
import atexit
import base64
import importlib
import json
import mimetypes
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
import re
import zlib
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, unquote, urljoin, urlsplit

CONFIG = json.loads(base64.b64decode("__CONFIG_B64__").decode("utf-8"))

if getattr(sys, "frozen", False):
    BASE_DIR = sys._MEIPASS
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

PROJECT_DIR = os.path.join(BASE_DIR, "_project")
if not os.path.isdir(PROJECT_DIR) and CONFIG.get("dev_project"):
    PROJECT_DIR = CONFIG["dev_project"]

_children = []


def _cleanup():
    for proc in _children:
        try:
            proc.terminate()
        except Exception:
            pass


atexit.register(_cleanup)


def find_free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def app_port():
    """The same port at every start: the browser keeps what an app saved (localStorage, logins) per address and port.

    A second window of the same app, or another program on that port, gets the next one of a fixed list.
    """
    if any(arg.startswith("--selftest-out=") for arg in sys.argv[1:]):
        return find_free_port()
    first = zlib.crc32(CONFIG.get("app_id", "H2EApp").encode("utf-8"))
    for n in range(8):
        port = 20000 + (first + n * 7919) % 25000           # below the range Windows hands out by itself
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return find_free_port()


def app_data_dir():
    root = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    path = os.path.join(root, CONFIG.get("app_id", "H2EApp"))
    os.makedirs(path, exist_ok=True)
    return path


# ---------------------------------------------------------------- the language of the person
WORDS = json.loads(base64.b64decode("__WORDS__").decode("utf-8"))       # {code: {"name": ..., "words": {...}}}
WINDOWS_LANGUAGES = __WINDOWS_LANGUAGES__
LANGUAGE = [""]


def language():
    """The one chosen on the setup screen, or else the one of Windows, or else English."""
    if not LANGUAGE[0]:
        try:
            with open(os.path.join(app_data_dir(), ".language"), encoding="ascii") as fh:
                LANGUAGE[0] = fh.read(8).strip()
        except (OSError, ValueError):
            pass
        if LANGUAGE[0] not in WORDS:
            try:
                import ctypes
                number = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            except Exception:
                number = 9
            LANGUAGE[0] = WINDOWS_LANGUAGES.get(number & 0x3FF, "en")
    return LANGUAGE[0]


def say(key, **values):
    text = WORDS[language()]["words"][key]
    for name, value in values.items():
        # in Arabic, a name in Latin letters must not mix up the order of the words around it
        text = text.replace("{%s}" % name, "\u2068%s\u2069" % value if language() == "ar" else str(value))
    return text


# ---------------------------------------------------------------- static mode
class StaticHandler(SimpleHTTPRequestHandler):
    extensions_map = dict(
        SimpleHTTPRequestHandler.extensions_map,
        **{
            ".js": "text/javascript",
            ".mjs": "text/javascript",
            ".css": "text/css",
            ".json": "application/json",
            ".wasm": "application/wasm",
            ".svg": "image/svg+xml",
            ".webmanifest": "application/manifest+json",
            ".map": "application/json",
        }
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=PROJECT_DIR, **kwargs)

    def log_message(self, format, *args):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")       # a newer version of the app must not show old files
        super().end_headers()

    def send_head(self):
        base = CONFIG.get("base") or ""                     # a site built for https://host/my-repo/
        if base and self.path.startswith(base):
            self.path = "/" + self.path[len(base):]
        home = "/" + quote(CONFIG.get("start") or "index.html")
        url_path = unquote(urlsplit(self.path).path)
        fs_path = self.translate_path(self.path)
        if not os.path.exists(fs_path):
            # /about  ->  about.html   (Next.js / Astro / Nuxt static exports)
            if os.path.isfile(fs_path + ".html"):
                self.path = url_path.rstrip("/") + ".html"
            # /any/client/route  ->  index.html   (React/Vue/Angular routers)
            elif "." not in url_path.rsplit("/", 1)[-1]:
                self.path = home
        elif os.path.isdir(fs_path) and not os.path.isfile(os.path.join(fs_path, "index.html")):
            self.path = home
        return super().send_head()


class LocalServer(ThreadingHTTPServer):
    request_queue_size = 128          # the default of 5 refuses files when a page loads many at once
    allow_reuse_address = False       # on Windows it would let two programs share one port


def start_static():
    port = app_port()
    server = LocalServer(("127.0.0.1", port), StaticHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return "http://127.0.0.1:%d%s" % (port, CONFIG.get("base") or "/"), server.shutdown


# ------------------------------------------------------------------- php mode
PRESERVE = ("storage", ".env", "database/database.sqlite")


def _php_ini(php_dir, data_dir):
    ext_dir = os.path.join(php_dir, "ext")
    wanted = ["curl", "fileinfo", "gd", "intl", "mbstring", "exif", "mysqli",
              "openssl", "pdo_mysql", "pdo_pgsql", "pdo_sqlite", "sqlite3", "zip", "sodium"]
    lines = [
        "extension_dir=\"%s\"" % ext_dir,
        "memory_limit=512M",
        "upload_max_filesize=64M",
        "post_max_size=64M",
        "date.timezone=UTC",
        "display_errors=Off",
        "log_errors=On",
        "error_log=\"%s\"" % os.path.join(data_dir, "php-error.log"),
    ]
    for name in wanted:
        if os.path.isfile(os.path.join(ext_dir, "php_%s.dll" % name)):
            lines.append("extension=%s" % name)
    path = os.path.join(data_dir, "php.ini")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return path


LARAVEL_DATABASE = "ConnectionStrings__Database"             # the name the setup screen saves it by


def _laravel_env(data_dir, app_dir):
    """The database of this app for Laravel: values given in memory win from the .env file in its folder."""
    env = dict(os.environ, PHP_CLI_SERVER_WORKERS="4")
    if not CONFIG.get("servers"):
        return env
    saved = "" if TESTING else site_settings(data_dir).get(LARAVEL_DATABASE) or ""     # a test of the builder never touches a real database
    if not saved:
        return dict(env, DB_CONNECTION="sqlite", DB_URL="", DB_DATABASE=os.path.join(app_dir, "database", "database.sqlite"))
    parts = connection_parts(saved)
    return dict(env, DB_URL="", DB_CONNECTION=CONFIG.get("laravel_driver") or "mysql", DB_HOST=parts.get("host", ""), DB_PORT=parts.get("port", ""),
                DB_DATABASE=parts.get("database", ""), DB_USERNAME=parts.get("user", ""), DB_PASSWORD=parts.get("password", ""))


def database_says(text):
    """What the database answered, out of the output or the log of a PHP site."""
    found = re.findall(r"SQLSTATE\[\w+\]:?\s*(?:\[\d+\]\s*)?(.+?)(?= \((?:Connection|SQL): |\r?\n|$)", text)
    return found[0].strip()[:300] if found else ""          # later ones are repeats inside the trace


def laravel_says(app_dir):
    logs = os.path.join(app_dir, "storage", "logs")
    try:
        newest = max((os.path.join(logs, n) for n in os.listdir(logs) if n.endswith(".log")), key=os.path.getmtime)
        with open(newest, "rb") as fh:
            fh.seek(max(0, os.path.getsize(newest) - 60000))
            text = fh.read().decode("utf-8", "replace")
        last = (re.findall(r"^\[[^\]\n]+\] \w+\.(?:ERROR|CRITICAL|EMERGENCY): .*", text, re.M) or [""])[-1]
        return database_says(last) or re.split(r" \(View: | \{\"", last.partition(": ")[2])[0].strip()[:300]
    except (OSError, ValueError):
        return ""


def _prepare_laravel(php, ini, app_dir, env=None):
    """Get its folder and its tables ready. Returns what the database said when that did not work."""
    env_path = os.path.join(app_dir, ".env")
    example = os.path.join(app_dir, ".env.example")
    if not os.path.isfile(env_path) and os.path.isfile(example):
        with open(example, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        for old, fresh in ((r"^APP_ENV=local\b.*$", "APP_ENV=production"), (r"^APP_DEBUG=true\b.*$", "APP_DEBUG=false")):
            text = re.sub(old, fresh, text, flags=re.M)     # people see a normal error page, not the code
        with open(env_path, "w", encoding="utf-8") as fh:
            fh.write(text)
    if not os.path.isfile(env_path) or not os.path.isfile(os.path.join(app_dir, "artisan")):
        return ""
    with open(env_path, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    if "APP_KEY=base64:" not in text:
        subprocess.run([php, "-c", ini, "artisan", "key:generate", "--force"], cwd=app_dir,
                       capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    db_dir = os.path.join(app_dir, "database")
    if os.path.isdir(db_dir):
        sqlite_file = os.path.join(db_dir, "database.sqlite")
        if not os.path.exists(sqlite_file):
            open(sqlite_file, "a").close()
    for sub in ("framework/cache", "framework/sessions", "framework/views", "logs"):
        os.makedirs(os.path.join(app_dir, "storage", sub), exist_ok=True)
    os.makedirs(os.path.join(app_dir, "bootstrap", "cache"), exist_ok=True)
    # Create / update the tables once per build and per database (sessions, cache, users ...)
    env = env or dict(os.environ)
    target = "|".join(env.get(k, "") for k in ("DB_CONNECTION", "DB_HOST", "DB_PORT", "DB_DATABASE")) if CONFIG.get("servers") else ""
    ready = CONFIG.get("build_id", "") + (" %08x" % zlib.crc32(target.encode("utf-8")) if target else "")
    stamp = os.path.join(app_dir, ".h2e-migrated")
    done = ""
    if os.path.isfile(stamp):
        with open(stamp, encoding="utf-8") as fh:
            done = fh.read().strip()
    if done != ready:
        made = subprocess.run([php, "-c", ini, "artisan", "migrate", "--force", "--no-ansi"], cwd=app_dir, env=env,
                              capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if made.returncode and CONFIG.get("servers"):       # tried again at the next start
            said = (made.stdout + made.stderr).decode("utf-8", "replace")
            return database_says(said) or " ".join(said.split())[:300] or say("first_page_error")
        if not os.path.exists(os.path.join(app_dir, "public", "storage")):          # uploaded files get an address
            subprocess.run([php, "-c", ini, "artisan", "storage:link"], cwd=app_dir,
                           capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        with open(stamp, "w", encoding="utf-8") as fh:
            fh.write(ready)
    return ""


def _php_settings(data_dir, app_dir):
    """The project's .env values, given to PHP in memory: getenv(), $_ENV and phpdotenv read them there."""
    if CONFIG.get("php_framework") == "laravel":
        return _laravel_env(data_dir, app_dir)              # Laravel reads the rest from the .env file in its own folder
    env = dict(os.environ, PHP_CLI_SERVER_WORKERS="4")
    env.update(_bundled_env())
    env.update(_user_env(data_dir))
    path = os.path.join(app_dir, ".env")
    if CONFIG.get("env_file") and not os.path.exists(path):  # phpdotenv stops when there is no file at all
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("# The settings of this app are given to it in memory when it starts.\n")
    return env


def start_php():
    global START_ERROR
    php_dir = os.path.join(BASE_DIR, "_php")
    php = os.path.join(php_dir, "php.exe")
    data_dir = app_data_dir()
    app_dir = os.path.join(data_dir, "app")
    _copy_site(PROJECT_DIR, app_dir, PRESERVE)
    ini = _php_ini(php_dir, data_dir)
    docroot = os.path.join(app_dir, CONFIG.get("php_docroot", "."))
    try:
        env = _php_settings(data_dir, app_dir)
    except Exception as exc:
        START_ERROR = START_WHY[0] = say("protected_settings", reason=exc)
        return "http://127.0.0.1:1/", (lambda: None)
    if CONFIG.get("php_framework") == "laravel":
        why = _prepare_laravel(php, ini, app_dir, env)
        if why:
            START_WHY[0] = why
            START_ERROR = say("could_not_start") + "\n\n" + why
            return "http://127.0.0.1:1/", (lambda: None)
    port = app_port()
    url = "http://127.0.0.1:%d/" % port
    if CLOSED:
        return url, (lambda: None)
    proc = subprocess.Popen(
        [php, "-c", ini, "-S", "127.0.0.1:%d" % port, "-t", docroot],
        cwd=app_dir, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    _children.append(proc)
    _tie(proc)
    wait_up(proc, port, url, os.path.join(data_dir, "php-error.log"), 60)
    if CONFIG.get("php_framework") == "laravel" and FIRST_ANSWER[0] >= 500:
        START_WHY[0] = laravel_says(app_dir)
    return url, proc.terminate


# ------------------------------------------------------------------ uninstall (installer builds)
__UNINSTALL__


# ------------------------------------------------------------------- node mode
TESTING = any(a.startswith("--selftest-out=") for a in sys.argv)
START_ERROR, START_WHY = "", [""]                           # the whole message, and only its reason
CLOSED = []                                                 # filled when the window is gone
FIRST_ANSWER = [200]
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _kill_tree(proc):
    try:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, creationflags=NOWIN)
    except Exception:
        pass


def ask(url, timeout):
    """Open an address of this PC: never through a proxy, and never on to another address."""
    from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

    class Stay(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if urlsplit(newurl)[:2] != urlsplit(url)[:2]:
                return None                                 # reported as the answer it is, such as 302
            return HTTPRedirectHandler.redirect_request(self, req, fp, code, msg, headers, newurl)
    return build_opener(ProxyHandler({}), Stay()).open(url, timeout=timeout)


def answers(address):
    try:
        ask(address, 30).close()
        return True
    except Exception as exc:
        code = getattr(exc, "code", None)
        FIRST_ANSWER[0] = code or 200
        slow = isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError)
        return bool(code) or slow                           # an error page, or a slow first page: the server is up


def wait_up(proc, port, url, log_path, limit, search=False):
    """Wait until the server answers. Returns its address; START_ERROR says why when it does not."""
    global START_ERROR
    begun = time.time()
    while time.time() - begun < limit and not CLOSED:
        if proc.poll() is not None:
            time.sleep(0.2)
            START_WHY[0] = server_says() or say("server_ended", code=proc.returncode)
            START_ERROR = "\n\n".join((say("could_not_start"), START_WHY[0], say("details", path=log_path)))
            return url
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.settimeout(1)
            ready = probe.connect_ex(("127.0.0.1", port)) == 0
        if ready and answers(url):
            return url
        if search and time.time() - begun > 4 and not ready:           # its code sets the address
            for other in _own_ports(proc.pid):
                address = "http://localhost:%d/" % other
                if answers(address):
                    return address
        time.sleep(0.1)
    if not CLOSED:
        START_WHY[0] = server_says() or say("server_silent")
        START_ERROR = "\n\n".join((say("could_not_start"), START_WHY[0], say("details", path=log_path)))
    return url


__ENV__
def start_node():
    global START_ERROR
    node = os.path.join(BASE_DIR, "_node", "node.exe")
    entry = os.path.join(PROJECT_DIR, CONFIG.get("node_entry") or "server.js")
    data_dir = app_data_dir()
    env = dict(os.environ)
    try:
        env.update(_bundled_env())
    except Exception as exc:
        START_ERROR = START_WHY[0] = say("protected_settings", reason=exc)
        return "http://127.0.0.1:1/", (lambda: None)
    env.update(_user_env(data_dir))
    port = app_port()
    url = "http://127.0.0.1:%d/" % port
    env.update({"PORT": str(port), "HOSTNAME": "127.0.0.1", "NODE_ENV": "production",
                "NEXT_TELEMETRY_DISABLED": "1"})
    log_path = os.path.join(data_dir, "server.log")
    mode = "wb" if os.path.isfile(log_path) and os.path.getsize(log_path) > 1000000 else "ab"
    log = open(log_path, mode)
    if CLOSED:
        return url, (lambda: None)
    proc = subprocess.Popen([node, entry], cwd=os.path.dirname(entry), env=env, stdout=log, stderr=log,
                            creationflags=NOWIN)
    _children.append(proc)
    _tie(proc)
    wait_up(proc, port, url, log_path, 60)
    return url, (lambda: _kill_tree(proc))


def _copy_site(src, dst, preserve=()):
    """Bring the site's folder up to date. What the site or the person changed or added there is kept."""
    legacy = os.path.isfile(os.path.join(dst, ".h2e-build"))   # a PHP app of an older HTML2EXE: no sums, so only its data is recognised
    note = os.path.join(dst, ".h2e-files.json")
    try:
        with open(note, encoding="utf-8") as fh:
            known = json.load(fh)
    except (OSError, ValueError):
        known = {}
    if known.get("build") == CONFIG.get("build_id"):
        return
    os.makedirs(dst, exist_ok=True)

    def crc(name):
        value = 0
        with open(name, "rb") as fh:
            for part in iter(lambda: fh.read(1 << 20), b""):
                value = zlib.crc32(part, value)
        return value
    old, half, new, todo = known.get("files") or {}, known.get("next") or {}, {}, []

    def mine(rel, target, have):
        """Did the site or the person write this file? A database can keep its newest rows in a file beside it."""
        for beside in (target + "-wal", target + "-journal"):
            if os.path.isfile(beside) and os.path.getsize(beside):
                return True
        if legacy and not known:
            return rel.lower().endswith((".db", ".sqlite", ".sqlite3", ".db3"))
        return have not in (old.get(rel), half.get(rel))
    try:
        with open(os.path.join(src, ".h2e-sums.json"), encoding="utf-8") as fh:
            sums = json.load(fh)
    except (OSError, ValueError):
        sums = {}
    for root, _dirs, files in os.walk(src):
        for name in files:
            full = os.path.join(root, name)
            rel = os.path.relpath(full, src)
            if rel == ".h2e-sums.json":
                continue
            target = os.path.join(dst, rel)
            new[rel] = sums[rel] if rel in sums else crc(full)
            if os.path.isfile(target):
                have = crc(target)
                program = rel.lower().endswith((".dll", ".exe", ".deps.json", ".runtimeconfig.json"))
                kept = any((rel.replace(os.sep, "/") + "/").startswith(p + "/") for p in preserve)
                if have == new[rel] or kept or (not program and mine(rel, target, have)):
                    continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            todo.append((full, target))

    def remember(**what):
        with open(note + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(what, fh)
        os.replace(note + ".tmp", note)

    def put(pair):                                          # never half a file, also when the PC goes off now
        shutil.copyfile(pair[0], pair[1] + ".h2e-tmp")
        os.replace(pair[1] + ".h2e-tmp", pair[1])
    if not legacy or known:
        remember(build="", files=old, next=new)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(put, todo))
    for rel, value in old.items():                          # files of an older version that are gone now
        target = os.path.join(dst, rel)
        kept = any((rel.replace(os.sep, "/") + "/").startswith(p + "/") for p in preserve)
        if rel not in new and not kept and os.path.isfile(target) and crc(target) == value and not mine(rel, target, value):
            os.remove(target)
    remember(build=CONFIG.get("build_id"), files=new)


def _tie(proc):
    """Let Windows end the server when this program ends in any way, also from Task Manager."""
    try:
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        limits = (ctypes.c_ubyte * 144)()                   # JOBOBJECT_EXTENDED_LIMIT_INFORMATION, 64 bit
        ctypes.c_uint32.from_buffer(limits, 16).value = 0x2000                 # KILL_ON_JOB_CLOSE
        _tie.job = k.CreateJobObjectW(None, None)
        k.SetInformationJobObject(_tie.job, 9, limits, 144)
        k.AssignProcessToJobObject(_tie.job, int(proc._handle))
    except Exception:
        pass


def _own_ports(pid):
    """The ports a program listens on, for a site that chooses its address itself."""
    try:
        text = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, errors="replace", creationflags=NOWIN).stdout
    except Exception:
        return []
    rows = [line.split() for line in text.splitlines()]
    return sorted({int(r[1].rsplit(":", 1)[1]) for r in rows if len(r) >= 5 and r[-1] == str(pid) and r[2].endswith(":0")})


SERVER_LOG = ["", 0]


def server_says():
    """The reason in the server's own words: the first line of its last exception."""
    try:
        with open(SERVER_LOG[0], "rb") as fh:
            fh.seek(SERVER_LOG[1])
            lines = fh.read(400000).decode("utf-8", "replace").splitlines()
    except (OSError, ValueError):
        return ""
    import re
    found = [m.groups() for m in (re.search(r"(?:^|\s|\()(?:[A-Z]\w*\.)+(\w*Exception)(?: \([^)]*\))?: (.+)", line) for line in lines) if m]
    clear = [text for kind, text in found if kind != "Win32Exception"] or [text for _kind, text in found]     # that one is only a number of Windows
    return clear[-1].strip()[:300] if clear else ""


def start_dotnet(testing=False):
    global START_ERROR
    data_dir = app_data_dir() if not testing else __import__("tempfile").mkdtemp(prefix="h2e-site-")
    site = os.path.join(data_dir, "site")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("ASPNETCORE_", "DOTNET_", "KESTREL__"))
           and k.upper() not in ("URLS", "HTTP_PORTS", "HTTPS_PORTS", "HTTPS_PORT")}
    try:
        _copy_site(PROJECT_DIR, site)
        env.update(site_settings(data_dir))
    except ValueError as exc:
        START_ERROR = START_WHY[0] = say("protected_settings", reason=exc)
        return "http://127.0.0.1:1/", (lambda: None)
    except OSError as exc:
        START_ERROR = START_WHY[0] = say("files_not_ready", reason=exc)
        return "http://127.0.0.1:1/", (lambda: None)
    port = app_port()
    url = "http://127.0.0.1:%d/" % port
    env.update({"ASPNETCORE_CONTENTROOT": site, "HTTPS_PORT": "-1", "AllowedHosts": "*"})        # -1: no jump to an https address nobody serves
    if CONFIG.get("own_address"):                           # instead of the addresses in its code
        env.update({"ASPNETCORE_URLS": url[:-1], "ASPNETCORE_PREFERHOSTINGURLS": "true"})
    else:                                                   # the only setting that also wins from UseUrls() and app.Run("http://...")
        env["Kestrel__Endpoints__H2E__Url"] = url[:-1]
    env.setdefault("ASPNETCORE_ENVIRONMENT", "Production")
    log_path = os.path.join(data_dir, "server.log")
    mode = "wb" if os.path.isfile(log_path) and os.path.getsize(log_path) > 1000000 else "ab"
    log = open(log_path, mode)
    log.seek(0, 2)
    SERVER_LOG[:] = [log_path, log.tell()]
    if CLOSED:
        return url, (lambda: None)
    proc = subprocess.Popen([os.path.join(site, CONFIG["dotnet_entry"])], cwd=site, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                            creationflags=NOWIN)
    _children.append(proc)
    _tie(proc)

    def stop():
        _kill_tree(proc)
        log.close()
        if testing:
            for _ in range(20):
                shutil.rmtree(data_dir, ignore_errors=True)
                if not os.path.exists(data_dir):
                    break
                time.sleep(0.2)

    return wait_up(proc, port, url, log_path, 90, search=True), stop


__SETUP__
WAIT_PAGE = """<!doctype html><html lang="__LANG__" dir="auto"><meta charset="utf-8"><style>
html{height:100%;color-scheme:light dark}body{margin:0;height:100%;display:grid;place-content:center;justify-items:center;gap:14px;
font:15px "Segoe UI",sans-serif;background:Canvas;color:CanvasText}
i{width:26px;height:26px;border-radius:50%;border:3px solid color-mix(in srgb,CanvasText 18%,transparent);border-top-color:CanvasText;
animation:t 1s linear infinite}@keyframes t{to{transform:rotate(1turn)}}@media(prefers-reduced-motion:reduce){i{display:none}}
p{margin:0;min-height:1.4em;font-size:13px;opacity:0;animation:s .3s 8s forwards}@keyframes s{to{opacity:.75}}
</style><i></i><div role="status">__STARTING__</div><p>__SLOW__</p>"""


def wait_page():
    return WAIT_PAGE.replace("__LANG__", language()).replace("__STARTING__", say("starting")).replace("__SLOW__", say("starting_slow"))


def page_files(url, html):
    """The scripts and style sheets of our own that a page loads."""
    import re
    found = []
    for tag in re.findall(r"<(?:script|link)\b[^>]*>", re.sub(r"(?s)<!--.*?-->", "", html), re.I):
        link = tag[:5].lower() == "<link"
        if link and not re.search(r"rel\s*=\s*[\"']?[^\"'>]*(stylesheet|modulepreload)", tag, re.I):
            continue
        hit = re.search((r"href" if link else r"\ssrc") + r"\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))", tag, re.I)
        full = urljoin(url, next((g for g in hit.groups() if g), "").replace("&amp;", "&")) if hit else ""
        full = quote(full.split("#")[0], safe="%/:?=&~+!$,;'@()*[]")        # accents and spaces, the way a browser asks
        if full.startswith(url.split("/", 3)[0] + "//" + urlsplit(url).netloc + "/") and full not in found:
            found.append(full)
    return found[:40]


def right_to_left():
    return 0x180000 if language() == "ar" else 0            # MB_RIGHT and MB_RTLREADING


def fatal(message):
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, message, CONFIG.get("title", "App"), 0x10 | right_to_left())
    except Exception:
        print(message)


# ------------------------------------------------------------------ WebView2
def webview2_installed():
    if sys.platform != "win32":
        return True
    try:
        import winreg
    except ImportError:
        return True
    guid = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    places = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients" + chr(92) + guid),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\EdgeUpdate\Clients" + chr(92) + guid),
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\EdgeUpdate\Clients" + chr(92) + guid),
    ]
    for hive, sub in places:
        try:
            with winreg.OpenKey(hive, sub) as key:
                value, _ = winreg.QueryValueEx(key, "pv")
                if value and value != "0.0.0.0":
                    return True
        except OSError:
            continue
    return False


def ask_install_webview2():
    import ctypes
    text = say("webview2", app=CONFIG.get("title", "App"))
    answer = ctypes.windll.user32.MessageBoxW(0, text, CONFIG.get("title", "App"), 0x4 | 0x20 | right_to_left())
    if answer == 6:  # Yes
        webbrowser.open("https://developer.microsoft.com/microsoft-edge/webview2/")


# ---------------------------------------------------------------------- main
def main():
    args = sys.argv[1:]
    selftest_out = None
    probes = ["/"]
    for arg in args:
        if arg.startswith("--selftest-out="):
            selftest_out = arg.split("=", 1)[1]
        elif arg.startswith("--selftest-probe="):
            probes = arg.split("=", 1)[1].split(",")

    if selftest_out:
        LANGUAGE[0] = "en"                                  # the builder reads the answer

    if "--uninstall" in args and CONFIG.get("installer"):
        return uninstall("--quiet" in args)

    mode = CONFIG.get("mode")
    start = {"php": start_php, "node": start_node, "dotnet": lambda: start_dotnet(bool(selftest_out))}.get(mode, start_static)

    def safe_start():
        global START_ERROR
        try:
            return start()
        except Exception as exc:                            # for example a virus scanner that blocks the server
            START_WHY[0] = str(exc)
            START_ERROR = say("could_not_start") + "\n\n%s" % exc
            return "http://127.0.0.1:1/", (lambda: None)
    url, stop = safe_start() if selftest_out or mode not in ("php", "node", "dotnet") else ("", lambda: None)

    if selftest_out:
        from urllib.error import HTTPError
        results, assets = [], []
        for path in probes:
            try:
                with ask(url.rstrip("/") + path, 30) as resp:
                    body = resp.read()
                    kind = resp.headers.get("Content-Type", "")
                    results.append({"path": path, "status": resp.status, "bytes": len(body), "type": kind})
                    if path == "/" and "html" in kind:
                        for full in page_files(resp.geturl(), body.decode("utf-8", "replace")):
                            entry = {"path": urlsplit(full).path, "script": not urlsplit(full).path.lower().endswith(".css")}
                            try:
                                with ask(full, 15) as part:
                                    entry["status"] = part.status
                            except Exception as err:
                                entry["status"] = getattr(err, "code", None) or 0
                            assets.append(entry)
            except HTTPError as err:
                results.append({"path": path, "status": err.code, "bytes": 0, "type": ""})
            except Exception as err:
                results.append({"path": path, "status": 0, "error": str(err)})
        with open(selftest_out, "w", encoding="utf-8") as fh:
            json.dump({"url": url, "results": results, "assets": assets, "startError": START_ERROR, "serverSays": server_says() or START_WHY[0]}, fh)
        stop()
        return 0

    if not webview2_installed():
        ask_install_webview2()
        stop()
        return 3

    import webview
    try:
        webview.settings["ALLOW_DOWNLOADS"] = True          # otherwise a download link does nothing
    except Exception:
        pass
    server, code = {"stop": stop}, []

    asks = mode == "dotnet" or bool(CONFIG.get("servers"))   # it has a setup screen
    api = SetupApi() if asks else None

    def ask_first():
        """Ask before the first start, when the code of the site needs a setting that nobody filled in."""
        if not asks:
            return False
        if "--settings" in args:
            return True
        try:
            return bool(first_time(site_settings(app_data_dir()))) and not os.path.isfile(skipped)
        except Exception:
            return False                                    # starting the site says what is wrong

    def boot():
        """Start the server while its window already shows that something happens. A site that misses a setting asks for it."""
        global START_ERROR
        ask, reason, address = ask_first(), None, ""
        if ask:
            window.events.loaded.wait(20)                   # a page that comes before the first one is ready gets lost
        while not CLOSED:
            if ask:
                answer = ask_settings(window, api, reason, bool(address))
                if not answer:
                    return
                if answer == "skip" and address:
                    return window.load_url(address)
                if answer == "skip":
                    open(skipped, "w").close()
                window.load_html(wait_page())
                server["stop"]()
            START_ERROR, START_WHY[0], FIRST_ANSWER[0] = "", "", 200
            address, server["stop"] = safe_start()
            if CLOSED:                                      # the person did not wait
                return server["stop"]()
            if asks and (START_ERROR or FIRST_ANSWER[0] >= 500):
                ask, reason = True, server_says() or START_WHY[0] or say("first_page_error")
                address = "" if START_ERROR else address
                continue
            if START_ERROR:
                fatal(START_ERROR)
                code.append(4)
                return window.destroy()
            return window.load_url(address)
    skipped = os.path.join(app_data_dir(), ".setup-skipped")
    window = webview.create_window(
        CONFIG.get("title", "App"), **({"url": url} if url else {"html": wait_page()}),
        width=int(CONFIG.get("width", 1100)), height=int(CONFIG.get("height", 760)),
        resizable=bool(CONFIG.get("resizable", True)),
        fullscreen=bool(CONFIG.get("fullscreen", False)),
        background_color=CONFIG.get("background", "#ffffff"), js_api=api,
    )
    # private_mode would forget everything the app saves (localStorage, cookies, logins) when its window closes
    window.events.closed += lambda *_: CLOSED.append(1)
    webview.start(None if url else boot, debug=False, private_mode=False, storage_path=os.path.join(app_data_dir(), "webview"))
    CLOSED.append(1)
    if not url:
        for child in list(_children):                       # also when it was still starting
            _kill_tree(child)
    server["stop"]()
    return code[0] if code else 0


if __name__ == "__main__":
    sys.exit(main())
'''


SETUP_NONE = 'SetupApi = site_settings = first_time = ask_settings = None\n'          # only .NET sites and sites with a database server have a setup screen


def render_launcher(config):
    """Return launcher source with ``config`` (a JSON-able dict) embedded."""
    payload = base64.b64encode(json.dumps(config).encode('utf-8')).decode('ascii')
    from . import words
    from .setup_screen import SETUP_PAGE, SETUP_SNIPPET
    said = base64.b64encode(json.dumps(words.table(), ensure_ascii=False).encode('utf-8')).decode('ascii')
    from .winshell import SNIPPET, UNINSTALL_SNIPPET
    return (LAUNCHER_SOURCE.replace('__CONFIG_B64__', payload)
            .replace('__WORDS__', said).replace('__WINDOWS_LANGUAGES__', repr(words.WINDOWS))
            .replace('__SETUP__', SETUP_SNIPPET.replace('__SETUP_PAGE__', repr(SETUP_PAGE)) if config.get('mode') == 'dotnet' or config.get('servers') else SETUP_NONE)
            .replace('__ENV__', ENV_SNIPPET.strip() + '\n\n')
            .replace('__UNINSTALL__', SNIPPET + UNINSTALL_SNIPPET))
