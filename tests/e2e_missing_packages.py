"""Real builds of programs whose packages are missing, incomplete, unknown or optional; every result is started (slow, needs internet).

    python tests/e2e_missing_packages.py [name ...]
"""
import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

# name: (files, settings, what must happen). "runs": text the finished program prints. "stops": text of the explanation.
CASES = {
    'gui-no-list': ({'organize.py': 'import customtkinter as ctk, tkinter as tk\napp = ctk.CTk()\nctk.CTkButton(app, text="x").pack()\napp.update()\n'
                                    'print("RUN-OK", len(app.winfo_children()))\napp.destroy()'}, {'options': {'hideConsole': False}}, ('runs', 'RUN-OK')),
    'short-list': ({'main.py': 'import colorama, requests\nfrom PIL import Image\nprint("RUN-OK", requests.__name__, Image.new("RGB", (2, 2)).size)',
                    'requirements.txt': 'colorama\n'}, {}, ('runs', 'RUN-OK requests (2, 2)')),
    'wrong-names': ({'main.py': 'import yaml, bs4, dotenv, win32api\nprint("RUN-OK", yaml.safe_load("a: 1"), bs4.BeautifulSoup("<b>x</b>", "html.parser").b.text)'},
                    {}, ('runs', "RUN-OK {'a': 1} x")),
    'folder-output': ({'main.py': 'import numpy as np\nprint("RUN-OK", int(np.arange(4).sum()))'}, {'outputType': 'folder'}, ('runs', 'RUN-OK 6')),
    'optional': ({'main.py': 'try:\n    import zz_not_a_package\nexcept ImportError:\n    zz_not_a_package = None\nprint("RUN-OK", zz_not_a_package)'},
                 {}, ('runs', 'RUN-OK None')),
    'inside-function': ({'main.py': 'def go():\n    import humanize\n    return humanize.intcomma(12345)\nprint("RUN-OK", go())'}, {}, ('runs', 'RUN-OK 12,345')),
    'neighbour': ({'main.py': 'print("RUN-OK")', 'old_test.py': 'import zz_not_a_package'}, {}, ('runs', 'RUN-OK')),
    'own-folders': ({'main.py': 'import os, sys\nsys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "libs"))\nimport mytool\nprint("RUN-OK", mytool.V)',
                     'libs/mytool.py': 'import tabulate\nV = tabulate.tabulate([[1]], tablefmt="plain")'}, {}, ('runs', 'RUN-OK 1')),
    'data-files': ({'main.py': 'import pyfiglet, emoji\nprint("RUN-OK", len(pyfiglet.figlet_format("Hi")) > 20, emoji.emojize(":thumbs_up:") != ":thumbs_up:")'},
                   {}, ('runs', 'RUN-OK True True')),
    # loads a part of itself by a name PyInstaller cannot see: the check notices it and the program is built again
    'repair': ({'main.py': 'import h2edyn\nprint("RUN-OK", h2edyn.V)', 'requirements.txt': 'h2edyn @ file:///{ROOT}/src/repair-lib\n',
                '../repair-lib/pyproject.toml': '[project]\nname = "h2edyn"\nversion = "1.0"\n[tool.setuptools]\npackages = ["h2edyn"]\n',
                '../repair-lib/h2edyn/__init__.py': 'import importlib\nV = importlib.import_module("h2edyn." + "".join(["hid", "den"])).V',
                '../repair-lib/h2edyn/hidden.py': 'V = 7'}, {}, ('runs', 'RUN-OK 7')),
    'unknown': ({'main.py': 'import zz_my_company_tool\nprint("never")'}, {}, ('stops', 'zz_my_company_tool')),
    'typed': ({'main.py': 'import pyjokes\nprint("RUN-OK", len(pyjokes.get_joke()) > 5)'}, {'options': {'extraPackages': 'pyjokes'}}, ('runs', 'RUN-OK True')),
    'python2': ({'main.py': 'import Tkinter\nprint("never")'}, {}, ('stops', 'Python 2')),
    'node-no-list': ({'tool.js': 'const { nanoid } = require("nanoid");\nconst ms = require("ms");\nconsole.log("RUN-OK", nanoid().length, ms("1h"));'}, {},
                     ('runs', 'RUN-OK 21 3600000')),
    'node-unknown': ({'tool.js': 'require("zz-not-a-package-h2e-test");\nconsole.log("never");'}, {}, ('stops', 'zz-not-a-package-h2e-test')),
}


def run_case(name, root):
    from h2e import jobs
    from h2e.backends import registry
    files, settings, (expect, text) = CASES[name]
    folder, out = os.path.join(root, 'src', name), os.path.join(root, 'out', name)
    for rel, code in files.items():
        os.makedirs(os.path.dirname(os.path.join(folder, rel)), exist_ok=True)
        with open(os.path.join(folder, rel), 'w', encoding='utf-8') as fh:
            fh.write(code.replace('{ROOT}', root.replace(os.sep, '/')))

    def build(job):
        found = registry.inspect_folder(folder)['candidates'][0]
        return registry.build(found['backendId'], found, {'name': 'mp ' + name, 'version': '1.0.0', 'outputType': 'portable', 'outputDir': out,
                                                          'entry': found['selectedEntry'], **settings}, job)
    start = time.time()
    job = jobs.start_job('e2e', build)
    while job.status == 'running':
        time.sleep(0.5)
    result, problem = job.result or {}, ''
    if expect == 'stops':
        from h2e.explain import explain
        said = result.get('explain') or explain(job.lines, result.get('error')) or {}
        if result.get('success') or text not in said.get('what', ''):
            problem = f'expected a clear stop, got {result.get("error")!r} / {said}'
        elif os.path.isdir(out) and any(n.endswith('.exe') for n in os.listdir(out)):
            problem = 'a program was delivered anyway'
        shown = said.get('what')
    elif not result.get('success'):
        problem, shown = 'build failed: ' + str(result.get('error')), ''
    else:
        ran = subprocess.run([result['exePath']], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120,
                             env={**os.environ, 'PYTHONUTF8': '1'}, creationflags=subprocess.CREATE_NO_WINDOW)
        shown = ran.stdout.strip()[-80:]
        if text not in ran.stdout:
            problem = f'exit {ran.returncode}: {ran.stdout[-300:]} {ran.stderr[-600:]}'
        elif result.get('sourceUnchanged') is False:
            problem = 'the project folder changed'
    twice = sum('Building again' in line for line in job.lines)
    print(f'{"FAIL" if problem else "ok  "} {name:16} {time.time() - start:4.0f}s  {shown}  added={result.get("added")} repairs={twice} '
          f'warnings={result.get("warnings")}', flush=True)
    if problem:
        print('     ' + problem + '\n     ' + '\n     '.join([x[:300] for x in job.lines[-6:]]), flush=True)
    return not problem


def main():
    root = tempfile.mkdtemp(prefix='h2e-missing-')
    local = os.environ['LOCALAPPDATA']
    os.environ['PIP_CACHE_DIR'] = os.path.join(local, 'pip', 'cache')    # pip looks for it below the home folder
    os.environ['USERPROFILE'] = os.environ['HOME'] = root        # projects are remembered there, not in the real Documents
    names = sys.argv[1:] or list(CASES)
    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        good = list(pool.map(lambda n: run_case(n, root), names))
    print(json.dumps({'passed': sum(good), 'of': len(good)}))
    return 0 if all(good) else 1


if __name__ == '__main__':
    sys.exit(main())
