# Contributing to ECL

Thanks for helping improve ECL. Contributions should preserve the interpreter's explicit parser/runtime boundary and keep safe APIs allowlisted.

## Local setup

1. Install Python 3.11 or newer. Install Tcl/Tk as well if you want to run ECL programs that use the `gui` library.
2. Create and activate a virtual environment.
3. Install dependencies with `python -m pip install -r requirements.txt`. The PySide6 control panel can be smoke-tested without a display by setting `QT_QPA_PLATFORM=offscreen`.
4. Run checks with `python -m compileall -q main.py cli_style.py interpreter.py runtime.py control_panel.py tests` and `python -m unittest discover -s tests -v`.

## Pull requests

- Keep ECL source interpretation in the lexer/parser/interpreter. Do not translate scripts to Python or call Python `eval()`/`exec()` on ECL input.
- Add or update tests for behavior changes, permissions, and error cases.
- Avoid committing local environments, runtime files, logs, or generated executables.
- Update `docs/Language-Reference.md` and `README.md` when syntax or public commands change.
- Explain security consequences when adding file, network, subprocess, or Python interop behavior.

## Reporting a change

Describe the user-visible behavior, tests run, platform(s) checked, and any security/compatibility tradeoffs.
