'use strict';
/* HTML to EXE Builder - UI logic. Plain JS, no framework. Talks to the local API in builder.py.
   fetch('/api/...') calls are given the session token by a snippet the server injects into <head>. */

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const ico = (id) => `<svg class="i" aria-hidden="true"><use href="#i-${id}"/></svg>`;

function h(tag, props, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === false || v == null) continue;
    if (k === 'class') node.className = v;
    else if (k === 'text') node.textContent = v;
    else if (k === 'html') node.innerHTML = v;
    else if (k.startsWith('on')) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) node.append(kid);
  return node;
}

async function api(path, body) {
  const opts = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  try {
    const res = await fetch('/api/' + path, opts);
    const data = await res.json().catch(() => ({}));
    data._status = res.status;
    return data;
  } catch (err) {
    return { error: 'Could not reach the builder (' + err.message + ')', _status: 0 };
  }
}

function toast(message, bad = false) {
  const t = h('div', { class: 'toast' + (bad ? ' bad' : ''), text: message });
  $('#toasts').append(t);
  setTimeout(() => t.remove(), 3200);
}

const S = { projects: [], system: null, view: 'dashboard' };
const REQUIRED_TOOLS = ['python', 'pyinstaller', 'pywebview', 'webview2'];
const NODE_FRAMEWORKS = ['vite', 'cra', 'astro', 'nextjs', 'nuxt', 'angular', 'gatsby', 'sveltekit', 'generic'];

/* ------------------------------------------------------------------ helpers */
const dirname = (p) => String(p || '').replace(/[\\/][^\\/]*$/, '');
const clean = (p) => String(p || '').trim().replace(/^["']+|["']+$/g, '');
const fmtTime = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;
const fmtDate = (iso) => { const d = new Date(iso); return isNaN(d) ? '' : d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' }); };
const ansi = (s) => String(s).replace(/\u001b\[[0-9;]*[A-Za-z]/g, '');
const BAD_NAME = /[\\/:*?"<>|]/;
const outputType = () => ($('input[name="outType"]:checked') || {}).value || 'portable';
function exeFileName(name) {
  // mirrors h2e/exe_build.py safe_exe_name: accents are dropped, anything else but letters, digits, _ . - becomes _
  const given = String(name || '').trim();
  const safe = given.normalize('NFKD').replace(/[^\x00-\x7f]/g, '').replace(/[^A-Za-z0-9_.-]+/g, '_').replace(/^[._]+|[._]+$/g, '');
  if (safe || !given) return (safe || 'App') + '.exe';
  let crc = -1;                                               // a name in another alphabet
  for (const b of new TextEncoder().encode(given)) { crc ^= b; for (let i = 0; i < 8; i++) crc = crc >>> 1 ^ (crc & 1 ? 0xEDB88320 : 0); }
  return `App-${((crc ^ -1) >>> 0).toString(16).padStart(8, '0')}.exe`;
}
function suggestName(folderName) {
  const n = String(folderName || '').replace(/[\\/:*?"<>|]+/g, '-').trim();
  return n.slice(0, 60) || 'MyApp';
}
function readFileAsDataURL(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(r.result);
    r.onerror = () => reject(r.error);
    r.readAsDataURL(file);
  });
}

/* ------------------------------------------------------------------ router */
const VIEWS = ['dashboard', 'app', 'build', 'projects', 'source', 'python', 'android', 'system'];
function go(view, { focus = true } = {}) {
  if (!VIEWS.includes(view)) view = 'dashboard';
  S.view = view;
  $$('.nav').forEach((n) => {
    if (n.dataset.view === view) n.setAttribute('aria-current', 'page'); else n.removeAttribute('aria-current');
  });
  if ($(`#railMore [data-view="${view}"]`)) $('#railMore').open = true;
  VIEWS.forEach((v) => { $('#view-' + v).hidden = v !== view; });
  if (location.hash !== '#' + view) history.replaceState(null, '', '#' + view);
  $('#main').scrollTop = 0;
  if (view === 'projects') renderProjects();
  if (view === 'system') loadSystem();
  if (view === 'android') loadAndroid();
  if (view === 'build') renderRecent();
  if (view === 'dashboard') loadDashboard();
  if (view === 'python') renderPyRecent();
  if (focus) $('#h-' + view)?.focus({ preventScroll: true });
}
$$('.nav').forEach((n) => n.addEventListener('click', () => go(n.dataset.view)));

// Links inside this window do not open the system browser: ask the builder to do it (https only).
$('#kofiLink').addEventListener('click', (e) => { e.preventDefault(); api('open-url', { url: e.currentTarget.href }); });

function stage(view, name) {
  const root = $('#view-' + view);
  $$('[data-stage]', root).forEach((s) => { s.hidden = s.dataset.stage !== name; });
  $('.lede', root).hidden = name === 'job';      // the job panel has its own title
}

/* inline field error (same pattern on every view): message under the field, aria-invalid, focus */
function fieldError(input, message) {
  const field = input.closest('.field'), fold = input.closest('details');
  if (fold) fold.open = true;
  let p = $('.err', field);
  if (!p) { p = h('p', { class: 'err', role: 'alert' }); field.append(p); }
  p.textContent = message;
  input.setAttribute('aria-invalid', 'true');
  input.focus();
  input.addEventListener('input', () => { input.setAttribute('aria-invalid', 'false'); p.hidden = true; }, { once: true });
  p.hidden = false;
  field.scrollIntoView({ block: 'nearest' });       // the message too, not only the field
}

/* ------------------------------------------------------------------ window controls */
$('#winMin').addEventListener('click', () => api('minimize-window', {}));
$('#winMax').addEventListener('click', () => api('maximize-window', {}));
/* Windows does the moving and resizing itself (h2e/window.py). The page only says where a drag starts, so
   nothing but the title bar moves the window. */
$('#titlebar').addEventListener('mousedown', (down) => {
  if (down.button !== 0 || down.target.closest('button')) return;
  const move = (e) => {
    if (!(e.buttons & 1)) return stop();
    if (Math.abs(e.screenX - down.screenX) + Math.abs(e.screenY - down.screenY) < 4) return;    // a click, not a drag
    stop(); api('drag-window', { part: 'title' });
  };
  const stop = () => { removeEventListener('mousemove', move); removeEventListener('mouseup', stop); };
  addEventListener('mousemove', move); addEventListener('mouseup', stop);
});
$('#titlebar').addEventListener('dblclick', (e) => { if (!e.target.closest('button')) api('maximize-window', {}); });
for (const part of ['top', 'bottom', 'left', 'right', 'top-left', 'top-right', 'bottom-left', 'bottom-right']) {
  document.body.append(h('div', { class: 'win-edge', 'data-part': part, 'aria-hidden': 'true', onmousedown: (e) => { if (e.button === 0) { e.preventDefault(); api('drag-window', { part }); } } }));
}
function syncMaximized() {
  const max = outerWidth >= screen.availWidth - 2 && outerHeight >= screen.availHeight - 2, label = max ? 'Restore' : 'Maximize';
  document.documentElement.classList.toggle('win-max', max);
  $('#winMax use').setAttribute('href', max ? '#i-restore' : '#i-max');
  $('#winMax').title = label; $('#winMax').setAttribute('aria-label', label);
}
addEventListener('resize', syncMaximized); syncMaximized();
$('#winClose').addEventListener('click', () => api('close-window', {}));

/* ------------------------------------------------------------------ jobs: the tape strip */
/* cfg: { title, steps:[{label, rx}], start: async () => ({endpoint,payload}|{error}), render: (kind, data) => nodes }.
   Resolves when the job has ended, so use .finally() to clean up. */
async function runJob(host, cfg) {
  host.replaceChildren($('#tpl-job').content.cloneNode(true));
  const root = $('.job', host);
  const title = $('.job-title', root), tape = $('.tape', root), now = $('.step-now', root);
  const resultBox = $('.result', root), logEl = $('.log', root), cancelBtn = $('.cancel', root), elapsedEl = $('.elapsed', root);
  title.textContent = cfg.title;
  title.focus({ preventScroll: true });
  if (cfg.quiet) { logEl.closest('details').open = false; $('summary', logEl.closest('details')).textContent = 'Show technical details'; }

  const steps = cfg.steps.map((s, i) => h('li', { 'data-s': i === 0 ? 'active' : 'idle', html: ico('check') }, h('span', { text: s.label })));
  tape.append(...steps);
  let current = 0, jobId = null, cancelled = false;
  const t0 = Date.now();
  const timer = setInterval(() => { elapsedEl.textContent = fmtTime((Date.now() - t0) / 1000); }, 1000);
  const setStep = (idx) => {
    current = Math.max(current, idx);
    steps.forEach((li, i) => { li.dataset.s = i < current ? 'done' : i === current ? 'active' : 'idle'; });
    if (cfg.quiet) now.textContent = cfg.steps[current].say || '';
  };
  if (cfg.quiet) setStep(0);

  $('.copy', root).addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(logEl.textContent); toast('Log copied'); } catch { toast('Could not copy the log', true); }
  });
  cancelBtn.addEventListener('click', async () => {
    cancelled = true;
    cancelBtn.disabled = true; cancelBtn.textContent = 'Cancelling...';
    if (jobId) await api('job-cancel', { id: jobId });
  });

  const addLines = (lines) => {
    const nearEnd = logEl.scrollHeight - logEl.scrollTop - logEl.clientHeight < 48;
    for (const raw of lines) {
      const line = ansi(raw);
      const cls = /^\$ /.test(line) ? 'l-cmd' : /(error|failed|traceback|ERR!|fatal)/i.test(line) ? 'l-err' : /(successful|passed|complete[d]?\b|ready)/i.test(line) ? 'l-ok' : '';
      logEl.append(cls ? h('span', { class: cls, text: line + '\n' }) : document.createTextNode(line + '\n'));
      cfg.steps.forEach((s, i) => { if (s.rx && s.rx.test(line)) setStep(i); });
      if (!cfg.quiet && line.trim() && !/^\s*(INFO|WARNING|DEBUG)\b/.test(line)) now.textContent = line.trim().slice(0, 120);
    }
    if (nearEnd) logEl.scrollTop = logEl.scrollHeight;
  };

  const finish = (kind, data) => {
    clearInterval(timer);
    cancelBtn.hidden = true;
    now.textContent = '';
    if (kind === 'ok') steps.forEach((li) => { li.dataset.s = 'done'; });
    else steps[current].dataset.s = kind === 'stop' ? 'stop' : 'fail';
    resultBox.hidden = false;
    resultBox.dataset.kind = kind;
    resultBox.replaceChildren(...cfg.render(kind, { ...data, jobId }));
    title.textContent = kind === 'ok' ? 'Finished' : kind === 'stop' ? 'Cancelled' : 'Build failed';
    title.focus({ preventScroll: true });
    resultBox.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    if (kind === 'ok') { logEl.closest('details').open = false; }
    if (kind === 'fail' && !data.explain) { logEl.closest('details').open = true; logEl.scrollTop = logEl.scrollHeight; }
  };

  // 1. preparatory step (e.g. register the project) then start the server-side job
  const started = await cfg.start(addLines);
  if (started.error) { finish('fail', { error: started.error }); return; }
  const res = await api(started.endpoint, { ...started.payload, async: true });
  if (!res.jobId) { finish(res.success === false || res.error ? 'fail' : 'ok', res); return; }
  jobId = res.jobId;

  let since = 0, misses = 0;
  while (true) {
    await new Promise((r) => setTimeout(r, 600));
    const snap = await api('job-status?id=' + encodeURIComponent(jobId) + '&since=' + since);
    if (!snap.status) { if (++misses > 15) { finish('fail', { error: snap.error || 'The builder stopped answering.' }); return; } continue; }
    misses = 0;
    since = snap.next;
    if (snap.lines?.length) addLines(snap.lines);
    if (snap.status === 'running') continue;
    const data = snap.result || {};
    if (snap.status === 'cancelled' || cancelled && /cancel/i.test(data.error || '')) finish('stop', data);
    else if (snap.status === 'done') finish('ok', data);
    else finish('fail', data);
    return;
  }
}

/* result blocks (the finished label) */
function resultBlock(kind, parts) {
  const strip = { ok: 'Done', fail: 'Failed', stop: 'Cancelled' }[kind];
  return [
    h('div', { class: 'result-strip', html: (kind === 'ok' ? ico('check') : kind === 'fail' ? ico('warn') : ico('close')) }, h('span', { text: strip })),
    h('div', { class: 'result-body' }, parts),
  ];
}
function failParts(data, again) {
  const msg = data.error || 'Something went wrong. The log below has the details.';
  const why = data.explain;
  if (why) {
    return [
      h('h3', { class: 'why', text: why.what }),
      h('p', { class: 'result-text', text: why.fix }),
      h('p', { class: 'result-hint', text: 'Your project was not changed.' }),
      h('div', { class: 'result-actions' },
        why.tool && installButton(why.tool, again?.fn),
        again && h('button', { class: 'btn btn-primary', type: 'button', onclick: again.fn, text: again.label })),
    ];
  }
  const sysHint = /node\.?js|python|pyinstaller|java|android sdk|composer|jdk/i.test(msg);
  return [
    h('p', { class: 'result-text', text: msg }),
    h('div', { class: 'result-actions' },
      again && h('button', { class: 'btn btn-primary', type: 'button', onclick: again.fn, text: again.label }),
      sysHint && h('button', { class: 'btn', type: 'button', onclick: () => go('system'), text: 'Open System check' })),
  ];
}
const openFolder = (path) => api('open-folder', { folderPath: path }).then((r) => { if (r.success === false) toast(r.error || 'Could not open the folder', true); });

/* ================================================================== BUILD */
const B = { scan: null, folder: '', iconData: '', iconFile: '', auto: null, autoOff: false, busy: false };
const bPath = $('#bPath'), bMsg = $('#bMsg');

/* One build at a time. The page that builds gets a dot in the menu, so it can be found again. */
function setBusy(view) {
  B.busy = !!view;
  $$('.nav').forEach((n) => { n.classList.toggle('building', n.dataset.view === view); n.title = n.getAttribute('aria-label') + (n.dataset.view === view ? ': building now' : ''); });
}

/* Reading a big folder takes time. Only the newest answer of a page may change it, and none while a build runs.
   ask(view) returns a check for when the answer is there: 'old', 'busy', or '' when it may be shown. */
const asked = {};
function ask(view) {
  const n = asked[view] = (asked[view] || 0) + 1;
  return () => asked[view] !== n ? 'old' : B.busy ? 'busy' : '';
}
const BUSY_NOW = 'A build is running. Open this folder again when it has finished.';

async function browseFolder(into, opts = {}) {
  const res = await api('browse-folder', opts);
  if (res.folderPath) { into.value = res.folderPath; into.dispatchEvent(new Event('input')); return res.folderPath; }
  if (res.error) toast(res.error, true);
  return '';
}

const OUT_DIRS = [];                                          // one destination for all pages
function wireOutputDir(input, btn, hint) {
  const saved = localStorage.getItem('h2e.outputDir') || '';
  if (saved && !input.value) input.value = saved;
  const sync = () => {
    const val = clean(input.value);
    if (hint) hint.textContent = val ? `Saved to ${val}` : 'Saved to your Downloads folder.';
  };
  OUT_DIRS.push(() => { input.value = localStorage.getItem('h2e.outputDir') || ''; sync(); });
  input.addEventListener('input', () => { localStorage.setItem('h2e.outputDir', clean(input.value)); OUT_DIRS.forEach((f) => f()); });
  btn.addEventListener('click', () => browseFolder(input, { title: 'Select destination folder for build output', initialDir: clean(input.value) }));
  sync();
}

async function scanFolder(path, name) {
  if (B.busy) { toast('A build is still running. Wait for it to finish or cancel it first.', true); return; }
  path = clean(path);
  bMsg.className = 'msg'; bMsg.textContent = '';
  if (!path) { bMsg.textContent = 'Choose a folder first.'; bPath.focus(); return; }
  bPath.value = path;
  bMsg.className = 'msg info'; bMsg.textContent = 'Reading the folder...';       // visible feedback for big projects
  const late = ask('build'), res = await api('scan-folder', { folderPath: path }), why = late();
  if (why === 'old') return;
  bMsg.className = 'msg'; bMsg.textContent = why ? BUSY_NOW : '';
  if (why) return;
  if (!res.success) { bMsg.textContent = res.error === 'Invalid folder path' ? 'That folder does not exist. Check the path and try again.' : (res.error || 'Could not read that folder.'); return; }
  B.scan = res; B.folder = res.folderPath;
  enterReady(name);
}

function nodeMissing() {
  const c = S.system?.checks?.find((x) => x.id === 'node');
  return !!c && !c.ok;
}

const mb = (n) => (n / 1048576).toFixed(n < 10485760 ? 1 : 0) + ' MB';

const size = (n) => n < 104858 ? Math.max(1, Math.round(n / 1024)) + ' KB' : mb(n);
const WEBVIEW2 = 'Microsoft Edge WebView2 runtime (already on Windows 11 and up-to-date Windows 10)';      // h2e/backends/base.py
const needsText = (list) => list.length === 1 && list[0].startsWith(WEBVIEW2)
  ? 'Runs on Windows 11 and up-to-date Windows 10. It uses the Microsoft Edge WebView2 runtime, which they already have.' + list[0].slice(WEBVIEW2.length).replace(/^[;.]\s*(\w)(.*?)\.?$/, (_, a, b) => ` ${a.toUpperCase()}${b}.`)
  : /^None\b/.test(list[0]) ? 'The other PC needs nothing else.' + list[0].replace(/^None\.?/, '') : 'The other PC needs: ' + list.map((n) => n.replace(/\.$/, '')).join('; ') + '.';

const kindName = (a) => a.kind === 'tauri' ? 'Tauri desktop app' : a.kind === 'rust' ? 'Rust program' : a.kind === 'custom' ? a.label : a.label + ' app';

/* A desktop app has its own back end: a web-only build would drop it, so Website to EXE hands it over. */
async function sourceRedirect(folder) {
  const box = $('#rSource'), form = $('#bForm');
  box.hidden = true; form.hidden = false;
  const r = await api('analyze-source', { folderPath: folder });
  if (B.folder !== folder) return;
  // a Rust helper tool deep inside a web project must not take the website away
  const app = (r.apps || []).find((a) => a.kind === 'tauri' || (!a.rel && ['rust', 'electron', 'wails', 'flutter'].includes(a.kind)));
  if (!app) return;
  form.hidden = true; box.hidden = false;
  const kind = kindName(app);
  $('#rDetect').replaceChildren(h('span', { class: 'chip chip-ink', text: kind }));
  $('#rNotes').replaceChildren(); $('#rEnv').hidden = true; $('#rEnvInfo').hidden = true;
  const open = h('button', { class: 'btn btn-primary', type: 'button', text: 'Open in Source to EXE' });
  open.addEventListener('click', () => { go('source'); sourceAnalyse(folder); });
  box.replaceChildren(
    h('p', { class: 'help', text: `This is ${/^[AEIOU]/.test(kind) ? 'an' : 'a'} ${kind}, not only a website. Building it here would leave its back end out.` }),
    open);
}

/* ================================================================== SOURCE */
const SRC = { apps: [], iconData: '', iconFile: '', auto: null, autoOff: false, fromFavicon: false };

async function sourceAnalyse(path) {
  if (B.busy) { toast('A build is still running. Wait for it to finish or cancel it first.', true); return; }
  const msg = $('#sMsg');
  path = clean(path);
  msg.className = 'msg'; msg.textContent = '';
  stage('source', 'choose');
  if (!path) { msg.textContent = 'Choose a folder first.'; $('#sPath').focus(); return; }
  $('#sPath').value = path;
  msg.className = 'msg info'; msg.textContent = 'Looking for apps in the folder...';
  const late = ask('source'), r = await api('analyze-source', { folderPath: path }), why = late();
  if (why === 'old') return;
  msg.className = 'msg'; msg.textContent = why ? BUSY_NOW : '';
  if (why) return;
  if (!r.success) { msg.textContent = r.error || 'Could not read that folder.'; return; }
  SRC.apps = r.apps;
  $('#sShown').textContent = r.folder; $('#sShown').title = r.folder;
  $('#sPick').replaceChildren(...r.apps.map((a, i) => h('option', { value: String(i), text: a.kind === 'custom' ? 'Something else: my own build command' : `${a.name} (${a.label || kindName(a)}${a.rel ? ', ' + a.rel : ''})` })));
  $('#sPickWrap').hidden = r.apps.length < 2;
  showApp(r.apps[0]);
  stage('source', 'ready');
  $('#main').scrollTop = 0;
  $('#sName').focus({ preventScroll: true });
}

function showApp(p) {
  const tauri = p.kind === 'tauri', command = p.command !== undefined;
  $('#sCommandWrap').hidden = !command;
  $('#sCommand').value = p.command || ''; $('#sOutput').value = p.output || ''; $('#sProgram').value = '';
  $('#sName').value = p.name; $('#sVersion').value = p.version || '1.0.0'; $('#sPublisher').value = p.publisher || '';
  $$('#sForm input').forEach((i) => i.setAttribute('aria-invalid', 'false'));
  $$('#sForm .err').forEach((e) => e.remove());
  $('#sPublisherWrap').hidden = p.kind === 'rust'; $('#sIconWrap').hidden = p.kind === 'rust';
  $('#sOutTypeWrap').hidden = !command;
  const sOut = () => ($('input[name="sOut"]:checked') || {}).value || 'installer';
  sIcon.reset();
  SRC.auto = p.appIcon || p.favicon || null;
  SRC.fromFavicon = !p.appIcon && !!p.favicon;           // a project without an app icon is given its favicon
  $('#sFavicon').hidden = !(p.appIcon && p.favicon);
  sIcon.paint();
  $('#sDetect').replaceChildren(...[
    h('span', { class: 'chip chip-ink', text: kindName(p) }),
    h('span', { class: 'chip', text: `${p.name} ${p.version || ''}`.trim() }),
    tauri && p.frontEnd && h('span', { class: 'chip', text: p.frontEnd + ' interface' }),
    tauri && h('span', { class: 'chip', text: 'Rust back end' }),
    p.rel && h('span', { class: 'chip', text: 'in ' + p.rel })].filter(Boolean));
  const problems = p.problems || [];
  $('#sNotes').replaceChildren(...problems.map((n) => h('li', { html: ico('warn') }, h('span', { text: n }))));
  const help = (text) => h('p', { class: 'help', text });
  const go2 = h('button', { class: 'btn btn-primary', type: 'button', text: tauri || (command && p.setup) ? 'Build the installer' : 'Build the app' });
  go2.disabled = !command && problems.length > 0;   // a command can be corrected above
  go2.addEventListener('click', () => {
    const exclude = [...$('#sPlan').querySelectorAll('input[type=checkbox]')].filter((i) => !i.checked).map((i) => i.value);
    const name = $('#sName').value.trim(), version = $('#sVersion').value.trim();
    if (!name || BAD_NAME.test(name)) return fieldError($('#sName'), name ? 'The name cannot contain / \\ : * ? " < > |' : 'Give the app a name.');
    if (!/^\d+\.\d+\.\d+([-+][0-9A-Za-z.-]+)?$/.test(version)) return fieldError($('#sVersion'), 'Use three numbers, like 1.0.0.');
    const extra = command ? { command: $('#sCommand').value.trim(), output: $('#sOutput').value.trim(), program: $('#sProgram').value.trim(), project: p.project, outputType: sOut() } : {};
    if (command && !extra.command) return fieldError($('#sCommand'), 'Type the command that builds this project.');
    if (command && !extra.output) return fieldError($('#sOutput'), 'Type the folder the build makes.');
    const iconData = SRC.iconData || (SRC.fromFavicon && !SRC.autoOff ? SRC.auto.dataUri : '');
    const outputDir = clean($('#sOutDir').value);
    runSource({ ...p, name }, { exclude, name, version, publisher: p.kind === 'rust' ? '' : $('#sPublisher').value.trim(), iconData, outputDir, ...extra });
  });
  const optional = p.optional || [];
  const ticks = optional.map((e) => h('li', {}, h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: 'checked', value: e.path }), h('span', {}, h('b', { text: e.path }), h('small', { text: mb(e.bytes) })))));
  const parts = tauri ? [
    help("The interface and the Rust back end are built together by the project's own Tauri setup into one installer."),
    p.install && help(`Dependencies are not installed yet. The build runs "${p.install}" first.`),
    p.license !== undefined && help(p.license ? `License shown by the installer: ${p.license}.` : 'No LICENSE file in the project, so the installer shows no license page.'),
    p.ownBranding !== undefined && help(p.ownBranding ? 'The installer uses the design already set in the project.' : 'Installer colours are taken from the app icon.'),
    optional.length > 0 && help('Packed into the app (untick to leave out of this build; nothing is deleted):'),
    optional.length > 0 && h('ul', { class: 'env-list tauri-list' }, ticks),
    (p.resources || []).length > 0 && help('Extra files installed beside the app: ' + p.resources.map((r) => r.split('/').pop()).join(', ') + '.'),
    (p.droppedByBuild || []).length > 0 && help('Removed by the build step of this project: ' + p.droppedByBuild.join(', ') + '.'),
    help('The installer is saved in Downloads and replaces an older one with the same name.'),
  ] : command ? [
    help('The command runs in a private copy of the project, so your files are not changed. Everything in the folder it makes goes into the app, so it must hold your .exe and what it needs.'),
    help(p.setup ? 'You get an installer in Downloads.' : 'Inno Setup is not installed, so you get a zip in Downloads.'),
    !['electron', 'dotnet'].includes(p.kind) && help('The name, version, publisher and icon apply to the installer. Your program keeps the details its own build gives it.'),
  ] : [
    help('Built with cargo in release mode. You get a folder in Downloads with the program.'),
    help((p.beside || []).length ? 'Copied next to the program: ' + p.beside.join(', ') + '.' : 'No data folders were found. If the program reads files from disk while it runs, copy them next to it yourself.'),
  ];
  $('#sPlan').replaceChildren(...parts.filter(Boolean), go2);
}

const sIcon = iconPicker(SRC, 's');
const paintPicked = sIcon.paint;
sIcon.paint = () => {
  paintPicked();
  if (SRC.iconData) return;
  if (SRC.auto && !SRC.fromFavicon) { $('#sIconClear').hidden = true; $('#sIconName').textContent = "The app's own icon: " + SRC.auto.relative; }
};
$('#sFavicon').addEventListener('click', () => {
  const app = SRC.apps[+$('#sPick').value || 0];
  SRC.iconData = app.favicon.dataUri; SRC.iconFile = 'Favicon: ' + app.favicon.relative;
  sIcon.paint();
});

function runSource(p, options) {
  if (B.busy) { toast('A build is still running.', true); return; }
  setBusy('source');
  stage('source', 'job');
  runJob($('#view-source [data-stage="job"]'), {
    title: `Building ${p.name}`,
    steps: p.kind === 'tauri'
      ? [{ label: 'Prepare' }, { label: 'Interface', rx: /beforeBuildCommand|vite|run build/i }, { label: 'Rust back end', rx: /Compiling|Finished/ }, { label: 'Installer', rx: /makensis|Bundling|nsis/i }]
      : p.kind === 'rust' ? [{ label: 'Prepare' }, { label: 'Compile', rx: /Compiling|Finished/ }]
      : [{ label: 'Prepare' }, { label: 'Build', rx: /^\$ / }, { label: 'Installer', rx: /Inno|Compiling installer|ISCC/i }],
    start: async () => ({ endpoint: 'build-source', payload: { folderPath: p.dir, kind: p.kind, ...options } }),
    render: (kind, data) => resultBlock(kind, kind === 'ok'
      ? [h('p', { class: 'result-text', text: `${data.path} (${mb(data.bytes)})` }), ...(data.warnings || []).map((w) => h('p', { class: 'env-warn', role: 'alert', text: w })), h('div', { class: 'result-actions' }, h('button', { class: 'btn btn-primary', type: 'button', text: 'Open folder', onclick: () => openFolder(data.folder) }))]
      : failParts(data, { label: 'Back to the project', fn: () => stage('source', 'ready') })),
  }).finally(() => { setBusy(''); loadProjects(); });
}

$('#sBrowse').addEventListener('click', async () => { const p = await browseFolder($('#sPath')); if (p) sourceAnalyse(p); });
$('#sPathForm').addEventListener('submit', (e) => { e.preventDefault(); sourceAnalyse($('#sPath').value); });
$('#sChange').addEventListener('click', () => { stage('source', 'choose'); $('#sBrowse').focus(); });
$('#sPick').addEventListener('change', (e) => showApp(SRC.apps[+e.target.value]));

function enterReady(presetName) {
  const a = B.scan.analysis || {};
  $('#rPath').textContent = B.folder;
  $('#rPath').title = B.folder;

  const detect = $('#rDetect');
  detect.replaceChildren(h('span', { class: 'chip chip-ink', text: a.frameworkLabel || a.projectType || 'Project' }));
  const sup = a.support || 'supported';
  detect.append(sup === 'supported'
    ? h('span', { class: 'chip chip-ok', html: ico('check') }, 'Supported')
    : h('span', { class: 'chip chip-warn', html: ico('warn') }, sup[0].toUpperCase() + sup.slice(1)));

  if (a.server) detect.append(h('span', { class: 'chip', html: ico('build') }, 'Runs a Node server'));
  const notes = [...(a.notes || [])];
  const fw = a.framework || 'static', nothing = fw === 'static' && !(B.scan.htmlFiles || []).length;
  if (nothing) detect.replaceChildren(h('span', { class: 'chip chip-warn', html: ico('warn') }, 'No website found'));
  $('#bBuild').disabled = nothing;
  if (nothing) notes.push('No .html files found in this folder. Pick the folder that contains your index.html, or a project with a build step.');
  if (NODE_FRAMEWORKS.includes(fw) && nodeMissing()) notes.push('This project needs Node.js to build, and it is not installed. Install it from System check first.');
  if (fw === 'laravel') notes.push('Laravel support is experimental: it needs a vendor folder (or Composer) and was tested on a stock app only.');
  $('#rNotes').replaceChildren(...notes.map((n) => {
    const info = /bundled Node\.js server/.test(n);          // explains what will happen, not a problem
    return h('li', { class: info ? 'note-info' : '', html: ico(info ? 'check' : 'warn') }, h('span', { text: n }));
  }));

  $('#rName').value = presetName || suggestName(B.scan.folderName);
  validateName();
  clearIcon();
  B.folderToken = B.folder; rIcon.detect(B.folder);
  stage('build', 'ready');
  $('#main').scrollTop = 0;
  $('#rName').focus({ preventScroll: true });
  $('#rName').select();
  $('#rNextWrap').hidden = (a.framework || '') !== 'nextjs';
  $('#rNextMode').value = 'auto';
  loadEnv().then(() => sourceRedirect(B.folder));
}

function validateName() {
  const input = $('#rName'), help = $('#rNameHelp');
  const name = input.value.trim();
  let err = '';
  if (!name) err = 'Give the app a name.';
  else if (BAD_NAME.test(name)) err = 'The name cannot contain / \\ : * ? " < > |';
  input.setAttribute('aria-invalid', err ? 'true' : 'false');
  help.classList.toggle('err', !!err);
  if (err) { help.textContent = err; return false; }
  const file = outputType() === 'installer'
    ? exeFileName(name).replace(/\.exe$/, '-Setup.exe')
    : outputType() === 'folder'
      ? exeFileName(name).replace(/\.exe$/, '') + '\\' + exeFileName(name)
      : exeFileName(name);
  help.replaceChildren(outputType() === 'folder' ? 'Output: ' : 'File name: ', h('b', { id: 'rFile', text: file }));
  const clash = S.projects.find((p) => p.id === name);
  if (clash && clash.sourceFolder && clash.sourceFolder.toLowerCase() !== B.folder.toLowerCase()) {
    help.append(' A project with this name already exists; building replaces it.');
  }
  return true;
}
$('#rName').addEventListener('input', validateName);
$$('input[name="outType"]').forEach((r) => r.addEventListener('change', () => {
  const mode = outputType(), installer = mode === 'installer';
  $('#rInstallerFields').hidden = !installer;
  $('#rInstallerEngine').hidden = !installer;
  if (installer) engineHint();
  $('#bBuild').firstChild.textContent = installer ? 'Build installer' : mode === 'folder' ? 'Build app folder' : 'Build EXE';
  validateName();
}));

/* Icon picker shared by the website and Python pages: own choice > icon found in the project > default */
function iconPicker(S, p) {
  const el = { img: $('#' + p + 'IconPrev'), cube: $('#' + p + 'Cube'), name: $('#' + p + 'IconName'), clear: $('#' + p + 'IconClear'), file: $('#' + p + 'Icon') };
  const pk = {
    paint() {
      if (S.iconData) { el.img.src = S.iconData; el.img.hidden = false; el.cube.toggleAttribute("hidden", true); el.name.textContent = S.iconFile; el.clear.hidden = false; }
      else if (S.auto && !S.autoOff) { el.img.src = S.auto.dataUri; el.img.hidden = false; el.cube.toggleAttribute("hidden", true); el.name.textContent = 'Found in your project: ' + S.auto.relative; el.clear.hidden = false; }
      else { el.img.hidden = true; el.cube.toggleAttribute("hidden", false); el.name.textContent = S.auto ? 'Default icon (the one found was removed)' : 'Default icon'; el.clear.hidden = true; }
    },
    reset() { S.iconData = ''; S.iconFile = ''; S.auto = null; S.autoOff = false; el.file.value = ''; pk.paint(); },
    async detect(folder) {
      const r = await api('find-icon', { folderPath: folder });
      if (r && r.found && S.folderToken === folder) { S.auto = r; pk.paint(); }
    },
  };
  el.file.addEventListener('change', async (e) => {
    const f = e.target.files[0];
    S.iconData = f ? await readFileAsDataURL(f) : ''; S.iconFile = f ? f.name : '';
    pk.paint();
  });
  el.clear.addEventListener('click', () => { if (S.iconData) { S.iconData = ''; S.iconFile = ''; el.file.value = ''; } else S.autoOff = true; pk.paint(); });
  return pk;
}
const rIcon = iconPicker(B, 'r');
const clearIcon = () => rIcon.reset();

$('#bBrowse').addEventListener('click', async () => { const p = await browseFolder(bPath); if (p) scanFolder(p); });
$('#bPathForm').addEventListener('submit', (e) => { e.preventDefault(); scanFolder(bPath.value); });
$('#rChange').addEventListener('click', () => { stage('build', 'choose'); $('#bBrowse').focus(); });

$('#bForm').addEventListener('submit', (e) => {
  e.preventDefault();
  if (!validateName()) return;
  if (outputType() === 'installer' && !/^\d+(\.\d+){0,3}$/.test($('#rVersion').value.trim())) {
    return fieldError($('#rVersion'), 'Use a version like 1.0.0 (numbers separated by dots).');
  }
  startBuild();
});

function startBuild() {
  const name = $('#rName').value.trim();
  const folder = B.folder, icon = B.iconData;
  const options = {
    windowWidth: Math.max(320, parseInt($('#rW').value, 10) || 1100),
    windowHeight: Math.max(240, parseInt($('#rH').value, 10) || 760),
    resizable: $('#rResize').checked,
    fullscreen: $('#rFull').checked,
    nextMode: ($('#rNextWrap').hidden ? 'auto' : $('#rNextMode').value),
    outputType: outputType(),
    outputDir: clean($('#rOutDir').value),
    appVersion: $('#rVersion').value.trim(),
    publisher: $('#rPublisher').value.trim(),
    ...envOptions(),
  };
  const again = { label: 'Change settings and try again', fn: () => { stage('build', 'ready'); $('#rName').focus(); } };
  stage('build', 'job');
  setBusy('build');
  runJob($('#view-build [data-stage="job"]'), {
    title: options.outputType === 'installer' ? `Building the installer for ${name}` : `Building ${name}`,
    steps: [
      { label: 'Prepare' },
      { label: 'Build site', rx: /Installing dependencies|Building with:|Using existing (build|static)|Downloading portable PHP|Composer|\$ npm/i },
      { label: 'Package', rx: /Preparing a clean copy|Packaging with PyInstaller|PyInstaller/i },
      { label: 'Verify', rx: /Verifying the new EXE/i },
      ...(options.outputType === 'installer' ? [{ label: 'Installer', rx: /installer/i }] : []),
    ],
    start: async (log) => {
      log(['Copying your project (dependencies and caches are skipped)...']);
      const made = await api('create-project', { name, folderPath: folder, author: '', version: '1.0.0', description: '' });
      if (!made.success) return { error: made.error || 'Could not register the project.' };
      loadProjects();
      return { endpoint: 'build-project', payload: { projectName: name, projectId: name, iconData: icon || undefined, autoIcon: !B.autoOff, options } };
    },
    render: (kind, data) => {
      if (kind === 'ok') {
        const verified = data.selfTest && data.selfTest.ok;
        return resultBlock('ok', [
          h('div', { class: 'result-name', text: data.exeName || exeFileName(name) }),
          h('div', { class: 'result-meta' }, data.sizeMb != null && h('span', { html: 'Size <b>' + data.sizeMb + ' MB</b>' }), data.kind === 'installer' && h('span', { html: 'Installer <b>v' + ((data.installer || {}).version || '1.0.0') + '</b>' }), h('span', { html: 'Type <b>' + (B.scan.analysis?.frameworkLabel || B.scan.analysis?.projectType || 'Web app') + '</b>' })),
          h('div', { class: 'verify ' + (verified ? 'good' : 'warn'), html: ico(verified ? 'check' : 'warn') }, verified ? 'Tested: the .exe starts and serves your app.' : 'Built, but the automatic start-up test did not pass. Run it once yourself.'),
          installerNote(data),
          serverNote(data, name),
          leakNote(data),
          h('div', { class: 'result-path', text: data.exePath || '' }),
          h('div', { class: 'result-actions' },
            h('button', { class: 'btn btn-primary', type: 'button', html: ico('folder'), onclick: () => openFolder(data.folder || dirname(data.exePath)) }, 'Open folder'),
            h('button', { class: 'btn', type: 'button', onclick: resetBuild, text: 'Build another app' })),
        ]);
      }
      if (kind === 'stop') return resultBlock('stop', [h('p', { class: 'result-text', text: 'The build was cancelled. Nothing was changed in your project.' }), h('div', { class: 'result-actions' }, h('button', { class: 'btn btn-primary', type: 'button', onclick: again.fn, text: 'Back to settings' }))]);
      return resultBlock('fail', failParts(data, again));
    },
  }).finally(() => { setBusy(''); loadProjects(); });
}

function resetBuild() {
  B.scan = null; bPath.value = ''; bMsg.textContent = '';
  stage('build', 'choose'); renderRecent(); $('#bBrowse').focus();
}

/* recent list on the Build page */
function renderRecent() {
  const list = $('#bRecent'), first = $('#bFirstRun');
  const items = S.projects.filter(isWeb).sort((a, b) => String(b.created).localeCompare(String(a.created))).slice(0, 5);
  list.replaceChildren(...items.map((p) => h('li', {},
    h('div', { class: 'r-name' }, p.name, h('span', { class: 'r-path', text: p.sourceFolder || p.downloadFolder || '' })),
    h('span', { class: 'chip', text: projectKind(p) }),
    h('button', { class: 'btn btn-sm', type: 'button', onclick: () => rebuild(p), html: ico('refresh') }, 'Rebuild'))));
  list.hidden = !items.length;
  first.hidden = !!items.length;
  $('#h-recent').hidden = !items.length;
}
const projectKind = (p) => (p.analysis?.frameworkLabel?.split(' (')[0] || p.analysis?.projectType || 'Project').replace(/ \/ pre-built site/i, '');

function rebuild(p) {
  if (p.kind === 'universal') { go('app', { focus: false }); appInspect(p.sourceFolder, p); return; }
  const path = (p.sourceFolder && p.sourceFolder.trim()) || p.downloadFolder;
  if (isPython(p)) { go('python', { focus: false }); pyAnalyse(path, p.name); return; }
  go('build', { focus: false });
  scanFolder(path, p.name);
}

function engineHint() {
  const inno = (S.system && S.system.checks || []).find((c) => c.id === 'inno');
  const el = $('#rInstallerEngine');
  if (!S.system) { el.textContent = ''; refreshSystem().then(engineHint); return; }
  el.textContent = inno && inno.ok
    ? 'Will be built with Inno Setup, the Windows standard installer compiler.'
    : 'Will be built with the built-in installer. Installing Inno Setup (System check) gives installers that antivirus programs flag less often.';
}

/* ================================================================== SECRETS (.env files)
   Only names, kinds and lengths ever reach this page; the values are read by the builder when it builds. */
function envOptions() {
  const out = { envMode: 'bundle', envExclude: [] };
  if ($('#rEnv').hidden) return out;
  out.envMode = ($('input[name="envMode"]:checked') || {}).value || 'bundle';
  out.envExclude = $$('#rEnvList input[type="checkbox"]').filter((c) => !c.checked).map((c) => c.value);
  return out;
}

function updateEnvWarning() {
  const mode = ($('input[name="envMode"]:checked') || {}).value;
  const risky = $$('#rEnvList input[type="checkbox"]').filter((c) => c.checked && c.dataset.risk === 'high');
  const warn = $('#rEnvWarn');
  warn.hidden = !(mode === 'bundle' && risky.length);
  if (!warn.hidden) {
    warn.textContent = `${risky.map((c) => c.value).join(', ')} ${risky.length === 1 ? 'looks like a credential' : 'look like credentials'}. Anyone who receives this .exe can ` +
      'extract values that are stored inside it. Keep database passwords and private keys on a server and let the app ' +
      'call it, or choose "Do not bundle" and give each person their own .env.';
  }
}

async function loadEnv() {
  const box = $('#rEnv'), info = $('#rEnvInfo');
  box.hidden = true; info.hidden = true;
  const folder = B.folder;
  const res = await api('env-scan', { folderPath: folder });
  if (folder !== B.folder || !res.success || !(res.vars || []).length) return;
  const n = res.vars.length, files = res.files.join(', ');
  const server = !!(B.scan && B.scan.analysis && B.scan.analysis.server);
  if (!server) {
    // Static sites only use variables while building (public ones are inlined into the page): nothing is stored.
    info.hidden = false;
    info.replaceChildren(h('span', { html: ico('check') }), `Found ${n} variable${n === 1 ? '' : 's'} in ${files}. They are used while building only; nothing secret is stored in the .exe.`);
    return;
  }
  $('#rEnvIntro').textContent = `Found ${n} variable${n === 1 ? '' : 's'} in ${files}. Values are never shown on screen or written to the log.`;
  $('#rEnvList').replaceChildren(...res.vars.map((v) => h('li', {},
    h('input', { type: 'checkbox', value: v.name, checked: true, 'aria-label': 'Include ' + v.name, 'data-risk': v.risk, onchange: updateEnvWarning }),
    h('span', { class: 'env-name', text: v.name, title: v.name }),
    v.kind === 'public' ? h('span', { class: 'chip', text: 'Public' })
      : v.risk === 'high' ? h('span', { class: 'chip chip-warn', html: ico('warn') }, 'Credential')
      : h('span', { class: 'chip chip-ink', text: 'Secret' }),
    h('span', { class: 'env-len', text: `${v.length} chars` }))));
  $$('input[name="envMode"]').forEach((r) => r.addEventListener('change', updateEnvWarning));
  box.hidden = false;
  updateEnvWarning();
}

function installerNote(data) {
  if (data.kind !== 'installer') return null;
  const i = data.installer || {};
  return h('p', { class: 'result-hint' }, 'Run it to install the app (current user, no administrator rights). Silent install: ',
    h('code', { text: (i.silent || 'Setup.exe /S') }), '. Installed apps can be removed in Windows settings under Apps. ',
    i.engine === 'inno' ? 'Built with Inno Setup.' : 'Built with the built-in installer; install Inno Setup (see System check) for installers that antivirus programs flag less often.',
    i.verified === false ? ' Warning: the installer check did not pass.' : '');
}

function leakNote(data) {
  const leaks = data.leaks || [];
  if (!leaks.length) return null;
  const names = leaks.map((l) => l.name).join(', ');
  return h('p', { class: 'env-warn', role: 'alert' },
    `${names} ${leaks.length === 1 ? 'was' : 'were'} found as plain text inside the built app (for example in ${leaks[0].files[0]}). ` +
    'It will be readable inside the .exe even though secrets are encrypted. Read it from the server side at run time instead of ' +
    'writing it into pages or code.');
}

function serverNote(data, name) {
  if (!data.server) return null;
  const s = data.secrets || {};
  const folder = '%LOCALAPPDATA%\\H2E-' + String(data.exeName || exeFileName(name)).replace(/\.exe$/i, '');
  let text;
  if (s.encrypted) text = h('span', {}, h('b', { text: `${s.bundled} variable${s.bundled === 1 ? '' : 's'}` }), ' encrypted (AES-256) and bundled. They are decrypted in memory when the app starts. To override a value, put a .env file in ', h('b', { text: folder }), '.');
  else if (s.mode === 'none') text = h('span', {}, h('b', { text: 'No secrets bundled.' }), ' The app reads its keys from a .env file in ', h('b', { text: folder }), '.');
  else text = h('span', { text: 'Runs its own local Node server. No secrets were found to bundle.' });
  return h('p', { class: 'result-secrets' }, text);
}

/* ================================================================== PROJECTS */
async function loadProjects() {
  const res = await api('projects');
  S.projects = res.projects || [];
  const c = $('#projCount');
  c.textContent = S.projects.length; c.hidden = !S.projects.length;
  if (S.view === 'projects') renderProjects();
  if (S.view === 'build' && !$('#view-build [data-stage="choose"]').hidden) renderRecent();
  renderAndroidRecent();
}

function renderProjects() {
  const host = $('#pTable');
  if (!S.projects.length) {
    host.replaceChildren(h('div', { class: 'empty' },
      h('h2', { text: 'No projects yet' }),
      h('p', { text: 'Build your first app and it will be listed here, so you can rebuild it after changing your code.' }),
      h('button', { class: 'btn btn-primary', type: 'button', onclick: () => go('app'), text: 'Build an app' })));
    return;
  }
  const rows = [...S.projects].sort((a, b) => String(b.created).localeCompare(String(a.created))).map((p) => {
    let armed = false;
    const del = h('button', { class: 'btn btn-sm btn-danger', type: 'button', 'aria-label': 'Delete ' + p.name, title: 'Delete', html: ico('trash') });
    const armedLabel = document.createTextNode('Confirm?');
    del.addEventListener('click', async () => {
      if (!armed) {
        armed = true; del.append(armedLabel); del.setAttribute('aria-label', 'Confirm delete ' + p.name);
        setTimeout(() => { armed = false; armedLabel.parentNode && armedLabel.parentNode.removeChild(armedLabel); del.setAttribute('aria-label', 'Delete ' + p.name); }, 3000);
        return;
      }
      const r = await api('delete-project', { projectId: p.id });
      if (r.success) { toast(`Deleted ${p.name}`); loadProjects(); } else toast(r.error || 'Could not delete the project', true);
    });
    return h('tr', {},
      h('td', {}, h('span', { class: 't-name', title: p.name, text: p.name }), h('span', { class: 't-sub', title: p.sourceFolder || p.downloadFolder, text: p.sourceFolder || p.downloadFolder || '' })),
      h('td', {}, h('span', { class: 'chip', text: projectKind(p) })),
      h('td', { class: 'num', text: fmtDate(p.created) }),
      h('td', {}, h('div', { class: 'row-actions' },
        h('button', { class: 'btn btn-sm', type: 'button', onclick: () => rebuild(p), html: ico('refresh') }, 'Rebuild'),
        h('button', { class: 'btn btn-sm icon-btn', type: 'button', 'aria-label': 'Open folder of ' + p.name, title: 'Open folder', onclick: () => openFolder((p.sourceFolder && p.sourceFolder.trim()) || p.downloadFolder), html: ico('folder') }),
        del)));
  });
  host.replaceChildren(h('table', { class: 'table' },
    h('thead', {}, h('tr', {}, h('th', { text: 'Project' }), h('th', { text: 'Type' }), h('th', { text: 'Created' }), h('th', { 'aria-label': 'Actions' }))),
    h('tbody', {}, rows)));
}

/* ================================================================== PYTHON */
const PY = { iconData: '', iconFile: '', auto: null, autoOff: false, entry: '', path: '' };
const isPython = (p) => p.analysis?.framework === 'python';
const isWeb = (p) => !isPython(p) && (p.kind !== 'universal' || ['web', 'aspnet'].includes(p.backendId));
const pyOutput = () => ($('input[name="pyOut"]:checked') || {}).value || 'portable';
async function pyAnalyse(path, presetName) {
  if (B.busy) { toast('A build is still running. Wait for it to finish or cancel it first.', true); return; }
  const msg = $('#pyMsg');
  path = clean(path);
  msg.className = 'msg'; msg.textContent = '';
  if (!path) { msg.textContent = 'Choose a folder or a .py file first.'; $('#pyPath').focus(); return; }
  $('#pyPath').value = path;
  msg.className = 'msg info'; msg.textContent = 'Reading the project...';
  const late = ask('python'), r = await api('analyze-python', { pythonPath: path }), why = late();
  if (why === 'old') return;
  msg.className = 'msg'; msg.textContent = why ? BUSY_NOW : '';
  if (why) return;
  if (!r || r.error) { msg.textContent = (r && r.error) || 'Could not read that project.'; return; }
  PY.entry = r.entry; PY.path = path;
  $('#pyShown').textContent = path; $('#pyShown').title = path;
  const detect = $('#pyDetect');
  detect.replaceChildren(
    h('span', { class: 'chip chip-ink', text: r.projectType }),
    h('span', { class: 'chip', text: 'Entry: ' + r.entry }),
    h('span', { class: 'chip', text: r.requirements.file ? `${r.requirements.packages.length} package${r.requirements.packages.length === 1 ? '' : 's'} in ${r.requirements.file}` : 'No requirements file' }),
    ...(r.pyFiles > 1 ? [h('span', { class: 'chip', text: r.pyFiles + ' .py files' })] : []));
  $('#pyNotes').replaceChildren(...r.warnings.map((n) => h('li', { html: ico('warn') }, h('span', { text: n }))),
    ...((r.adds || []).length ? [h('li', { class: 'note-info', html: ico('check') }, h('span', { text: `Your code also needs ${r.adds.join(', ')}. The builder downloads it and puts it in the app.` }))] : []));
  $('#pyName').value = presetName || suggestName(r.folderName);
  $('#pyHide').checked = r.gui;
  pyIcon.reset(); PY.folderToken = r.folder; pyIcon.detect(r.folder);
  stage('python', 'ready');
  $('#main').scrollTop = 0;
  $('#pyName').focus({ preventScroll: true });
}
$('#pyBrowse').addEventListener('click', async () => { const p = await browseFolder($('#pyPath')); if (p) pyAnalyse(p); });
$('#pyPathForm').addEventListener('submit', (e) => { e.preventDefault(); pyAnalyse($('#pyPath').value); });
$('#pyChange').addEventListener('click', () => { stage('python', 'choose'); $('#pyBrowse').focus(); });
function renderPyRecent() {
  const list = $('#pyRecent'), first = $('#pyFirstRun');
  const items = S.projects.filter(isPython).sort((a, b) => String(b.created).localeCompare(String(a.created))).slice(0, 5);
  list.replaceChildren(...items.map((p) => h('li', {},
    h('div', { class: 'r-name' }, p.name, h('span', { class: 'r-path', text: p.sourceFolder || '' })),
    h('span', { class: 'chip', text: 'Python' }),
    h('button', { class: 'btn btn-sm', type: 'button', onclick: () => rebuild(p), html: ico('refresh') }, 'Rebuild'))));
  list.hidden = !items.length; first.hidden = !!items.length; $('#h-pyrecent').hidden = !items.length;
}
$$('input[name="pyOut"]').forEach((r) => r.addEventListener('change', () => {
  const mode = pyOutput();
  $('#pyInstallerFields').hidden = mode !== 'installer';
  const single = $('#pySingle');
  if (mode === 'folder') { single.checked = false; single.disabled = true; }
  else if (mode === 'portable') { single.checked = true; single.disabled = false; }
  else { single.checked = false; single.disabled = false; }
}));
const pyIcon = iconPicker(PY, 'py');
$('#pyForm').addEventListener('submit', (e) => {
  e.preventDefault();
  const path = PY.path, name = $('#pyName').value.trim();
  if (B.busy) { toast('A build is still running.', true); return; }
  if (!name || BAD_NAME.test(name)) return fieldError($('#pyName'), name ? 'The name cannot contain / \\ : * ? " < > |' : 'Give the EXE a name.');
  const back = () => { stage('python', 'ready'); };
  stage('python', 'job');
  setBusy('python');
  runJob($('#view-python [data-stage="job"]'), {
    title: `Building ${name}`,
    steps: [
      { label: 'Analyse' },
      { label: 'Environment', rx: /environment|Requirements unchanged|Installing \d+ requirement/i },
      { label: 'Package', rx: /Running PyInstaller|Spec file/i },
      ...(pyOutput() === 'installer' ? [{ label: 'Installer', rx: /Installer engine|Packaging the installer|Inno/i }] : []),
      { label: 'Finish', rx: /BUILD SUCCESSFUL/i },
    ],
    start: async () => ({ endpoint: 'convert-python-to-exe', payload: { pythonPath: path, exeName: name, entry: PY.entry || undefined, hideConsole: $('#pyHide').checked, singleFile: pyOutput() === 'folder' ? false : $('#pySingle').checked, optimize: $('#pyOpt').checked, isolated: $('#pyIsolated').checked, uacAdmin: $('#pyAdmin').checked, outputType: pyOutput(), outputDir: clean($('#pyOutDir').value), appVersion: $('#pyVersion').value.trim() || '1.0.0', publisher: $('#pyPublisher').value.trim(), iconData: PY.iconData || undefined, autoIcon: !PY.autoOff } }),
    render: (kind, data) => {
      if (kind === 'ok') return resultBlock('ok', [
        h('div', { class: 'result-name', text: data.exeName || name + '.exe' }),
        h('div', { class: 'result-meta' }, data.size && h('span', { html: 'Size <b>' + data.size + '</b>' }),
          h('span', { html: 'Type <b>' + (data.kind === 'installer' ? 'Installer' : data.kind === 'folder' ? 'Application folder' : 'Portable') + '</b>' }),
          data.isolated && h('span', { html: 'Clean environment <b>' + data.packages + ' packages</b>' })),
        h('div', { class: 'result-path', text: data.exePath || '' }),
        installerNote(data),
        ...(data.warnings || []).map((w) => h('p', { class: 'env-warn', role: 'alert', text: w })),
        h('div', { class: 'result-actions' },
          h('button', { class: 'btn btn-primary', type: 'button', html: ico('folder'), onclick: () => openFolder(data.folder || dirname(data.exePath)) }, 'Open folder'),
          h('button', { class: 'btn', type: 'button', onclick: back, text: 'Build another' })),
      ]);
      if (kind === 'stop') return resultBlock('stop', [h('p', { class: 'result-text', text: 'The conversion was cancelled.' }), h('div', { class: 'result-actions' }, h('button', { class: 'btn btn-primary', type: 'button', onclick: back, text: 'Back to settings' }))]);
      return resultBlock('fail', failParts(data, { label: 'Back to settings', fn: back }));
    },
  }).finally(() => { setBusy(''); loadProjects(); });
});

/* ================================================================== ANDROID */
const AN = { ok: false };
async function loadAndroid() {
  const box = $('#aPrereq');
  box.replaceChildren(h('span', { class: 'help', text: 'Checking Java, Android SDK and Node.js...' }));
  const r = await api('check-android-prereqs');
  const items = [['Java JDK 17+', r.java, 'https://adoptium.net'], ['Android SDK', r.sdk, 'https://developer.android.com/studio'], ['Node.js', r.node, 'https://nodejs.org']];
  AN.ok = !!r.allOk;
  box.replaceChildren(...items.map(([label, st, url]) => h('span', { class: 'p-item' },
    h('span', { class: 'chip ' + (st?.ok ? 'chip-ok' : 'chip-bad'), html: st?.ok ? ico('check') : ico('warn') }, st?.ok ? 'Ready' : 'Missing'),
    h('span', { text: label }),
    !st?.ok && h('button', { class: 'link', type: 'button', onclick: () => api('open-url', { url }), text: 'Get' }))),
    h('button', { class: 'btn btn-sm btn-quiet', type: 'button', onclick: loadAndroid, html: ico('refresh') }, 'Check again'));
  const missing = items.filter(([, st]) => !st?.ok).map(([l]) => l);
  $('#aGate').textContent = missing.length ? 'Install ' + missing.join(', ') + ' first, then check again.' : '';
  $('#aBuild').disabled = !AN.ok;
}
function renderAndroidRecent() {
  const box = $('#aRecent');
  if (!box) return;
  const items = S.projects.filter(isWeb).sort((a, b) => String(b.created).localeCompare(String(a.created))).slice(0, 6);
  box.replaceChildren(...items.map((p) => h('button', { class: 'chip chip-btn', type: 'button', onclick: () => { $('#aPath').value = (p.sourceFolder && p.sourceFolder.trim()) || p.downloadFolder; $('#aName').value = p.name; syncPkg(); }, text: p.name })));
}
const syncPkg = () => { $('#aPkg').value = 'com.example.' + (($('#aName').value || 'myapp').toLowerCase().replace(/[^a-z0-9]+/g, '') || 'myapp'); };
$('#aName').addEventListener('input', syncPkg);
$('#aBrowse').addEventListener('click', async () => { const p = await browseFolder($('#aPath')); if (p && $('#aName').value === 'MyApp') { $('#aName').value = suggestName(p.split(/[\\/]/).pop()); syncPkg(); } });
$('#aForm').addEventListener('submit', (e) => {
  e.preventDefault();
  const path = clean($('#aPath').value), name = $('#aName').value.trim(), pkg = $('#aPkg').value.trim();
  if (!path) return fieldError($('#aPath'), 'Choose a web project folder first.');
  if (!/^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$/.test(pkg)) { $('#aPkgHelp').textContent = 'Use a package id like com.example.myapp (lowercase letters and digits, dot separated).'; $('#aPkgHelp').classList.add('err'); $('#aPkg').setAttribute('aria-invalid', 'true'); $('#aPkg').focus(); return; }
  $('#aPkg').setAttribute('aria-invalid', 'false'); $('#aPkgHelp').classList.remove('err'); $('#aPkgHelp').textContent = 'Lowercase, dot separated.';
  if (B.busy) { toast('A build is still running.', true); return; }
  const back = () => stage('android', 'form');
  stage('android', 'job');
  setBusy('android');
  runJob($('#view-android [data-stage="job"]'), {
    title: `Building ${name} for Android`,
    steps: [
      { label: 'Prepare' },
      { label: 'Web build', rx: /npm (install|run build)|Stubbed|Next\.js|static export/i },
      { label: 'Capacitor', rx: /Capacitor|cap (init|sync|add)|npx cap/i },
      { label: 'Gradle', rx: /Gradle|assembleDebug/i },
    ],
    start: async () => ({ endpoint: 'build-android', payload: { folderPath: path, appName: name, packageName: pkg } }),
    render: (kind, data) => {
      if (kind === 'ok') return resultBlock('ok', [
        h('div', { class: 'result-name', text: name + '.apk' }),
        h('div', { class: 'result-path', text: data.apkPath || '' }),
        h('div', { class: 'result-actions' },
          h('button', { class: 'btn btn-primary', type: 'button', html: ico('folder'), onclick: () => openFolder(data.apkFolder || dirname(data.apkPath)) }, 'Open folder'),
          h('button', { class: 'btn', type: 'button', onclick: back, text: 'Build another' })),
      ]);
      if (kind === 'stop') return resultBlock('stop', [h('p', { class: 'result-text', text: 'The build was cancelled.' }), h('div', { class: 'result-actions' }, h('button', { class: 'btn btn-primary', type: 'button', onclick: back, text: 'Back to settings' }))]);
      return resultBlock('fail', failParts(data, { label: 'Back to settings', fn: back }));
    },
  }).finally(() => setBusy(''));
});

/* ================================================================== INSTALL A TOOL
   Only the id of a tool is sent; the builder holds the fixed list of packages (h2e/tool_installer.py). */
const toolDialog = $('#toolDialog');
let toolBusy = false;
function installButton(tool, after) {
  return tool.installable
    ? h('button', { class: 'btn btn-sm', type: 'button', 'aria-label': 'Install ' + tool.label, onclick: () => askInstall(tool, after), text: 'Install' })
    : h('button', { class: 'btn btn-sm', type: 'button', 'aria-label': 'Get ' + tool.label, onclick: () => api('open-url', { url: tool.url }), html: ico('ext') }, 'Get');
}
function askInstall(tool, after) {
  $('#toolAsk').hidden = false; $('#toolJob').hidden = true;
  $('#toolTitle').textContent = `Install ${tool.label}?`;
  $('#toolWhy').textContent = tool.reason || '';
  const row = (k, ...v) => h('div', {}, h('dt', { text: k }), h('dd', {}, v));
  $('#toolFacts').replaceChildren(
    row('Package', tool.package),
    row('From', tool.installable === 'pip' ? 'PyPI, the Python package index' : tool.installable === 'download' ? 'Its official website, downloaded and checked by this builder' : 'The official Windows package manager (winget)'),
    row('Made by', tool.vendor),
    row('Licence', tool.license, ' ', h('button', { class: 'link', type: 'button', onclick: () => api('open-url', { url: tool.url }), text: 'Website' })));
  $('#toolNote').hidden = !tool.note; $('#toolNote').textContent = tool.note || '';
  $('#toolGo').onclick = () => {
    toolBusy = true;
    $('#toolAsk').hidden = true; $('#toolJob').hidden = false;
    const close = () => h('button', { class: 'btn btn-primary', type: 'button', onclick: () => toolDialog.close(), text: 'Close' });
    runJob($('#toolJob'), {
      title: `Installing ${tool.label}`,
      steps: [{ label: 'Install' }, { label: 'Check', rx: /is ready\.$/ }],
      start: async () => ({ endpoint: 'install-tool', payload: { toolId: tool.id, acceptedLicense: true } }),
      render: (kind, data) => resultBlock(kind, [
        h('p', { class: 'result-text', text: kind === 'ok' ? `${tool.label} is installed and ready to use.` : kind === 'stop' ? 'The installation was cancelled.' : data.error || 'The installation failed.' }),
        h('div', { class: 'result-actions' }, close())]),
    }).finally(() => { toolBusy = false; S.system = null; refreshSystem(); if (after) after(); });
  };
  toolDialog.showModal(); $('#toolGo').focus();
}
$('#toolCancel').addEventListener('click', () => toolDialog.close());
toolDialog.addEventListener('cancel', (e) => { if (toolBusy) e.preventDefault(); });     // Esc must not hide a running install

/* ================================================================== BUILD APP: any project (h2e/backends/) */
const U = { iconData: '', iconFile: '', auto: null, autoOff: false, candidates: [], c: null, path: '', saved: null };
const OUT_NAMES = { portable: 'Portable', folder: 'App folder', installer: 'Installer', msi: 'MSI installer', zip: 'Zip file' };
const OUTPUTS = [
  ['portable', 'Portable EXE', 'One file. Double-click to run; nothing to install. Unsigned single-file EXEs unpack on launch and may trigger antivirus heuristics.'],
  ['folder', 'Application folder', 'A folder with the app and its files. Opens faster and has fewer antivirus false positives.'],
  ['installer', 'Setup installer', 'Installs a fast app folder with shortcuts. Install Inno Setup for the cleanest, most trusted installers.'],
  ['msi', 'MSI installer', 'Windows Installer package (.msi). Good for IT deployment and fewer antivirus warnings.'],
];
const SHARE = {
  portable: 'To share it, send this one file.', folder: 'To share it, send the whole folder, not only the .exe.', installer: 'To share it, send this Setup file. It installs the app.',
  msi: 'To share it, send this .msi file. It installs the app.', zip: 'To share it, send this zip. It has to be unpacked first.',
};
const BADGES = { standalone: 'chip-ok', bundled_runtime: 'chip-ink', system_runtime_launcher: 'chip-warn', unknown: '' };
const BADGE_NAMES = { standalone: 'True standalone EXE', bundled_runtime: 'Bundled runtime', system_runtime_launcher: 'Runtime launcher', unknown: 'Depends on your build' };
const uIcon = iconPicker(U, 'u');
const uOut = () => ($('input[name="uOutType"]:checked') || {}).value || '';

async function appInspect(path, saved) {
  if (B.busy) { toast('A build is still running. Wait for it to finish or cancel it first.', true); return; }
  const msg = $('#uMsg');
  path = clean(path);
  stage('app', 'choose');
  msg.className = 'msg'; msg.textContent = '';
  if (!path) { msg.textContent = 'Choose a folder first.'; $('#uPath').focus(); return; }
  $('#uPath').value = path;
  msg.className = 'msg info'; msg.replaceChildren('Looking at the project... ', h('button', { class: 'link', type: 'button', onclick: () => { ask('app'); msg.textContent = ''; $('#uPath').focus(); }, text: 'Stop' }));
  const late = ask('app'), r = await api('inspect-folder', { folderPath: path }), why = late();
  if (why === 'old') return;
  msg.className = 'msg'; msg.textContent = why ? BUSY_NOW : '';
  if (why) return;
  if (!r.success) { msg.textContent = r.error || 'Could not read that folder.'; return; }
  U.path = path; U.candidates = r.candidates; U.diagnostics = r.diagnostics;
  U.saved = saved && saved.kind === 'universal' ? saved : null;
  $('#uShown').textContent = path; $('#uShown').title = path;
  $('#uPick').replaceChildren(...r.candidates.map((c, i) => h('option', { value: String(i), text: c.backendId === 'custom' ? 'Something else: my own build command' : `${c.name} (${c.label}${c.rel ? ', in ' + c.rel : ''})` })));
  const real = r.candidates.filter((c) => c.backendId !== 'custom').length;
  let at = U.saved ? r.candidates.findIndex((c) => c.backendId === U.saved.backendId && ['kind', 'project'].every((k) => !(U.saved.app || {})[k] || c[k] === U.saved.app[k])) : 0;
  if (at < 0) { at = 0; U.saved = null; }
  $('#uPick').value = String(at);
  showCandidate(r.candidates[at], true);
  $('#uPickWrap').hidden = real < 2;                          // one project: nothing to choose
  $('#uUnknown').hidden = !!(real || U.saved); $('#uKnown').hidden = !(real || U.saved);
  $('#uUnknownWhy').textContent = U.diagnostics.unsupportedReason || '';
  if (U.saved) await applySaved(U.saved);
  if (late()) return;
  stage('app', 'ready');
  $('#main').scrollTop = 0;
  $($('#uKnown').hidden ? '#uOther' : '#uName').focus({ preventScroll: true });
}

/* fresh: another project was picked, so the name, version and icon start again */
function showCandidate(c, fresh) {
  U.c = c;
  if (fresh) {
    $('#uName').value = suggestName(c.name); $('#uVersion').value = c.version || '1.0.0'; $('#uPublisher').value = c.publisher || '';
    $$('#uForm input').forEach((i) => i.setAttribute('aria-invalid', 'false'));
    $$('#uForm .err').forEach((e) => e.remove());
    uIcon.reset(); U.auto = c.icon; uIcon.paint();
  }
  const entries = c.entryPoints || [];
  $('#uEntryWrap').hidden = entries.length < 2 && entries[0]?.file === c.selectedEntry || !entries.length;
  const list = entries.some((e) => e.file === c.selectedEntry) || !entries.length ? entries : [{ file: c.selectedEntry, why: 'chosen' }, ...entries];
  $('#uEntry').replaceChildren(...list.map((e) => h('option', { value: e.file, text: `${e.file} (${e.why})` })));
  $('#uEntry').value = c.selectedEntry;
  const deps = c.dependencies || [];
  $('#uDepsWrap').hidden = !deps.length;
  $('#uDeps').textContent = deps.slice(0, 8).join(', ') + (deps.length > 8 ? ` and ${deps.length - 8} more` : '');
  $('#uFilesWrap').hidden = !c.assets;
  if (c.assets) $('#uFiles').textContent = `${c.assets.count}${c.assets.truncated ? '+' : ''} file${c.assets.count === 1 ? '' : 's'}, ${size(c.assets.bytes)}: ${c.assets.items.join(', ')}${c.assets.more ? ` and ${c.assets.more} more` : ''}`;
  $('#uWarn').replaceChildren(...[...(c.warnings || []), ...(U.diagnostics.problems || [])].map((n) => h('li', { html: ico('warn') }, h('span', { text: n }))));
  $('#uAdds').hidden = !(c.adds || []).length;
  $('#uAdds').textContent = `Your code also needs ${(c.adds || []).join(', ')}. The builder downloads it and puts it in the app.`;
  $('#uWrong').hidden = c.backendId === 'custom' || !U.candidates.some((x) => x.backendId === 'custom');
  $('#uNotes').replaceChildren(...(c.notes || []).map((n) => h('li', { class: 'note-info', html: ico('check') }, h('span', { text: n }))));
  if (fresh) $('#uReady').hidden = true;
  getReady($('#uMissing'), c.missingTools || [], c.blocked);
  renderOptions(c); renderEnvChoice(c); renderOutputs(c, fresh); renderModel();
}

/* What this PC still needs, with one button for all of it. Every tool is its own job on the builder's side. */
const megabytes = (n) => n >= 1000 ? `${(n / 1000).toFixed(1)} GB` : `${n} MB`;
function getReady(host, tools, blocked) {
  host.hidden = !tools.length || !!blocked;
  if (host.hidden) return;
  const own = tools.filter((t) => t.installable), manual = tools.filter((t) => !t.installable), admin = own.filter((t) => t.admin);
  const total = own.reduce((n, t) => n + (t.mb || 0), 0);
  const title = h('h2', { id: 'uReadyTitle', tabindex: '-1', text: tools.length === 1 ? 'This PC needs one more tool' : `This PC needs ${tools.length} more tools` });
  const lead = h('p', { class: 'help', text: own.length ? `HTML2EXE gets ${own.length === 1 ? 'it' : 'them'} for you from the official source${total ? `, about ${megabytes(total)}` : ''}. You only do this once.` : tools.length === 1 ? 'Install it from its website, then check again.' : 'Install them from their websites, then check again.' });
  const rows = tools.map((t) => {
    const state = h('span', { class: 'need-state', text: t.installable ? (t.mb ? megabytes(t.mb) : '') : '' }), bar = h('i', { class: 'need-bar', hidden: true }, h('i'));
    const reason = h('small', { text: t.reason });
    const li = h('li', { 'data-s': 'idle' }, h('span', { class: 'need-mark', html: ico('check') }), h('div', {}, h('b', { text: t.label }), reason, bar),
      t.installable ? state : h('button', { class: 'btn btn-sm', type: 'button', 'aria-label': `Get ${t.label} from its website`, onclick: () => api('open-url', { url: t.url }), html: ico('ext') }, 'Get'));
    return { t, li, state, bar, reason };
  });
  const about = h('details', { class: 'more-info' }, h('summary', { text: 'Who makes this, and the licences' }), h('dl', { class: 'facts' }, own.map((t) =>
    h('div', {}, h('dt', { text: t.label }), h('dd', {}, `${t.vendor}. ${t.license}. `, t.note ? t.note + ' ' : '', h('button', { class: 'link', type: 'button', 'aria-label': `Website of ${t.label}`, onclick: () => api('open-url', { url: t.url }), text: 'Website' }))))));
  const say = h('p', { class: 'help need-say', role: 'status', 'aria-live': 'polite' });
  say.textContent = own.length ? `By continuing you accept ${own.length === 1 ? 'its licence' : 'their licences'}.${admin.length ? ` Windows will ask for permission to install ${admin.map((t) => t.label).join(' and ')}.` : ''}` : '';
  const go = h('button', { class: 'btn btn-primary', type: 'button', id: 'uGet', text: 'Download and continue' });
  const stop = h('button', { class: 'btn', type: 'button', hidden: true, text: 'Cancel' });
  const again = h('button', { class: 'btn', type: 'button', hidden: !manual.length, onclick: () => reinspect(), text: 'Check again' });
  const log = h('pre', { class: 'log', tabindex: '0', 'aria-label': 'Technical details' }), logBox = h('details', { class: 'more-info', hidden: true }, h('summary', { text: 'Show technical details' }), log);
  let jobId = null, cancelled = false;
  const one = async (row) => {
    const { li, state, bar, t, reason } = row, fill = bar.firstChild;
    li.dataset.s = 'active'; bar.hidden = false; bar.classList.add('wait'); state.textContent = 'Starting'; reason.textContent = t.reason;
    say.textContent = `Getting ${t.label}...`;
    const res = await api('install-tool', { toolId: t.id, acceptedLicense: true, async: true });
    let data = res, since = 0, misses = 0;
    if (res.jobId) {
      jobId = res.jobId;
      if (cancelled) await api('job-cancel', { id: jobId });
      for (;;) {
        await new Promise((r) => setTimeout(r, 500));
        const snap = await api('job-status?id=' + encodeURIComponent(jobId) + '&since=' + since);
        if (!snap.status) { if (++misses > 15) { data = { error: 'The builder stopped answering.' }; break; } continue; }
        misses = 0; since = snap.next;
        for (const raw of snap.lines || []) {
          const line = ansi(raw), part = /^\s*(\d{1,3})%\s*$/.exec(line);
          if (part) { bar.classList.remove('wait'); fill.style.width = part[1] + '%'; state.textContent = part[1] + '%'; } else {
            log.append(line + '\n'); log.scrollTop = log.scrollHeight;
            if (/Unpacking|^\$ /.test(line)) { bar.classList.add('wait'); fill.style.width = ''; state.textContent = 'Installing'; }
          }
        }
        if (snap.status !== 'running') { data = snap.result || {}; if (snap.status === 'cancelled') cancelled = true; break; }
      }
      jobId = null;
    }
    bar.hidden = true;
    if (data.success) { li.dataset.s = 'done'; state.textContent = 'Ready'; return true; }
    li.dataset.s = cancelled ? 'idle' : 'fail'; state.textContent = cancelled ? (t.mb ? megabytes(t.mb) : '') : 'Failed';
    if (!cancelled) { reason.textContent = data.error || 'It could not be installed.'; logBox.open = true; }
    return false;
  };
  go.onclick = async () => {
    if (toolBusy) return;
    toolBusy = true; cancelled = false;
    go.hidden = again.hidden = true; stop.hidden = false; stop.disabled = false; stop.textContent = 'Cancel'; logBox.hidden = false; stop.focus();
    title.textContent = 'Getting your PC ready'; host.dataset.busy = '';
    let ok = true;
    for (const row of rows) if (row.t.installable && row.li.dataset.s !== 'done' && !(ok = await one(row) && ok)) break;
    toolBusy = false; delete host.dataset.busy; S.system = null; refreshSystem();
    if (!host.contains(go)) return;
    stop.hidden = true; go.hidden = false; again.hidden = !manual.length;
    if (!ok) {
      title.textContent = cancelled ? 'Stopped. Nothing is broken' : `${(rows.find((r) => r.li.dataset.s === 'fail') || rows[0]).t.label} could not be installed`;
      say.textContent = cancelled ? 'What was already installed stays. You can go on whenever you like.' : 'Check the internet connection, then try again.';
      go.textContent = cancelled ? 'Continue' : 'Try again'; title.focus(); return;
    }
    await reinspect();
    if ($('#uMissing').hidden) { $('#uReady').hidden = false; $('#uBuild').scrollIntoView({ block: 'nearest' }); $('#uBuild').focus({ preventScroll: true }); }
  };
  stop.onclick = async () => { cancelled = true; stop.disabled = true; stop.textContent = 'Cancelling...'; if (jobId) await api('job-cancel', { id: jobId }); };
  go.hidden = !own.length;
  host.setAttribute('aria-labelledby', 'uReadyTitle');
  host.replaceChildren(title, lead, h('ul', { class: 'need-list' }, rows.map((r) => r.li)), ...(own.length ? [about] : []), logBox, h('div', { class: 'need-foot' }, say, h('div', { class: 'need-acts' }, again, stop, go)));
}

/* the badge and the "needs" line follow the options that change them */
function currentModel() {
  const c = U.c, o = readOptions();
  let model = c.packagingModel, needs = c.targetRequirements;
  for (const [id, map] of Object.entries(c.modelsByOption || {})) model = map[o[id]] || model;
  for (const [id, map] of Object.entries(c.requirementsByOption || {})) needs = map[o[id]] || needs;
  needs = (c.requirementsByOutput || {})[uOut()] || needs;
  return { model, needs };
}
function renderModel() {
  const c = U.c, { model, needs } = currentModel();
  $('#uHead').replaceChildren(h('b', { text: c.name }), h('span', { class: 'chip', text: c.label }),
    ...(c.blocked ? [] : [h('span', { class: 'chip ' + BADGES[model], html: model === 'standalone' ? ico('check') : model === 'system_runtime_launcher' ? ico('warn') : '' }, BADGE_NAMES[model])]),
    ...(c.maturity !== 'ready' ? [h('span', { class: 'chip', text: c.maturity })] : []));
  const p = $('#uNeeds');
  p.classList.toggle('warn', model === 'system_runtime_launcher');
  p.textContent = c.blocked ? '' : needsText(needs);
}

function renderOutputs(c, fresh) {
  const before = fresh ? '' : uOut(), can = c.supportedOutputs;
  const best = c.category === 'desktop' && can.includes('installer') && !c.zipInstead ? 'installer' : can[0];
  const pick = can.includes(before) ? before : best;
  const no = $('#uOutNo'), notes = c.outputNotes || {};
  no.replaceChildren(...OUTPUTS.filter(([id]) => !can.includes(id)).map(([id, title]) => {
    const line = h('span', {}, h('b', { text: title }), ': ' + notes[id]);
    if (id === 'msi' && c.msiTool) line.append(' ', h('button', { class: 'link', type: 'button', onclick: () => (c.msiTool.installable ? askInstall(c.msiTool, reinspect) : api('open-url', { url: c.msiTool.url })), text: 'Get WiX' }));
    return line;
  }));
  if (c.setupTool) no.append(h('span', {}, h('b', { text: 'Setup installer' }), ': Needs Inno Setup, a free tool. ', h('button', { class: 'link', type: 'button', onclick: () => (c.setupTool.installable ? askInstall(c.setupTool, reinspect) : api('open-url', { url: c.setupTool.url })), text: 'Get Inno Setup' })));
  no.hidden = !no.children.length;
  $('#uOut').replaceChildren($('#uOut legend'), ...OUTPUTS.filter(([id]) => can.includes(id)).map(([id, title, text]) =>
    h('label', { class: 'choice' }, h('input', { type: 'radio', name: 'uOutType', value: id, checked: id === pick, onchange: syncOutput }),
      h('span', {}, h('b', {}, (id === 'installer' && c.zipInstead ? 'Zip file' : title) + ' ', can.length > 1 && id === best && c.category !== 'custom' && h('span', { class: 'best', text: 'Recommended' })), h('small', { text: notes[id] || text })))));
  syncOutput();
}
function syncOutput() {
  const kind = uOut(), stop = !!U.c.blocked, blocked = stop || U.c.backendId !== 'custom' && (U.c.missingTools || []).length > 0;
  $('#uMsi').hidden = kind !== 'msi';
  $('#uEulaWrap').hidden = !U.c.wixEula;
  $('#uBuild').firstChild.textContent = { portable: 'Build EXE', folder: 'Build app folder', installer: U.c.zipInstead ? 'Build zip' : 'Build installer', msi: 'Build MSI' }[kind] || 'Build';
  $('#uBuild').disabled = blocked;
  $('#uOutChange').hidden = blocked;
  renderModel();
  const dir = clean($('#uOutDir').value);
  $('#uOutHint').textContent = stop ? 'This project cannot be built yet. The reason is shown above.' : blocked ? 'This PC needs the tools above first.' : dir ? `Saved to ${dir}` : 'Saved to your Downloads folder.';
}

/* options are described by the backend, so a new backend needs no code here */
function renderOptions(c) {
  const opts = c.options || [];
  $('#uMore').open = c.backendId === 'custom';                // its command has to be typed; the rest has good defaults
  $('#uOptions').replaceChildren(...opts.map((o) => {
    const id = 'uo-' + o.id, help = o.help && h('p', { class: 'help', id: id + '-help', text: o.help });
    if (o.type === 'check') return h('label', { class: 'check' }, h('input', { type: 'checkbox', id, 'data-opt': o.id, checked: !!o.default, onchange: renderModel }), h('span', {}, h('b', { text: o.label }), o.help && h('small', { text: o.help })));
    if (o.type === 'checklist') return h('div', { class: 'field wide' }, h('b', { text: o.label }), help,
      h('ul', { class: 'env-list tauri-list', 'data-opt': o.id, 'data-list': true }, o.choices.map((ch) => h('li', {}, h('input', { type: 'checkbox', value: ch.value, checked: true, 'aria-label': 'Include ' + ch.label }), h('span', { class: 'env-name', text: ch.label })))));
    const input = o.type === 'select'
      ? h('select', { id, 'data-opt': o.id, onchange: renderModel }, o.choices.map((ch) => h('option', { value: ch.value, selected: ch.value === o.default, text: ch.label })))
      : h('input', { type: o.type, id, 'data-opt': o.id, value: o.default, min: o.min, max: o.max, placeholder: { command: 'For example: npm run dist', output: 'For example: dist/win-unpacked' }[o.id], spellcheck: 'false', 'aria-describedby': help ? id + '-help' : null });
    return h('div', { class: 'field' + (o.id === 'command' ? ' wide' : '') }, h('label', { for: id, text: o.label }), input, help);
  }));
}
function readOptions() {
  const out = {};
  for (const node of $$('#uOptions [data-opt]')) {
    const id = node.dataset.opt;
    if (node.dataset.list != null) out[id] = $$('input', node).filter((i) => !i.checked).map((i) => i.value);
    else if (node.type === 'checkbox') out[id] = node.checked;
    else if (node.type === 'number') out[id] = Math.min(+node.max, Math.max(+node.min, parseInt(node.value, 10) || +node.defaultValue));
    else out[id] = node.value.trim();
  }
  return out;
}

function renderMissing(c) {
  const needs = c.needs || [];
  $('#uAsk').hidden = !needs.length;
  $('#uAskList').replaceChildren(...needs.map((n, i) => {
    const input = h('input', { type: 'password', id: 'un-' + i, 'data-need': n.name, autocomplete: 'off', spellcheck: 'false', placeholder: 'Leave empty: the app asks for it', 'aria-describedby': n.example ? 'une-' + i : null, oninput: syncEnvWarning });
    const show = h('button', { class: 'btn', type: 'button', 'aria-label': 'Show ' + n.label, text: 'Show', onclick: () => { const on = input.type === 'password'; input.type = on ? 'text' : 'password'; show.textContent = on ? 'Hide' : 'Show'; show.setAttribute('aria-label', (on ? 'Hide ' : 'Show ') + n.label); } });
    return h('div', { class: 'field' }, h('label', { for: 'un-' + i, text: n.label }), h('div', { class: 'path-form' }, input, show), n.example && h('p', { class: 'help', id: 'une-' + i, text: 'For example ' + n.example }));
  }));
}
const readNeeds = () => Object.fromEntries($$('#uAskList input[data-need]').filter((i) => i.value.trim()).map((i) => [i.dataset.need, i.value.trim()]));

function renderEnvChoice(c) {
  renderMissing(c);
  $('#uEnvNone').textContent = c.backendId === 'aspnet' ? 'The app asks each person for them when it cannot start without.' : "Each person puts their own .env file in the app's data folder.";
  const env = c.env;
  $('#uEnv').hidden = !env;
  if (!env) return;
  $('#uEnvIntro').textContent = `Found ${env.vars.length} variable${env.vars.length === 1 ? '' : 's'} in ${env.files.join(', ')}. Values are never shown on screen or written to the log.`;
  $('#uEnvList').replaceChildren(...env.vars.map((v) => h('li', {},
    h('input', { type: 'checkbox', value: v.name, checked: !v.off, 'aria-label': 'Include ' + v.name, 'data-risk': v.risk, onchange: syncEnvWarning }),
    h('span', { class: 'env-name', text: v.name, title: v.name }),
    v.kind === 'public' ? h('span', { class: 'chip', text: 'Public' }) : v.risk === 'high' ? h('span', { class: 'chip chip-warn', html: ico('warn') }, 'Credential') : h('span', { class: 'chip chip-ink', text: 'Private' }),
    h('span', { class: 'env-len', text: `${v.length} chars` }))));
  syncEnvWarning();
}
const uEnvMode = () => $('input[name="uEnvMode"]:checked').value;
function syncEnvWarning() {
  const risky = $('#uEnv').hidden ? [] : $$('#uEnvList input').filter((i) => i.checked && i.dataset.risk === 'high').map((i) => i.value);
  const warn = $('#uEnvWarn');
  warn.hidden = !(risky.length && uEnvMode() === 'bundle');
  warn.textContent = `${risky.slice(0, 5).join(', ')}${risky.length > 5 ? ` and ${risky.length - 5} more` : ''} ${risky.length === 1 ? 'looks like a credential' : 'look like credentials'}. Someone who takes the app apart can read values stored inside it.`;
}
$$('input[name="uEnvMode"]').forEach((r) => r.addEventListener('change', syncEnvWarning));

/* look again: another entry point was chosen, or a tool was installed. What was typed stays. */
async function reinspect() {
  if (!U.c) return;
  const c = U.c, entry = $('#uEntry').value;
  const r = await api('inspect-folder', { folderPath: c.dir, only: { backendId: c.backendId, kind: c.kind, name: c.name, entry } });
  if (U.c !== c) return;                                      // another project was picked meanwhile
  const again = r.success && r.candidates[0];
  if (!again) { toast(r.error || 'Could not read the project again.', true); return; }
  Object.assign(again, { rel: c.rel });
  U.candidates[U.candidates.indexOf(c)] = again;
  showCandidate(again, false);
}

async function applySaved(p) {
  const o = p.options || {}, set = (sel, v) => { if (v != null) $(sel).value = v; };
  if (o.entry && o.entry !== U.c.selectedEntry && [...$('#uEntry').options].some((x) => x.value === o.entry)) { $('#uEntry').value = o.entry; await reinspect(); }
  set('#uName', p.name); set('#uVersion', o.version); set('#uPublisher', o.publisher); set('#uOutDir', o.outputDir || null); set('#uMsiScope', o.msiScope);
  U.autoOff = o.autoIcon === false; uIcon.paint();
  for (const [id, v] of Object.entries(o.options || {})) {
    const node = $(`#uOptions [data-opt="${CSS.escape(id)}"]`);
    if (!node) continue;
    if (node.dataset.list != null) $$('input', node).forEach((i) => { i.checked = !(v || []).includes(i.value); });   // saved: what was left out
    else if (node.type === 'checkbox') node.checked = !!v; else node.value = v;
  }
  const out = $(`input[name="uOutType"][value="${CSS.escape(o.outputType || '')}"]`);
  if (out && !out.disabled) out.checked = true;
  if (o.envMode === 'none') $('input[name="uEnvMode"][value="none"]').checked = true;
  const off = new Set((U.c.env ? U.c.env.vars : []).filter((v) => v.off && !(o.envKnown || []).includes(v.name)).map((v) => v.name));   // new since then
  $$('#uEnvList input').forEach((i) => { i.checked = !off.has(i.value) && !(o.envExclude || []).includes(i.value); });
  syncEnvWarning(); syncOutput(); renderModel();
}

$('#uForm').addEventListener('submit', (e) => {
  e.preventDefault();
  const c = U.c, name = $('#uName').value.trim(), version = $('#uVersion').value.trim(), options = readOptions(), outputType = uOut();
  if (B.busy) { toast('A build is still running.', true); return; }
  if (!name || BAD_NAME.test(name)) return fieldError($('#uName'), name ? 'The name cannot contain / \\ : * ? " < > |' : 'Give the app a name.');
  if (c.backendId === 'source' || c.backendId === 'custom') {
    if (!/^\d+\.\d+\.\d+([-+][0-9A-Za-z.-]+)?$/.test(version)) return fieldError($('#uVersion'), 'Use three numbers, like 1.0.0.');
  } else if (!/^\d+(\.\d+){0,3}$/.test(version)) return fieldError($('#uVersion'), 'Use a version like 1.0.0 (numbers separated by dots).');
  if (outputType === 'msi') {
    const [a, b = 0, d = 0] = version.split(/[-+]/)[0].split('.').map(Number);
    if (a > 255 || b > 255 || d > 65535) return fieldError($('#uVersion'), 'An MSI cannot have a number above 255.255.65535. Use a smaller version, or choose the Setup installer.');
  }
  const empty = (c.options || []).find((o) => o.required && !options[o.id]);
  if (empty) { return fieldError($('#uo-' + empty.id), 'This is needed to build the project.'); }
  if (outputType === 'msi' && c.wixEula && !$('#uEula').checked) return fieldError($('#uEula'), 'WiX cannot build the MSI until its licence is accepted.');
  const dest = clean($('#uOutDir').value).replace(/\//g, '\\').replace(/\\+$/, '').toLowerCase() + '\\', own = c.dir.replace(/\\+$/, '').toLowerCase() + '\\';
  if (dest.startsWith(own)) return fieldError($('#uOutDir'), 'This folder is inside your project. Choose one outside it, or leave it empty for Downloads.');
  const config = {
    name, version, publisher: $('#uPublisher').value.trim(), outputType, outputDir: clean($('#uOutDir').value), options,
    entry: (c.entryPoints || []).length ? $('#uEntry').value : '', iconData: U.iconData || undefined, autoIcon: !U.autoOff,
    envMode: uEnvMode(), envExclude: $$('#uEnvList input').filter((i) => !i.checked && c.env).map((i) => i.value),
    envKnown: c.env ? c.env.vars.map((v) => v.name) : [], envAdd: (c.needs || []).length ? readNeeds() : undefined,
    msiScope: $('#uMsiScope').value, acceptWixEula: outputType === 'msi' && $('#uEula').checked,
  };
  const back = { label: 'Go back and try again', fn: () => { stage('app', 'ready'); $('#uName').focus(); } };
  const packed = c.category === 'desktop' || c.category === 'custom';
  stage('app', 'job');
  setBusy('app');
  runJob($('#view-app [data-stage="job"]'), {
    title: `Building ${name}`,
    quiet: true,
    steps: [{ label: 'Prepare', say: 'Getting everything ready...' },
      packed ? { label: 'Build', say: 'Building your app. The first time can take 15 minutes or more. You can keep using your PC.', rx: /^\$ |Compiling/ } : { label: 'Package', say: 'Packing your app into a Windows program. This usually takes a minute or two.', rx: /PyInstaller|Joining the program/i },
      ...(packed ? [] : [{ label: 'Check', say: 'Starting the new program once to check that it works...', rx: /Verifying the new|BUILD SUCCESSFUL/i }]),
      ...(outputType === 'installer' || outputType === 'msi' ? [{ label: 'Installer', say: 'Making the installer...', rx: /Installer engine|Packaging the installer|Compiling installer|Inno Setup|\bwix\b|makensis/i }] : [])],
    start: async () => ({ endpoint: 'build-universal', payload: { backendId: c.backendId, candidate: { ...c, icon: c.category === 'desktop' ? c.icon : undefined }, config } }),
    render: (kind, data) => {
      if (kind === 'stop') return resultBlock('stop', [h('p', { class: 'result-text', text: 'The build was cancelled. Nothing was changed in your project.' }), h('div', { class: 'result-actions' }, h('button', { class: 'btn btn-primary', type: 'button', onclick: back.fn, text: 'Back to settings' }))]);
      if (kind === 'fail') return resultBlock('fail', failParts(data, back));
      const check = data.check || {}, tone = check.ok ? 'good' : 'warn';
      return resultBlock('ok', [
        h('div', { class: 'result-name', text: data.exeName }),
        h('div', { class: 'result-meta' }, h('span', {}, 'Size ', h('b', { text: data.sizeMb + ' MB' })), h('span', {}, 'Type ', h('b', { text: OUT_NAMES[data.kind] || 'Program' })), h('span', {}, 'Kind ', h('b', { text: data.packagingLabel }))),
        check.text && (check.ok == null ? h('p', { class: 'result-hint', text: check.text }) : h('div', { class: 'verify ' + tone, html: ico(check.ok ? 'check' : 'warn') }, check.text)),
        data.sourceUnchanged && h('div', { class: 'verify good', html: ico('check') }, 'Your project folder was not changed.'),
        (data.added || []).length > 0 && h('p', { class: 'result-hint', text: 'Added for you: ' + data.added.join(', ') + '.' }),
        h('p', { class: 'result-text', text: `${SHARE[data.kind] || ''} ${needsText(data.targetRequirements)}`.trim() }),
        data.kind === 'installer' && data.installer && installerNote(data),
        ...(data.warnings || []).map((w) => h('p', { class: 'env-warn', role: 'alert', text: w })),
        h('p', { class: 'result-hint', text: 'The first time, Windows may show "Windows protected your PC", because the app is not signed. That is normal for your own app: choose More info, then Run anyway.' }),
        h('div', { class: 'result-path', text: data.exePath }),
        h('div', { class: 'result-actions' },
          h('button', { class: 'btn btn-primary', type: 'button', html: ico('folder'), onclick: () => openFolder(data.folder) }, 'Open folder'),
          data.jobId && /\.(exe|msi)$/i.test(data.exePath) && h('button', { class: 'btn', type: 'button', onclick: () => runBuilt(data.jobId) }, data.kind === 'installer' || data.kind === 'msi' ? 'Install it here' : 'Run it now'),
          h('button', { class: 'btn', type: 'button', onclick: () => { stage('app', 'choose'); $('#uPath').value = ''; $('#uBrowse').focus(); }, text: 'Build another app' })),
      ].filter(Boolean));
    },
  }).finally(() => { setBusy(''); loadProjects(); });
});

async function runBuilt(jobId) {
  const r = await api('run-built', { jobId });
  toast(r.success ? 'Starting...' : r.error || 'It could not be started.', !r.success);
}
function useOwnCommand() {
  const at = U.candidates.findIndex((c) => c.backendId === 'custom');
  $('#uUnknown').hidden = true; $('#uKnown').hidden = false;
  $('#uPickWrap').hidden = U.candidates.length < 2;           // the way back
  $('#uPick').value = String(at);
  showCandidate(U.candidates[at], true);
  $('#uo-command')?.focus();
}
$('#uOwn').addEventListener('click', useOwnCommand);
$('#uOwn2').addEventListener('click', useOwnCommand);
$('#uOther').addEventListener('click', () => $('#uBrowse').click());
$('#uOutChange').addEventListener('click', () => $('#uOutBrowse').click());
$('#uBrowse').addEventListener('click', async () => { const p = await browseFolder($('#uPath')); if (p) appInspect(p); });
$('#uBrowseFile').addEventListener('click', async () => { const p = await browseFolder($('#uPath'), { file: true, title: 'Pick a script' }); if (p) appInspect(p); });
$('#uPathForm').addEventListener('submit', (e) => { e.preventDefault(); appInspect($('#uPath').value); });
$('#uChange').addEventListener('click', () => { if (toolBusy) { toast('Tools are being installed. Wait a moment, or cancel that first.', true); return; } ask('app'); stage('app', 'choose'); $('#uBrowse').focus(); });
$('#uPick').addEventListener('change', (e) => showCandidate(U.candidates[+e.target.value], true));
$('#uEntry').addEventListener('change', reinspect);
$('#uOutDir').addEventListener('input', () => { if (U.c) syncOutput(); });
$('#uEulaLink').addEventListener('click', () => api('open-url', { url: 'https://wixtoolset.org/osmf/' }));

/* ================================================================== SYSTEM */
async function loadSystem() {
  const body = $('#sysBody');
  if (S.system) renderSystem(); else body.replaceChildren(h('p', { class: 'help', text: 'Checking this PC...' }));   // never an empty page
  await refreshSystem();
  renderSystem();
}
async function refreshSystem() {
  const data = await api('system-check');
  if (data.checks) S.system = data;
  const bad = (S.system?.checks || []).filter((c) => REQUIRED_TOOLS.includes(c.id) && !c.ok);
  const dot = $('#healthDot');
  dot.dataset.s = !S.system ? '' : bad.length ? 'bad' : 'ok';
  dot.title = bad.length ? `${bad.length} required tool(s) missing` : 'Everything needed to build is installed';
}
function renderSystem() {
  const sys = S.system;
  const body = $('#sysBody');
  if (!sys) { body.replaceChildren(h('p', { class: 'err', text: 'The system check could not run.' })); return; }
  const rows = sys.checks.map((c) => {
    const optional = /optional/i.test(c.label) || /android/i.test(c.neededFor || '') && !REQUIRED_TOOLS.includes(c.id);
    const chip = c.ok ? h('span', { class: 'chip chip-ok', html: ico('check') }, 'OK') : h('span', { class: 'chip ' + (optional ? 'chip-warn' : 'chip-bad') }, optional ? 'Optional' : 'Missing');
    const isUrl = /^https:\/\//.test(c.fix || '');
    return h('div', { class: 'sys-row' }, chip,
      h('div', { class: 'sys-name', text: c.label.replace(/ \(optional\)/i, '') }),
      h('div', { class: 'sys-detail' }, c.ok ? c.detail : (isUrl || c.installable ? c.detail : 'Run: ' + c.fix), h('small', { text: 'Needed for: ' + c.neededFor })),
      h('div', { class: 'sys-act' }, !c.ok && c.installable ? installButton(c.tool, loadSystem) : !c.ok && isUrl && h('button', { class: 'btn btn-sm', type: 'button', onclick: () => api('open-url', { url: c.fix }), html: ico('ext') }, 'Get')));
  });
  const more = [{ label: 'Scripts (Python, Node.js, PowerShell, Batch)', support: 'supported' }, { label: 'Desktop apps (Tauri, Electron, .NET, Rust)', support: 'supported' }, { label: '.NET websites (ASP.NET, Blazor)', support: 'supported' },
    { label: 'Other desktop apps (Go, Wails, Flutter, CMake)', support: 'experimental' }];
  const fw = [...(sys.frameworks || []), ...more].map((f) => h('div', { class: 'sys-row sys-can' },
    h('span', { class: 'chip ' + (f.support === 'supported' ? 'chip-ok' : 'chip-warn'), text: f.support }),
    h('div', { class: 'sys-detail' }, h('span', { class: 'sys-name', text: f.label.split(' (')[0] }), f.label.includes(' (') && h('small', { text: f.label.split(' (').slice(1).join(' (').replace(/\)$/, '') }))));
  body.replaceChildren(h('div', { class: 'sys-split' },
    h('div', { class: 'sys-group' }, h('h2', { class: 'sec', text: 'Tools' }), h('div', { class: 'sys-rows' }, rows)),
    h('div', { class: 'sys-group' }, h('h2', { class: 'sec', text: 'What you can build' }), h('div', { class: 'sys-rows' }, fw))));
}
$('#sysRefresh').addEventListener('click', async () => { S.system = null; await loadSystem(); toast('System checked'); });

/* ================================================================== DASHBOARD */
async function loadDashboard() {
  const d = await api('dashboard');
  if (!d || d.error) return;
  $('#dProjects').textContent = d.projects;
  $('#dBuilt').textContent = d.builtApps;
  $('#dAvg').textContent = d.avgSizeMb == null ? '-' : (d.avgSizeMb >= 1000 ? (d.avgSizeMb / 1024).toFixed(1) + ' GB' : '~' + Math.round(d.avgSizeMb) + ' MB');
  $('#dPython').textContent = d.python;
  $('#appVersion').textContent = 'V' + d.version;
  const list = $('#dRecent');
  list.replaceChildren(...d.recent.map((r) => h('li', {},
    h('div', { class: 'r-name' }, r.name, h('span', { class: 'r-path', text: `${OUT_NAMES[r.kind] || 'Portable'} · ${r.sizeMb} MB · ${fmtDate(r.at)}` })),
    h('span', { class: 'chip', text: r.label }),
    h('button', { class: 'btn btn-sm icon-btn', type: 'button', 'aria-label': 'Open folder of ' + r.name, title: 'Open folder', onclick: () => openFolder(dirname(r.exePath)), html: ico('folder') }))));
  list.hidden = !d.recent.length;
  $('#dNoBuilds').hidden = !!d.recent.length;
}
$$('[data-go]').forEach((b) => b.addEventListener('click', () => go(b.dataset.go)));

/* ================================================================== start */
window.addEventListener('hashchange', () => { const v = location.hash.slice(1); if (v !== S.view) go(v, { focus: false }); });
(async function init() {
  wireOutputDir($('#uOutDir'), $('#uOutBrowse'), $('#uOutHint'));
  wireOutputDir($('#rOutDir'), $('#rOutBrowse'), $('#rOutHint'));
  wireOutputDir($('#pyOutDir'), $('#pyOutBrowse'), $('#pyOutHint'));
  wireOutputDir($('#sOutDir'), $('#sOutBrowse'), null);
  go((location.hash || '#dashboard').slice(1), { focus: false });
  await loadProjects();
  renderRecent();
  if (S.view === 'build') $('#bBrowse').focus({ preventScroll: true });
  refreshSystem();      // fills the health dot in the rail; does not block the UI
})();
