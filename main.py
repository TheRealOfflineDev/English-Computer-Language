"""Command-line entry point for English Computer Language."""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from cli_style import cli_print, colorize
from interpreter import ECLInterpreter, ECLError, VERSION
from runtime import APP_DIR, RUNTIME_FILE, RuntimeServer, load_settings, runtime_request


def _python_command(*arguments: str) -> list[str]:
    """Select the host Python when this launcher was frozen as an executable."""
    if not getattr(sys, "frozen", False):
        return [sys.executable, *arguments]
    for name in ("python.exe", "python3.exe", "python"):
        executable = shutil.which(name)
        if executable:
            return [executable, *arguments]
    launcher = shutil.which("py.exe") or shutil.which("py")
    if launcher:
        return [launcher, "-3", *arguments]
    raise RuntimeError("Running .py files requires Python to be installed and available on PATH.")


def _self_command(*arguments: str) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, *arguments]
    return [sys.executable, str(Path(__file__).resolve()), *arguments]


def _print_program_output(message: str) -> None:
    cli_print(str(message), "cyan")


def _start_runtime_detached() -> None:
    if RUNTIME_FILE.exists():
        try:
            runtime_request("status")
            cli_print("ECL runtime is already running.", "yellow")
            return
        except RuntimeError:
            RUNTIME_FILE.unlink(missing_ok=True)
    args = _self_command("--runtime")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    if os.name == "nt":
        subprocess.Popen(args, cwd=str(APP_DIR), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=creationflags)
    else:
        subprocess.Popen(args, cwd=str(APP_DIR), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        try:
            runtime_request("status")
            cli_print("ECL runtime started in the background.", "green")
            return
        except RuntimeError:
            time.sleep(0.1)
    raise RuntimeError("The runtime did not start. Check your Python installation and permissions.")


def _console() -> int:
    cli_print(f"ECL {VERSION} interactive console. Type help or exit.", "cyan")
    interpreter = ECLInterpreter(output=_print_program_output)
    while True:
        try:
            line = input(colorize("ECL> ", "green"))
        except EOFError:
            print()
            return 0
        command = line.strip().lower()
        if command in {"exit", "quit"}:
            return 0
        if command == "help":
            cli_print("Enter ECL instructions. Use a blank line to finish a multi-line block.\n"
                      "Commands: help, exit, quit. Libraries require 'add lib name'.", "blue")
            continue
        if not line.strip():
            continue
        lines = [line]
        if line.rstrip().endswith(":"):
            while True:
                try:
                    more = input(colorize("... ", "dim"))
                except EOFError:
                    break
                if not more.strip():
                    break
                lines.append(more)
        try:
            interpreter.run("\n".join(lines))
        except ECLError as exc:
            cli_print(str(exc), "red", file=sys.stderr)
    

def _run_file(filename: str, *, runtime_mode: bool = False) -> int:
    path = Path(filename).expanduser().resolve()
    if path.suffix.lower() == ".py":
        try:
            return subprocess.run(_python_command(str(path)), cwd=str(path.parent), check=False).returncode
        except OSError as exc:
            cli_print(f"Could not start Python file '{path.name}': {exc}", "red", file=sys.stderr)
            return 2
    if path.suffix.lower() != ".ecl":
        cli_print("ECL Error: program files must end in .ecl or .py", "red", file=sys.stderr)
        return 2
    try:
        source = path.read_text(encoding="utf-8")
        settings = load_settings()
        input_func = _runtime_input if runtime_mode else input
        ECLInterpreter(
            file_root=path.parent,
            input_func=input_func,
            output=print if runtime_mode else _print_program_output,
            allow_network=bool(settings.get("allow_network", False)),
            allow_raw_python=bool(settings.get("allow_raw_python", False)),
        ).run(source)
    except OSError as exc:
        cli_print(f"ECL Error: could not read '{path.name}': {exc}", "red", file=sys.stderr)
        return 2
    except ECLError as exc:
        cli_print(str(exc), "red", file=sys.stderr)
        return 1
    return 0


def _runtime_input(prompt: str) -> str:
    """Prompt for ECL input in a desktop dialog inside a managed GUI process."""
    try:
        import tkinter as tk
        from tkinter import simpledialog
        root = tk.Tk()
        root.withdraw()
        try:
            answer = simpledialog.askstring("ECL Input", prompt, parent=root)
            return "" if answer is None else answer
        finally:
            root.destroy()
    except Exception as exc:
        raise RuntimeError(f"Could not open the ECL input dialog: {exc}") from exc


def _run_in_runtime(filename: str) -> int:
    path = Path(filename).expanduser().resolve()
    if path.suffix.lower() not in {".ecl", ".py"}:
        cli_print("Runtime programs must end in .ecl or .py", "red", file=sys.stderr)
        return 2
    try:
        try:
            runtime_request("status")
        except RuntimeError:
            _start_runtime_detached()
        result = runtime_request("start", path=str(path))
        cli_print(f"Started {path.name} in the ECL runtime (application {result['id']}).", "green")
        return 0
    except (RuntimeError, OSError, ValueError) as exc:
        cli_print(f"Could not run '{path.name}' in the runtime: {exc}", "red", file=sys.stderr)
        return 1


def _run_runtime_ecl(filename: str) -> int:
    """Internal child-process entry point used by the runtime supervisor."""
    return _run_file(filename, runtime_mode=True)


def _run_terminal_file(filename: str) -> int:
    """Run a file from Explorer with a console that remains open afterwards."""
    result = _run_file(filename)
    try:
        input(colorize(f"\nECL finished with exit code {result}. Press Enter to close this window...", "yellow"))
    except EOFError:
        pass
    return result


def _open_control_panel() -> int:
    try:
        from control_panel import run_control_panel
        run_control_panel(show=True)
        return 0
    except ImportError as exc:
        cli_print(f"Could not load the ECL control panel: {exc}", "red", file=sys.stderr)
        return 1


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ecl", description="Run English Computer Language programs.")
    parser.add_argument("file", nargs="?", help="An ECL source file (.ecl) or Python file (.py)")
    parser.add_argument("-v", "--version", action="version", version=f"ECL {VERSION}")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("-c", "--console", action="store_true", help="Open the ECL interactive console")
    modes.add_argument("-rt", "--runtime", action="store_true", help="Run the background runtime in this process")
    modes.add_argument("-sr", "--start-runtime", action="store_true", help="Start the runtime independently")
    modes.add_argument("-st", "--stop-runtime", action="store_true", help="Stop the background runtime")
    modes.add_argument("-rr", "--restart-runtime", action="store_true", help="Restart the background runtime")
    modes.add_argument("-cp", "--control-panel", action="store_true", help="Open the ECL system-tray control panel")
    parser.add_argument("--run-in-runtime", metavar="FILE", help="Run an .ecl or .py file as a managed runtime application")
    parser.add_argument("--runtime-ecl", metavar="FILE", help=argparse.SUPPRESS)
    parser.add_argument("--terminal", metavar="FILE", help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_argument_parser().parse_args(argv)
    try:
        if args.runtime:
            cli_print(f"Starting ECL runtime {VERSION}.", "cyan")
            server = RuntimeServer()
            server.serve_until_stopped()
            return 0
        if args.start_runtime:
            _start_runtime_detached()
            return 0
        if args.stop_runtime:
            runtime_request("stop_runtime")
            cli_print("ECL runtime stopped.", "green")
            return 0
        if args.restart_runtime:
            try:
                runtime_request("stop_runtime")
            except RuntimeError:
                pass
            _start_runtime_detached()
            return 0
        if args.console:
            return _console()
        if args.control_panel:
            return _open_control_panel()
        if args.run_in_runtime:
            return _run_in_runtime(args.run_in_runtime)
        if args.runtime_ecl:
            return _run_runtime_ecl(args.runtime_ecl)
        if args.terminal:
            return _run_terminal_file(args.terminal)
        if args.file:
            return _run_file(args.file)
        build_argument_parser().print_help()
        return 0
    except (RuntimeError, ValueError) as exc:
        cli_print(f"ECL: {exc}", "red", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
