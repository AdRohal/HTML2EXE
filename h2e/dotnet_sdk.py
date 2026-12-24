"""The .NET SDK for this builder alone, for PCs that do not have it.

It is Microsoft's own zip file, unpacked into the folder of HTML2EXE. No administrator rights, nothing is registered in
Windows and no other program sees it. Deleting the folder removes it again.
"""
import json
import os
import platform
import re
import shutil

from . import own_tools

NEEDED = 10                                                      # an older SDK cannot build newer projects, this one builds both
NEWEST = 11                                                      # for projects that ask for it; it builds the older ones too
HOST = 'https://builds.dotnet.microsoft.com/dotnet/'
INDEX = HOST + 'release-metadata/%d.0/releases.json'
SPACE = 1500 * 2**20                                             # the zip and the unpacked files together

# the first run of an SDK otherwise changes the person's PATH, makes a web certificate and sends usage data,
# and compilers stay in memory after a build
for _name, _value in (('DOTNET_ADD_GLOBAL_TOOLS_TO_PATH', 'false'), ('DOTNET_GENERATE_ASPNET_CERTIFICATE', 'false'),
                      ('DOTNET_CLI_TELEMETRY_OPTOUT', '1'), ('DOTNET_NOLOGO', '1'),
                      ('UseSharedCompilation', 'false'), ('MSBUILDDISABLENODEREUSE', '1')):
    os.environ.setdefault(_name, _value)


def folder():
    return os.path.join(own_tools.base(), 'dotnet')


def tool_for(folder, project):
    """(tool id, version) of the SDK a project file needs, from its TargetFramework."""
    from .tauri_builder import _read
    text, here = _read(os.path.join(folder, project)), os.path.abspath(folder)
    for _ in range(5):                                           # settings a whole solution shares
        if re.search(r'<TargetFrameworks?>[^<$]*net\d', text):
            break
        text, here = _read(os.path.join(here, 'Directory.Build.props')), os.path.dirname(here)
    asked = [int(n) for value in re.findall(r'<TargetFrameworks?>([^<]*)<', re.sub(r'<!--.*?-->', '', text, flags=re.S))
             for n in re.findall(r'\bnet(\d+)\.\d', value)]
    return ('dotnet11', NEWEST) if max(asked, default=0) >= NEWEST else ('dotnet', NEEDED)


def _has_sdk(program, needed=NEEDED):
    """dotnet.exe is also there on PCs that can only run .NET programs. Building needs a recent sdk folder beside it."""
    sdk = os.path.join(os.path.dirname(os.path.realpath(program)), 'sdk')
    try:
        return any(n.split('.')[0].isdigit() and int(n.split('.')[0]) >= needed and os.path.isfile(os.path.join(sdk, n, 'dotnet.dll'))
                   for n in os.listdir(sdk))
    except OSError:
        return False


def find(needed=NEEDED):
    """The dotnet.exe that can build, or ''. The private copy is put on this program's own PATH when the PC has none that is new enough."""
    program = shutil.which('dotnet')
    if program and _has_sdk(program, needed):
        return program
    own = os.path.join(folder(), 'dotnet.exe')
    if not (os.path.isfile(own) and _has_sdk(own, needed)):
        return ''
    os.environ['PATH'] = folder() + os.pathsep + os.environ.get('PATH', '')
    return own


def _latest(needed):
    """(version, address, SHA-512) of the newest SDK for this PC."""
    rid = 'win-arm64' if platform.machine().upper() == 'ARM64' else 'win-x64'
    with own_tools.fetch(INDEX % needed, HOST) as answer:
        index = json.load(answer)
    version = index['latest-sdk']
    for release in index['releases']:
        for sdk in release.get('sdks') or [release['sdk']]:
            if sdk['version'] == version:
                for item in sdk['files']:
                    if item['name'] == f'dotnet-sdk-{rid}.zip':
                        return version, item['url'], item['hash'].lower()
    raise ValueError('Microsoft lists no SDK for this PC.')


def install(job, needed=NEEDED):
    """Download, check and unpack. Raises OSError or ValueError with the reason; an older copy stays until the new one is ready."""
    def source():
        version, url, wanted = _latest(needed)
        return version, url, HOST, 'sha512', wanted
    own_tools.unpack(job, 'dotnet', 'the .NET SDK', SPACE, 300, source, lambda folder: _has_sdk(os.path.join(folder, 'dotnet.exe'), needed))
