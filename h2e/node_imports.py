"""Which npm packages does a Node.js program load? Read from its code, for scripts without a (complete) package.json."""
import json
import os
import re

BUILTIN = set('''assert async_hooks buffer child_process cluster console constants crypto dgram diagnostics_channel dns domain events fs http http2
https inspector module net os path perf_hooks process punycode querystring readline repl stream string_decoder sys timers tls trace_events tty
url util v8 vm wasi worker_threads zlib test sqlite sea electron'''.split())
EXTENSIONS = ('.js', '.mjs', '.cjs')
# strings and comments are matched first, so a word inside them is never taken for code
TOKEN = re.compile(r'''
    //[^\n]* | /\*.*?\*/
  | (?<![\w$.])(?:require|import)\s*\(\s*(["'])(?P<call>[^"'\n]+)\1\s*[,)]
  | ^[ \t]*(?:import|export)\b(?:[^"';()]*?\bfrom\s*|\s*)(["'])(?P<from>[^"'\n]+)\3
  | (?:(?<=[=(,:\[!&|?;{}])|(?<=\breturn)|^)[ \t]*/(?![*/])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/[a-z]*
  | "(?:\\.|[^"\\\n])*" | '(?:\\.|[^'\\\n])*' | `(?:\\.|[^`\\])*`
''', re.X | re.S | re.M)
OPTIONAL = re.compile(r'\btry\s*\{[^{}]*\}')
PACKAGE = re.compile(r'^(@[a-z0-9~-][a-z0-9._~-]*/)?[a-z0-9~-][a-z0-9._~-]*$')


def _names(code):
    maybe = [m.span() for m in OPTIONAL.finditer(code)]
    for match in TOKEN.finditer(code):
        name = match.group('call') or match.group('from')
        if name:
            yield name, any(a <= match.start() < b for a, b in maybe)


def scan(folder, entry):
    """``{'required': [packages], 'optional': [...]}`` reached from ``entry``. ``optional`` ones are loaded inside try { }."""
    required, optional, seen, todo = set(), set(), set(), [os.path.normpath(os.path.join(folder, entry))]
    root = os.path.normpath(folder) + os.sep
    while todo:
        script = todo.pop()
        if script in seen or not script.startswith(root):
            continue
        seen.add(script)
        try:
            with open(script, encoding='utf-8', errors='replace') as fh:
                code = fh.read(2_000_000)
        except OSError:
            continue
        for name, maybe in _names(code):
            if name.startswith('.'):
                full = os.path.normpath(os.path.join(os.path.dirname(script), name))
                todo += [p for p in (full, *(full + e for e in EXTENSIONS), *(os.path.join(full, 'index' + e) for e in EXTENSIONS))
                         if p.endswith(EXTENSIONS) and os.path.isfile(p)][:1]
                continue
            package = '/'.join(name.split('/')[:2 if name.startswith('@') else 1])
            if ':' in name or package in BUILTIN or not PACKAGE.match(package):
                continue
            (optional if maybe else required).add(package)
    return {'required': sorted(required), 'optional': sorted(optional - required)}


def installed(folder, package):
    """The version in the project's own node_modules, '' when it is not there."""
    try:
        with open(os.path.join(folder, 'node_modules', *package.split('/'), 'package.json'), encoding='utf-8') as fh:
            return str(json.load(fh).get('version') or '')
    except (OSError, ValueError, AttributeError):
        return ''


def specs(folder, packages, pkg):
    """What to give npm: the version the project uses, when it says so anywhere."""
    out = []
    for name in packages:
        version = installed(folder, name)
        for group in ('dependencies', 'devDependencies', 'optionalDependencies', 'peerDependencies'):
            version = version or str(((pkg or {}).get(group) or {}).get(name) or '')
        out.append(f'{name}@{version}' if re.fullmatch(r'[\^~]?\d[\w.+-]*', version) else name)
    return out
