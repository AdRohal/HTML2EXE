"""The small script every packed Python program starts with, and what it needs to know about the project.

``python main.py`` does more than run a file: it can be started again for ``multiprocessing``, it knows its package, its folder and the
folder it was started in. A packed program loses these, so the start script gives them back. The person's own files are not changed.
"""
import ast
import json
import os
import re

ENTRY_MODULE = '_h2e_entry'

START = r'''
def _h2e_start(cfg):
    import importlib.util, os, sys, types
    main, own_folder = sys.modules['__main__'], _h2e_own_folder
    path = os.path.join(sys._MEIPASS, *cfg['entry'].split('/'))

    def named(code):
        return code.replace(co_filename=path, co_consts=tuple(named(c) if isinstance(c, types.CodeType) else c for c in code.co_consts))

    def run(module):
        module.__dict__.update(__file__=path, __package__=cfg['package'] or None, __spec__=None)
        if cfg['package']:
            importlib.import_module(cfg['package'])
        code = named(importlib.util.find_spec(cfg['module']).loader.get_code(cfg['module']))
        for name in ('_h2e_start', '_h2e_own_folder', '_h2e_cfg'):
            module.__dict__.pop(name, None)
        exec(code, module.__dict__)

    try:                                    # a worker process gets the functions of the program, but does not start it a second time
        import multiprocessing.spawn as spawn
        first = spawn.prepare

        def prepare(data):
            first(data)
            module = types.ModuleType('__mp_main__')
            sys.modules['__main__'] = sys.modules['__mp_main__'] = module
            run(module)
        spawn.prepare = prepare
        multiprocessing = sys.modules['multiprocessing']
        multiprocessing.freeze_support()
    except ImportError:
        pass
    if cfg['files']:
        os.chdir(own_folder(cfg))
        if cfg['start']:
            os.makedirs(cfg['start'], exist_ok=True)
            os.chdir(cfg['start'])
    run(main)


def _h2e_own_folder(cfg):
    """A folder that stays, holding the program's files. A file the program or the person changed is kept."""
    import json, os, shutil, sys, zlib
    root = os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'), cfg['app_id'], 'files')
    note = os.path.join(root, '.h2e-files.json')
    os.makedirs(root, exist_ok=True)
    try:
        with open(note, encoding='utf-8') as fh:
            known = json.load(fh)
    except (OSError, ValueError):
        known = {}
    same, sums = known.get('build') == cfg['build'], dict(known.get('files') or {})

    def crc(name):
        value = 0
        with open(name, 'rb') as fh:
            for part in iter(lambda: fh.read(1 << 20), b''):
                value = zlib.crc32(part, value)
        return value
    for top in cfg['files']:
        source = os.path.join(sys._MEIPASS, top)
        found = [source] if os.path.isfile(source) else [os.path.join(r, f) for r, _d, fs in os.walk(source) for f in fs]
        for full in found:
            rel = os.path.relpath(full, sys._MEIPASS)
            target = os.path.join(root, rel)
            there = os.path.isfile(target)
            if there and same:
                continue
            now = crc(full)
            if not there or (crc(target) == sums.get(rel) and now != sums.get(rel)):
                os.makedirs(os.path.dirname(target), exist_ok=True)
                try:
                    shutil.copyfile(full, target)
                except OSError:
                    if not there:
                        raise
            sums[rel] = now
    if not same:
        with open(note, 'w', encoding='utf-8') as fh:
            json.dump({'build': cfg['build'], 'files': sums}, fh)
    return root


'''


def start_source(check, entry, package='', app_id='', build='', files=(), start=''):
    """The start script. ``check`` is the code of the builder's own test, ``files`` are copied to a folder of the app's own first."""
    cfg = {'entry': entry, 'module': ENTRY_MODULE, 'package': package, 'app_id': app_id, 'build': build, 'files': sorted(files), 'start': start}
    return (check + START + f'import json as _json\n_h2e_cfg = _json.loads({json.dumps(cfg)!r})\ndel _json\n'
            '_h2e_start(_h2e_cfg)\n')


# ================================================================================================== reading the project
def package_of(folder, entry, tree):
    """``(package, folder it lies in)`` for a program meant to be started as ``python -m package``; ``('', '')`` for a normal script."""
    parts = entry.split('/')[:-1]
    if not parts:
        return '', ''
    relative = tree is not None and any(isinstance(n, ast.ImportFrom) and n.level for n in ast.walk(tree))
    has_init = [os.path.isfile(os.path.join(folder, *parts[:i + 1], '__init__.py')) for i in range(len(parts))]
    if not relative and not (entry.endswith('/__main__.py') and has_init[-1]):
        return '', ''
    first = len(parts) - 1
    while first > 0 and has_init[first - 1]:
        first -= 1
    return '.'.join(parts[first:]), '/'.join(parts[:first])


def uses_input(trees):
    """Does the program ask questions in a console?"""
    return any(isinstance(n, ast.Call) and getattr(n.func, 'id', '') == 'input' for t in trees for n in ast.walk(t))


def takes_arguments(trees):
    for tree in trees:
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr == 'argv' and getattr(node.value, 'id', '') == 'sys':
                if not _qt_argv(tree, node):
                    return True
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or '']
                if {n.split('.')[0] for n in names} & {'argparse', 'click', 'typer', 'optparse', 'getopt', 'docopt', 'fire'}:
                    return True
    return False


def _qt_argv(tree, wanted):
    """``QApplication(sys.argv)`` is in every Qt program and says nothing."""
    return any(isinstance(n, ast.Call) and getattr(n.func, 'id', getattr(n.func, 'attr', '')).endswith('Application') and wanted in n.args
               for n in ast.walk(tree))


IGNORED_CALLS = {'print', 'input', 'get', 'getenv', 'getattr', 'setattr', 'hasattr', 'startswith', 'endswith', 'add_argument', 'setdefault', 'pop',
                 'split', 'replace', 'joinpath', 'append', 'add', 'index', 'count', 'find', 'format', 'info', 'debug', 'warning', 'error', 'exception',
                 'Flask', 'Blueprint', 'render_template', 'send_from_directory', 'url_for', 'route', 'get_template', 'import_module', 'title', 'files',
                 'set_caption', 'Label', 'Button', 'showinfo', 'showerror', 'insert', 'configure', 'config', 'savefig', 'unlink', 'remove', 'mkdir', 'makedirs'}
FOLDER_CALLS = {'Path', 'listdir', 'scandir', 'walk', 'glob', 'iglob', 'isdir', 'exists', 'StaticFiles', 'Jinja2Templates', 'FileSystemLoader', 'chdir'}


def short_names(trees, is_there):
    """Files and folders of the project the code opens by a short name such as ``open("config.json")``.

    That only works when the program is started in its project folder. Names joined to ``__file__`` or ``sys._MEIPASS`` do not count.
    ``is_there(name)`` says ``'file'``, ``'folder'`` or ``''``.
    """
    names, writes = {}, set()
    here = any(getattr(n, 'id', '') == '__file__' or getattr(n, 'attr', '') == '_MEIPASS' or getattr(n, 'value', None) == '_MEIPASS'
               for t in trees for n in ast.walk(t))
    own = {n.name for t in trees for n in ast.walk(t) if isinstance(n, (ast.FunctionDef, ast.ClassDef))}

    def text(node):
        """The fixed text of a name and whether more follows: "a/b.png" or f"a/{x}.png"."""
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value, False
        if isinstance(node, ast.JoinedStr) and node.values and isinstance(node.values[0], ast.Constant):
            return str(node.values[0].value), True
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod)):
            return text(node.left)[0], True
        if isinstance(node, ast.Call) and getattr(node.func, 'attr', '') == 'join' and node.args and 'path' in ast.unparse(node.func):
            parts = [text(a)[0] for a in node.args]
            if parts[0]:
                fixed = parts[:parts.index('')] if '' in parts else parts
                return '/'.join(fixed) + ('/' if '' in parts else ''), '' in parts
        return '', False

    def check(node, folders, line):
        value, more = text(node)
        name = value.replace('\\', '/').removeprefix('./')
        if not name or len(name) > 200 or name.startswith(('/', '..')) or re.search(r'[:*?"<>|\n]', name):
            return
        if more:
            name = name.rpartition('/')[0]
            if name and is_there(name) == 'folder':
                names.setdefault(name, line)
            return
        kind = is_there(name.rstrip('/'))
        if kind == 'file' or (kind == 'folder' and (folders or '/' in name)):
            names.setdefault(name.rstrip('/'), line)

    for tree in trees:
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                called = getattr(node.func, 'id', getattr(node.func, 'attr', ''))
                values = [*node.args, *(k.value for k in node.keywords)]
                mode = next((v for v in [*(a for a in node.args[1:2]), *(k.value for k in node.keywords if k.arg == 'mode')]
                             if isinstance(v, ast.Constant) and isinstance(v.value, str)), None)
                if called.startswith(('to_', 'save', 'write')) or (called == 'open' and mode is not None and set(mode.value) & set('wx')):
                    writes.update((text(a)[0].replace('\\', '/'), node.lineno) for a in values[:1])
                    continue
                if called in IGNORED_CALLS or called == 'join' or (called in own and here):
                    continue
                for value in values:
                    check(value, called in FOLDER_CALLS, node.lineno)
            elif isinstance(node, ast.Assign) and not here:
                check(node.value, False, node.lineno)
    first_write = {}
    for name, line in writes:
        first_write[name] = min(line, first_write.get(name, line))
    return sorted(n for n, line in names.items() if not (n in first_write and first_write[n] <= line))
