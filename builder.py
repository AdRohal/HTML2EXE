"""
HTML to EXE Builder - GUI Application
Professional UI for managing projects and building EXEs
"""

import os
import sys
import json
import webview
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
import argparse
import subprocess
import shutil
import webbrowser
import tkinter as tk
from tkinter import filedialog
import secrets

# Force UTF-8 encoding for console output to support emojis and Unicode
if sys.stdout and hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if sys.stderr and hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

from h2e import dashboard, iconfinder, jobs, projects, python_builder, syscheck  # noqa: E402
from h2e import secrets as envsecrets  # noqa: E402
from h2e import source_builder, tauri_builder  # noqa: E402
from h2e import tool_installer  # noqa: E402
from h2e import workspace  # noqa: E402
from h2e.backends import registry, source_backend  # noqa: E402
from h2e.analyzer import ProjectAnalyzer, walk_project  # noqa: E402
from h2e.android_builder import AndroidBuilder  # noqa: E402
from h2e.exe_build import build_exe  # noqa: E402
from h2e.explain import explain  # noqa: E402
from h2e.security import API_TOKEN, is_safe_project_id, project_dir_for  # noqa: E402,F401
from h2e.window import Controls  # noqa: E402


def _pywebview_version():
    """pywebview has no __version__ attribute; ask the package metadata."""
    try:
        from importlib.metadata import version
        return version('pywebview')
    except Exception:
        return 'unknown'


class LocalServer(ThreadingHTTPServer):
    request_queue_size = 128                # the default of 5 refuses files when the page loads many at once


class BuilderHTTPHandler(SimpleHTTPRequestHandler):
    """HTTP handler for serving builder UI and API"""
    
    builder_root = None

    def handle_error(self, request, client_address):
        """Suppress harmless connection-aborted errors (client closed window)."""
        import sys
        exc = sys.exc_info()[1]
        if isinstance(exc, ConnectionAbortedError):
            return
        super().handle_error(request, client_address)
    
    def _is_authorized(self):
        """Check Host, Origin and API token for /api/ requests."""
        port = self.server.server_address[1]
        allowed_hosts = {f'localhost:{port}', f'127.0.0.1:{port}'}
        if self.headers.get('Host', '') not in allowed_hosts:
            return False
        origin = self.headers.get('Origin')
        if origin and origin not in {f'http://{h}' for h in allowed_hosts}:
            return False
        supplied = self.headers.get('X-Builder-Token', '')
        return secrets.compare_digest(supplied.encode(), API_TOKEN.encode())

    def _reject(self):
        # Drain a small request body first: answering 403 with unread data makes Windows reset the
        # connection, and the client would see a network error instead of a clean 403.
        try:
            length = int(self.headers.get('Content-Length') or 0)
            if 0 < length <= 1_000_000:
                self.rfile.read(length)
        except (ValueError, OSError):
            pass
        self.close_connection = True
        self.send_error(403, "Forbidden")

    def do_GET(self):
        """Handle GET requests"""
        # Parse URL
        parsed = urlparse(self.path)
        path = parsed.path
        
        # API endpoints
        if path.startswith('/api/'):
            if not self._is_authorized():
                return self._reject()
            self.query = parse_qs(parsed.query)
            self.handle_api_request(path[5:], 'GET')
            return
        
        # Serve builder UI
        if path == '/' or path == '/index.html':
            self.serve_file('builder_ui/index.html')
            return
        
        # Serve static files
        static_files = {
            '/style.css': 'builder_ui/style.css',
            '/app.js': 'builder_ui/app.js',
        }
        
        # Serve assets (images, etc)
        if path.startswith('/assets/'):
            asset_path = 'builder_ui' + path
            self.serve_file(asset_path)
            return
        
        if path in static_files:
            self.serve_file(static_files[path])
            return
        
        self.send_error(404, "Not Found")
    
    def do_POST(self):
        """Handle POST requests"""
        parsed = urlparse(self.path)
        path = parsed.path
        
        if path.startswith('/api/'):
            if not self._is_authorized():
                return self._reject()
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length).decode('utf-8')
            self.handle_api_request(path[5:], 'POST', body)
            return
        
        self.send_error(404, "Not Found")
    
    def do_PUT(self):
        """Handle PUT requests"""
        parsed = urlparse(self.path)
        path = parsed.path
        
        if path.startswith('/api/'):
            if not self._is_authorized():
                return self._reject()
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length).decode('utf-8')
            self.handle_api_request(path[5:], 'PUT', body)
            return
        
        self.send_error(404, "Not Found")
    
    def do_DELETE(self):
        """Handle DELETE requests"""
        parsed = urlparse(self.path)
        path = parsed.path
        
        if path.startswith('/api/'):
            if not self._is_authorized():
                return self._reject()
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length).decode('utf-8')
            self.handle_api_request(path[5:], 'DELETE', body)
            return
        
        self.send_error(404, "Not Found")
    
    query = {}

    @staticmethod
    def remember_source_build(folder, data, result):
        """List an app made with Source to EXE under Projects; Rebuild opens it in Build App."""
        kind = str(data.get('kind') or '')
        name = str(data.get('name') or '').strip() or (tauri_builder.product(folder)[0] if kind == 'tauri' else os.path.basename(os.path.abspath(folder)))
        config = {'name': name, 'version': data.get('version'), 'publisher': data.get('publisher'), 'outputDir': data.get('outputDir'),
                  'outputType': data.get('outputType') or ('folder' if kind == 'rust' else 'installer'),
                  'options': {k: data[k] for k in ('command', 'output', 'program', 'exclude') if data.get(k)}}
        size = {'exePath': result.get('exePath') or result.get('path', ''), 'kind': result.get('kind', 'installer'),
                'sizeMb': round(result.get('bytes', 0) / 1048576, 1)}
        projects.remember_app(name, folder, 'custom' if kind == 'custom' else 'source', source_backend.LABELS.get(kind, 'Desktop app'), config, size,
                              {'kind': kind, 'project': str(data.get('project') or '')})

    ASYNC_ENDPOINTS = ('build-project', 'convert-python-to-exe', 'build-android', 'build-source', 'build-universal',
                       'install-tool')

    @staticmethod
    def _run_built(job_id):
        job = jobs.get_job(job_id)
        if not job or job.kind not in BuilderHTTPHandler.ASYNC_ENDPOINTS or job.kind == 'install-tool' or job.status != 'done':
            return {'success': False, 'error': 'That build is not known any more. Open its folder instead.'}
        path = str((job.result or {}).get('exePath') or '')
        if not path.lower().endswith(('.exe', '.msi')) or not os.path.isfile(path):
            return {'success': False, 'error': 'The program is not there any more. Was it moved or deleted?'}
        os.environ['PYINSTALLER_RESET_ENVIRONMENT'] = '1'         # the app must not think it is a part of the builder
        try:
            os.startfile(path, cwd=os.path.dirname(path))
        except OSError as exc:
            return {'success': False, 'error': f'Windows did not start it: {exc.strerror or exc}'}
        finally:
            os.environ.pop('PYINSTALLER_RESET_ENVIRONMENT', None)
        return {'success': True}

    def _start_async(self, endpoint, body):
        """Run a long endpoint as a background job and return its id."""
        def run(job):
            responder = _CapturingHandler.__new__(_CapturingHandler)
            responder.captured = None
            responder.query = {}
            responder.handle_api_request(endpoint, 'POST', body)
            data, status = responder.captured or ({'success': False, 'error': 'No result'}, 500)
            if status >= 400 and not data.get('error'):
                data['error'] = f'Failed (HTTP {status})'
            if endpoint != 'install-tool' and data.get('error') and not data.get('explain') and not job.cancel_requested:
                why = explain(job.snapshot()['lines'], data['error'])
                if why and why['tool']:                           # offer to install it, unless it is there already
                    why['tool'] = None if tool_installer.find(why['tool']) else tool_installer.describe(why['tool'], 'The build needs it.')
                data['explain'] = why
            return data
        job = jobs.start_job(endpoint, run)
        self.send_json({'success': True, 'jobId': job.id})

    def handle_api_request(self, endpoint, method, body=None):
        """Handle API requests"""
        if method == 'POST' and endpoint in self.ASYNC_ENDPOINTS and body:
            try:
                wants_async = bool(json.loads(body).get('async'))
            except ValueError:
                wants_async = False
            if wants_async and not isinstance(self, _CapturingHandler):
                return self._start_async(endpoint, body)
        try:
            if endpoint == 'projects' and method == 'GET':
                # List all existing projects from Documents/HTML2EXE folder
                try:
                    found = []
                    user_home = os.path.expanduser('~')
                    projects_dir = os.path.join(user_home, 'Documents', 'HTML2EXE')
                    
                    print(f"\n📂 Searching for projects in: {projects_dir}")
                    
                    if os.path.exists(projects_dir):
                        project_list = os.listdir(projects_dir)
                        print(f"Found {len(project_list)} project folder(s)")
                        
                        for project_name in project_list:
                            project_path = os.path.join(projects_dir, project_name)
                            if os.path.isdir(project_path):
                                # Check if it has project.json
                                project_json_path = os.path.join(project_path, 'project.json')
                                project_meta = {}
                                if not os.path.isfile(project_json_path):
                                    continue                       # only caches of a build that never finished
                                
                                print(f"  ✓ Loading: {project_name}")
                                
                                if os.path.exists(project_json_path):
                                    try:
                                        with open(project_json_path, 'r', encoding='utf-8') as f:
                                            project_meta = json.load(f)
                                    except Exception as e:
                                        print(f"    ⚠️  Error reading metadata: {e}")
                                
                                project_info = {
                                    'id': project_name,
                                    'name': project_meta.get('name', project_name),
                                    'path': project_path,
                                    'downloadFolder': project_meta.get('downloadFolder', ''),
                                    'sourceFolder': project_meta.get('sourceFolder', ''),
                                    'description': project_meta.get('description', ''),
                                    'version': project_meta.get('version', 'unknown'),
                                    'author': project_meta.get('author', ''),
                                    'created': project_meta.get('created', ''),
                                    'kind': project_meta.get('kind', ''),
                                    'backendId': project_meta.get('backendId', ''),
                                    'options': project_meta.get('options') or {},
                                    'app': project_meta.get('app') or {},
                                    'analysis': project_meta.get('analysis', {
                                        'projectType': 'Unknown',
                                        'frameworks': [],
                                        'technologies': []
                                    })
                                }
                                found.append(project_info)
                    else:
                        print(f"  Projects directory does not exist yet")
                    
                    print(f"Returning {len(found)} project(s)\n")
                    self.send_json({'success': True, 'projects': found})
                except Exception as e:
                    print(f"❌ Error listing projects: {e}")
                    self.send_json({'error': str(e)}, 500)
            
            elif endpoint == 'system-info' and method == 'GET':
                info = {
                    'python_version': f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
                    'platform': sys.platform,
                    'pywebview_version': _pywebview_version(),
                }
                self.send_json(info)
            
            elif endpoint == 'settings' and method == 'GET':
                self.send_json({
                    'serverPort': 8000,
                    'windowWidth': 1024,
                    'windowHeight': 768,
                })
            
            elif endpoint == 'scan-folder' and method == 'POST':
                # Get folder path from request body
                if body:
                    # body is already decoded as string
                    data = json.loads(body)
                    folder_path = data.get('folderPath', '')
                    
                    # Create builder instance to scan folder
                    builder = HTMLToEXEBuilder()
                    result = builder.scan_folder(folder_path)
                    self.send_json(result)
                else:
                    self.send_json({'error': 'No folder path provided'}, 400)
            
            elif endpoint == 'analyze-project' and method == 'POST':
                # Analyze a project folder
                if body:
                    data = json.loads(body)
                    folder_path = data.get('folderPath', '')
                    
                    analyzer = ProjectAnalyzer(folder_path)
                    analysis = analyzer.analyze()
                    self.send_json({'success': True, 'analysis': analysis})
                else:
                    self.send_json({'error': 'No folder path provided'}, 400)
            
            elif endpoint == 'browse-folder' and method == 'POST':
                # Open Windows folder browser dialog
                try:
                    data = json.loads(body) if body else {}
                    title = str(data.get('title') or 'Select a folder')[:120]
                    initial = str(data.get('initialDir') or '').strip()
                    if not initial or not os.path.isdir(initial):
                        initial = os.path.expanduser('~')
                    # Hide the root window
                    root = tk.Tk()
                    root.withdraw()
                    root.attributes('-topmost', True)
                    
                    # Open folder dialog, or a file dialog for a single script
                    if data.get('file') is True:
                        folder_path = filedialog.askopenfilename(title=title, initialdir=initial, filetypes=[
                            ('Scripts', ' '.join('*' + ext for ext in registry.SCRIPT_TYPES))])
                    else:
                        folder_path = filedialog.askdirectory(
                            title=title,
                            initialdir=initial
                        )
                    
                    root.destroy()
                    
                    if folder_path:
                        self.send_json({'success': True, 'folderPath': os.path.normpath(folder_path)})
                    else:
                        self.send_json({'success': False, 'cancelled': True})
                except Exception as e:
                    self.send_json({'error': f'Failed to open folder dialog: {str(e)}'}, 500)
            
            elif endpoint == 'build-project' and method == 'POST':
                # Build project to EXE (HTML / frameworks / PHP). See h2e/exe_build.py
                try:
                    data = json.loads(body) if body else {}
                    job = jobs.current_job() or jobs.Job('exe')
                    result = build_exe(data, job)
                    if result.get('success'):
                        dashboard.record_for_project(data.get('projectId'), result)
                        self.send_json(result)
                    else:
                        self.send_json(result, 400)
                except jobs.JobCancelled:
                    raise
                except Exception as e:
                    import traceback
                    traceback.print_exc()
                    self.send_json({'success': False, 'error': f'Build error: {str(e)}'}, 500)

            elif endpoint == 'system-check' and method == 'GET':
                self.send_json(syscheck.run_checks(AndroidBuilder.check_prerequisites))

            elif endpoint == 'job-status' and method == 'GET':
                job = jobs.get_job((self.query.get('id') or [''])[0])
                if not job:
                    self.send_json({'error': 'Unknown job'}, 404)
                else:
                    since = int((self.query.get('since') or ['0'])[0] or 0)
                    self.send_json(job.snapshot(since))

            elif endpoint == 'job-cancel' and method == 'POST':
                data = json.loads(body) if body else {}
                job = jobs.get_job(data.get('id', ''))
                if job:
                    job.cancel()
                self.send_json({'success': bool(job)})

            elif endpoint == 'create-project' and method == 'POST':
                # Create/register a new project. See h2e/projects.py
                if not body:
                    self.send_json({'error': 'No project data provided'}, 400)
                else:
                    try:
                        self.send_json(*projects.create(json.loads(body)))
                    except Exception as e:
                        import traceback
                        traceback.print_exc()
                        self.send_json({'error': f'Failed to create project: {str(e)}'}, 500)

            elif endpoint in ('minimize-window', 'maximize-window', 'drag-window') and method == 'POST':
                # The title bar and edges of the page. See h2e/window.py
                controls = getattr(BuilderHTTPHandler, 'window_controls', None)
                try:
                    if controls is None:
                        self.send_json({'success': False, 'message': 'Window instance not available'})
                        return
                    if endpoint == 'minimize-window':
                        controls.minimize()
                    elif endpoint == 'maximize-window':
                        controls.toggle_maximize()
                    else:
                        controls.drag((json.loads(body) if body else {}).get('part'))
                    self.send_json({'success': True})
                except ValueError as e:
                    self.send_json({'error': str(e)}, 400)
                except Exception as e:
                    self.send_json({'error': f'The window did not respond: {e}'}, 500)

            elif endpoint == 'close-window' and method == 'POST':
                """Close the application"""
                try:
                    if hasattr(BuilderHTTPHandler, 'window_instance') and BuilderHTTPHandler.window_instance:
                        BuilderHTTPHandler.window_instance.destroy()
                    self.send_json({'success': True, 'message': 'Window closed'})
                except Exception as e:
                    self.send_json({'error': f'Window close error: {str(e)}'}, 500)
            
            elif endpoint == 'convert-python-to-exe' and method == 'POST':
                if not body:
                    self.send_json({'error': 'No project data provided'}, 400)
                else:
                    try:
                        payload = json.loads(body)
                    except ValueError:
                        self.send_json({'error': 'Request body is not valid JSON'}, 400)
                        return
                    result, status = python_builder.convert(payload)
                    self.send_json(result, status)

            elif endpoint == 'find-icon' and method == 'POST':
                data = json.loads(body) if body else {}
                folder = str(data.get('folderPath', ''))
                found = iconfinder.find_icon(os.path.abspath(folder)) if folder and os.path.isdir(folder) else None
                if found:
                    found.pop('path', None)               # the page needs the picture and the name, not the disk path
                self.send_json({'success': True, 'found': bool(found), **(found or {})})

            elif endpoint == 'dashboard' and method == 'GET':
                self.send_json(dashboard.stats())

            elif endpoint == 'analyze-python' and method == 'POST':
                data = json.loads(body) if body else {}
                try:
                    self.send_json(python_builder.analyze(str(data.get('pythonPath', ''))))
                except FileNotFoundError as exc:
                    self.send_json({'error': str(exc)}, 404)
                except ValueError as exc:
                    self.send_json({'error': str(exc)}, 400)

            elif endpoint in ('analyze-source', 'build-source') and method == 'POST':
                data = json.loads(body) if body else {}
                folder = str(data.get('folderPath', ''))
                if not folder or not os.path.isdir(folder):
                    self.send_json({'success': False, 'error': 'That folder does not exist. Check the path and try again.'}, 400)
                elif endpoint == 'analyze-source':
                    apps = []
                    for app in source_builder.find_apps(folder) + [source_builder.custom(folder)]:
                        try:
                            apps.append(source_builder.plan(app))
                        except (OSError, ValueError) as exc:
                            apps.append({**app, 'problems': [f'Could not read this app: {exc}']})
                    self.send_json({'success': True, 'folder': os.path.abspath(folder), 'apps': apps})
                else:
                    result = source_builder.build(folder, str(data.get('kind', '')), data.get('exclude') or [],
                                                  out_dir=str(data.get('outputDir') or '').strip(), options=data)
                    if result['success']:
                        self.remember_source_build(folder, data, result)
                    self.send_json(result, 200 if result['success'] else 500)

            elif endpoint == 'inspect-folder' and method == 'POST':
                # What is in this folder, and what could be built from it? Reads only. See h2e/backends/
                data = json.loads(body) if body else {}
                try:
                    self.send_json(registry.inspect_folder(data.get('folderPath') or '', data.get('only')))
                except (FileNotFoundError, ValueError) as exc:
                    self.send_json({'success': False, 'error': str(exc)}, 400)

            elif endpoint == 'build-universal' and method == 'POST':
                data = json.loads(body) if body else {}
                try:
                    result = registry.build(data.get('backendId'), data.get('candidate') or {}, data.get('config') or {},
                                            jobs.current_job() or jobs.Job('universal'))
                except ValueError as exc:
                    result = {'success': False, 'error': str(exc)}
                self.send_json(result, 200 if result['success'] else 400)

            elif endpoint == 'run-built' and method == 'POST':
                # Starts what a finished build made. The page sends the id of the build, never a path
                data = json.loads(body) if body else {}
                result = self._run_built(str(data.get('jobId') or ''))
                self.send_json(result, 200 if result['success'] else 400)

            elif endpoint == 'install-tool' and method == 'POST':
                # Only ids from the fixed list in h2e/tool_installer.py; never a command from the page
                data = json.loads(body) if body else {}
                result = tool_installer.install(data.get('toolId'), data.get('acceptedLicense'))
                self.send_json(result, 200 if result['success'] else 400)

            elif endpoint == 'env-scan' and method == 'POST':
                data = json.loads(body) if body else {}
                folder = str(data.get('folderPath', ''))
                if not folder or not os.path.isdir(folder):
                    self.send_json({'error': 'Invalid folder path'}, 400)
                else:
                    self.send_json({'success': True, **envsecrets.describe(os.path.abspath(folder))})

            elif endpoint == 'open-url' and method == 'POST':
                # "Install Node.js" style links: open in the default browser, https only
                data = json.loads(body) if body else {}
                url = str(data.get('url', ''))
                if url.startswith('https://') and len(url) < 400:
                    webbrowser.open(url)
                    self.send_json({'success': True})
                else:
                    self.send_json({'success': False, 'error': 'Only https links can be opened'}, 400)

            elif endpoint == 'open-folder' and method == 'POST':
                try:
                    data = json.loads(body) if body else {}
                    folder_path = data.get('folderPath', '')
                    relative = data.get('relative', False)
                    if relative:
                        user_home = os.path.expanduser('~')
                        folder_path = os.path.join(user_home, folder_path.replace('/', os.sep))
                    if folder_path and os.path.exists(folder_path):
                        subprocess.Popen(['explorer', os.path.abspath(folder_path)])
                        self.send_json({'success': True})
                    elif folder_path:
                        parent = os.path.dirname(folder_path)
                        if os.path.exists(parent):
                            subprocess.Popen(['explorer', os.path.abspath(parent)])
                            self.send_json({'success': True})
                        else:
                            self.send_json({'success': False, 'error': 'Folder not found'})
                    else:
                        self.send_json({'success': False, 'error': 'No folder path provided'})
                except Exception as e:
                    self.send_json({'error': str(e)}, 500)

            elif endpoint == 'delete-project' and method == 'POST':
                try:
                    data = json.loads(body) if body else {}
                    project_id = data.get('projectId', '')
                    if not project_id:
                        self.send_json({'error': 'No project ID provided'}, 400)
                        return
                    metadata_dir = project_dir_for(project_id)
                    if metadata_dir is None:
                        self.send_json({'error': 'Invalid project ID'}, 400)
                        return
                    if os.path.exists(metadata_dir):
                        try:
                            with open(os.path.join(metadata_dir, 'project.json'), encoding='utf-8') as fh:
                                meta = json.load(fh)
                            workspace.remove_working_copy(meta.get('downloadFolder', ''), meta.get('sourceFolder', ''))
                        except (OSError, ValueError):
                            pass
                        shutil.rmtree(metadata_dir)
                        print(f"✅ Deleted project: {project_id}")
                        self.send_json({'success': True, 'message': f'Project {project_id} deleted'})
                    else:
                        self.send_json({'success': True, 'message': 'Project not found on disk (already removed)'})
                except Exception as e:
                    self.send_json({'error': str(e)}, 500)

            elif endpoint == 'check-android-prereqs' and method == 'GET':
                result = AndroidBuilder.check_prerequisites()
                self.send_json(result)

            elif endpoint == 'build-android' and method == 'POST':
                if body:
                    try:
                        data = json.loads(body)
                        builder = AndroidBuilder()
                        result = builder.build(data)
                        self.send_json(result)
                    except jobs.JobCancelled:
                        raise
                    except Exception as e:
                        import traceback
                        traceback.print_exc()
                        self.send_json({'success': False, 'error': str(e)}, 500)
                else:
                    self.send_json({'error': 'No build data provided'}, 400)

            else:
                self.send_json({'error': 'Endpoint not found'}, 404)

        except jobs.JobCancelled:
            raise          # the job runner reports "cancelled", not a 500
        except Exception as e:
            self.send_json({'error': str(e)}, 500)
    
    def serve_file(self, file_path):
        """Serve a static file"""
        ui_root = os.path.realpath(os.path.join(self.builder_root, 'builder_ui'))
        full_path = os.path.realpath(os.path.join(self.builder_root, file_path))

        # Never serve anything outside builder_ui/ (blocks ../ traversal)
        try:
            inside = os.path.commonpath([ui_root, full_path]) == ui_root
        except ValueError:
            inside = False
        if not inside:
            self.send_error(403, "Forbidden")
            return

        if not os.path.isfile(full_path):
            self.send_error(404, "File Not Found")
            return

        try:
            with open(full_path, 'rb') as f:
                content = f.read()

            if file_path.endswith('index.html'):
                # Give our own page the API token and make every same-origin
                # fetch('/api/...') carry it.
                bootstrap = (
                    '<script>(function(){var t=' + json.dumps(API_TOKEN) + ';'
                    'var f=window.fetch;window.fetch=function(u,o){'
                    'o=o||{};var s=(typeof u==="string")?u:(u&&u.url)||"";'
                    'if(s.indexOf("/api/")!==-1){var h=new Headers(o.headers||{});'
                    'h.set("X-Builder-Token",t);o.headers=h;}'
                    'return f.call(this,u,o);};})();</script>'
                ).encode('utf-8')
                content = content.replace(b'<head>', b'<head>' + bootstrap, 1)
            
            # Set content type
            content_type = self.guess_type(file_path)
            self.send_response(200)
            self.send_header('Content-type', content_type)
            self.send_header('Content-Length', len(content))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(content)
        except Exception as e:
            self.send_error(500, str(e))
    
    def send_json(self, data, status=200):
        """Send JSON response"""
        response = json.dumps(data).encode('utf-8')
        try:
            self.send_response(status)
            self.send_header('Content-type', 'application/json')
            self.send_header('Content-Length', len(response))
            self.end_headers()
            self.wfile.write(response)
        except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError):
            pass  # Client closed connection (e.g. window destroyed) — harmless
    
    def guess_type(self, path):
        """Guess MIME type"""
        if path.endswith('.css'):
            return 'text/css'
        elif path.endswith('.js'):
            return 'application/javascript'
        elif path.endswith('.json'):
            return 'application/json'
        elif path.endswith('.html'):
            return 'text/html'
        else:
            return 'application/octet-stream'
    
    def log_message(self, format, *args):
        """Suppress server logging"""
        pass


class _CapturingHandler(BuilderHTTPHandler):
    """Runs API code inside a background job and captures send_json()."""
    captured = None

    def send_json(self, data, status=200):
        self.captured = (data, status)


class HTMLToEXEBuilder:
    """Main builder application"""
    
    def __init__(self, projects_dir='projects', port=8000):
        self.projects_dir = os.path.abspath(projects_dir)
        self.port = port
        self.server_url = f"http://localhost:{port}"
        
        # Create projects directory if it doesn't exist
        try:
            os.makedirs(self.projects_dir, exist_ok=True)
        except OSError:                                          # installed for everyone in Program Files
            pass
    
    def start_server(self):
        """Start HTTP server"""
        # Handle both frozen (PyInstaller) and normal Python execution
        if getattr(sys, 'frozen', False):
            # Running as PyInstaller executable
            builder_root = sys._MEIPASS
        else:
            # Running as normal Python script
            builder_root = os.path.dirname(os.path.abspath(__file__))
        
        BuilderHTTPHandler.builder_root = builder_root
        
        # Threaded: one slow request (a big folder scan, the native folder dialog) must not freeze
        # the window, the job log polling or the title-bar buttons.
        server = LocalServer(('localhost', self.port), BuilderHTTPHandler)
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        
        return server
    
    def launch_ui(self):
        """Launch the builder UI in PyWebView"""
        server = self.start_server()
        
        # Get screen dimensions to center the window
        try:
            # Get monitor dimensions using tkinter
            root = tk.Tk()
            root.withdraw()  # Hide the window
            screen_width = root.winfo_screenwidth()
            screen_height = root.winfo_screenheight()
            root.destroy()
            
            # Calculate window size: 85% of screen, capped at 1400x860
            window_width = min(int(screen_width * 0.85), 1400)
            window_height = min(int(screen_height * 0.85), 860)
            x_position = (screen_width - window_width) // 2
            y_position = (screen_height - window_height) // 2

            print(f"Monitor resolution: {screen_width}x{screen_height}")
            print(f"Window position: ({x_position}, {y_position})")
        except Exception as e:
            print(f"Warning: Could not get screen dimensions: {e}")
            window_width = 1280
            window_height = 800
            x_position = 100
            y_position = 100

        # Create window with frameless style and custom controls
        window = webview.create_window(
            title='HTML to EXE Builder',
            url=self.server_url,
            width=window_width,
            height=window_height,
            x=x_position,
            y=y_position,
            resizable=True,
            min_size=(1024, 600),
            frameless=True,
            easy_drag=False,                                    # only the title bar moves the window, not the whole page
            background_color='#0f172a'
        )
        
        # Store window instance for API access
        BuilderHTTPHandler.window_instance = window
        BuilderHTTPHandler.window_controls = Controls(window)
        
        try:
            webview.start(debug=False)
        except Exception as e:
            print(f"Error: {e}")
        finally:
            server.shutdown()
    
    def scan_folder(self, folder_path):
        """Scan folder for HTML/CSS/JS files and return structure with analysis"""
        try:
            folder_path = os.path.abspath(folder_path)
            
            # Check if folder exists
            if not os.path.isdir(folder_path):
                return {'error': 'Invalid folder path'}
            
            # Find main HTML file
            html_files = []
            css_files = []
            js_files = []
            asset_files = []
            total_files = 0
            
            for root, file in walk_project(folder_path):
                if True:
                    total_files += 1
                    if file.endswith('.html'):
                        html_files.append(os.path.relpath(os.path.join(root, file), folder_path))
                    elif file.endswith(('.css', '.scss', '.sass')):
                        css_files.append(os.path.relpath(os.path.join(root, file), folder_path))
                    elif file.endswith('.js'):
                        js_files.append(os.path.relpath(os.path.join(root, file), folder_path))
                    elif file.endswith(('png', '.jpg', '.jpeg', '.gif', '.svg', '.webp', '.ico')):
                        asset_files.append(os.path.relpath(os.path.join(root, file), folder_path))
            
            # Find entry point (index.html or first HTML file)
            entry_file = None
            if 'index.html' in html_files:
                entry_file = 'index.html'
            elif html_files:
                entry_file = html_files[0]
            
            # Extract folder name for project name
            folder_name = os.path.basename(folder_path)
            
            # Analyze project for framework and version info
            analyzer = ProjectAnalyzer(folder_path)
            analysis = analyzer.analyze()
            
            return {
                'success': True,
                'folderPath': folder_path,
                'folderName': folder_name,
                'entryFile': entry_file,
                'htmlFiles': html_files,
                'cssFiles': css_files,
                'jsFiles': js_files,
                'assetFiles': asset_files[:10],  # Limit to 10 for preview
                'totalFiles': total_files,
                'summary': {
                    'htmlCount': len(html_files),
                    'cssCount': len(css_files),
                    'jsCount': len(js_files),
                    'assetCount': len(asset_files)
                },
                'analysis': analysis  # Add analysis results
            }
        except Exception as e:
            return {'error': f'Error scanning folder: {str(e)}'}
    

def main():
    parser = argparse.ArgumentParser(description='HTML to EXE Builder')
    parser.add_argument('--port', type=int, default=8000, help='Server port')
    parser.add_argument('--projects', default='projects', help='Projects directory')
    
    args = parser.parse_args()
    
    from h2e import own_tools
    own_tools.use_node()                                         # the Node.js this builder downloaded, when the PC has none of its own
    builder = HTMLToEXEBuilder(projects_dir=args.projects, port=args.port)
    
    user_home = os.path.expanduser('~')
    projects_cache_dir = os.path.join(user_home, 'Documents', 'HTML2EXE')
    downloads_dir = os.path.join(user_home, 'Downloads')
    
    print(f"🚀 HTML to EXE Builder")
    print(f"Starting at http://localhost:{args.port}")
    print(f"\n📂 Storage Locations:")
    print(f"  • Projects cache: {projects_cache_dir}")
    print(f"  • Download folder: {downloads_dir}")
    print(f"\n{'='*60}\n")
    
    try:
        builder.launch_ui()
    except KeyboardInterrupt:
        print("\nShutdown...")
        sys.exit(0)


if __name__ == '__main__':
    main()
