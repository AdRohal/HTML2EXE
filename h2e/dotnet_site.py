"""ASP.NET Core websites: find them, publish them in a private copy, and keep their secrets out of the packed files.

The published site is a program of its own (Kestrel, with the .NET runtime beside it). The launcher starts it hidden on this PC and shows it
in the window of the app. Blazor WebAssembly sites have no server: they are packed like any other static site.
"""
import json
import os
import re
import shutil

from . import command_builder, dotnet_sdk, secrets, source_copy, tauri_builder

LABELS = {'web': 'ASP.NET website', 'wasm': 'Blazor WebAssembly site'}
SKIP = {'bin', 'obj', 'node_modules', '.git', '.vs', 'packages', 'TestResults', 'wwwroot'}
DATABASES = (('PostgreSQL', r'Npgsql|PostgreSQL'), ('SQL Server', r'SqlServer|Data\.SqlClient'), ('MySQL', r'MySql|MariaDb'), ('Oracle', r'Oracle\.'),
             ('MongoDB', r'MongoDB'), ('Redis', r'StackExchange\.?Redis'))
# files that belong to the developer's PC: "dotnet publish" copies them, and anyone could read them in the app
PRIVATE_FILE = re.compile(r'(^\.env(\..+)?|^secrets(\..+)?\.json|^local\.settings\.json|\.local\.json|^appsettings\.(Development|Local|Staging|Test)(\..+)?\.json|\.user|\.(pfx|p12|key|kdbx))$', re.I)
PUBLIC_PRIVATE = re.compile(r'(^\.env(\..+)?|\.local\.json|\.(pfx|p12|key|kdbx))$', re.I)     # in wwwroot the site itself lists its settings files
ADDRESS = re.compile(r'^(Kestrel__|Urls$|https?_ports?$|AllowedHosts$)', re.I)       # where the site listens: the app decides that
PASSWORD_IN_VALUE = re.compile(r'(password|pwd|accountkey|sharedaccesskey|secret)\s*=\s*[^;\s]|[?&]sig=|^[a-z][a-z0-9+.-]*://[^/\s:@]*:[^/\s@]+@|PRIVATE KEY-----', re.I)
SECRET_NAME = re.compile(r'(password|passwd|passphrase|pwd|secret|secrets|api_?key|private_?key(_?id)?|access_?key|token|signing_?key|credentials?)$', re.I)
SECRET_WORD = re.compile(r'(^|_|[a-z0-9])(Key|KEY|Pass|PASS|Pat|PAT)$|^(key|pass|pat)$')      # "Jwt:Key", but not "Monkey"
ON_THIS_PC = re.compile(r'(?:^|;)\s*(?:server|data source|host|address|addr)\s*=\s*(?:tcp:|np:)?(\(localdb\)|\(local\)|localhost|127\.0\.0\.1|\[?::1\]?|\.)(?=[\\,:;\s]|$)', re.I)
GONE = object()
JSON_PARTS = re.compile(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/|,(?=\s*[}\]])', re.S)


# ================================================================================================== settings files
def read_json(path):
    """An appsettings file: JSON that may have comments and commas too many. None when it cannot be read."""
    text = tauri_builder._read(path).lstrip('\ufeff')
    try:
        text = JSON_PARTS.sub(lambda m: m.group(1) or ' ', text)
        value = json.loads(re.sub(r'("(?:\\.|[^"\\])*")|,(?=\s*[}\]])', lambda m: m.group(1) or '', text))
        return value if isinstance(value, dict) else None
    except ValueError:
        return None


def flatten(value, at=''):
    """``{'ConnectionStrings__Main': '...'}``: the names .NET uses for settings in environment variables."""
    if isinstance(value, (dict, list)):
        out = {}
        for key, inner in (value.items() if isinstance(value, dict) else enumerate(value)):
            out.update(flatten(inner, (f'{at}__' if at else '') + str(key).replace(':', '__')))
        return out
    return {} if value is None or not at else {at: str(value).lower() if isinstance(value, bool) else str(value)}


def is_secret(name, value):
    if value.lower() in ('', 'true', 'false'):
        return False
    parts = [p for p in name.split('__') if not p.isdigit()] or ['']         # "Secrets__0" is one of the "Secrets"
    return bool(PASSWORD_IN_VALUE.search(value) or secrets.CREDENTIAL_URL.match(value) or SECRET_NAME.search(parts[-1]) or
                SECRET_WORD.search(parts[-1]))


def hide(job, values):
    """Keep these secrets, and the passwords inside them, out of the log and out of messages."""
    found = {v for k, v in values.items() if is_secret(k, v)}
    found |= {m.group(2).strip('"\'') for v in found for m in re.finditer(r'(password|pwd|accountkey|sharedaccesskey|secret)\s*=\s*([^;]+)', v, re.I)}
    job.add_secrets({v for v in found if len(v) >= 6})


def _settings_files(folder):
    """The appsettings files of a site, the one that counts most last: other names, appsettings.json, then Production."""
    out = []
    for root, dirs, files in os.walk(folder):
        below = root != folder
        if below and any(n.lower().endswith(('.csproj', '.fsproj', '.vbproj')) for n in files):
            dirs.clear()                                         # another project
            continue
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not d.startswith('.'))
        out += [os.path.relpath(os.path.join(root, n), folder) for n in sorted(files) if re.fullmatch(r'appsettings.*\.json', n, re.I)]
    rank = {'appsettings.json': 1, 'appsettings.production.json': 2}
    return sorted(out, key=lambda n: (rank.get(n.lower(), 0), n))


def _user_secrets(text):
    found = re.search(r'<UserSecretsId>\s*([\w.-]+)\s*<', text)
    return os.path.join(os.environ.get('APPDATA') or '', 'Microsoft', 'UserSecrets', found.group(1), 'secrets.json') if found else ''


def settings(folder, project):
    """What the site is configured with, for the page and the build.

    ``{'values': {name: value}, 'sources': {name: file}, 'developer': {names}}``: secrets from the normal settings files, and everything that
    only the developer's own files hold (``developer``), because the finished app would not have it.
    """
    names = _settings_files(folder)
    shipped, values, sources, developer = {}, {}, {}, set()
    for name in [n for n in names if not PRIVATE_FILE.search(os.path.basename(n))]:
        found = flatten(read_json(os.path.join(folder, name)) or {})
        shipped.update(found)
        for key, value in found.items():
            if is_secret(key, value):
                values[key], sources[key] = value, name
    own = [(n, os.path.join(folder, n)) for n in names if PRIVATE_FILE.search(os.path.basename(n))]
    vault = _user_secrets(tauri_builder._read(os.path.join(folder, project)))
    if vault and os.path.isfile(vault):
        own.append(('user secrets', vault))
    for name, path in own:
        for key, value in flatten(read_json(path) or {}).items():
            if key.startswith(('Logging__', 'Serilog__', 'DetailedErrors')) or ADDRESS.search(key) or not value or shipped.get(key) == value:
                continue
            if key in values and key not in developer:
                continue                                         # the app has a value of its own for this
            if key not in shipped or not shipped[key] or is_secret(key, value):
                values[key], sources[key] = value, name
                developer.add(key)
    return {'values': values, 'sources': sources, 'developer': developer, 'filled': {n for n, v in shipped.items() if v},
            'connections': {n: v for n, v in shipped.items() if n.lower().startswith('connectionstrings__') and v and not is_secret(n, v)
                            and not re.search(r'source\s*=[^;]*\.(db3?|sqlite3?)\s*(;|$)', v, re.I)},
            'local': any(ON_THIS_PC.search(v) for v in {**shipped, **values}.values() if v)}


def describe(found):
    """What the page may show: never the values."""
    out = []
    for name, value in found['values'].items():
        secret = is_secret(name, value)
        out.append({'name': name, 'kind': 'secret', 'risk': 'high' if secret else 'normal', 'length': len(value), 'file': found['sources'][name],
                    'off': name in found['developer']})
    return {'files': sorted({v['file'] for v in out}), 'vars': out} if out else None


# ================================================================================================== finding
def _references(folder, project):
    text = command_builder.without_comments(tauri_builder._read(os.path.join(folder, project)))
    return [os.path.normpath(os.path.join(folder, r.replace('\\', os.sep).replace('/', os.sep))) for r in
            re.findall(r'<ProjectReference[^>]*Include\s*=\s*"([^"$]+)"', text)]


def find(folder):
    """``[(folder, project file, 'web' or 'wasm')]`` in and below ``folder``. The browser part of a hosted site is not one of its own."""
    found, used = [], set()
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not d.startswith('.'))
        if os.path.relpath(root, folder).count(os.sep) > 5:
            dirs.clear()
        for name in sorted(files):
            if name.lower().endswith(('.csproj', '.fsproj', '.vbproj')):
                role = command_builder.dotnet_role(root, name)
                if role in LABELS:
                    found.append((root, name, role))
                if role == 'web':
                    used |= {os.path.normcase(p) for p in _references(root, name)}
    return [f for f in found if f[2] != 'wasm' or os.path.normcase(os.path.join(f[0], f[1])) not in used]


def has_pages(folder):
    """Does the project itself hold pages? A site with pages is more likely the app than an API beside it."""
    if os.path.isfile(os.path.join(folder, 'wwwroot', 'index.html')):
        return True
    for _root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in SKIP and not d.startswith('.')]
        if any(n.lower().endswith(('.cshtml', '.razor')) for n in files):
            return True
    return False


def databases(folder, project):
    """Database servers the site or the libraries it uses talk to."""
    text, seen, todo = '', set(), [os.path.join(folder, project)]
    while todo and len(seen) < 40:
        path = todo.pop()
        if path in seen or not os.path.isfile(path):
            continue
        seen.add(path)
        text += ''.join(re.findall(r'<PackageReference[^>]*Include\s*=\s*"([^"]+)"', tauri_builder._read(path))) + '\n'
        todo += _references(os.path.dirname(path), os.path.basename(path))
    return [name for name, pattern in DATABASES if re.search(pattern, text)]


def needs(folder, project, found):
    """Settings the code cannot do without and that have no value in the project: ``['ConnectionStrings__Main']``. The app asks for them."""
    have = {n.lower() for n, v in found['values'].items() if v} | {n.lower() for n in found.get('filled') or ()}
    names, seen, todo = [], set(), [os.path.join(folder, project)]
    while todo and len(seen) < 40:
        path = todo.pop(0)
        if path in seen or not os.path.isfile(path):
            continue
        seen.add(path)
        todo += _references(os.path.dirname(path), os.path.basename(path))
        for root, dirs, files in os.walk(os.path.dirname(path)):
            dirs[:] = [d for d in dirs if d not in SKIP and not d.startswith('.')]
            for name in files:
                if not name.lower().endswith(('.cs', '.fs', '.vb', '.razor')):
                    continue
                text = re.sub(r'(?m)^\s*//.*$', '', tauri_builder._read(os.path.join(root, name)))
                names += ['ConnectionStrings__' + n for n in re.findall(r'\bGetConnectionString\(\s*"([\w.-]+)"\s*\)', text)]
                names += [n.replace(':', '__') for n in re.findall(     # Configuration["Mail:Host"] ?? throw ...
                    r'onfiguration(?:\[\s*|\.GetValue<string>\(\s*)"([\w:.-]+)"\s*[\])]\s*\?\?\s*throw\b', text)]
    return [n for n in dict.fromkeys(names) if n.lower() not in have and not ADDRESS.search(n)]


# ================================================================================================== building
def clean_output(out):
    """Take private files, passwords and fixed addresses out of the published site.

    Returns ``(removed files, {name: value} taken out)``. A settings file that cannot be read stops the build: it could hold a password.
    """
    from .recipes import BuildError
    removed, blanked, readable = [], {}, []
    for root, _dirs, files in os.walk(out):
        public = os.path.relpath(root, out).split(os.sep)[0].lower() == 'wwwroot'
        for name in files:
            path, plain = os.path.join(root, name), re.sub(r'\.(gz|br)$', '', name, flags=re.I)       # compressed copies of public files
            rel = os.path.relpath(path, out)
            if name == 'createdump.exe':
                os.remove(path)
            elif (PUBLIC_PRIVATE if public else PRIVATE_FILE).search(plain) or (name.lower().endswith('.pem') and 'PRIVATE KEY' in tauri_builder._read(path)):
                os.remove(path)
                removed.append(rel)
            elif public and PRIVATE_FILE.search(plain):          # the list of files of the site names it, so an empty one stays
                if plain == name:
                    with open(path, 'w', encoding='utf-8') as fh:
                        fh.write('{}')
                    removed.append(rel)
                else:
                    os.remove(path)
            elif not public and re.fullmatch(r'appsettings.*\.json', name, re.I):
                readable.append(path)
    for path in sorted(readable):
        data, hidden = read_json(path), {}
        if data is None:
            raise BuildError(f'{os.path.relpath(path, out)} cannot be read as settings, so it cannot be checked for passwords. Correct that file first.')

        def blank(value, at=''):
            if isinstance(value, dict):
                inner = {k: blank(v, (f'{at}__' if at else '') + k.replace(':', '__')) for k, v in value.items()}
                return {k: v for k, v in inner.items() if v is not GONE}         # an empty value could win from the one the app gets
            if isinstance(value, list):
                return ['' if v is GONE else v for v in (blank(v, f'{at}__{i}') for i, v in enumerate(value))]
            if isinstance(value, (str, int, float)) and not isinstance(value, bool) and is_secret(at, str(value)):
                hidden[at] = str(value)
                return GONE
            return value
        data, own_address = blank(data), False
        for key in list(data):
            if key.lower() == 'urls':
                own_address = data.pop(key) is not None
            elif key.lower() == 'kestrel' and isinstance(data[key], dict):
                own_address = any(data[key].pop(k, None) for k in list(data[key]) if k.lower() == 'endpoints') or own_address
        if hidden or own_address:
            blanked.update(hidden)
            with open(path, 'w', encoding='utf-8') as fh:
                json.dump(data, fh, indent=2, ensure_ascii=False)
    return removed, blanked


def readable_secrets(out):
    """Other JSON files of the published site that seem to hold a password or a key. Names only."""
    found = []
    for root, _dirs, files in os.walk(out):
        for name in sorted(files):
            path = os.path.join(root, name)
            if not name.lower().endswith('.json') or re.search(r'\.(deps|runtimeconfig|staticwebassets.*)\.json$', name) or os.path.getsize(path) > 1_000_000:
                continue
            for key, value in flatten(read_json(path) or {}).items():
                if value and value.lower() not in ('true', 'false') and (PASSWORD_IN_VALUE.search(value) or SECRET_NAME.search(key)):
                    found.append(os.path.relpath(path, out))
                    break
    return found


def entry_of(out, project):
    """The program of the published site: the one its web.config names, or the .exe that has a ``.runtimeconfig.json``."""
    stem = os.path.splitext(project)[0]
    named = re.search(r'processPath="(?:\.[\\/])?([^"\\/]+\.exe)"', tauri_builder._read(os.path.join(out, 'web.config')))
    if named and os.path.isfile(os.path.join(out, named.group(1))):
        return named.group(1)
    names = [n[:-len('.runtimeconfig.json')] for n in sorted(os.listdir(out)) if n.endswith('.runtimeconfig.json')]
    names = [n for n in names if os.path.isfile(os.path.join(out, n + '.exe'))]
    return (stem if stem in names else names[0]) + '.exe' if names else ''


def listens_in_code(folder):
    """Does the code open its own addresses (``ConfigureKestrel(o => o.ListenAnyIP(5000))``)? These stay open beside the one of the app."""
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in SKIP and not d.startswith('.')]
        for name in files:
            if name.endswith(('.cs', '.fs', '.vb')) and re.search(r'\.Listen(AnyIP|Localhost|UnixSocket|NamedPipe)?\s*\(', text := tauri_builder._read(
                    os.path.join(root, name))) and re.search(r'Kestrel', text):
                return True
    return False


def publish(folder, project, role, work, job):
    """Publish the site into ``work``. Returns the plan for :func:`h2e.exe_build.build_exe`. The project itself is not written to."""
    from .recipes import BuildError
    number = dotnet_sdk.tool_for(folder, project)[1]
    if not dotnet_sdk.find(number):
        raise BuildError(f'The .NET SDK {number} is not on this PC. Pick your project again and install it from there.')
    out = os.path.join(work, 'site')
    shutil.rmtree(out, ignore_errors=True)
    job.log('Publishing the site with the .NET SDK (the first time takes a few minutes)...')
    with source_copy.private_copy(folder) as copy:
        cmd = ['dotnet', 'publish', os.path.join(copy, project), '-c', 'Release', '-o', out, '-nodeReuse:false', '-p:DebugType=none',
               '-p:TreatWarningsAsErrors=false', '-p:UseSharedCompilation=false']           # no compiler that stays in memory
        text = tauri_builder._read(os.path.join(folder, project))    # such options reach the browser part of a site too, so only when needed
        cmd += [f'-p:{name}=false' for name in ('PublishTrimmed', 'PublishAot', 'PublishSingleFile') if role == 'web' and f'<{name}>' in text]
        if role == 'web':
            cmd += ['-r', 'win-x64', '--self-contained', 'true']
        if command_builder._dotnet_major(work) >= 8:
            cmd += ['--artifacts-path', os.path.join(work, 'obj')]
        code = job.run_cmd(cmd, cwd=work)                        # not in the project: its global.json may ask for an SDK this PC does not have
    shutil.rmtree(os.path.join(work, 'obj'), ignore_errors=True)
    if code != 0 or not os.path.isdir(out):
        raise BuildError('The site could not be published with the .NET SDK. The log shows the reason.')
    removed, blanked = clean_output(out)
    hide(job, blanked)
    if removed:
        job.log('Not packed, because they belong to your PC: ' + ', '.join(removed[:8]))
    if blanked:
        job.log('Taken out of the settings files, because anyone could read them there: ' + ', '.join(sorted(blanked)))
    plan = {'framework': 'aspnet', 'taken_out': sorted(blanked), 'readable': readable_secrets(out), 'notes': [], 'php_framework': '', 'php_docroot': '', 'node_entry': '', 'dotnet_entry': ''}
    if role == 'wasm':
        return {**plan, 'kind': 'static', 'source_dir': os.path.join(out, 'wwwroot')}
    entry = entry_of(out, project)
    if not entry:
        raise BuildError('The published site has no program to start.')
    if os.path.isfile(os.path.join(out, 'web.config')):          # only for the IIS server, and it can hold passwords
        os.remove(os.path.join(out, 'web.config'))
    from .exe_build import write_sums
    write_sums(out)
    data = [n for n in sorted(os.listdir(out)) if re.search(r'\.(db|sqlite3?|mdf)$', n, re.I)]
    return {**plan, 'kind': 'dotnet', 'source_dir': out, 'dotnet_entry': entry, 'own_address': listens_in_code(folder), 'databases': data}
