"""What a build backend is, and the report it gives about a project.

A backend answers three questions about a folder: is there something here I can build (``detect``), what exactly is it
and what would the result need (``inspect``), and please build it (``build``). ``detect`` and ``inspect`` only read.
"""
import os

from .. import iconfinder, installer, secrets, tool_installer

STANDALONE = 'standalone'                      # runs on any supported Windows PC, nothing else needed
BUNDLED_RUNTIME = 'bundled_runtime'            # carries its runtime, or uses the WebView2 that Windows has
SYSTEM_RUNTIME_LAUNCHER = 'system_runtime_launcher'   # starts a runtime that must already be on the target PC
UNKNOWN = 'unknown'                            # a person's own command: only they know what it makes
PACKAGING_MODELS = {
    STANDALONE: 'True standalone EXE',
    BUNDLED_RUNTIME: 'Bundled runtime',
    SYSTEM_RUNTIME_LAUNCHER: 'Runtime launcher',
    UNKNOWN: 'Depends on your build',
}
OUTPUTS = ('portable', 'folder', 'installer', 'msi')
NO_REQUIREMENTS = 'None. Everything it needs is inside.'
WEBVIEW2 = 'Microsoft Edge WebView2 runtime (already on Windows 11 and up-to-date Windows 10)'
VCRUNTIME = 'Microsoft Visual C++ runtime (already on most PCs)'
SKIP_DIRS = {'node_modules', '.git', '.github', '.vs', '.vscode', '.idea', '__pycache__', 'venv', '.venv', 'env', 'dist', 'build',
             'out', 'target', 'bin', 'obj', 'vendor', 'coverage', 'release'}
ENTRY_LIMIT = 30


def option(oid, kind, label, default, help='', choices=(), **extra):
    """One backend-specific setting for the UI. ``kind``: check | select | number | text | checklist."""
    return {'id': oid, 'type': kind, 'label': label, 'default': default, 'help': help,
            'choices': [{'value': v, 'label': text} for v, text in choices], **extra}


def missing(tool_id, reason, found=None):
    """A ``missingTools`` list: empty when the tool is there."""
    return [] if (found if found is not None else tool_installer.find(tool_id)) else [tool_installer.describe(tool_id, reason)]


def names_in(folder):
    try:
        return sorted(os.listdir(folder))
    except OSError:
        return []


def files_with(folder, *extensions):
    return [n for n in names_in(folder) if n.lower().endswith(extensions) and os.path.isfile(os.path.join(folder, n))]


def tree_summary(folder, skip=SKIP_DIRS, limit=20000):
    """How much would be packed: ``{'items': top-level names, 'count', 'bytes', 'truncated'}``."""
    count = size = 0
    truncated = False
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in skip]
        for name in files:
            if secrets.is_env_file_name(name):                   # never packed
                continue
            count += 1
            try:
                size += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
        if count > limit:
            truncated = True
            break
    items = [n + ('/' if os.path.isdir(os.path.join(folder, n)) else '') for n in names_in(folder)
             if n not in skip and not secrets.is_env_file_name(n)]
    return {'items': items[:12], 'more': max(0, len(items) - 12), 'count': count, 'bytes': size, 'truncated': truncated}


def is_personal(folder):
    """Desktop, Downloads, Documents or the user folder: other files there are private, not part of a project."""
    home = os.path.expanduser('~')
    return os.path.realpath(folder) in {os.path.realpath(os.path.join(home, d)) for d in ('', 'Desktop', 'Downloads', 'Documents')}


class Backend:
    id = ''
    label = ''
    category = 'custom'                        # web | script | desktop | custom
    maturity = 'ready'                         # ready | experimental

    def detect(self, folder):
        """Candidates in ``folder``: dicts made by :meth:`candidate`. Read-only and fast."""
        raise NotImplementedError

    def inspect(self, candidate):
        """The report for one candidate (:meth:`report`). Read-only."""
        raise NotImplementedError

    def build(self, candidate, config, job):
        """Build it. Writes only to ``config['outputDir']``, the app's own folders and temporary ones."""
        raise NotImplementedError

    # -------------------------------------------------------------------------------------------------- helpers
    def candidate(self, folder, root, name, score, **extra):
        """``score`` ranks candidates: the higher, the more clearly this is what the folder is about."""
        rel = os.path.relpath(folder, root)
        rel = '' if rel == '.' or rel.startswith('..') else rel.replace('\\', '/')
        return {'backendId': self.id, 'dir': folder, 'rel': rel, 'name': name, 'score': score - (40 if rel else 0), **extra}

    def report(self, candidate, **fields):
        """A complete inspection report: the given fields on top of safe defaults."""
        out = {**candidate, 'backendId': self.id, 'label': self.label, 'category': self.category, 'maturity': self.maturity,
               'version': '1.0.0', 'publisher': '', 'entryPoints': [], 'selectedEntry': '', 'dependencies': [], 'assets': None,
               'icon': None, 'packagingModel': UNKNOWN, 'targetRequirements': [], 'supportedOutputs': [], 'outputNotes': {},
               'missingTools': [], 'warnings': [], 'adds': [], 'notes': [], 'options': [], 'env': None, **fields}
        if out['packagingModel'] not in PACKAGING_MODELS:
            raise ValueError(f'{self.id}: unknown packaging model {out["packagingModel"]!r}')
        out['missingTools'] = list({t['id']: t for t in reversed(out['missingTools'])}.values())[::-1]     # each tool once
        out['packagingLabel'] = PACKAGING_MODELS[out['packagingModel']]
        self._outputs(out)
        return out

    @staticmethod
    def _outputs(out):
        """Offer MSI only when WiX is there, and say why an output cannot be chosen."""
        notes = out['outputNotes']
        if 'msi' in out['supportedOutputs']:
            if not installer.find_wix():
                out['supportedOutputs'] = [o for o in out['supportedOutputs'] if o != 'msi']
                notes['msi'] = 'Needs the WiX Toolset v4 or newer. Install it, or use the Setup installer instead.'
                out['msiTool'] = tool_installer.describe('wix', notes['msi'])
            else:
                out['wixEula'] = installer.wix_eula_id()
        for kind in OUTPUTS:
            if kind not in out['supportedOutputs']:
                notes.setdefault(kind, 'Not available for this kind of project.')

    @staticmethod
    def find_icon(folder):
        found = iconfinder.find_icon(folder)
        return {'relative': found['relative'], 'dataUri': found['dataUri']} if found else None

