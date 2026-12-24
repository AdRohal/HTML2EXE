"""The small program placed around a script (.ps1, .bat, .cmd) or a Node.js app.

It carries the script and its files, starts the right runtime with the command line it was given, and ends with the
script's own exit code. ``render`` returns its source with the configuration embedded; PyInstaller turns it into an .exe.
"""
import base64
import json

from .launcher import ENV_SNIPPET

SOURCE = r'''
import base64
import ctypes
import importlib
import json
import os
import shutil
import signal
import subprocess
import sys

CONFIG = json.loads(base64.b64decode("__CONFIG_B64__").decode("utf-8"))
FROZEN = getattr(sys, "frozen", False)
BASE_DIR = sys._MEIPASS if FROZEN else os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.join(BASE_DIR, "_app")
SCRIPT = os.path.join(APP_DIR, CONFIG["entry"].replace("/", os.sep))
HIDDEN = CONFIG.get("hide_console", False)
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SELFTEST = "--h2e-selftest-out="


def app_data_dir():
    path = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), CONFIG["app_id"])
    os.makedirs(path, exist_ok=True)
    return path


def fail(message, code=1):
    if HIDDEN or sys.stderr is None:
        ctypes.windll.user32.MessageBoxW(0, message, CONFIG["title"], 0x10)
    else:
        print(message, file=sys.stderr)
    sys.exit(code)


__ENV__


def runtime():
    """Full path of the program that runs the script, or '' when this PC does not have it."""
    system = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    kind = CONFIG["runtime"]
    if kind == "node":
        path = os.path.join(BASE_DIR, "_node", "node.exe")
    elif kind == "powershell":
        path = os.path.join(system, "WindowsPowerShell", "v1.0", "powershell.exe")
    elif kind == "pwsh":
        path = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "PowerShell", "7", "pwsh.exe")
        if not os.path.isfile(path):
            path = shutil.which("pwsh") or ""
    else:
        path = os.path.join(system, "cmd.exe")
    return path if path and os.path.isfile(path) else ""


def batch_argument(value):
    """Quote one argument for a batch file, so that & | % and quotes stay text instead of becoming commands."""
    if any(c in value for c in "\r\n\0"):
        fail("An argument contains a line break, which a batch file cannot receive.")
    plain = value and all(c.isalnum() or c in "#$*+-./:?@\\_" for c in value) and not value.endswith("\\")
    value = value.replace("%", "%%cd:~,%").replace('"', '""')
    return value if plain else '"' + value + '"'


def command(program, args):
    kind = CONFIG["runtime"]
    if kind == "node":
        return [program, SCRIPT] + args
    if kind in ("powershell", "pwsh"):
        cmd = [program, "-NoLogo", "-NoProfile", "-ExecutionPolicy", CONFIG.get("policy") or "Bypass"]
        if HIDDEN:
            cmd += ["-WindowStyle", "Hidden"]
        return cmd + ["-File", SCRIPT] + args
    line = " ".join(['"' + SCRIPT + '"'] + [batch_argument(a) for a in args])
    return '"%s" /e:ON /v:OFF /d /s /c "%s"' % (program, line)


def environment():
    env = dict(os.environ)
    if CONFIG["runtime"] == "node":
        try:
            env.update(_bundled_env())
        except Exception as exc:
            fail("The app's protected settings could not be read (%s)." % exc)
        env.update(_user_env(app_data_dir()))
        env.setdefault("NODE_ENV", "production")
    if CONFIG["runtime"] == "powershell":
        # Started from PowerShell 7, this variable points at modules Windows PowerShell cannot load.
        env = {k: v for k, v in env.items() if k.upper() != "PSMODULEPATH"}
    env.update({"H2E_APP_DIR": APP_DIR, "H2E_CALLER_DIR": os.getcwd(),
                "H2E_EXE_DIR": os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__)),
                "PYINSTALLER_RESET_ENVIRONMENT": "1"})
    return env


def end_with_parent(proc):
    """Tie the child to this program, so that ending the app never leaves a server running in the background."""
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", wintypes.DWORD), ("c", ctypes.c_size_t),
                    ("d", ctypes.c_size_t), ("e", wintypes.DWORD), ("f", ctypes.c_size_t), ("g", wintypes.DWORD),
                    ("h", wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("Basic", Basic), ("io", ctypes.c_uint64 * 6), ("m", ctypes.c_size_t * 4)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = kernel.CreateJobObjectW(None, None)
    info = Extended()
    info.Basic.LimitFlags = 0x2000                                    # kill the child when the last handle closes
    kernel.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
    kernel.AssignProcessToJobObject(job, int(proc._handle))
    return job


def selftest(out):
    """Check that everything the script needs is in place. The script itself is not run: it may change things."""
    problem = ""
    if not os.path.isfile(SCRIPT):
        problem = "the script is missing"
    elif not runtime():
        problem = "the runtime is missing"
    else:
        try:
            _bundled_env()
        except Exception as exc:
            problem = "the protected settings cannot be read: %s" % exc
    with open(out, "w", encoding="utf-8") as fh:
        json.dump({"ok": not problem, "problem": problem, "files": sum(len(f) for _r, _d, f in os.walk(APP_DIR))}, fh)
    sys.exit(0)


def main():
    args = sys.argv[1:]
    if len(args) == 1 and args[0].startswith(SELFTEST):
        selftest(args[0][len(SELFTEST):])
    program = runtime()
    if not program:
        fail(CONFIG.get("missing") or "The runtime this app needs is not installed.", 127)
    if os.name == "nt":
        ctypes.windll.kernel32.SetDllDirectoryW(None)                 # the script must not load this program's DLLs
    options = {"env": environment(), "cwd": APP_DIR if CONFIG.get("work_dir") == "app" else None}
    log = None
    if HIDDEN:
        log = open(os.path.join(app_data_dir(), "last-run.log"), "wb")
        options.update(stdin=subprocess.DEVNULL, stdout=log, stderr=log, creationflags=NOWIN)
    signal.signal(signal.SIGINT, signal.SIG_IGN)                      # Ctrl+C belongs to the script
    try:
        proc = subprocess.Popen(command(program, args), **options)
    except OSError as exc:
        fail("The app could not start: %s" % exc)
    job = end_with_parent(proc) if CONFIG["runtime"] == "node" else None
    code = proc.wait()
    if log:
        log.close()
    del job
    sys.exit(code - (1 << 32) if code >= (1 << 31) else code)


if __name__ == "__main__":
    main()
'''


def render(config):
    payload = base64.b64encode(json.dumps(config).encode('utf-8')).decode('ascii')
    return SOURCE.replace('__CONFIG_B64__', payload).replace('__ENV__', ENV_SNIPPET.strip())
