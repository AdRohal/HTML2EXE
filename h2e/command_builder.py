"""Source to EXE for everything that is not Tauri or plain Rust: run the project's build command, then
wrap the folder it produces into an installer.

A new app type is one entry in detect() and recipe(). Anything not detected uses the person's own command.
"""
import glob
import json
import os
import re
import shutil
import subprocess
import tempfile

from h2e import dotnet_sdk, installer, jobs, source_copy, tauri_builder, workspace
from h2e.exe_build import process_icon, safe_exe_name

OUT = 'h2e-out'  # stands for a temporary folder: a build never writes this into the project
LABELS = {'electron': 'Electron', 'dotnet': '.NET', 'wails': 'Wails', 'flutter': 'Flutter', 'go': 'Go',
          'cmake': 'C/C++ (CMake)', 'custom': 'Your own command'}
HELPERS = ('createdump.exe', 'crashpad_handler.exe', 'chrome_crashpad_handler.exe', 'elevate.exe', 'uninstall.exe')


def _dependencies(folder):
    pkg = tauri_builder._json(os.path.join(folder, 'package.json'))
    return {**pkg.get('dependencies', {}), **pkg.get('devDependencies', {})}


def is_old_dotnet(text):
    """A .NET Framework project of the old kind (before "SDK-style" project files)."""
    return '<Project' in text and not re.search(r'<Project[^>]*\sSdk\s*=|<Sdk\s|<Import[^>]*\sSdk\s*=', text, re.I)


TEST_LIBRARY = re.compile(r'Microsoft\.NET\.Test\.Sdk|Microsoft\.Testing\.|MSTest|"(xunit|nunit|tunit)[."]|<IsTestProject>\s*true', re.I)


def without_comments(text):
    return re.sub(r'<!--.*?-->', '', text, flags=re.S)


def dotnet_role(folder, name):
    """What a .NET project file makes: 'program', 'console' (a program without a window), 'web', 'wasm' (Blazor
    WebAssembly), 'tests', 'host' (starts other projects while developing), 'library' or 'old'."""
    text = without_comments(tauri_builder._read(os.path.join(folder, name)))
    if is_old_dotnet(text):
        return 'old'                                              # needs Visual Studio itself: the dotnet command cannot build it
    shared, here = '', os.path.abspath(folder)                    # settings a whole solution shares
    for _ in range(5):
        shared += without_comments(tauri_builder._read(os.path.join(here, 'Directory.Build.props')))
        here = os.path.dirname(here)
    if TEST_LIBRARY.search(text) or (re.search(r'(^|[._-]|[a-z])Tests?$', os.path.splitext(name)[0]) and TEST_LIBRARY.search(shared)):
        return 'tests'
    if re.search(r'<OutputType>\s*Library\s*<', text, re.I):
        return 'library'
    if re.search(r'Sdk\.Web["\'/]', text, re.I):
        return 'web'
    if 'sdk.blazorwebassembly' in text.lower():
        return 'wasm'
    if 'Aspire.AppHost' in text or '<IsAspireHost>' in text:
        return 'host'
    kind = re.search(r'<OutputType>\s*(\w+)\s*</OutputType>', text, re.I) or re.search(r'<OutputType>\s*(\w+)\s*</OutputType>', shared, re.I)
    if (not kind or kind.group(1).lower() not in ('exe', 'winexe')) and 'Sdk.Worker' not in text:
        return 'library'
    window = kind and kind.group(1).lower() == 'winexe' or re.search(r'<Use(WPF|WindowsForms|Maui|WinUI)>\s*true|Avalonia', text + shared, re.I)
    if not window and re.search(r'<FrameworkReference[^>]*Microsoft\.AspNetCore\.App', text):
        return 'web'
    return 'program' if window else 'console'


def _sdk_for(folder, name):
    return dotnet_sdk.tool_for(folder, next((n for n in _project_files(folder) if os.path.splitext(n)[0] == name), name + '.csproj'))


def _dotnet_details(folder, name):
    """(version, company, files are copied next to the program) from the project file."""
    file = next((n for n in _project_files(folder) if os.path.splitext(n)[0] == name), '')
    text = tauri_builder._read(os.path.join(folder, file)) if file else ''
    shared = tauri_builder._read(os.path.join(folder, 'Directory.Build.props'))
    def value(tag):
        hit = re.search(rf'<{tag}>\s*([^<$]+?)\s*</{tag}>', text) or re.search(rf'<{tag}>\s*([^<$]+?)\s*</{tag}>', shared)
        return hit.group(1) if hit else ''
    version = re.match(r'\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?', value('Version') or value('VersionPrefix') or value('AssemblyVersion'))
    return version.group(0) if version else '', value('Company'), bool(
        re.search(r'<CopyToOutputDirectory>\s*(Always|PreserveNewest)|CopyToOutputDirectory\s*=\s*"(Always|PreserveNewest)', text))


def _project_files(folder):
    """.NET projects in ``folder`` that make a program (not a library, not tests)."""
    out = []
    for name in sorted(os.listdir(folder)):
        if name.lower().endswith(('.csproj', '.fsproj', '.vbproj')):
            if dotnet_role(folder, name) in ('program', 'console'):
                out.append(name)
    return out


def _go_main(folder):
    return os.path.isdir(folder) and any(re.search(r'^package main\b', tauri_builder._read(os.path.join(folder, n)), re.M)
                                         for n in os.listdir(folder) if n.endswith('.go') and not n.endswith('_test.go'))


def go_has_window(folder):
    """Whether a Go project uses a window library. Any other program needs its console, or nobody can see or stop it."""
    return bool(re.search(r'fyne\.io/|lxn/walk|gioui\.org|webview|ebiten|raylib|systray|tailscale/walk|/giu\b', tauri_builder._read(os.path.join(folder, 'go.mod'))))


def _own_version(kind, folder):
    file, pattern = {'cmake': ('CMakeLists.txt', r'project\s*\([^)]*?\bVERSION\s+(\d+(?:\.\d+){1,2})'),
                     'flutter': ('pubspec.yaml', r'^version:\s*["\']?(\d+\.\d+\.\d+)'),
                     'wails': ('wails.json', r'"productVersion"\s*:\s*"(\d+\.\d+\.\d+)')}.get(kind, ('', ''))
    hit = re.search(pattern, tauri_builder._read(os.path.join(folder, file)), re.I | re.M) if file else None
    return hit.group(1) + ('.0' if hit.group(1).count('.') == 1 else '') if hit else ''


VC_FILES = ('msvcp140.dll', 'vcruntime140.dll', 'vcruntime140_1.dll')


def add_vc_runtime(folder):
    """Put the Visual C++ files a program asks for next to it. Returns False when it needs them and they are not on this PC."""
    files = {n.lower(): os.path.join(folder, n) for n in os.listdir(folder)}
    needs, x64 = False, True
    for name, path in files.items():
        if name.endswith(('.exe', '.dll')) and name not in VC_FILES:
            with open(path, 'rb') as fh:
                data = fh.read()
            if any(n.encode() in data.lower() for n in VC_FILES):
                at = int.from_bytes(data[60:64], 'little')
                needs, x64 = True, x64 and data[at + 4:at + 6] == b'\x64\x86'
    missing = [n for n in VC_FILES if n not in files]
    if not needs or not missing:
        return True
    found = [d for root in ('ProgramFiles', 'ProgramFiles(x86)') if os.environ.get(root)
             for d in glob.glob(os.path.join(glob.escape(os.environ[root]), 'Microsoft Visual Studio', '*', '*', 'VC', 'Redist', 'MSVC', '*', 'x64', 'Microsoft.VC*.CRT'))
             if all(os.path.isfile(os.path.join(d, n)) for n in VC_FILES)]
    if not x64 or not found:
        return False
    newest = max(found, key=lambda d: [int(p) for p in re.findall(r'\d+', d.split(os.sep)[-3])])
    for name in missing:
        shutil.copy2(os.path.join(newest, name), os.path.join(folder, name))
    return True


def detect(folder, top=False):
    """[(kind, app name)] for the app types found directly in ``folder``."""
    has = lambda *parts: os.path.exists(os.path.join(folder, *parts))
    here = os.path.basename(folder)
    if has('wails.json'):
        return [('wails', tauri_builder._json(os.path.join(folder, 'wails.json')).get('name') or here)]
    if 'electron' in _dependencies(folder):
        pkg = tauri_builder._json(os.path.join(folder, 'package.json'))
        name = pkg.get('productName') or pkg.get('build', {}).get('productName') or pkg.get('name') or here
        return [('electron', name.split('/')[-1])]
    if has('pubspec.yaml') and has('windows'):
        return [('flutter', here)]
    found = [('dotnet', os.path.splitext(n)[0]) for n in _project_files(folder)]
    if found:
        return found
    if has('go.mod'):
        if _go_main(folder):
            return [('go', here)]
        inside = os.path.join(folder, 'cmd')                      # the usual place when a project makes several programs
        return [('go', n) for n in sorted(os.listdir(inside)) if _go_main(os.path.join(inside, n))] if os.path.isdir(inside) else []
    if top and has('CMakeLists.txt'):
        return [('cmake', here)]
    return []


def recipe(kind, folder, name, options=None):
    """(command, output folder) for a detected app; the chosen details are passed where the tool accepts them."""
    options = options or {}
    q = lambda value: '"' + value.replace('"', '').replace('%', '') + '"'
    version, publisher, icon = options.get('version'), options.get('publisher'), options.get('ico')
    if kind == 'electron':
        deps = _dependencies(folder)
        if '@electron-forge/cli' in deps and 'electron-builder' not in deps:
            return 'npx electron-forge package', 'out'  # forge names the folder after the app
        cmd = f'npx --yes electron-builder --win dir --publish never -c.directories.output={OUT}'
        if options.get('name'):
            cmd += f' -c.productName={q(options["name"])}'
        if version:
            cmd += f' -c.extraMetadata.version={q(version)}'
        if icon:
            cmd += f' -c.win.icon={q(icon)}'
        return cmd, OUT + '/win-unpacked'
    if kind == 'dotnet':
        project = next((n for n in _project_files(folder) if os.path.splitext(n)[0] == name), name + '.csproj')
        cmd = f'dotnet publish {q(project)} -c Release -r win-x64 --self-contained true -o {OUT}'
        if options.get('outputType') == 'portable':
            cmd += ' -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true -p:DebugType=embedded'
        for key, value in (('Version', version), ('Company', publisher), ('ApplicationIcon', icon)):
            if value:
                cmd += f' -p:{key}={q(value)}'
        return cmd, OUT
    if kind == 'wails':
        return 'wails build -trimpath', 'build/bin'
    if kind == 'flutter':
        number = re.match(r'\d+\.\d+\.\d+', version or '')
        return 'flutter build windows --release' + (f' --build-name={number.group(0)}' if number else ''), 'build/windows/x64/runner/Release'
    if kind == 'go':
        flags = '-s -w' + (' -H windowsgui' if go_has_window(folder) else '')
        what = f'"./cmd/{name}"' if not _go_main(folder) and os.path.isdir(os.path.join(folder, 'cmd', name)) else '.'
        return f'go build -trimpath -ldflags "{flags}" -o {OUT}/{safe_exe_name(name)}.exe {what}', OUT
    if kind == 'cmake':
        return (f'cmake -S . -B {OUT}/build -DCMAKE_RUNTIME_OUTPUT_DIRECTORY_RELEASE:PATH={OUT}/app'
                f' && cmake --build {OUT}/build --config Release'), OUT + '/app'
    return '', ''


def plan(app):
    command, output = recipe(app['kind'], app['dir'], app['name'])
    tool = command.split(' ')[0]
    problems = []
    if tool and not (dotnet_sdk.find(_sdk_for(app['dir'], app.get('project') or app['name'])[1]) if tool == 'dotnet' else shutil.which(tool)):
        problems.append(f'"{tool}" is not installed on this PC. Install it, or change the command.')
    found = tauri_builder.iconfinder.find_icon(app['dir'])
    pkg = tauri_builder._json(os.path.join(app['dir'], 'package.json'))
    version, company, beside = _dotnet_details(app['dir'], app.get('project') or app['name']) if app['kind'] == 'dotnet' else ('', '', False)
    return {**app, 'version': version or _own_version(app['kind'], app['dir']) or str(pkg.get('version') or '1.0.0'), 'publisher': company, 'filesBeside': beside, 'command': command, 'output': output,
            'problems': problems, 'setup': installer.resolve_engine('auto') == 'inno',
            'favicon': {'relative': found['relative'], 'dataUri': found['dataUri']} if found else None}


def redirect_output(command, output, folder):
    """Point every ``h2e-out`` in a command and its output folder at ``folder``, outside the project."""
    command = re.sub(rf'"{OUT}([^"]*)"|(?<![\w./\\-]){OUT}((?:[/\\][\w.-]+)*)(?![\w-])',
                     lambda m: '"' + folder + (m.group(1) or m.group(2) or '').replace('/', os.sep) + '"', command)
    first, _, rest = output.replace('\\', '/').partition('/')
    return command, os.path.join(folder, *rest.split('/')) if first == OUT and rest else folder if first == OUT else output


def _dotnet_major(folder):
    try:
        said = subprocess.run(['dotnet', '--version'], cwd=folder, capture_output=True, text=True, timeout=60,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return int(said.stdout.split('.')[0]) if said.returncode == 0 else 0    # a refusal lists the SDKs that are there
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0


def _any_sdk(folder):
    """A project can insist on one exact SDK version (global.json). When this PC has another one, let the private copy use that."""
    inside = os.path.normcase(os.path.realpath(source_copy.store())) + os.sep
    here = os.path.realpath(folder)
    while os.path.normcase(here).startswith(inside):             # never the person's own file
        path = os.path.join(here, 'global.json')
        if os.path.isfile(path):
            from .dotnet_site import read_json                   # the file may hold comments
            wish = read_json(path) or {}
            if not isinstance(wish.get('sdk'), dict):
                return
            asked = wish.pop('sdk').get('version')
            workspace._drop_read_only(path)
            with open(path, 'w', encoding='utf-8') as fh:
                json.dump(wish, fh)
            print(f'The project asks for .NET SDK {asked}, which is not on this PC. Building with the one that is here.')
            return
        here = os.path.dirname(here)


def output_folder(folder, output):
    """The folder to pack. Never the project itself: that would ship the source code and its secrets."""
    full = os.path.realpath(os.path.join(folder, output))
    project = os.path.realpath(folder)
    if not output.strip() or project == full or project.startswith(full.rstrip(os.sep) + os.sep):
        raise ValueError('The output folder must be a folder the build makes, not the project folder itself.')
    if not os.path.isdir(full):
        raise ValueError(f'The build made no folder "{output}". Check the output folder.')
    for name in os.listdir(full):
        if name.startswith('.env') or name == '.git':
            raise ValueError(f'"{name}" is in the output folder, so it is not packed. Secrets must not be shipped.')
    return full


def main_program(folder, preferred, name):
    """The .exe that the shortcuts start."""
    exes = sorted(n for n in os.listdir(folder) if n.lower().endswith('.exe') and n.lower() not in HELPERS)
    if preferred:
        wanted = preferred if preferred.lower().endswith('.exe') else preferred + '.exe'
        match = [n for n in exes if n.lower() == wanted.lower()]
    else:
        plain = lambda n: ''.join(c for c in n.lower() if c.isalnum())
        match = [n for n in exes if plain(n[:-4]) == plain(name)] or (exes if len(exes) == 1 else [])
    if match:
        return os.path.join(folder, match[0])
    if not exes:
        raise ValueError('The output folder has no .exe to start.')
    raise ValueError('Type which program to start. Found: ' + ', '.join(exes))


def is_program(path):
    """A Windows program starts with the letters MZ, whatever its name says."""
    with open(path, 'rb') as fh:
        return fh.read(2) == b'MZ'


def _forget_old_output(folder, output, source):
    """Remove what an earlier build left in the private copy, so that a command which makes nothing cannot pass for one that works.

    A folder that is also in the person's project stays: it can hold files the build does not make.
    """
    full = os.path.realpath(os.path.join(folder, output))
    root = os.path.realpath(folder)
    if output and full.startswith(root + os.sep) and source and os.path.realpath(source) != root and \
            not os.path.exists(os.path.join(source, os.path.relpath(full, root))):
        shutil.rmtree(full, ignore_errors=True)


def _electron_version(folder, root):
    """The installed Electron when it is not in the app's own node_modules (npm workspaces): electron-builder does not find it there."""
    here = folder
    while True:
        found = tauri_builder._json(os.path.join(here, 'node_modules', 'electron', 'package.json')).get('version')
        if found:
            return '' if here == folder else str(found)
        if here == root or os.path.dirname(here) == here:
            return ''
        here = os.path.dirname(here)


def build(folder, kind, options, out_dir=''):
    try:
        clean = tauri_builder.clean_options(options)
    except ValueError as exc:
        return {'success': False, 'error': str(exc)}
    name = clean['name'] or os.path.basename(folder)
    version = clean['version'] or '1.0.0'
    out_dir = out_dir or os.path.join(os.path.expanduser('~'), 'Downloads')
    work = tempfile.mkdtemp(prefix='h2e-src-')
    job = jobs.current_job()
    out_type = str((options or {}).get('outputType') or 'installer').strip()
    try:
        icon = process_icon(clean['iconData'], work, safe_exe_name(name), job or _Printed())
        command = str((options or {}).get('command') or '').strip()
        output = str((options or {}).get('output') or '').strip()
        default_command, default_output = recipe(kind, folder, str((options or {}).get('project') or name))
        suggested = not command or command == default_command
        if suggested:
            # the untouched suggestion also gets the chosen name, version, publisher and icon
            command, _ = recipe(kind, folder, str((options or {}).get('project') or name), {**clean, 'ico': icon, 'outputType': out_type})
        output = output or default_output
        if not command:
            return {'success': False, 'error': 'Type the command that builds this project.'}
        command, output = redirect_output(command, output, os.path.join(work, 'out'))
        if kind == 'dotnet':
            number = _sdk_for(folder, str((options or {}).get('project') or name))[1]
            if not dotnet_sdk.find(number):
                return {'success': False, 'error': f'The .NET SDK {number} is not on this PC. Pick your project again and install it from there.'}
            if not _dotnet_major(folder):
                _any_sdk(folder)
        if kind == 'dotnet' and '--artifacts-path' not in command and _dotnet_major(folder) >= 8:
            command += f' --artifacts-path "{os.path.join(work, "obj")}"'       # keeps bin/ and obj/ out of the project
        root = tauri_builder.workspace_root(folder)
        if os.path.isfile(os.path.join(folder, 'package.json')) and not os.path.isdir(os.path.join(root, 'node_modules')):
            manager = tauri_builder.install_command(root)
            if jobs.run(' '.join(manager), cwd=root, shell=True).returncode != 0:
                return {'success': False, 'error': 'Installing the dependencies failed. The log shows the reason.'}
        if suggested and kind == 'electron' and 'electron-builder' in command:
            installed = _electron_version(folder, root)
            command += f' -c.electronVersion={installed}' if installed else ''
        source = (options or {}).get('sourceFolder') or ''
        if kind == 'custom':
            _forget_old_output(folder, output, source)
        ended = jobs.run(command, cwd=folder, shell=True).returncode
        if ended != 0:
            last = next((t.strip() for t in reversed(job.lines if job else []) if t.strip() and not t.startswith('$ ')), '')
            return {'success': False, 'error': 'The build command failed. The log shows the reason.' if kind != 'custom' or not last else
                    f'Your build command stopped with error {ended}. The last thing it said: {last[:200]}'}
        if kind == 'electron' and output == 'out':  # electron-forge: out/<app>-win32-x64
            made = [d for d in os.listdir(os.path.join(folder, 'out')) if '-win32-' in d]
            output = 'out/' + made[0] if made else output
        if kind == 'cmake' and suggested and not glob.glob(os.path.join(glob.escape(output), '*.exe')):   # the project chooses its own folder
            made = {os.path.dirname(p) for p in glob.glob(os.path.join(glob.escape(work), 'out', 'build', '**', '*.exe'), recursive=True) if 'CMakeFiles' not in p}
            output = made.pop() if len(made) == 1 else output
        payload = output_folder(folder, output)
        program = main_program(payload, str((options or {}).get('program') or '').strip(), name)
        if not is_program(program):
            raise ValueError(f'{os.path.basename(program)} is not a Windows program, although its name ends in .exe. Check what your build makes.')
        ready = kind not in ('cmake', 'flutter') or add_vc_runtime(payload)
        result = _package(job or _Printed(), payload, program, name, version, clean['publisher'], icon, work, out_dir, out_type,
                          source=(options or {}).get('sourceFolder') or folder, options=options)
        return {**result, 'needsVcRuntime': not ready}
    except (ValueError, RuntimeError, OSError) as exc:
        return {'success': False, 'error': str(exc)}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _package(job, payload, program, name, version, publisher, icon, work, out_dir, out_type='installer', source='',
             options=None):
    os.makedirs(out_dir, exist_ok=True)
    base = f'{safe_exe_name(name)}-{version}'
    if out_type == 'folder':
        dest = os.path.join(out_dir, base)
        workspace.check_app_folder(dest, source, ('SHA256.txt',))
        staged = os.path.join(work, 'deliver')
        shutil.copytree(payload, staged)
        programs = [n for n in sorted(os.listdir(staged)) if n.lower().endswith('.exe') and n.lower() not in HELPERS]
        with open(os.path.join(staged, 'SHA256.txt'), 'w', newline='\n') as f:
            f.writelines(f'{installer.file_sha256(os.path.join(staged, n))}  {n}\n' for n in programs)
        workspace.deliver_app_folder(staged, dest)
        return {'success': True, 'kind': 'folder', 'path': dest, 'folder': dest, 'bytes': workspace.folder_size(dest),
                'exePath': os.path.join(dest, os.path.basename(program)), 'warnings': []}
    warnings = []
    if out_type == 'portable':
        extra = [n for n in sorted(os.listdir(payload)) if n != os.path.basename(program) and not n.lower().endswith('.pdb')]
        if extra:
            raise ValueError('This program needs the files next to it (' + ', '.join(extra[:4]) + (', ...' if len(extra) > 4 else '')
                             + '), so it cannot be one portable .exe. Choose Application folder or Installer.')
        dest = os.path.join(out_dir, safe_exe_name(name) + '.exe')
        shutil.copy2(program, dest)
    elif out_type == 'msi':
        dest = installer.build_installer(job, work, program, safe_exe_name(name), name, version, publisher, icon,
                                         out_dir, installer.resolve_engine('msi'), payload,
                                         **installer.msi_options(options or {}))
    elif installer.resolve_engine('auto') == 'inno':
        dest = installer.build_installer(job, work, program, safe_exe_name(name), name, version, publisher, icon,
                                         out_dir, 'inno', payload)
    else:  # the built-in installer needs the app to understand --uninstall, which other programs do not
        dest = shutil.make_archive(os.path.join(out_dir, base), 'zip', payload)
        warnings.append('Inno Setup is not installed, so this is a zip with the app, not an installer.')
    digest = installer.file_sha256(dest)
    with open(dest + '.sha256', 'w', newline='\n') as f:
        f.write(f'{digest}  {os.path.basename(dest)}\n')
    kind = 'zip' if dest.endswith('.zip') else out_type
    return {'success': True, 'kind': kind, 'path': dest, 'exePath': dest, 'folder': out_dir, 'bytes': os.path.getsize(dest), 'warnings': warnings}


class _Printed:
    """Stands in for a job outside the app (tests, scripts)."""
    log = staticmethod(print)

    @staticmethod
    def run_cmd(cmd, cwd=None, **_):
        return jobs.run(cmd, cwd=cwd).returncode
