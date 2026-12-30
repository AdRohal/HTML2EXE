<div align="center">

<img src="./builder_ui/assets/logo.png" alt="HTML2EXE logo" width="120">

# HTML2EXE

**Turn websites, scripts and app projects into Windows programs and installers. No command line needed.**

[![Version](https://img.shields.io/badge/version-2.8.1-7c3aed)](https://github.com/AdRohal/HTML2EXE/releases)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-0f172a)](#requirements)
[![License](https://img.shields.io/badge/license-MIT-34d399)](./LICENSE)
[![Ko-fi](https://img.shields.io/badge/Ko--fi-Support%20me-ff5e5b?logo=ko-fi&logoColor=white)](https://ko-fi.com/adrohal)

[**Download the installer**](https://github.com/AdRohal/HTML2EXE/releases) · [Run from source](#run-it-from-the-source-code) · [Roadmap](./docs/ROADMAP.md) · [Support on Ko-fi](https://ko-fi.com/adrohal)

<img src="./docs/images/dashboard.png" alt="The HTML2EXE dashboard" width="860">

</div>

---

## What it does

HTML2EXE is a desktop app. You pick a folder, it works out what is inside, and it gives you a finished Windows program: a single portable `.exe`, an application folder, a `Setup.exe` or an `.msi` installer.

| Tool | What you give it | What you get | Status |
|---|---|---|---|
| **Build App** | Any of the projects below, or a Node.js, PowerShell or Batch script. It finds out what it is | A portable `.exe`, a folder, a Setup or an MSI installer, with a clear note of what the other PC needs | New |
| **Website to EXE** | A website or web app: plain HTML, React, Vue, Svelte, Astro, Next.js, Nuxt, Angular, Gatsby, SvelteKit, a Node project with a build script. PHP and Laravel (experimental) | A portable `.exe` or an installer. People who run it need only WebView2, which current Windows has | Ready |
| **Python to EXE** | A Python script or project folder | A portable `.exe` / folder, or an installer | Ready |
| **Source to EXE** | The source code of a desktop app (Tauri, Electron, .NET, Rust, Go, Flutter, Wails, or your own build command), also inside a monorepo | An installer (a folder with the program for plain Rust) | Ready |
| **Website to Android (APK)** | A web project | An installable `.apk` (using Capacitor) | **Under work (beta)** |

Everything runs on your PC. Nothing is uploaded anywhere.

---

## Download and install

1. Open the [**Releases**](https://github.com/AdRohal/HTML2EXE/releases) page and download `HTML2EXE-Installer-V2.8.1.exe` (or `HTML2EXE-Portable-V2.8.1.zip` for a no-install portable copy).
2. Run it. The wizard shows the license, then asks where to install:
   - **Only for me** (recommended): no administrator permission needed.
   - **For all users of this PC**: Windows asks for administrator permission and it installs to `Program Files`.
3. Start **HTML2EXE** from the Start menu or the desktop shortcut.

<p align="center">
  <img src="./docs/images/installer-welcome.png" alt="Installer: welcome" width="31%">
  <img src="./docs/images/installer-license.png" alt="Installer: license" width="31%">
  <img src="./docs/images/installer-options.png" alt="Installer: options" width="31%">
</p>

To remove it: Windows **Settings > Apps**, or run `HTML2EXE.exe --uninstall`.

> **Check your download (optional).** Each release has a `.sha256` file. In PowerShell: `Get-FileHash .\HTML2EXE-Installer-V2.8.1.exe -Algorithm SHA256`, then compare it with the file.
>
> **SmartScreen & Antivirus (False Positives).** Because HTML2EXE is free open-source software and releases are not yet Authenticode code-signed, Windows SmartScreen, Windows Defender, or Norton may flag the installer or generated single-file `.exe`s via generic PyInstaller heuristics. You can verify the SHA-256 above, use the portable `.zip` release, or run directly from source with Python (`pip install -r requirements.txt` then `python builder.py`). For apps you build yourself, **Application folder**, **Inno Setup**, or **MSI** produce far fewer false positives than single-file Portable `.exe`.
>
> **Optional code signing.** If you have a Windows code-signing certificate and `signtool.exe` (Windows SDK), set `H2E_SIGN_PFX` (and `H2E_SIGN_PASSWORD`) or `H2E_SIGN_THUMBPRINT` / `H2E_SIGN_SUBJECT` before launching HTML2EXE or running `tools/build_release.py` to automatically Authenticode-sign both built `.exe`s and installers.

### Requirements

| To... | You need |
|---|---|
| Run HTML2EXE | Windows 10 or 11 (64-bit) and the WebView2 runtime (already on current Windows) |
| Build websites, Python, Node.js and .NET projects | Nothing to prepare. When Python, Node.js or the .NET SDK is missing, **Build App** downloads it for you, without administrator rights. Your own Python 3.10+ (tested on 3.12) and Node.js 18+ are used when you have them |
| Build Rust, Tauri, Go and C++ projects | The tools of that language. **Build App** offers to install them with the Windows package manager (`winget`); some ask for administrator permission |
| Build Flutter and Wails projects | Install Flutter or Wails yourself; HTML2EXE gives you the link |
| Use Source to EXE | The tools of your project, and Inno Setup 6 for installers of Electron, .NET and own-command projects |
| Make nicer installers (optional) | [Inno Setup 6](https://jrsoftware.org/isdl.php). Without it the built-in installer is used |
| Make `.msi` installers (optional) | [WiX Toolset](https://wixtoolset.org/) 4 or newer. From version 6 on, organisations that earn money with it may owe a [maintenance fee](https://wixtoolset.org/osmf/) |
| Build Android apps (beta) | JDK 17+, Android SDK, Node.js |
| Run the apps you make | It depends on the project: see [what the other PC needs](#what-the-other-pc-needs) |

---

## How to use it

### Build App: any project

1. **Pick** a folder, or a single script.
2. **Check** what was found, and the name and icon. Everything else has a good default; version, publisher and other options are under *More settings*. If the folder holds several apps or scripts, choose one.
3. **Get missing tools**, if there are any. One panel lists what this PC still needs and how big it is; *Who makes this, and the licences* shows the details. Nothing is downloaded until you press the button.
4. **Choose** what you want to get (the recommended one is marked) and press **Build**. At the end you can start the new program right there.

<img src="./docs/images/build-app.png" alt="Build App: a React project was found, with the choice of a portable EXE, a folder or a Setup installer" width="860">

**A tool is missing?** One button downloads everything the project needs, then you go straight on to Build:

<img src="./docs/images/missing-tools.png" alt="Build App downloads Node.js and Python for a PC that does not have them" width="860">

**The result** says that it was tested, what the other PC needs, and where the file is:

<img src="./docs/images/build-result.png" alt="A finished build: the Setup file, its size and what the other PC needs" width="860">

When a build fails, the page says what is wrong and what to do, for example "The Python package X could not be found. Check its name in requirements.txt". The full log is one click away. A folder that cannot be built gets a clear answer too, instead of a form.

> **Your source code is never touched.** HTML2EXE reads your folder and builds somewhere else: websites and desktop apps are built in a private copy, so even tools that like to write next to your code (npm, Cargo, Flutter, your own command) cannot reach it. After each build in Build App your folder is compared with how it was before, and the result tells you it was not changed.

#### What the other PC needs

| Badge | Meaning | Projects | The other PC needs |
|---|---|---|---|
| **True standalone EXE** | Everything is inside | Python, Rust, Go, .NET, C++ (CMake), Flutter, Node.js as one joined file (experimental) | Nothing, or for some Rust programs the Visual C++ runtime most PCs have. C++ and Flutter apps carry it when the builder's PC has the C++ tools |
| **Bundled runtime** | Carries its runtime, or uses the browser part of Windows | Websites, Next.js, PHP, Node.js, Electron, Tauri, Wails | Nothing for Node.js and Electron. WebView2 for the others (part of Windows 11 and current Windows 10) |
| **Runtime launcher** | A small program that starts your script | PowerShell (`.ps1`), Batch (`.bat`, `.cmd`) | Windows PowerShell 5.1 or `cmd.exe` (part of Windows), or PowerShell 7 if you choose it, plus every program your script starts |

Good to know about scripts:

- The arguments and the exit code go through: `MyTool.exe -Name x` works like the script itself.
- Anyone who opens the `.exe` can read the script. Do not put passwords in it.
- In a portable `.exe`, the packed files live in a temporary folder that is deleted when the program ends. Write results somewhere else.
- The builder checks that the program is complete, but it does not run your script, because that could change things on your PC. Run it once yourself.

### 1. Website to EXE

Pick the project folder (or paste its path). HTML2EXE detects the framework, builds it when needed (`npm install` and the build script), tests the result and packs it.

<img src="./docs/images/website-to-exe.png" alt="Website to EXE" width="860">

- **Portable or installer.** A portable app is one `.exe` file; an installer adds Start menu and desktop shortcuts, appears in Windows Apps and can be removed cleanly. Version and publisher are set here.
- **Icon.** Leave it empty and HTML2EXE looks for your site's icon: `<link rel="icon">`, the web manifest, `favicon`, `logo`, `apple-touch-icon`... It shows what it found. You can remove it or choose your own PNG or ICO.
- **Saved data stays.** What the site keeps in the browser (`localStorage`) is still there after a restart. Apps built with an older version must be built once more for this.
- **Tested before you get it.** The finished program is started and its pages, scripts and styles are loaded. If one is missing, the build stops and names it.
- **PHP settings.** Values from `.env` are packed encrypted and reach PHP through `getenv()`.
- **Window options.** Size, resizable, full screen. Next.js can be a static export or a server app (see below).
- **Your original folder is never changed.** Builds use a temporary copy that is deleted afterwards.

#### .NET websites (ASP.NET Core and Blazor)

Pick the folder of the solution in **Build App**. The website is found (not its tests or helper tools), published with the .NET SDK in a private copy, and packed with the .NET runtime. The person who gets the app does not need .NET.

- MVC, Razor Pages, Blazor Server, Blazor Web App and Blazor WebAssembly work. A project that is only an API has no page to show and is refused with that reason. Old ASP.NET (.NET Framework) is not possible.
- The site runs hidden on the person's PC, only reachable from that PC. Its files are in `%LOCALAPPDATA%\H2E-<app>\site`, so a SQLite database, uploads and logins are kept, also after an update.
- **A database server is not inside the app.** A site that uses PostgreSQL, SQL Server or MySQL needs one that every PC can reach. The app asks for its address the first time, or when it cannot be reached.
- `appsettings.Development.json`, `*.local.json`, user secrets and certificates are never packed. Passwords and keys in the `appsettings` files are taken out and packed encrypted, if you tick them. Everyone who has the app could still get them out with enough effort, so do not pack the password of a shared database.
- **Missing settings are asked for, never searched in a text file.** Build App lists the settings your code needs but the project has no value for. Fill them in there, or leave them empty: the app then shows a setup screen the first time it opens (server, database, user, password), checks that the server answers, saves the values encrypted for that Windows account and opens the site. When the site cannot start later on, for example after a password change, the same screen comes back with the reason. It speaks English, French, Arabic, Spanish, Portuguese, Russian, Indonesian, Chinese, Japanese and Korean: the language of Windows first, and a menu to change it. After a Setup install, **<app> settings** in the Start menu opens it at any time (or start the .exe with `--settings`).
- Administrators can still put a `.env` file in `%LOCALAPPDATA%\H2E-<app>`, with lines such as `ConnectionStrings__Main=Host=...`. It wins over what was typed in the app.

### 2. Python to EXE

<img src="./docs/images/python-to-exe.png" alt="Python to EXE" width="860">

- It reads the project first: entry point (`main.py`, `app.py`... or a file with `if __name__ == "__main__"`), window app or command-line, `requirements.txt`, data files.
- **Clean environment**: with a `requirements.txt` the program is built in its own virtual environment, so it only contains what the project lists.
- Options: one file or one folder, hide the console, optimized bytecode, administrator prompt, hidden imports, version info in the file's Properties.
- Options that only matter to developers carry a **For developers** tag, and the safe defaults carry **Recommended for production**.
- **No `requirements.txt`? No problem.** The packages your code uses are read from the code and added (for example `customtkinter`, or `opencv-python` for `import cv2`). Packages missing from an incomplete list are added too. For a package name it does not know, it asks you and does not guess.
- **Checked before you get it**: the finished program is opened in a check mode that loads all its packages without running your code. If one is missing, the build is repaired or stops with a clear message. A mistake in one of your files stops it too, with the file and line. Your own code is not run, so open the finished app once yourself.
- **Your own files are found.** When your code opens `config.json` or `assets/player.png` by a short name, the app starts in a folder of its own that holds your files (`%LOCALAPPDATA%\H2E-<app>\files`). Files it saves by a short name are kept there, also after an update. You can change this under *Details*, "Start in".
- `multiprocessing`, programs started as `python -m package`, and servers started with `uvicorn.run("main:app")` work.
- `requirements.txt` may name other files (`-r other.txt`) or come from PowerShell (UTF-16). Lists from Poetry, `setup.cfg` and `setup.py` are read too.
- A `.env` file is never bundled, also not one inside a subfolder.
- Not possible yet: Streamlit apps and Django sites started through `manage.py`. The builder says so before it builds.

### 3. Source to EXE

For desktop apps that have their own back end. Website to EXE would only pack the interface, so it sends these projects here.

- Pick the top folder. The app is found inside it (`src-tauri` in the root or in a monorepo such as `apps/desktop`), and if there are several you choose one.
- **Tauri** apps are built with the project's own Tauri CLI: interface, Rust back end, bundled resources. Source to EXE makes the Setup installer; **Build App** also makes a portable `.exe`, an application folder or an MSI. Only the Setup installer adds WebView2 when a PC does not have it, and an app that needs files next to it cannot be one portable `.exe`. Missing dependencies are installed first with the project's package manager.
- **Rust** programs are built with `cargo build --release`; `assets`, `resources`, `static`, `templates` and `config` folders are copied next to the program.
- You can set the app name, version, publisher and icon for the build (the app's own icon, its favicon, or your PNG or ICO).
- **Electron, .NET, Wails, Flutter, Go, CMake**: the build command and output folder are filled in and can be edited. The result is wrapped in an installer (needs Inno Setup; otherwise you get a zip).
- **Anything else**: choose *Something else*, type the command that builds your project and the folder it makes.
- The tools of your project's language must be installed on your PC (Node.js, .NET SDK, Rust, Go, Flutter...).

### 4. Projects and Dashboard

Every build is remembered. **Projects** lets you rebuild after changing your code, open the folder or delete the project. The **Dashboard** shows your numbers (projects, built apps, average size) and your latest builds.

<img src="./docs/images/projects.png" alt="Projects" width="860">

### 5. System check

Shows which tools this PC has (Python, PyInstaller, Node.js, Inno Setup, WebView2, Java, Android SDK), what each one unlocks, and installs or links to what is missing. Python, Node.js and the .NET SDK come from their official websites and are kept inside HTML2EXE's own folder, without administrator rights. Other tools use `pip` or the Windows package manager (`winget`). Only tools on a fixed list can be installed, and only after you accept.

<img src="./docs/images/system-check.png" alt="System check" width="860">

---

## Website to Android (APK): under work

<img src="./docs/images/android-beta.png" alt="Android APK (beta)" width="860">

This tool is in **beta** and still being worked on.

| Works | Still under work |
|---|---|
| Plain HTML/CSS/JS and React/Vue projects wrapped with Capacitor into a debug `.apk` | Next.js and Angular projects |
| Prerequisite check (JDK, Android SDK, Node.js) | Release-signed APKs and Play Store bundles |
| Live build log and cancel | Custom icons and splash screens |
| | Faster first build (it downloads about 1 GB of Gradle files) |

APKs are static sites: a site that needs its own backend or API routes will not work inside one.

---

## Apps with API routes and secrets (`.env.local`)

A Next.js app with API routes needs a server, so HTML2EXE builds a **server app**: Next's standalone output plus the Node.js runtime, started on a free `127.0.0.1` port and shown in the same window.

If the project has `.env.local` (or `.env`, `.env.production`...), the build screen lists the variables by **name, kind and length only**. Values are never shown, logged, or written into project files. You choose:

| Choice | What happens |
|---|---|
| **Encrypt and bundle** (default) | AES-256-GCM encrypted inside the `.exe`, decrypted in memory when the app starts |
| **Do not bundle** | Nothing secret in the `.exe`; each user adds their own `.env` in the app's data folder (`%LOCALAPPDATA%\H2E-<app>\.env`) |

The build redacts secrets in the log and scans the built files for leaked values. `NEXT_PUBLIC_*`, `VITE_*` and similar variables are public by design.

**Be honest about the limits.** Encryption stops copying and text searches. It cannot stop someone who reverse-engineers the `.exe`, because a program that decrypts its own secrets can be made to show them. Fine for keys you can rotate or apps you share with people you trust. Do not ship database passwords or private keys to strangers: keep those on a server.

---

## Run it from the source code

```powershell
git clone https://github.com/AdRohal/HTML2EXE.git
cd HTML2EXE
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python builder.py
```

`requirements.txt` installs `pywebview`, `pyinstaller`, `Pillow` and `cryptography`.

**Run the tests**

```powershell
python -m unittest discover -s tests            # unit tests (about 380)
python tests/e2e_python.py                      # slow: real Python build
python tests/e2e_scripts.py                     # slow: PowerShell, Batch and Node.js programs
python tests/e2e_msi.py                         # slow: needs the WiX Toolset
python tests/e2e_python_installer.py builtin    # slow: build, install, run, uninstall (or: inno)
```

**Build the release installer** (this makes `release/HTML2EXE-Installer-V<version>.exe` and its `.sha256`):

```powershell
python tools/build_release.py
```

It packs HTML2EXE without `tests/`, `docs/` or tooling folders and wraps it in the branded installer. The version comes from `APP_VERSION` in `h2e/dashboard.py`.

**Project layout**

```
builder.py            window + local API (token protected)
builder_ui/           the interface (index.html, style.css, app.js, assets)
h2e/
  exe_build.py        website -> EXE pipeline
  backends/           one adapter per kind of project, and the registry that picks the right one
  script_builder.py   PowerShell, Batch and Node.js -> EXE (script_launcher.py is the program around them)
  explain.py          turns the log of a failed build into plain words
  source_copy.py      the private copy that desktop apps are built in
  source_builder.py   desktop apps from source (with command_builder.py and tauri_builder.py)
  tool_installer.py   the fixed list of tools the app can install
  own_tools.py        a private Python and Node.js for PCs without them
  recipes.py          framework detection and builds (npm, Next.js, PHP)
  dotnet_sdk.py       a private .NET SDK for PCs without one
  dotnet_site.py      ASP.NET Core and Blazor sites -> EXE
  setup_screen.py     the setup screen of a finished .NET app
  words/              what finished apps say, one file per language
  python_builder.py   Python -> EXE (python_imports.py reads the code, python_start.py starts the finished program)
  installer.py        installers: Inno Setup, the built-in branded wizard and WiX (MSI)
  secrets.py          .env encryption (AES-256-GCM) and leak scan
  iconfinder.py       finds the icon of a project
  workspace.py        temporary working copies and caches
  jobs.py             background jobs, live log, cancel
  dashboard.py        numbers for the dashboard
  android_builder.py  Android (Capacitor), beta
tests/                unit tests and slow end-to-end scripts
tools/build_release.py
docs/                 roadmap and screenshots
```

---

## Releases

| Version | Highlights |
|---|---|
| **V2.8.1** (current) | Inno Setup release installer + portable `.zip` archive, `--onedir` app payloads inside installers (faster startup, fewer antivirus false positives), Windows PE version info on all web & built-in installer builds, and optional Authenticode signing (`H2E_SIGN_*`) |
| **V2.8.0** | One **Build App** page for every kind of project: websites, .NET, Python, Node.js, PowerShell, Batch, Tauri, Electron, Rust, Go, C++, Flutter, Wails. MSI installers. Works on a PC without developer tools: one button downloads what a project needs. Finished .NET and Laravel apps ask for missing settings, in ten languages. HTML files that are not named `index.html` open |
| **V2.7.1** | Fixes Source to EXE stopping with "expert_is_stale is not defined" on projects with a MetaTrader expert |
| **V2.7** | **Source to EXE**: installers from the source code of Tauri, Electron, .NET and Rust apps or your own build command (Go, Flutter, Wails and CMake are experimental); monorepos; your own name, version, publisher and icon |
| **V2.6** | Tauri projects built as one installer, with their Rust back end |
| **V2.5** | New dashboard, Website to EXE and Python to EXE redesigned, portable or installer for both, Next.js server mode with encrypted `.env`, automatic icon detection, branded installer with license, per-user or all-users install |

All versions are on the [Releases](https://github.com/AdRohal/HTML2EXE/releases) page. Planned work is in the [roadmap](./docs/ROADMAP.md).

---

## Where files go

| What | Where |
|---|---|
| Finished programs and installers | `Downloads\`, or the destination folder you choose |
| Project list and settings | `Documents\HTML2EXE\<project>\` |
| Build caches (`node_modules`, Python environments) | `Documents\HTML2EXE\<project>\cache\` |
| Tools HTML2EXE downloaded (Python, Node.js, .NET SDK) | `%LOCALAPPDATA%\HTML2EXE\python\`, `node\`, `dotnet\` |
| Private copies of desktop app projects, with their build caches | `%LOCALAPPDATA%\HTML2EXE\src\` and `cargo\` (can be large; safe to delete) |
| Temporary working copy while building | `Downloads\<project>\`, deleted when the build ends |
| Android builds (beta) | `Documents\HTML2EXE_Android\<app>\` |
| A built app's saved data | `%LOCALAPPDATA%\H2E-<app>\` |

---

## Troubleshooting

| Problem | What to do |
|---|---|
| The app shows "Error 404" instead of my page | V2.7.1 only opened a page named `index.html`. Install V2.8.0 or newer and build the folder again |
| A tool shows as missing | Press the download button in **Build App**, or open **System check**; each row has an Install button or a link |
| Python build: a module is missing in the `.exe` | Add it to `requirements.txt` or list it under hidden imports; the build log names modules PyInstaller could not find |
| A script program works here but not on another PC | Look at *The other PC needs* on the build screen: a program the script starts may be missing there |
| Antivirus flags a built `.exe` or Setup | Unsigned PyInstaller single-file `.exe`s unpack to `%TEMP%` on launch and are frequently flagged by Defender/Norton heuristics (false positives). Prefer **Application folder**, **Inno Setup**, or **MSI** (which now install a non-self-extracting folder), or configure `H2E_SIGN_PFX` / `H2E_SIGN_THUMBPRINT` to Authenticode-sign your builds |
| "The requested operation requires elevation" | Fixed in V2.5: the installer now starts the app through Windows so the administrator prompt appears |
| Android: `JAVA_HOME` or SDK not found | Install Android Studio, or set `JAVA_HOME` / `ANDROID_HOME` |
| First Android build takes very long | It downloads about 1 GB; this is normal |

---

## Support the project

HTML2EXE is free and built by one person. If it saves you time, you can buy me a coffee.

<p align="center">
  <a href="https://ko-fi.com/adrohal"><img src="https://img.shields.io/badge/Support%20me%20on%20Ko--fi-ff5e5b?style=for-the-badge&logo=ko-fi&logoColor=white" alt="Support me on Ko-fi"></a>
</p>

---

## Author and license

Made by **AdRohal** · [ko-fi.com/adrohal](https://ko-fi.com/adrohal) · [Rohal.dev@hotmail.com](mailto:Rohal.dev@hotmail.com)

Released under the [MIT License](./LICENSE).
