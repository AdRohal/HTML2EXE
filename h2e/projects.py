"""The projects list: metadata in ``Documents\\HTML2EXE\\<name>``. A web project also has a temporary working copy in Downloads."""
import json
import os
from datetime import datetime

from . import dashboard, templates, workspace
from .analyzer import ProjectAnalyzer
from .security import is_safe_project_id, project_dir_for


NEVER_SAVED = ('iconData', 'envAdd')                             # envAdd: passwords that were typed for one build


def now():
    return datetime.now().isoformat(timespec='seconds')


def _read(metadata_dir):
    try:
        with open(os.path.join(metadata_dir, 'project.json'), encoding='utf-8') as fh:
            meta = json.load(fh)
        return meta if isinstance(meta, dict) else {}
    except (OSError, ValueError):
        return {}


def remember(metadata_dir, name, folder, backend_id, label, config, result, app=None):
    """Write the record of a Build App project, so that it is listed and Rebuild can fill in the same settings."""
    os.makedirs(metadata_dir, exist_ok=True)
    old = _read(metadata_dir)
    meta = {'name': name, 'kind': 'universal', 'backendId': backend_id, 'sourceFolder': folder, 'downloadFolder': '',
            'version': str(config.get('version') or '1.0.0'), 'author': str(config.get('publisher') or ''), 'description': '',
            'created': old.get('created') or datetime.now().isoformat(timespec='seconds'), 'app': app or {},
            'options': {k: v for k, v in config.items() if k not in NEVER_SAVED},
            'analysis': {'framework': backend_id, 'frameworkLabel': label, 'projectType': label, 'support': 'supported', 'notes': [],
                         'frameworks': [], 'technologies': []},
            'builds': old.get('builds', [])}
    with open(os.path.join(metadata_dir, 'project.json'), 'w', encoding='utf-8') as fh:
        json.dump(meta, fh, indent=2, ensure_ascii=False)
    dashboard.record_build(metadata_dir, result)


def remember_web(project_id, backend_id, candidate, config, result):
    """Add the settings of a Build App website to its record, so that Rebuild can fill them in again."""
    metadata_dir = project_dir_for(project_id)
    meta = _read(metadata_dir)
    meta.update(kind='universal', backendId=backend_id, app={'kind': str(candidate.get('kind') or '')},
                options={k: v for k, v in config.items() if k not in NEVER_SAVED})
    with open(os.path.join(metadata_dir, 'project.json'), 'w', encoding='utf-8') as fh:
        json.dump(meta, fh, indent=2, ensure_ascii=False)
    dashboard.record_build(metadata_dir, result)


def remember_app(name, folder, backend_id, label, config, result, app):
    """:func:`remember` for a desktop app. Another project that has the same name keeps its record. Never fails a build."""
    folder = os.path.abspath(folder)
    try:
        for n in range(1, 100):
            metadata_dir = project_dir_for(name if n == 1 else f'{name} ({n})')
            if metadata_dir is None:
                return
            meta = _read(metadata_dir)
            same = (meta.get('backendId'), meta.get('app')) == (backend_id, app) and \
                os.path.normcase(str(meta.get('sourceFolder'))) == os.path.normcase(folder)
            if same or not os.path.exists(metadata_dir):
                return remember(metadata_dir, name, folder, backend_id, label, config, result, app)
    except OSError as exc:
        print(f'The app was built, but it could not be added to Projects: {exc}')


def create(data):
    """Create or update a web project. Returns ``(result, http_status)``."""
    name = data.get('name', '')
    folder = data.get('folderPath', '')
    if not name:
        return {'error': 'Project name is required'}, 400
    if not is_safe_project_id(name):
        return {'error': 'Project name cannot contain any of: / : * ? " < > | or a backslash'}, 400

    metadata_dir = project_dir_for(name)
    working = workspace.working_copy_path(name, folder) if folder else os.path.join(workspace.downloads_root(), name)
    print(f'Project "{name}" from {folder or "a template"}')
    os.makedirs(working, exist_ok=True)
    os.makedirs(metadata_dir, exist_ok=True)

    if not folder:                                                 # no source folder: start from a template
        if not os.path.isfile(os.path.join(working, 'index.html')):
            templates.write_template(working, str(data.get('template') or 'blank'))
        folder = working
    old = _read(metadata_dir)
    meta = {
        'name': name,
        'builds': old.get('builds', []),
        'author': data.get('author', ''),
        'version': data.get('version', '1.0.0'),
        'description': data.get('description', ''),
        'sourceFolder': folder,
        'downloadFolder': working,
        'created': old.get('created') or datetime.now().isoformat(),
        'analysis': ProjectAnalyzer(folder).analyze(),
    }
    with open(os.path.join(metadata_dir, 'project.json'), 'w', encoding='utf-8') as fh:
        json.dump(meta, fh, indent=2, ensure_ascii=False)

    if os.path.isdir(folder) and os.path.realpath(folder) != os.path.realpath(working):
        print('Preparing the working copy...')
        print(f'Copied {workspace.sync_working_copy(folder, working, log=print)} items')
    return {'success': True, 'message': f'Project "{name}" created successfully!', 'downloadFolder': working,
            'metadataFolder': metadata_dir}, 200
