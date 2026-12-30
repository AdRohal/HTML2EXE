"""Pack a script and its files into a Windows program: portable .exe, application folder, Setup or MSI installer.

Used by the Node.js, PowerShell and Batch backends. The caller fills a staging folder; this module adds the launcher
(h2e/script_launcher.py), runs PyInstaller, checks the result and delivers it.
"""
import base64
import json
import os
import shutil
import subprocess
import uuid

from . import iconfinder, installer, projects, python_builder, script_launcher, secrets, signing, workspace
from .exe_build import python_for_pyinstaller, safe_exe_name
from .recipes import BuildError
from .security import is_safe_project_id, project_dir_for

SKIP = ('node_modules', '.git', '.github', '.vs', '.vscode', '.idea', '__pycache__', '.venv', 'venv', '*.log')
SELF_TEST = '--h2e-selftest-out='


def stage(source, dest, skip=SKIP, only=None):
    """Copy the project into the staging folder, without env files and development leftovers.

    ``only``: just these files (relative paths), for a script that is packed alone.
    """
    if only:
        for rel in only:
            target = os.path.join(dest, rel.replace('/', os.sep))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copy2(os.path.join(source, rel.replace('/', os.sep)), target)
        return dest
    base = shutil.ignore_patterns(*skip, workspace.MARKER)

    def ignore(folder, names):
        return set(base(folder, names)) | {n for n in names if secrets.is_env_file_name(n)}
    return shutil.copytree(source, dest, ignore=ignore, dirs_exist_ok=True)


class Build:
    """The folders and checked settings of one build. Raises BuildError when a setting cannot be used."""

    def __init__(self, job, folder, config, backend_id, label):
        self.job, self.folder, self.config, self.backend_id, self.label = job, os.path.abspath(folder), config, backend_id, label
        self.name = str(config.get('name') or os.path.basename(self.folder)).strip()
        if not is_safe_project_id(self.name):
            raise BuildError('The app name cannot contain any of: / \\ : * ? " < > |')
        self.exe_name = safe_exe_name(self.name)
        self.metadata_dir = project_dir_for(self.name)
        if self.metadata_dir is None:
            raise BuildError('This app name cannot be used. Choose another one.')
        self.out_type = config.get('outputType') or 'portable'
        self.version = installer.normalize_version(config.get('version'))
        self.publisher = installer.clean_publisher(config.get('publisher'))
        try:
            self.output_dir = workspace.resolve_output_dir(config.get('outputDir'), self.folder)
            if self.out_type == 'folder':
                workspace.check_app_folder(os.path.join(self.output_dir, self.exe_name), self.folder,
                                           (self.exe_name + '.exe', '_internal'))
            self.engine = ''
            if self.out_type in ('installer', 'msi'):
                self.engine = installer.resolve_engine('msi' if self.out_type == 'msi' else 'auto')
                if self.out_type == 'msi':
                    installer.msi_version(self.version)
        except (ValueError, RuntimeError) as exc:
            raise BuildError(str(exc)) from exc
        self.build_dir = os.path.join(self.metadata_dir, 'build')
        self.cache_dir = os.path.join(self.metadata_dir, 'cache')
        workspace.clean_build_files(self.build_dir)
        os.makedirs(self.build_dir, exist_ok=True)
        os.makedirs(self.output_dir, exist_ok=True)
        self.stage_dir = os.path.join(self.build_dir, 'stage')
        os.makedirs(self.stage_dir)

    def icon(self):
        data = self.config.get('iconData') or ''
        if not data and self.config.get('autoIcon', True) is not False:
            data, why = iconfinder.auto_icon_data(self.folder)
            if data:
                self.job.log(f'No icon chosen - using the one found in your project: {why}')
        return python_builder._prepare_icon(data or '', self.build_dir, self.exe_name)

    # ------------------------------------------------------------------------------------------------ the program
    def pack(self, launcher, extra_data=(), env_values=None):
        """Build the staged files plus launcher into dist/. Returns the path of the .exe."""
        job, build_dir = self.job, self.build_dir
        launcher = {'title': self.name, 'app_id': 'H2E-' + self.exe_name, 'build_id': uuid.uuid4().hex, **launcher}
        datas, hidden = [(self.stage_dir, '_app'), *extra_data], []
        if env_values:
            blob, share = secrets.encrypt_env(env_values, f'{launcher["app_id"]}:{launcher["build_id"]}')
            path = os.path.join(build_dir, 'secrets.bin')
            with open(path, 'wb') as fh:
                fh.write(blob)
            launcher.update(has_secrets=True, secret_share=base64.b64encode(share).decode('ascii'))
            datas.append((path, '_secrets'))
            hidden.append('cryptography.hazmat.primitives.ciphers.aead')
        main = os.path.join(build_dir, 'main.py')
        with open(main, 'w', encoding='utf-8') as fh:
            fh.write(script_launcher.render(launcher))
        version_file = os.path.join(build_dir, 'version-info.txt')
        with open(version_file, 'w', encoding='utf-8') as fh:
            fh.write(python_builder.version_info_text(self.name, self.version, self.publisher, self.exe_name))
        hooks = []
        if self.engine == 'builtin':
            hooks.append(os.path.join(build_dir, 'h2e_uninstall_hook.py'))
            with open(hooks[0], 'w', encoding='utf-8') as fh:
                fh.write(python_builder.uninstall_hook_source(self.name, self.exe_name))
        self.icon_path = self.icon()
        one_file = self.out_type == 'portable'
        spec = os.path.join(build_dir, self.exe_name + '.spec')
        with open(spec, 'w', encoding='utf-8') as fh:
            fh.write(python_builder.build_spec(main, build_dir, self.exe_name, datas, hidden, not launcher.get('hide_console'),
                                               self.icon_path, one_file, False, bool(self.config.get('uacAdmin')), version_file,
                                               hooks, ('tkinter', 'numpy', 'PIL')))
        dist = os.path.join(build_dir, 'dist')
        job.log('Packaging with PyInstaller...')
        if job.run_cmd(python_for_pyinstaller() + ['-m', 'PyInstaller', f'--distpath={dist}', '-y',
                                                   f'--workpath={os.path.join(build_dir, "work")}', spec], cwd=build_dir) != 0:
            raise BuildError('PyInstaller failed. See the log for details. (Is it installed? See System check.)')
        exe = os.path.join(dist, *([] if one_file else [self.exe_name]), self.exe_name + '.exe')
        if not os.path.isfile(exe):
            raise BuildError('PyInstaller finished but the program was not created.')
        try:
            signing.sign_file(exe, description=self.name, log=job.log)
        except RuntimeError as exc:
            raise BuildError(str(exc)) from exc
        return exe

    def self_test(self, exe):
        """The program checks its own contents; the script is not run, because it may change things on this PC."""
        if self.config.get('uacAdmin'):
            self.job.log('The start check is skipped: the program asks for administrator rights.')
            return {'ok': None, 'text': 'Not checked: the program asks for administrator rights. Run it once yourself.'}
        out = os.path.join(self.build_dir, 'selftest.json')
        if os.path.exists(out):
            os.remove(out)
        self.job.log('Verifying the new program...')
        try:
            subprocess.run([exe, SELF_TEST + out], timeout=120, capture_output=True, stdin=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            with open(out, encoding='utf-8') as fh:
                report = json.load(fh)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            report = {'ok': False, 'problem': str(exc)}
        if report['ok']:
            text = f'Checked: the program starts, and its files and runtime are in place. The script itself was not run.'
        else:
            text = f'The check did not pass: {report["problem"]}.'
        self.job.log(text)
        return {'ok': report['ok'], 'text': text}

    # ------------------------------------------------------------------------------------------------- delivery
    def deliver(self, exe, check, warnings=(), extra=None):
        """Move or wrap the finished program into the destination folder, and remember the project."""
        job, info = self.job, None
        app_mb = (workspace.folder_size(os.path.dirname(exe)) if self.out_type != 'portable' else os.path.getsize(exe)) / 1048576
        try:
            if self.out_type == 'folder':
                dest = workspace.deliver_app_folder(os.path.dirname(exe), os.path.join(self.output_dir, self.exe_name))
                final, where = os.path.join(dest, self.exe_name + '.exe'), dest
            elif self.engine:
                final = installer.build_installer(job, self.build_dir, exe, self.exe_name, self.name, self.version, self.publisher,
                                                  self.icon_path, self.output_dir, self.engine, payload_dir=os.path.dirname(exe),
                                                  **installer.msi_options(self.config))
                where = self.output_dir
                ok = installer.self_test(final, self.build_dir, job)['ok'] if self.engine == 'builtin' else True
                info = {'engine': self.engine, 'verified': ok, 'version': self.version, 'publisher': self.publisher,
                        'silent': installer.silent_command(final, self.engine)}
            else:
                final, where = os.path.join(self.output_dir, self.exe_name + '.exe'), self.output_dir
                shutil.copy2(exe, final)
        except (RuntimeError, OSError) as exc:
            raise BuildError(str(exc)) from exc
        size = round(app_mb if self.out_type == 'folder' else os.path.getsize(final) / 1048576, 1)
        self.register({'exePath': final, 'sizeMb': size, 'kind': self.out_type})
        workspace.clean_build_files(self.build_dir)
        job.log(f'BUILD SUCCESSFUL: {final} ({size} MB)')
        return {'success': True, 'kind': self.out_type, 'exePath': final, 'exeName': os.path.basename(final), 'folder': where,
                'sizeMb': size, 'installer': info, 'check': check, 'warnings': list(warnings), **(extra or {})}

    def register(self, result):
        projects.remember(self.metadata_dir, self.name, self.folder, self.backend_id, self.label,
                          {**self.config, 'version': self.version, 'publisher': self.publisher}, result)
