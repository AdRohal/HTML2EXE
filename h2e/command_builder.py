"""Source to EXE for everything that is not Tauri or plain Rust: run the project's build command, then
wrap the folder it produces into an installer.

A new app type is one entry in detect() and recipe(). Anything not detected uses the person's own command.
"""
import os
import shutil
import tempfile

from h2e import installer, jobs, tauri_builder
from h2e.exe_build import process_icon, safe_exe_name

OUT = 'h2e-out'  # the only folder emptied before a build, because HTML2EXE made it
LABELS = {'electron': 'Electron', 'dotnet': '.NET', 'wails': 'Wails', 'flutter': 'Flutter', 'go': 'Go',
          'cmake': 'C/C++ (CMake)', 'custom': 'Your own command'}
HELPERS = ('createdump.exe', 'crashpad_handler.exe', 'chrome_crashpad_handler.exe', 'elevate.exe', 'uninstall.exe')


def _dependencies(folder):
    pkg = tauri_builder._json(os.path.join(folder, 'package.json'))
    return {**pkg.get('dependencies', {}), **pkg.get('devDependencies', {})}


def _project_files(folder):
    """.NET projects in ``folder`` that make a program (not a library, not tests)."""
    out = []
    for name in sorted(os.listdir(folder)):
        if name.lower().endswith(('.csproj', '.fsproj', '.vbproj')):
            text = tauri_builder._read(os.path.join(folder, name))
            if ('Exe</OutputType>' in text) and 'Microsoft.NET.Test.Sdk' not in text and 'Sdk.Web' not in text:
                out.append(name)
    return out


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
    if has('go.mod') and has('main.go'):
        return [('go', here)]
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
        for key, value in (('Version', version), ('Company', publisher), ('ApplicationIcon', icon)):
            if value:
                cmd += f' -p:{key}={q(value)}'
        return cmd, OUT
    if kind == 'wails':
        return 'wails build', 'build/bin'
    if kind == 'flutter':
        return 'flutter build windows --release', 'build/windows/x64/runner/Release'
    if kind == 'go':
        return f'go build -trimpath -ldflags "-s -w -H windowsgui" -o {OUT}/{safe_exe_name(name)}.exe .', OUT
    if kind == 'cmake':
        return f'cmake -S . -B {OUT}/build && cmake --build {OUT}/build --config Release', OUT + '/build/Release'
    return '', ''


def plan(app):
    command, output = recipe(app['kind'], app['dir'], app['name'])
    tool = command.split(' ')[0]
    problems = []
    if tool and not shutil.which(tool):
        problems.append(f'"{tool}" is not installed on this PC. Install it, or change the command.')
    found = tauri_builder.iconfinder.find_icon(app['dir'])
    pkg = tauri_builder._json(os.path.join(app['dir'], 'package.json'))
    return {**app, 'version': str(pkg.get('version') or '1.0.0'), 'command': command, 'output': output,
            'problems': problems, 'setup': installer.resolve_engine('auto') == 'inno',
            'favicon': {'relative': found['relative'], 'dataUri': found['dataUri']} if found else None}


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
    try:
        icon = process_icon(clean['iconData'], work, safe_exe_name(name), job or _Printed())
        command = str((options or {}).get('command') or '').strip()
        output = str((options or {}).get('output') or '').strip()
        default_command, default_output = recipe(kind, folder, str((options or {}).get('project') or name))
        if not command or command == default_command:
            # the untouched suggestion also gets the chosen name, version, publisher and icon
            command, _ = recipe(kind, folder, str((options or {}).get('project') or name), {**clean, 'ico': icon})
        output = output or default_output
        if not command:
            return {'success': False, 'error': 'Type the command that builds this project.'}
        if output.replace('\\', '/').split('/')[0] == OUT:
            shutil.rmtree(os.path.join(folder, OUT), ignore_errors=True)
        root = tauri_builder.workspace_root(folder)
        if os.path.isfile(os.path.join(folder, 'package.json')) and not os.path.isdir(os.path.join(root, 'node_modules')):
            manager = tauri_builder.install_command(root)
            if jobs.run(' '.join(manager), cwd=root, shell=True).returncode != 0:
                return {'success': False, 'error': 'Installing the dependencies failed. The log shows the reason.'}
        if jobs.run(command, cwd=folder, shell=True).returncode != 0:
            return {'success': False, 'error': 'The build command failed. The log shows the reason.'}
        if kind == 'electron' and output == 'out':  # electron-forge: out/<app>-win32-x64
            made = [d for d in os.listdir(os.path.join(folder, 'out')) if '-win32-' in d]
            output = 'out/' + made[0] if made else output
        payload = output_folder(folder, output)
        program = main_program(payload, str((options or {}).get('program') or '').strip(), name)
        return _package(job or _Printed(), payload, program, name, version, clean['publisher'], icon, work, out_dir)
    except (ValueError, RuntimeError, OSError) as exc:
        return {'success': False, 'error': str(exc)}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _package(job, payload, program, name, version, publisher, icon, work, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    base = f'{safe_exe_name(name)}-{version}'
    warnings = []
    if installer.resolve_engine('auto') == 'inno':
        dest = installer.build_installer(job, work, program, safe_exe_name(name), name, version, publisher, icon,
                                         out_dir, 'inno', payload)
    else:  # the built-in installer needs the app to understand --uninstall, which other programs do not
        dest = shutil.make_archive(os.path.join(out_dir, base), 'zip', payload)
        warnings.append('Inno Setup is not installed, so this is a zip with the app, not an installer.')
    digest = installer.file_sha256(dest)
    with open(dest + '.sha256', 'w', newline='\n') as f:
        f.write(f'{digest}  {os.path.basename(dest)}\n')
    return {'success': True, 'path': dest, 'folder': out_dir, 'bytes': os.path.getsize(dest), 'warnings': warnings}


class _Printed:
    """Stands in for a job outside the app (tests, scripts)."""
    log = staticmethod(print)

    @staticmethod
    def run_cmd(cmd, cwd=None, **_):
        return jobs.run(cmd, cwd=cwd).returncode
