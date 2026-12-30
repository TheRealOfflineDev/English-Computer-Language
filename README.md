# English Computer Language (ECL)

ECL is a small interpreted language with readable English instructions, a hand-written lexer/expression parser, an indentation-aware statement parser, and a tree-walking interpreter. ECL source is interpreted directly; it is never translated to Python or passed to Python `eval()`/`exec()`.

> **Project status:** early-stage source release. The language and control-panel APIs may change. This repository does not publish a signed Windows executable.
>
# Please see the end of the readme

## Repository layout

- `main.py` — CLI, REPL, and direct file runner.
- `interpreter.py` — tokenizer, expression parser, statement parser, interpreter, and allowlisted built-ins.
- `runtime.py` — background runtime manager, process supervision, logs, settings, and localhost control protocol.
- `control_panel.py` — responsive PySide6 dashboard and optional Windows system-tray integration.
- `libraries/` — project-local custom `.ecllib` modules (empty by default).
- `docs/` — language reference.
- `tests/` — standard-library `unittest` suite.

## Requirements and setup

- Windows 10/11 or Linux (the tray experience is primarily intended for Windows)
- Python 3.11 or newer
- PySide6 for the control panel
- Tkinter for ECL programs that use the `gui` library; on Windows, use a Python installer that includes Tcl/Tk

Create an isolated environment and install the dashboard dependencies into the same Python used to launch ECL:

    py -m venv .venv
    .venv\Scripts\python.exe -m pip install -r requirements.txt

On Linux/macOS, activate `.venv` and use `python -m pip install -r requirements.txt`. PySide6 is required for the control panel. The command-line interpreter can run without the dashboard dependencies; tray integration and process resource metrics are optional.

Run source during development:

    .venv\Scripts\python.exe main.py path\to\program.ecl
    .venv\Scripts\python.exe main.py path\to\script.py
    .venv\Scripts\python.exe main.py -cp
    .venv\Scripts\python.exe main.py --control-panel

## Install on Windows

Install the build tools and create/install the per-user runtime:

    .venv\Scripts\python.exe -m pip install -r requirements-build.txt
    .venv\Scripts\python.exe build_runtime.py --install

This creates a **one-folder** Windows app in a versioned directory under `%APPDATA%\ECL` with `ecl.exe`, its private `_internal` runtime files, and generated `ecl.ico`/logo assets. Settings, logs, runtime state, and user libraries remain in `%APPDATA%\ECL`. Each upgrade installs side-by-side, so a console open on an older executable does not block the update. The installer puts the newest version directory first on the current user's PATH and registers `.ecl` files to open in a terminal using the ECL icon. Open a new CMD window after installation; try `ecl --version`. Double-click an `.ecl` file to run it; the console waits for Enter after the program finishes.

The executable is unsigned. Windows Defender or SmartScreen may still warn about locally built Python apps. **Do not disable protection or create an exclusion.** Review the source and build output, scan it using your security product, and stop/remove the installation if it is detected. ECL's regular source runner remains available without packaging through `python main.py path\to\program.ecl`.

Runtime controls and CLI:

    ecl --version
    ecl --console
    ecl --start-runtime
    ecl --stop-runtime
    ecl --restart-runtime
    ecl --runtime
    ecl --run-in-runtime path\to\program.ecl
    ecl --run-in-runtime path\to\script.py
    ecl --control-panel
    ecl -cp

Short aliases include `-v` (`--version`), `-c` (`--console`), `-rt` (`--runtime`), `-sr` (`--start-runtime`), `-st` (`--stop-runtime`), and `-rr` (`--restart-runtime`). Interactive CLI messages and ECL output use ANSI colors when attached to a terminal; set `NO_COLOR` to disable them.

Application files are installed beneath `%APPDATA%\ECL`; runtime settings, logs, libraries, and control state stay in that per-user folder. Control Panel → Settings can set the runtime refresh rate, start the runtime when the panel opens, keep the panel in the tray when closed, and ask before stopping the runtime. Closing the control panel does not stop the background runtime.

## Run checks

    .venv\Scripts\python.exe -m compileall -q main.py cli_style.py interpreter.py runtime.py control_panel.py tests
    .venv\Scripts\python.exe -m unittest discover -s tests -v

GitHub Actions runs compilation and unit tests on Windows and Ubuntu with supported Python versions.

## Safety model

ECL has no general Python access. Each program must explicitly add a library before calling its API. File operations are confined to the script's folder. Network access is disabled unless enabled in Settings, and only HTTPS requests and DNS resolution are exposed. The runtime's JSON control endpoint binds to localhost and authenticates with a random per-user token in the ECL application-data directory. Scripts have a one-million-instruction ceiling and bounded loops. GUI features require a desktop session.

The background runtime is a separate process from the control panel. It remains active when the control panel is closed. The resizable PySide6 control panel adapts to smaller windows and scrolls long pages. The tray application is optional; programs and the command-line interpreter can run without it.

## Syntax highlighting

ECL uses `.ecl`. The control-panel Console includes syntax highlighting and reusable ECL snippets. For external editors, associate `.ecl` with Python-like plain text or install a TextMate grammar extension that tokenizes ECL keywords (`if`, `else`, `repeat`, `while`, `create`, `change`, `delete`, `say`, `ask`, `add lib`, `run`) and quoted strings. No dedicated VS Code grammar is bundled yet.

## Current scope

The interpreter supports literals, arithmetic, comparisons, boolean operators, lists, function calls, variables, functions, conditionals, repeat/while loops, break/continue, input/output, and safe standard libraries. The `path` library manipulates path strings without accessing files, and `validate` provides basic type, number, email, and HTTPS URL checks. The control panel Utilities page documents these functions. Tkinter GUI covers windows, resizing, labels, buttons with click handlers, text inputs, checkboxes, dropdowns, images, horizontal/vertical layout, custom backgrounds, and message dialogs. Additional built-ins cover statistics, collections, CSV, hashes, and Base64. Install `.ecllib` custom ECL libraries in `libraries/` or `%APPDATA%\ECL\libraries`.

## Python integration and permissions

The runtime can separately supervise ordinary `.py` files (start/stop/restart and capture their combined output), and the CLI accepts `.py` files like Python. This runs normal Python with the current user's permissions; it is not sandboxed.

ECL source itself still uses the ECL parser and never evaluates Python. For intentional interop, enable **Allow ECL scripts to launch raw Python code** in Settings and use `add lib raw` plus `raw.python("print(1 + 1)")`. Raw Python executes in a separate Python process with a short timeout, but arbitrary code is not sandboxed and can access files, networks, and installed modules as the user. Leave the setting off for untrusted ECL files. Custom `.ecllib` libraries are ECL-only modules containing function declarations; no Python plugin is imported implicitly.

Dependencies are declared in `requirements.txt`; build-only PyInstaller is isolated in `requirements-build.txt`. The checked-in `Glossy Green ECL Hexagon Logo.png` is used by the panel, tray, executable, and `.ecl` file association; `ecl_icon.py` resizes it into runtime icon assets. Navigation/action PNGs are downloaded from Icons8 and require the attribution notice in `assets/icons/ATTRIBUTION.md` to be retained when redistributed. Run the tests with Python's built-in `unittest`. Contribution guidance is in `CONTRIBUTING.md`, and security reporting information is in `SECURITY.md`.

## License

Apchche 2.0 Licence more at LICENCE file

##NOTE:

Releases are currently under maintenance because some bugs
to use ECL you must download the 'Source code' and build it yourself.
