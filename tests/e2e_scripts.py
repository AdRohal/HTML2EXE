"""Real .exe builds of PowerShell, Batch and Node.js scripts through the HTTP API, then run them (slow).

    python tests/e2e_scripts.py [name ...]        (default: all, three builds at a time)

Checks for each: the exit code and output of the .exe, forwarded arguments, bundled files, and that the source
folder is byte for byte the same afterwards.
"""
import concurrent.futures
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

PS1 = 'param([string]$Name)\nWrite-Output "PS-OK $Name $(Get-Content "$PSScriptRoot\\data.txt")"\nexit 7\n'
BAT = '@echo off\r\necho BAT-OK %~1\r\ntype "%~dp0data.txt"\r\nexit /b 9\r\n'
CLI = ('#!/usr/bin/env node\nconst ms = require("ms");\nconst note = require("fs").readFileSync(__dirname + "/data.txt", "utf8");\n'
       'console.log("NODE-OK", process.argv[2], ms("2 days"), note.trim(), process.env.API_KEY);\nprocess.exit(11);\n')
SEA = 'const { word } = require("./lib/word");\nconsole.log("SEA-OK", word, process.argv.slice(2).join("|"));\nprocess.exit(13);\n'
KEY = 'sk-e2e-0123456789abcdef'
PACKAGE = {'name': 'clitool', 'version': '1.2.0', 'bin': 'cli.js', 'dependencies': {'ms': '2.1.3'}}
# name: (backend, files, output type, options, arguments, expected exit code, expected output)
CASES = {
    'ps1': ('powershell', {'main.ps1': PS1, 'data.txt': 'asset-ok'}, 'portable', {'runtime': 'powershell', 'bundleAssets': True},
            ['-Name', 'two words'], 7, ['PS-OK two words asset-ok']),
    'bat': ('batch', {'run.bat': BAT, 'data.txt': 'asset-ok'}, 'folder', {'bundleAssets': True}, ['a&b'], 9, ['BAT-OK', 'asset-ok']),
    'node': ('node', {'package.json': json.dumps(PACKAGE), 'cli.js': CLI, 'data.txt': 'asset-ok', '.env': f'API_KEY={KEY}\n'}, 'portable', {},
             ['two words'], 11, [f'NODE-OK two words 172800000 asset-ok {KEY}']),
    'sea': ('node', {'tool.js': SEA, 'lib/word.js': 'exports.word = "joined";'}, 'portable', {'nodeMode': 'sea'}, ['a', 'b c'], 13, ['SEA-OK joined a|b c']),
}


def fingerprint(folder):
    out = {}
    for root, _dirs, files in os.walk(folder):
        for name in files:
            with open(os.path.join(root, name), 'rb') as fh:
                out[os.path.relpath(os.path.join(root, name), folder)] = hashlib.sha256(fh.read()).hexdigest()
    return out


def main():
    names = sys.argv[1:] or list(CASES)
    home = tempfile.mkdtemp(prefix='h2e-scripts-')
    os.environ['USERPROFILE'] = os.environ['HOME'] = home
    sys.path.insert(0, ROOT)
    import builder
    from http.server import ThreadingHTTPServer
    builder.BuilderHTTPHandler.builder_root = ROOT
    server = ThreadingHTTPServer(('127.0.0.1', 0), builder.BuilderHTTPHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(path, body=None):
        req = urllib.request.Request(f'http://127.0.0.1:{server.server_address[1]}/api/{path}', method='GET' if body is None else 'POST',
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={'X-Builder-Token': builder.API_TOKEN, 'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as err:
            return json.load(err)

    def run(name):
        backend, files, out_type, options, args, code, expected = CASES[name]
        source = os.path.join(home, 'my projects', name)
        for rel, text in files.items():
            path = os.path.join(source, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8', newline='') as fh:
                fh.write(text)
        before = fingerprint(source)
        found = call('inspect-folder', {'folderPath': source})
        candidate = found['candidates'][0]
        if candidate['backendId'] != backend:
            return f'detected as {candidate["backendId"]}', []
        job = call('build-universal', {'async': True, 'backendId': backend, 'candidate': candidate, 'config': {
            'name': 'E2E ' + name, 'version': '1.2.0', 'publisher': 'Test', 'outputType': out_type, 'outputDir': os.path.join(home, 'out'),
            'entry': candidate['selectedEntry'], 'options': options}})
        lines, since = [], 0
        while True:
            time.sleep(1)
            snap = call(f'job-status?id={job["jobId"]}&since={since}')
            since = snap['next']
            lines += snap['lines']
            if snap['status'] != 'running':
                break
        result = snap['result'] or {}
        if not result.get('success'):
            return f'build failed: {result.get("error")}', lines
        if fingerprint(source) != before:
            return 'the source folder was changed', lines
        if (result.get('check') or {}).get('ok') is False:
            return f'self-test: {result["check"]["text"]}', lines
        if KEY in '\n'.join(lines):
            return 'a secret is in the log', lines
        res = subprocess.run([result['exePath'], *args], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120, cwd=home)
        if res.returncode != code or not all(text in res.stdout for text in expected):
            return f'exit {res.returncode}, output {res.stdout!r} {res.stderr[-300:]!r}', lines
        print(f'   {name}: {result["exePath"]} {result["sizeMb"]} MB, {result["packagingLabel"]}, needs: {result["targetRequirements"]}')
        return '', lines

    failures = 0
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        for name, (problem, lines) in zip(names, pool.map(run, names)):
            if problem:
                failures += 1
                print('\n'.join(lines[-25:]))
            print(f'== {name}: {"FAIL " + problem if problem else "PASS"}', flush=True)
    projects = {p['name'] for p in call('projects')['projects']}
    if projects != {'E2E ' + n for n in names}:
        failures += 1
        print('== projects list: FAIL', projects)
    server.shutdown()
    shutil.rmtree(home, ignore_errors=True)
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
