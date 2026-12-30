"""Optional Windows Authenticode code signing via ``signtool.exe`` (Windows SDK).

Signing is a no-op unless configured via build options or environment variables:

* ``H2E_SIGN_PFX`` (+ optional ``H2E_SIGN_PASSWORD``): path to a ``.pfx`` / ``.p12`` certificate file.
* ``H2E_SIGN_THUMBPRINT``: SHA-1 thumbprint of a certificate in the Windows certificate store.
* ``H2E_SIGN_SUBJECT``: subject name of a certificate in the Windows certificate store.
* ``H2E_SIGN_TIMESTAMP``: RFC 3161 timestamp server URL (default: ``http://timestamp.digicert.com``).
"""
import glob
import os
import shutil
import subprocess

DEFAULT_TIMESTAMP = 'http://timestamp.digicert.com'


def find_signtool():
    """Path of ``signtool.exe`` (Windows SDK) or None."""
    found = shutil.which('signtool')
    if found and os.path.isfile(found):
        return found
    kits = []
    for env_key in ('ProgramFiles(x86)', 'ProgramFiles'):
        root = os.environ.get(env_key)
        if not root:
            continue
        pattern = os.path.join(root, 'Windows Kits', '10', 'bin', '*', 'x64', 'signtool.exe')
        kits.extend(glob.glob(pattern))
    for path in sorted(kits, reverse=True):
        if os.path.isfile(path):
            return path
    return None


def signing_config(options=None):
    """Return a signing config dict if configured via ``options`` or ``H2E_SIGN_*`` env vars, else None."""
    opts = options or {}
    pfx = str(opts.get('signPfx') or os.environ.get('H2E_SIGN_PFX') or '').strip()
    password = str(opts.get('signPassword') or os.environ.get('H2E_SIGN_PASSWORD') or '')
    thumbprint = str(opts.get('signThumbprint') or os.environ.get('H2E_SIGN_THUMBPRINT') or '').strip()
    subject = str(opts.get('signSubject') or os.environ.get('H2E_SIGN_SUBJECT') or '').strip()
    timestamp = str(opts.get('signTimestamp') or os.environ.get('H2E_SIGN_TIMESTAMP') or DEFAULT_TIMESTAMP).strip()
    if not (pfx or thumbprint or subject):
        return None
    return {
        'pfx': pfx,
        'password': password,
        'thumbprint': thumbprint,
        'subject': subject,
        'timestamp': timestamp,
    }


def build_command(signtool, target, cfg, description=''):
    """Construct the ``signtool.exe sign`` command list (SHA-256 digest + RFC 3161 timestamp)."""
    cmd = [signtool, 'sign', '/fd', 'SHA256']
    if cfg.get('pfx'):
        cmd += ['/f', cfg['pfx']]
        if cfg.get('password'):
            cmd += ['/p', cfg['password']]
    elif cfg.get('thumbprint'):
        cmd += ['/sha1', cfg['thumbprint']]
    elif cfg.get('subject'):
        cmd += ['/n', cfg['subject']]
    if description:
        cmd += ['/d', description]
    if cfg.get('timestamp'):
        cmd += ['/tr', cfg['timestamp'], '/td', 'SHA256']
    cmd.append(target)
    return cmd


def sign_file(target, options=None, description='', log=None):
    """Authenticode-sign ``target`` (.exe or .msi) if signing is configured.

    Returns ``{'signed': bool, 'skipped': bool, 'path': target}``.
    Raises ``RuntimeError`` when signing is configured but ``signtool.exe`` is missing or fails.
    """
    cfg = signing_config(options)
    if not cfg:
        return {'signed': False, 'skipped': True, 'path': target}
    if cfg['pfx'] and not os.path.isfile(cfg['pfx']):
        raise RuntimeError(f'Code signing certificate file not found: {cfg["pfx"]}')
    signtool = find_signtool()
    if not signtool:
        raise RuntimeError('Code signing is configured, but signtool.exe (Windows SDK) was not found.')
    cmd = build_command(signtool, target, cfg, description=description)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=120,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(
            f'Code signing timed out for {os.path.basename(target)} (check network access to timestamp server).'
        ) from None
    except OSError as exc:
        raise RuntimeError(f'Code signing failed to start signtool.exe: {exc.strerror or exc}') from None
    if proc.returncode != 0:
        detail = '\n'.join(part for part in ((proc.stderr or '').strip(), (proc.stdout or '').strip()) if part)
        if cfg.get('password'):
            detail = detail.replace(cfg['password'], '***')
        raise RuntimeError(f'Code signing failed for {os.path.basename(target)}: {detail or "signtool error"}')
    if log:
        log(f'Signed {os.path.basename(target)} with Authenticode.')
    return {'signed': True, 'skipped': False, 'path': target}
