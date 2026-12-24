"""The setup screen of a finished .NET app: it asks for missing settings inside the window of the app, never in a text file.

``SETUP_SNIPPET`` becomes part of the launcher (h2e/launcher.py). What a person types is kept in ``settings.bin`` in the data folder of the
app, encrypted by Windows for that person (DPAPI): another account or another PC cannot read it.
"""

SETUP_PAGE = r'''<!doctype html><html><meta charset="utf-8"><title>Setup</title><style>
:root{color-scheme:light dark;--bg:light-dark(#f6f7f9,#14161a);--card:light-dark(#fff,#1d2026);--line:light-dark(#c9ced6,#454b57);--soft:light-dark(#e4e7ec,#2e333c);
--text:light-dark(#14181f,#eceef2);--dim:light-dark(#4d5665,#b3bac6);--act:light-dark(#1f56c4,#8fb4ff);--on:light-dark(#fff,#0c1a36);--bad:light-dark(#a8201a,#ffa8a0);
--badbg:light-dark(#fdeeed,#3a1f1f)}
*{box-sizing:border-box}[hidden]{display:none!important}
body{margin:0;min-height:100vh;display:grid;place-items:center;padding:28px 20px;background:var(--bg);color:var(--text);font:15px/1.5 "Segoe UI",system-ui,sans-serif}
main{width:min(560px,100%)}.top{display:flex;align-items:start;gap:20px;margin-bottom:8px}h1{flex:1;min-width:0;font-size:25px;line-height:1.3;margin:0;font-weight:600;text-wrap:balance;overflow-wrap:anywhere}
.top select{width:auto;height:34px;font-size:14px;padding:0 8px;background:var(--card)}
p{margin:0}.lead{color:var(--dim)}.say{margin:16px 0 0;padding:12px 14px;border-radius:8px;background:var(--badbg);color:var(--bad);overflow-wrap:anywhere}
form{margin-top:20px;padding:22px;border-radius:12px;background:var(--card);border:1px solid var(--soft)}
fieldset{border:0;padding:0;margin:0;min-width:0}fieldset+fieldset,.more{margin-top:20px;padding-top:18px;border-top:1px solid var(--soft)}
legend{float:inline-start;width:100%;padding:0;font-weight:600;font-size:16px}legend+*{clear:both}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:14px 16px;padding-top:12px}.wide{grid-column:1/-1}
.host{display:grid;grid-template-columns:1fr 104px;gap:16px}
label,.f{display:block}.f>span{display:block;margin-bottom:5px;font-size:14px}
input:not([type=checkbox]),select{width:100%;height:40px;padding:0 12px;font:inherit;color:inherit;background:var(--bg);border:1px solid var(--line);border-radius:7px}
input::placeholder{color:var(--dim);opacity:1;unicode-bidi:plaintext}
:focus-visible{outline:2px solid var(--act);outline-offset:2px}input[aria-invalid=true]{border-color:var(--bad)}
.eye{display:flex;align-items:center;background:var(--bg);border:1px solid var(--line);border-radius:7px}.eye input:not([type=checkbox]){flex:1;min-width:0;height:38px;border:0;background:none;outline:0}
.eye:has(input:focus-visible){outline:2px solid var(--act);outline-offset:2px}.eye button{flex:none;height:32px;padding:0 10px}.rtl input[dir=ltr]{text-align:right}
.c{display:flex;gap:10px;align-items:start;font-size:14px}.c input{width:18px;height:18px;margin:2px 0 0;accent-color:var(--act)}
button{font:inherit;cursor:pointer}.link{border:0;background:none;color:var(--act);border-radius:5px;padding:4px 0;font-size:14px}.link:hover{text-decoration:underline}
.go{height:42px;padding:0 22px;border:0;border-radius:8px;background:var(--act);color:var(--on);font-weight:600}.go:hover{filter:brightness(1.08)}
.go:disabled{opacity:.6;cursor:default}.act{display:flex;flex-wrap:wrap;align-items:center;gap:10px 20px;margin-top:22px}
summary{cursor:pointer;font-size:14px;color:var(--act)}small{display:block;margin-top:16px;color:var(--dim);font-size:13px}#err{margin-top:18px}
@media(max-width:480px){.host{grid-template-columns:1fr}.grid{grid-template-columns:1fr}}
</style><main><div class="top"><h1 id="h"></h1><select id="lang"></select></div><p class="lead" id="lead"></p><p class="say" id="reason" role="alert" dir="auto" hidden></p>
<form id="form" novalidate><div id="sets"></div>
<details class="more" id="more" hidden><summary data-t="other_settings"></summary><div class="grid" id="rest"></div></details>
<p class="say" id="err" role="alert" hidden></p>
<div class="act"><button class="go" id="go"></button><button class="link" type="button" id="skip"></button>
<button class="link" type="button" id="log" data-t="technical_log" hidden></button></div>
<small data-t="encrypted_note"></small></form></main>
<script>const D=__DATA__;
const $=(i)=>document.getElementById(i),el=(t,p,...k)=>{const n=Object.assign(document.createElement(t),p);n.append(...k.filter(Boolean));return n};
let L=D.lang;const live=[],T=(k,a)=>D.words[L].words[k].replace(/\{(\w+)\}/g,(m,x)=>a&&x in a?(L==='ar'?'\u2068'+a[x]+'\u2069':a[x]):m);
// a text that follows the chosen language; the name and its values may be functions
const tx=(node,k,a,to)=>{const f=()=>{const t=T(k.call?k():k,a&&a.call?a():a);to&&to.includes('-')?node.setAttribute(to,t):node[to||'textContent']=t};live.push(f);f();return node};
const face=()=>{const r=document.documentElement;r.lang=L;r.dir=L==='ar'?'rtl':'ltr';r.className=L==='ar'?'rtl':'';live.forEach((f)=>f())};
document.querySelectorAll('[data-t]').forEach((x)=>tx(x,x.dataset.t));
tx($('h'),...D.heading);tx(document,...D.heading,'title');tx($('lead'),D.lead);tx($('lang'),'language',null,'aria-label');
if(D.reason){tx($('reason'),'app_says',{text:D.reason});$('reason').hidden=false}
let force=false,n=0,go='save_open';tx($('go'),()=>go);const now=(k)=>{go=k;$('go').textContent=T(k)};const reads=[];
// text: [name, values] of a text, or the name of a setting as it is
const named=(node,text)=>{if(Array.isArray(text))tx(node,...text);else node.textContent=text;return node};
const field=(text,input,cls)=>{input.id='i'+(++n);return el('div',{className:'f '+(cls||'')},named(el('label',{htmlFor:input.id,className:'t',style:'margin-bottom:5px;font-size:14px'}),text),input)};
const secret=(text,saved,cls)=>{const i=el('input',{type:'password',autocomplete:'off',dir:'ltr'});if(saved)tx(i,'saved_hint',null,'placeholder');
 const b=tx(el('button',{type:'button',className:'link'}),()=>i.type==='password'?'show':'hide');tx(b,'show_field',()=>({field:Array.isArray(text)?T(...text):text}),'aria-label');
 b.onclick=()=>{const on=i.type==='password';i.type=on?'text':'password';b.textContent=T(on?'hide':'show')};
 const f=field(text,i,cls);const w=el('div',{className:'eye'});i.replaceWith(w);w.append(i,b);return[f,i]};
const plain=(v)=>el('input',{type:'text',value:v||'',dir:'ltr',spellcheck:false,autocomplete:'off'});
function database(d){const p=d.parts,g=el('div',{className:'grid'}),set=el('fieldset',{},named(el('legend',{}),d.label),g);
 const kind=el('select',{});D.kinds.forEach((k)=>kind.append(el('option',{value:k.id,textContent:k.id,selected:k.id===d.kind})));
 const host=tx(plain(p.host),'server_example',null,'placeholder'),port=plain(p.port),base=plain(p.database),user=plain(p.user),[pf,pass]=secret(['password'],d.saved);
 port.inputMode='numeric';const trust=el('input',{type:'checkbox',checked:!!p.trust});
 const tr=el('label',{className:'c wide'},trust,tx(el('span',{}),'trust'));
 const kf=field(['type'],kind,'wide');kf.hidden=D.kinds.length<2;
 const hp=el('div',{className:'host wide'},field(['server'],host),field(['port'],port));
 const parts=[kf,hp,field(['database_name'],base,'wide'),field(['user_name'],user),pf,tr];
 const [rf,raw]=secret(['connection_text'],false,'wide');let whole=false;
 const sw=tx(el('button',{type:'button',className:'link wide',style:'justify-self:start'}),()=>whole?'use_fields':'use_text');const sync=()=>{port.placeholder=(D.kinds.find((k)=>k.id===kind.value)||{}).port||'';parts.forEach((x)=>x.hidden=whole);kf.hidden=whole||D.kinds.length<2;
  tr.hidden=whole||kind.value!=='SQL Server';rf.hidden=!whole;sw.textContent=T(whole?'use_fields':'use_text')};
 sw.onclick=()=>{whole=!whole;sync();(whole?raw:host).focus()};kind.onchange=sync;g.append(...parts,rf,sw);sync();
 reads.push(()=>whole?{name:d.name,raw:raw.value}:{name:d.name,kind:kind.value,host:host.value,port:port.value,database:base.value,user:user.value,password:pass.value,trust:trust.checked});
 set.first=host;set.dataset.name=d.name;return set}
function simple(d){let f,i;if(d.type==='secret')[f,i]=secret(d.label,d.saved,'wide');else{i=plain(d.value);f=field(d.label,i,'wide')}
 f.dataset.name=d.name;reads.push(()=>({name:d.name,value:i.value,secret:d.type==='secret'}));return f}
const need=D.fields.filter((f)=>f.required),rest=D.fields.filter((f)=>!f.required);
const show=(list,box)=>{const g=el('div',{className:'grid'});list.forEach((d)=>{const x=d.type==='db'?database(d):simple(d);if(d.type==='db'&&box===$('sets'))box.append(x);else{x.classList.add('wide');g.append(x)}});if(g.childElementCount)box.append(...(box===$('rest')?[...g.children]:[g]))};
show(need,$('sets'));if(rest.length){show(rest,$('rest'));$('more').hidden=false;$('more').open=!need.length}
if(!D.fields.length){now('try_again')}
if(D.skip)tx($('skip'),D.skip);$('skip').hidden=!D.skip;$('log').hidden=!D.log;
const say=(t)=>{$('err').textContent=t||'';$('err').hidden=!t};
const api=()=>new Promise((r)=>window.pywebview&&window.pywebview.api&&window.pywebview.api.save?r(window.pywebview.api):window.addEventListener('pywebviewready',()=>r(window.pywebview.api),{once:true}));
$('form').addEventListener('input',()=>{if(force){force=false;now('save_open')}say('')});
$('form').onsubmit=async(e)=>{e.preventDefault();say('');const b=$('go'),t=go;b.disabled=true;now('checking');
 let r;try{r=await(await api()).save(JSON.stringify(reads.map((f)=>{const v=f();v.required=need.some((d)=>d.name===v.name);return v})),force)}catch(x){r={error:T('err_save')}}
 if(r&&r.error){b.disabled=false;now(t);say(r.error);if(r.anyway){force=true;now('save_anyway')}}};
$('skip').onclick=async()=>(await api()).skip();$('log').onclick=async()=>(await api()).log();
Object.entries(D.words).forEach(([c,w])=>$('lang').append(el('option',{value:c,lang:c,textContent:w.name,selected:c===L})));
$('lang').onchange=async()=>{L=$('lang').value;say('');if(force){force=false;go='save_open'}face();(await api()).language(L)};face();
const first=document.querySelector('#sets input:not([type=checkbox])');if(first)first.focus();
</script></html>'''

SETUP_SNIPPET = r'''
# ------------------------------------------------------------------ the settings a person fills in (.NET sites)
SETUP_PAGE = __SETUP_PAGE__
DB_KINDS = {"PostgreSQL": "5432", "SQL Server": "1433", "MySQL": "3306"}
DB_KEYS = {"host": ("host", "server", "data source", "datasource", "address", "addr", "network address"), "port": ("port",),
           "database": ("database", "initial catalog", "db"), "user": ("username", "user id", "userid", "user name", "uid", "user"),
           "password": ("password", "pwd", "psw"), "trust": ("trustservercertificate", "trust server certificate"),
           "windows": ("integrated security", "trusted_connection")}
DB_NAMES = {"PostgreSQL": ("Host", "Port", "Database", "Username", "Password"), "SQL Server": ("Server", "", "Database", "User ID", "Password"),
            "MySQL": ("Server", "Port", "Database", "User", "Password")}


def _dpapi(data, undo=False):
    """Encrypt for this Windows account, or decrypt again."""
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]
    keep = ctypes.create_string_buffer(data, len(data))
    source, result = Blob(len(data), ctypes.cast(keep, ctypes.c_void_p).value), Blob()
    call = getattr(ctypes.WinDLL("crypt32", use_last_error=True), "CryptUnprotectData" if undo else "CryptProtectData")
    call.argtypes = [ctypes.c_void_p] * 5 + [wintypes.DWORD, ctypes.c_void_p]
    if not call(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise OSError("DPAPI")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        free = ctypes.WinDLL("kernel32").LocalFree
        free.argtypes = [ctypes.c_void_p]
        free(result.data)


def saved_settings(data_dir):
    try:
        with open(os.path.join(data_dir, "settings.bin"), "rb") as fh:
            found = json.loads(_dpapi(fh.read(), undo=True).decode("utf-8"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(data_dir, values):
    """Keep these values. The same names in a .env file are switched off there, so that a password is not left in a text file."""
    path = os.path.join(data_dir, "settings.bin")
    data = _dpapi(json.dumps({**saved_settings(data_dir), **values}).encode("utf-8"))
    with open(path + ".tmp", "wb") as fh:
        fh.write(data)
    os.replace(path + ".tmp", path)
    plain = os.path.join(data_dir, ".env")
    if not os.path.isfile(plain):
        return
    with open(plain, "rb") as fh:
        text = fh.read()
    text = text.decode("utf-16" if text[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", "replace")
    lines, names = [], {n.lower() for n in values}
    for line in text.splitlines():
        name = line.partition("=")[0].replace("export ", "").strip().replace(":", "__")
        lines.append("# %s is saved in the app now" % name if "=" in line and name.lower() in names else line)
    if lines != text.splitlines():
        with open(plain + ".tmp", "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        os.replace(plain + ".tmp", plain)


def site_settings(data_dir):
    """Every setting the app gives to the site: packed in it, then saved by the person, then a .env file for administrators."""
    values = dict(_bundled_env())
    try:
        with open(os.path.join(data_dir, ".env"), encoding="utf-8", errors="replace") as fh:
            ours = fh.readline().startswith("# Settings of ")       # the file an earlier version of this app let people fill in
    except OSError:
        ours = False
    if ours:
        old = {k.replace(":", "__"): v for k, v in _user_env(data_dir).items() if v}
        if old:
            save_settings(data_dir, old)
    values.update(saved_settings(data_dir))
    values.update({k.replace(":", "__"): v for k, v in _user_env(data_dir).items()})
    return values


def parse_connection(text):
    """``[(key, value)]`` of a connection string. Quoted values may hold ``;`` and ``=``."""
    import re
    out = []
    for m in re.finditer(r"""\s*([^=;]+?)\s*=\s*("(?:[^"]|"")*"|'(?:[^']|'')*'|[^;]*)\s*(?:;|$)""", text):
        value = m.group(2).strip()
        if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1].replace(value[0] * 2, value[0])
        out.append((m.group(1), value))
    return out


def connection_parts(text):
    parts = {}
    for key, value in parse_connection(text or ""):
        for part, names in DB_KEYS.items():
            if key.lower() in names:
                parts[part] = value
    host = parts.get("host", "")
    if "," in host and "port" not in parts and host.rsplit(",", 1)[1].strip().isdigit():     # SQL Server writes "server,1433"
        parts["host"], parts["port"] = (p.strip() for p in host.rsplit(",", 1))
    if parts.get("host", "").lower().startswith("tcp:"):
        parts["host"] = parts["host"][4:]
    return parts


def make_connection(kind, parts, old=""):
    """The connection string for these fields. Other options of the old one, such as SSL, are kept."""
    names = DB_NAMES[kind]
    host, port = parts.get("host", "").strip(), str(parts.get("port") or "").strip()
    if kind == "SQL Server" and port and port != DB_KINDS[kind]:
        host += "," + port
    pairs = [(names[0], host), (names[1], port or DB_KINDS[kind]), (names[2], parts.get("database", "").strip()),
             (names[3], parts.get("user", "").strip()), (names[4], parts.get("password", ""))]
    pairs = [(k, v) for k, v in pairs if k and v]
    if kind == "SQL Server" and not parts.get("user"):
        pairs.append(("Integrated Security", "True"))
    if kind == "SQL Server" and parts.get("trust"):
        pairs.append(("TrustServerCertificate", "True"))
    known = {n for names in DB_KEYS.values() for n in names}
    pairs += [(k, v) for k, v in parse_connection(old) if k.lower() not in known]

    def quoted(value):
        if value != value.strip() or any(c in value for c in ";\"'="):
            return '"%s"' % value.replace('"', '""')
        return value
    return ";".join("%s=%s" % (k, quoted(v)) for k, v in pairs)


def from_address(text):
    """``postgres://user:password@host/name?sslmode=require``, the way many hosting companies show it, as .NET wants it."""
    from urllib.parse import parse_qsl
    parts = urlsplit(text)
    kind = {"postgres": "PostgreSQL", "postgresql": "PostgreSQL", "mysql": "MySQL"}.get(parts.scheme.lower())
    if not kind or not parts.hostname:
        return text
    made = make_connection(kind, {"host": parts.hostname, "port": parts.port, "database": unquote(parts.path.strip("/")),
                                  "user": unquote(parts.username or ""), "password": unquote(parts.password or "")})
    mode = dict(parse_qsl(parts.query)).get("sslmode", "")
    return made + (";SSL Mode=" + {"verify-full": "VerifyFull", "verify-ca": "VerifyCA"}.get(mode, mode.capitalize()) if mode and kind == "PostgreSQL" else "")


def missing_names(reason):
    """The settings an error message of the site names."""
    import re
    names = []
    if re.search(r"config|setting|missing|required|not (found|set)|connection ?string", reason, re.I):
        names = [n.replace(":", "__") for n in re.findall(r"\b[A-Za-z]\w*(?::[A-Za-z]\w*)+", reason)]
    for found in re.findall(r"connection ?string ['\"](\w+)['\"]", reason, re.I):
        names.append("ConnectionStrings__" + found)
    return list(dict.fromkeys(names))


def is_connection(name):
    return name.lower().startswith("connectionstrings__")


def first_time(values):
    """Settings the site needs, by its code, that have no value anywhere."""
    have = {k.lower() for k, v in values.items() if v}
    return [n for n in CONFIG.get("needs") or [] if n.lower() not in have]


def setup_fields(values, reason):
    """What the setup screen asks. Values that were saved are only shown when they are not secret."""
    import re
    named = missing_names(reason) or first_time(values)
    known = {n.lower(): n for n in list(values) + list(CONFIG.get("needs") or []) + list(CONFIG.get("settings") or [])}
    named = [known.get(n.lower(), n) for n in named]
    if not named and re.search(r"password|login|log in|connect|network|host|database|server|sql|timeout|timed out|refused|authenti", reason, re.I):
        named = [n for n in known.values() if is_connection(n)]
    kinds = [k for k in CONFIG.get("servers") or [] if k in DB_KINDS]
    order = named + sorted(n for n in known.values() if n not in named)
    databases = [n for n in order if is_connection(n)]
    out = []
    for name in dict.fromkeys(order):
        value, words = values.get(name) or "", name.replace("__", ": ")
        item = {"name": name, "required": name in named, "saved": bool(value), "type": "text", "label": re.sub(r"(?<=[a-z])(?=[A-Z])", " ", words)}
        if is_connection(name):
            parts = connection_parts(value)
            simple = not value or parts.get("host")
            if kinds and simple:
                item.update(type="db", kind=kinds[0], label=["database"] if len(databases) == 1 or [n for n in named if is_connection(n)] == [name]
                            else ["database_of", {"name": name.split("__", 1)[1]}], saved=bool(parts.get("password")),
                            parts={k: parts.get(k, "") for k in ("host", "port", "database", "user")})
                item["parts"]["trust"] = parts.get("trust", "").lower() in ("true", "yes")
            else:
                item.update(type="secret", label=["connection_text_of", {"name": name.split("__", 1)[1]}])
        elif re.search(r"(password|passwd|pwd|pass|secret|token|key|credentials?)$", name, re.I):
            item["type"] = "secret"
        else:
            item["value"] = value
        out.append(item)
    return out


def reachable(kind, host, port):
    """Does anything answer there? None when it cannot be checked this way."""
    if not host or "\\" in host or "," in host or host.startswith(("/", "(", ".")):
        return None
    try:
        socket.create_connection((host, int(port or DB_KINDS[kind])), timeout=6).close()
        return True
    except (OSError, ValueError):
        return False


class SetupApi:
    """What the setup page can ask the launcher. It only listens while that page is open, never to the pages of the site."""

    def __init__(self):
        self._open, self._answer, self._values, self._log = False, "", {}, ""
        self._done = threading.Event()

    def _finish(self, answer):
        self._open, self._answer = False, answer
        self._done.set()

    def save(self, text, force=False):
        if not self._open:
            return {"error": "The setup is closed."}
        new = {}
        for item in json.loads(text):
            name, old = item["name"], self._values.get(item["name"]) or ""
            if "raw" in item:
                if not item["raw"].strip():
                    return {"error": say("err_paste")}
                new[name] = from_address(item["raw"].strip())
            elif "host" in item:
                before = connection_parts(old)
                filled = any(item[k].strip() for k in ("host", "database", "user", "password"))
                if not filled and not old and not item.get("required"):
                    continue
                if item["port"].strip() and not (item["port"].strip().isdigit() and 0 < int(item["port"]) < 65536):
                    return {"error": say("err_port", number=DB_KINDS[item["kind"]])}
                for key, wrong in (("host", "err_server"), ("database", "err_database")):
                    if not item[key].strip():
                        return {"error": say(wrong)}
                if item["user"].strip() == "" and item["kind"] != "SQL Server":
                    return {"error": say("err_user")}
                if not item["password"] and before.get("password"):
                    if item["host"].strip().lower() != before.get("host", "").lower():
                        return {"error": say("err_password_again")}
                    item["password"] = before["password"]
                if reachable(item["kind"], item["host"].strip(), item["port"].strip()) is False and not force:
                    return {"error": say("err_no_answer", host=item["host"].strip(), port=item["port"].strip() or DB_KINDS[item["kind"]]), "anyway": True}
                new[name] = make_connection(item["kind"], item, old)
            elif item.get("required") and not item["value"].strip() and not old:
                return {"error": say("err_field", field=name.replace("__", ": "))}
            elif item["value"] or (old and not item.get("secret")):
                new[name] = item["value"]
        try:
            save_settings(app_data_dir(), {k: v for k, v in new.items() if v != self._values.get(k)})
        except OSError:
            return {"error": say("err_save")}
        self._finish("save")
        return {}

    def skip(self):
        if self._open:
            self._finish("skip")

    def language(self, code):
        if self._open and code in WORDS:
            LANGUAGE[0] = code
            try:
                with open(os.path.join(app_data_dir(), ".language"), "w", encoding="ascii") as fh:
                    fh.write(code)
            except OSError:
                pass                                        # it stays for this time

    def log(self):
        if self._open and self._log:
            os.startfile(self._log)


def ask_settings(window, api, reason, running):
    """Show the setup screen and wait. 'save', 'skip' or '' when the window was closed."""
    title = CONFIG.get("title", "App")
    try:
        api._values = {**(CONFIG.get("known") or {}), **site_settings(app_data_dir())}
    except Exception:
        api._values = dict(CONFIG.get("known") or {})
    fields = setup_fields(api._values, reason or "")
    if reason is None and not first_time(api._values):       # opened with --settings
        texts = {"heading": "settings_title", "reason": "", "skip": "settings_skip", "lead": "settings_lead"}
    elif reason is None:
        texts = {"heading": "setup_title", "reason": "", "skip": "setup_skip", "lead": "setup_lead"}
    else:
        texts = {"heading": "attention_title" if running else "failed_title", "reason": reason,
                 "lead": "check_lead" if fields else "retry_lead", "skip": "open_anyway" if running else ""}
    texts["heading"] = [texts["heading"], {"app": title}]
    api._log = SERVER_LOG[0] if reason is not None and os.path.isfile(SERVER_LOG[0] or "") else ""
    kinds = [k for k in CONFIG.get("servers") or [] if k in DB_KINDS] or list(DB_KINDS)
    data = json.dumps({**texts, "lang": language(), "words": WORDS, "fields": fields, "log": bool(api._log), "kinds": [{"id": k, "port": DB_KINDS[k]} for k in kinds]})
    api._done.clear()
    api._answer, api._open = "", True
    window.load_html(SETUP_PAGE.replace("__DATA__", data.replace("<", "\\u003c")))
    while not api._done.wait(0.3):
        if CLOSED:
            return ""
    return api._answer
'''
