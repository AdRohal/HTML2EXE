"""Say in plain words why a build failed, from the lines the tools wrote.

Compilers and package managers bury the one line that matters. Each rule below looks for such a line and answers the two
questions a person has: what is wrong, and what do I do now. Without a match nothing is claimed.
"""
import re

ANSI = re.compile(r'\x1b\[[0-9;?]*[A-Za-z]')
NO_NET = (r'getaddrinfo|ENOTFOUND|ETIMEDOUT|ECONNRESET|ECONNREFUSED .*registry|EAI_AGAIN|NewConnectionError|NameResolutionError|Temporary failure in name '
          r'resolution|Could not resolve host|spurious network error|failed to download from|Unable to load the service index')

# (pattern, what is wrong, what to do, id of a tool in h2e/tool_installer.py). {0}, {1} are the groups of the pattern.
# The first rule that matches any line wins, so causes come before their consequences.
RULES = [
    (r'ENOSPC|No space left on device|There is not enough space on the disk|WinError 112|os error 112|Not enough disk space',
     'The disk is full.', 'Free some space (a first desktop app build can need several GB), then build again.', ''),
    (NO_NET, 'The build could not reach the internet.', 'It downloads the packages your project uses. Check the connection, a VPN or a proxy, then build again.', ''),
    (r'WinError 225|contains a virus or potentially unwanted software',
     'Your antivirus stopped the build.', 'It blocked a file that was just made. Allow it in Windows Security (Protection history), then build again.', ''),

    # Flutter
    (r'requires symlink support', 'Flutter plugins need the Developer Mode of Windows.', 'Turn it on in Windows Settings (search for "Developer settings"), then build again.', ''),
    (r'FTK1011', 'The folder path is too long for the C++ tools.', 'Give the project and its folders shorter names, then build again.', ''),

    (r'Python with PyInstaller is not on this PC', 'Python with PyInstaller is not on this PC.', 'HTML2EXE packs apps with it. Install it, then build again.', 'python'),

    (r'Node\.js is required', 'This project needs Node.js, and it is not on this PC.', 'Install it, then build again.', 'node'),

    # Python
    (r'(?:No matching distribution found for|Could not find a version that satisfies the requirement) ([^\s;(]+)',
     'The Python package "{0}" could not be found.', 'Check its name and version in requirements.txt. It may also not support this Python version.', ''),
    (r'Microsoft Visual C\+\+ 14\.\d or greater is required',
     'A Python package has to be compiled, and the C++ tools are missing.',
     'Install "Desktop development with C++" from the Visual Studio Build Tools, or use a version of the package that comes ready-made.', ''),
    (r"ModuleNotFoundError: No module named '([^']+)'", 'The Python package "{0}" is not installed.',
     'Add it to requirements.txt in your project, then build again.', ''),

    # Node.js
    (r"npm (?:ERR!|error) 404\s+(?:The requested resource )?'?((?:@[^/\s]+/)?[^@\s']+)@", 'The npm package "{0}" could not be found.', 'Check its name in your code and in package.json. A private package needs a login first.', ''),
    (r'npm (?:ERR!|error) notarget No matching version found for (\S+?)\.?$', 'This version of an npm package does not exist: {0}.', 'Change the version in package.json.', ''),
    (r'npm (?:ERR!|error) (?:code )?ERESOLVE', 'Two npm packages of your project do not fit together.',
     'Run "npm install" in your project and solve the conflict it shows, or update the packages in package.json.', ''),
    (r'npm (?:ERR!|error) Missing script: "?([^"\s]+)', 'Your package.json has no "{0}" script.', 'Add it under "scripts", so the builder knows how to build the project.', ''),
    (r'JavaScript heap out of memory', 'Node.js ran out of memory.', 'Close other programs and build again. Very large projects may need a smaller build.', ''),
    (r'(?:Could not resolve|[Ff]ailed to resolve import) "([^"]+)"', 'Your code uses "{0}", which was not found.',
     'If it is a package, add it to package.json. If it is a file, check its name and folder; upper and lower case matter.', ''),
    (r"(?:Error: |Module not found: .*)Cannot find module '([^']+)'", 'Your code uses "{0}", which was not found.', 'If it is a package, add it to package.json. If it is a file, check its name and folder.', ''),
    (r"(\S+\.tsx?)[(:](\d+)[,:]\d+\)?\s*[:-]?\s*error (TS\d+: .+)", 'There is a mistake in your code: {0}, line {1}.', '{2}', ''),

    # Rust and Tauri
    (r'linker `link\.exe` not found|link\.exe.*not found', 'Rust needs the Microsoft C++ build tools, which are missing.',
     'Install "Desktop development with C++" from the Visual Studio Build Tools, then build again.', ''),
    (r'no default is configured|no default toolchain', 'Rust is installed but not set up yet.', 'Run "rustup default stable" once, or install Rust again from rustup.rs.', ''),
    (r'bundle identifier "?([^"\s]+)"? .*(?:must|only)', 'The app identifier "{0}" in tauri.conf.json is not valid.', 'Use only letters, digits, dots and hyphens, like com.example.myapp.', ''),
    (r'no matching package named `([^`]+)` found', 'The Rust package "{0}" could not be found.', 'Check its name in Cargo.toml.', ''),
    (r'^error(?:\[E\d+\])?: (?!could not compile|aborting|failed to run|process didn)(.+)$', 'The Rust compiler stopped: {0}', 'The log shows the file and line. Fix it in your project, then build again.', ''),

    # .NET
    (r'NETSDK1013', 'The project file does not say which .NET version it uses.', 'Open the project in Visual Studio and choose a target framework, then build again.', ''),
    (r'NETSDK1045|does not support targeting \.NET', 'Your project needs a newer .NET SDK than the one on this PC.', 'Install the version your project asks for, then build again.', 'dotnet11'),
    (r'error NU1102: Unable to find package (\S+) with version \((.+?)\)', 'This version of the NuGet package "{0}" does not exist: {1}', 'Change the version in the project file.', ''),
    (r'error NU110[13]: (?:Unable to find package )?([\w.-]*\w)', 'The NuGet package "{0}" could not be found.', 'Check its name and version in the project file.', ''),
    (r'([\w.-]+\.(?:cs|vb|fs|xaml|axaml|razor|cshtml))\((\d+),\d+\): error (\w+: .+?)(?: \[.*)?$', 'There is a mistake in your code: {0}, line {1}.', '{2}', ''),

    # any script
    (r'(?:SyntaxError|IndentationError|TabError): (.+)', 'There is a mistake in your code: {0}', 'The log shows where. Fix it in your project, then build again.', ''),
    (r"'(ng|vite|astro|next|nuxt|tsc|webpack|react-scripts|vue-cli-service|svelte-kit)' is not recognized", 'Your project uses "{0}", but its package.json does not list it.',
     'Add it with "npm install --save-dev" (the package of "ng" is @angular/cli), then build again.', ''),
    (r"'([\w.-]+)' is not recognized as an internal or external command", 'The program "{0}" is not installed on this PC.', 'Install it, or check the build command.', ''),
    (r"PermissionError: .*?'([^']+\.exe)'|Access to the path '([^']+\.exe)' is denied|\[WinError (?:5|32)\].*?'([^']+\.exe)'",
     'The old version of the app is still open: {0}', 'Close it, then build again.', ''),
]
RULES = [(re.compile(pattern, re.I if pattern is NO_NET else 0), *rest) for pattern, *rest in RULES]
TOOLS = {'cargo': 'rust', 'npm': 'node', 'npx': 'node', 'node': 'node', 'dotnet': 'dotnet', 'go': 'go', 'pwsh': 'pwsh', 'python': 'python'}


def explain(lines, error=''):
    """``{'what', 'fix', 'tool'}`` for a failed build, or None when the log does not say why."""
    texts = [ANSI.sub('', str(line)).rstrip() for line in lines]
    recovered = max((i for i, t in enumerate(texts) if re.search(r'Successfully installed|^added \d+ packages', t)), default=-1)
    network = texts[recovered + 1:]                              # a retry that worked is not the reason
    texts = [t for t in texts if t and not t.startswith('$ ')] + str(error or '').splitlines()
    for pattern, what, fix, tool in RULES:
        for text in (network if 'getaddrinfo' in pattern.pattern else texts):
            hit = pattern.search(text)
            if not hit:
                continue
            parts = [g for g in hit.groups() if g] or ['']
            if 'not recognized' in pattern.pattern:
                tool = TOOLS.get(parts[0].lower().removesuffix('.exe').removesuffix('.cmd'), '')
            return {'what': what.format(*parts)[:300], 'fix': fix.format(*parts)[:300], 'tool': tool}
    return None
