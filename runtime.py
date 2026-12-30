"""Long-lived ECL runtime and localhost control protocol.

The runtime executes programs on isolated worker threads. Its control server only
binds to loopback and uses a per-user random token stored in the user config folder.
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
import time
import traceback
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from interpreter import ECLInterpreter, ECLError, VERSION

APP_DIR = Path(os.environ.get("APPDATA", Path.home() / ".config")) / "ECL"
RUNTIME_FILE = APP_DIR / "runtime.json"
SETTINGS_FILE = APP_DIR / "settings.json"


def ensure_app_dir() -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)


def load_settings() -> dict[str, Any]:
    ensure_app_dir()
    try:
        settings = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        return settings if isinstance(settings, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {"start_with_windows": False, "allow_network": False}


def save_settings(settings: dict[str, Any]) -> None:
    ensure_app_dir()
    SETTINGS_FILE.write_text(json.dumps(settings, indent=2), encoding="utf-8")


def set_windows_startup(enabled: bool) -> None:
    """Register or remove a per-user login launcher without requiring admin rights."""
    if os.name != "nt":
        return
    startup = Path(os.environ.get("APPDATA", Path.home())) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    launcher = startup / "ECL Runtime.cmd"
    if not enabled:
        launcher.unlink(missing_ok=True)
        return
    startup.mkdir(parents=True, exist_ok=True)
    if getattr(sys, "frozen", False):
        command_args = [sys.executable, "--start-runtime"]
    else:
        python = Path(sys.executable)
        pythonw = python.with_name("pythonw.exe")
        executable = str(pythonw if pythonw.exists() else python)
        script = Path(__file__).resolve().with_name("main.py")
        command_args = [executable, str(script), "--start-runtime"]
    command = subprocess.list2cmdline(command_args)
    launcher.write_text("@echo off\r\n" + command + "\r\n", encoding="utf-8")


@dataclass
class Program:
    program_id: str
    name: str
    source: str
    source_path: str | None
    state: str = "starting"
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    error: str | None = None
    stop_event: threading.Event = field(default_factory=threading.Event)
    pause_event: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None
    process: subprocess.Popen[str] | None = None
    logs: list[dict[str, Any]] = field(default_factory=list)


class RuntimeManager:
    """Owns ECL applications and their logs without requiring the UI process."""

    def __init__(self, *, max_log_records: int = 2000):
        self._lock = threading.RLock()
        self._programs: dict[str, Program] = {}
        self._logs: list[dict[str, Any]] = []
        self._max_logs = max_log_records
        self.started_at = time.time()
        self.stopped = threading.Event()

    def log(self, message: str, level: str = "INFO", program_id: str | None = None) -> None:
        record = {"time": time.time(), "level": level, "message": message, "program_id": program_id}
        with self._lock:
            self._logs.append(record)
            del self._logs[:-self._max_logs]
            program = self._programs.get(program_id or "")
            if program:
                program.logs.append(record)
                del program.logs[:-250]

    def start_program(self, path: str | None = None, source: str | None = None, name: str | None = None) -> str:
        script_path: Path | None = None
        if source is None:
            if not path:
                raise ValueError("Provide a script path or source text.")
            script_path = Path(path).expanduser().resolve()
            if script_path.suffix.lower() not in {".ecl", ".py"}:
                raise ValueError("Runtime programs must use the .ecl or .py extension.")
            if script_path.suffix.lower() == ".ecl":
                source = script_path.read_text(encoding="utf-8")
            working_dir = script_path.parent
            display_name = name or script_path.name
            source_path = str(script_path)
        else:
            working_dir = Path.cwd()
            display_name = name or "ECL Console"
            source_path = None
        program = Program(uuid.uuid4().hex[:10], display_name, source or "", source_path)
        with self._lock:
            self._programs[program.program_id] = program
        settings = load_settings()
        output = lambda message, pid=program.program_id: self.log(str(message), program_id=pid)
        allow_network = bool(settings.get("allow_network", False))

        def execute() -> None:
            program.state = "running"
            self.log(f"Started {program.name}.", program_id=program.program_id)
            if script_path is not None:
                if script_path.suffix.lower() == ".py":
                    self._run_python_process(program, script_path)
                else:
                    self._run_ecl_process(program, script_path)
                return
            interpreter = ECLInterpreter(output=output, file_root=working_dir,
                                         allow_network=allow_network,
                                         stop_event=program.stop_event,
                                         pause_event=program.pause_event,
                                         allow_raw_python=bool(settings.get("allow_raw_python", False)))
            try:
                interpreter.run(source or "")
                if not program.stop_event.is_set():
                    program.state = "completed"
                    self.log(f"{program.name} completed.", program_id=program.program_id)
                else:
                    program.state = "stopped"
            except ECLError as exc:
                program.error = str(exc)
                program.state = "failed" if not program.stop_event.is_set() else "stopped"
                self.log(str(exc), "ERROR", program.program_id)
            except BaseException as exc:
                program.error = f"Runtime failure: {exc}"
                program.state = "failed"
                self.log(program.error + "\n" + traceback.format_exc(), "ERROR", program.program_id)
            finally:
                program.finished_at = time.time()

        program.thread = threading.Thread(target=execute, name=f"ECL-{program.program_id}", daemon=True)
        program.thread.start()
        return program.program_id

    def _run_ecl_process(self, program: Program, script_path: Path) -> None:
        """Run a file-based ECL app in its own interpreter process.

        Dedicated processes give GUI programs their own Tk main thread and allow
        the runtime to forcibly stop a non-cooperative application.
        """
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        options: dict[str, Any] = {"creationflags": creationflags} if os.name == "nt" else {}
        if getattr(sys, "frozen", False):
            command = [sys.executable, "--runtime-ecl", str(script_path)]
        else:
            entry_point = Path(__file__).resolve().with_name("main.py")
            command = [sys.executable, "-u", str(entry_point), "--runtime-ecl", str(script_path)]
        try:
            child = subprocess.Popen(
                command,
                cwd=str(script_path.parent), stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                encoding="utf-8", errors="replace", bufsize=1, **options,
            )
            program.process = child
            if program.stop_event.is_set():
                child.terminate()
            assert child.stdout is not None
            for line in child.stdout:
                self.log(line.rstrip("\r\n"), program_id=program.program_id)
            return_code = child.wait()
            if program.stop_event.is_set():
                program.state = "stopped"
            elif return_code == 0:
                program.state = "completed"
                self.log(f"{program.name} completed.", program_id=program.program_id)
            else:
                program.state = "failed"
                program.error = f"ECL application exited with code {return_code}."
                self.log(program.error, "ERROR", program.program_id)
        except OSError as exc:
            program.state = "failed"
            program.error = f"Could not start ECL application: {exc}"
            self.log(program.error, "ERROR", program.program_id)
        finally:
            if program.process and program.process.stdout:
                program.process.stdout.close()
            program.finished_at = time.time()

    def _run_python_process(self, program: Program, script_path: Path) -> None:
        """Run an explicitly selected Python file as a managed child process."""
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        options: dict[str, Any] = {"creationflags": creationflags} if os.name == "nt" else {}
        try:
            if getattr(sys, "frozen", False):
                python = shutil.which("python.exe") or shutil.which("python3.exe") or shutil.which("python")
                launcher = shutil.which("py.exe") or shutil.which("py")
                if python:
                    command = [python, "-u", str(script_path)]
                elif launcher:
                    command = [launcher, "-3", "-u", str(script_path)]
                else:
                    raise FileNotFoundError("Python was not found on PATH to run this .py file.")
            else:
                command = [sys.executable, "-u", str(script_path)]
            child = subprocess.Popen(
                command, cwd=str(script_path.parent),
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1, **options,
            )
            program.process = child
            if program.stop_event.is_set():
                child.terminate()
            assert child.stdout is not None
            for line in child.stdout:
                self.log(line.rstrip("\r\n"), program_id=program.program_id)
            return_code = child.wait()
            if program.stop_event.is_set():
                program.state = "stopped"
            elif return_code == 0:
                program.state = "completed"
                self.log(f"{program.name} completed.", program_id=program.program_id)
            else:
                program.state = "failed"
                program.error = f"Python process exited with code {return_code}."
                self.log(program.error, "ERROR", program.program_id)
        except OSError as exc:
            program.state = "failed"
            program.error = f"Could not start Python process: {exc}"
            self.log(program.error, "ERROR", program.program_id)
        finally:
            if program.process and program.process.stdout:
                program.process.stdout.close()
            program.finished_at = time.time()

    def stop_program(self, program_id: str) -> bool:
        program = self._find_program(program_id)
        if not program or program.state not in {"starting", "running", "paused"}:
            return False
        program.stop_event.set()
        program.pause_event.clear()
        program.state = "stopping"
        if program.process and program.process.poll() is None:
            program.process.terminate()
        self.log(f"Stopping {program.name}.", program_id=program_id)
        return True

    def pause_program(self, program_id: str) -> bool:
        program = self._find_program(program_id)
        if not program or program.state != "running":
            return False
        if program.process and program.process.poll() is None:
            try:
                import psutil
            except ImportError as exc:
                self.log(f"Could not pause {program.name}: {exc}", "WARNING", program_id)
                return False
            try:
                psutil.Process(program.process.pid).suspend()
            except (psutil.Error, OSError) as exc:
                self.log(f"Could not pause {program.name}: {exc}", "WARNING", program_id)
                return False
        program.pause_event.set()
        program.state = "paused"
        self.log(f"Paused {program.name}.", program_id=program_id)
        return True

    def resume_program(self, program_id: str) -> bool:
        program = self._find_program(program_id)
        if not program or program.state != "paused":
            return False
        if program.process and program.process.poll() is None:
            try:
                import psutil
            except ImportError as exc:
                self.log(f"Could not resume {program.name}: {exc}", "WARNING", program_id)
                return False
            try:
                psutil.Process(program.process.pid).resume()
            except (psutil.Error, OSError) as exc:
                self.log(f"Could not resume {program.name}: {exc}", "WARNING", program_id)
                return False
        program.pause_event.clear()
        program.state = "running"
        self.log(f"Resumed {program.name}.", program_id=program_id)
        return True

    def restart_program(self, program_id: str) -> str:
        program = self._find_program(program_id)
        if not program:
            raise ValueError("Application was not found.")
        source, path, name = program.source, program.source_path, program.name
        self.stop_program(program_id)
        if program.thread:
            program.thread.join(timeout=2)
            if program.thread.is_alive() and program.process and program.process.poll() is None:
                program.process.kill()
                program.thread.join(timeout=2)
        return self.start_program(path=path, source=source if path is None else None, name=name)

    def stop_all(self) -> None:
        for program in self.list_programs(active_only=True):
            self.stop_program(program["id"])
        for program in list(self._programs.values()):
            if program.thread and program.thread.is_alive():
                program.thread.join(timeout=2)

    def shutdown(self) -> None:
        self.stopped.set()
        self.stop_all()
        self.log("ECL runtime stopped.")

    def list_programs(self, active_only: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            programs = list(self._programs.values())
        if active_only:
            programs = [program for program in programs if program.state in {"starting", "running", "paused", "stopping"}]
        return [self._program_info(program) for program in programs]

    @staticmethod
    def _program_info(program: Program) -> dict[str, Any]:
        return {"id": program.program_id, "name": program.name, "path": program.source_path,
                "state": program.state, "started_at": program.started_at,
                "finished_at": program.finished_at, "error": program.error}

    def status(self) -> dict[str, Any]:
        active = self.list_programs(active_only=True)
        cpu_percent: float | None = None
        memory_mb: float | None = None
        try:
            import psutil
            process = psutil.Process(os.getpid())
            cpu_percent = process.cpu_percent(interval=None)
            memory_mb = process.memory_info().rss / (1024 * 1024)
        except ImportError:
            pass
        return {"running": not self.stopped.is_set(), "version": VERSION,
                "uptime": max(0, time.time() - self.started_at), "active_applications": len(active),
                "cpu_percent": cpu_percent, "memory_mb": memory_mb,
                "programs": self.list_programs(), "logs": self.get_logs(limit=100)}

    def get_logs(self, limit: int = 100, program_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            logs = [item for item in self._logs if program_id is None or item["program_id"] == program_id]
            return [dict(item) for item in logs[-max(0, min(limit, self._max_logs)):]]

    def clear_logs(self) -> int:
        with self._lock:
            count = len(self._logs)
            self._logs.clear()
            for program in self._programs.values():
                program.logs.clear()
            return count

    def _find_program(self, program_id: str) -> Program | None:
        with self._lock:
            return self._programs.get(program_id)


class _ControlHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        try:
            request = json.loads(self.rfile.readline(1_000_000).decode("utf-8"))
            server = cast(RuntimeServer, self.server)
            if request.get("token") != server.token:
                response = {"ok": False, "error": "Unauthorized runtime client."}
            else:
                response = server.dispatch(request)
        except Exception as exc:
            response = {"ok": False, "error": str(exc)}
        self.wfile.write((json.dumps(response) + "\n").encode("utf-8"))


class RuntimeServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, manager: RuntimeManager | None = None, host: str = "127.0.0.1", port: int = 0):
        self.manager = manager or RuntimeManager()
        self.token = secrets.token_urlsafe(32)
        super().__init__((host, port), _ControlHandler)
        self.thread: threading.Thread | None = None

    def dispatch(self, request: dict[str, Any]) -> dict[str, Any]:
        action = request.get("action")
        manager = self.manager
        if action == "status": return {"ok": True, "data": manager.status()}
        if action == "logs": return {"ok": True, "data": manager.get_logs(int(request.get("limit", 100)))}
        if action == "clear_logs": return {"ok": True, "data": manager.clear_logs()}
        if action == "start":
            pid = manager.start_program(path=request.get("path"), source=request.get("source"), name=request.get("name"))
            return {"ok": True, "data": {"id": pid}}
        if action == "stop": return {"ok": True, "data": manager.stop_program(str(request.get("id", "")))}
        if action == "pause": return {"ok": True, "data": manager.pause_program(str(request.get("id", "")))}
        if action == "resume": return {"ok": True, "data": manager.resume_program(str(request.get("id", "")))}
        if action == "restart":
            return {"ok": True, "data": {"id": manager.restart_program(str(request.get("id", "")))}}
        if action == "stop_runtime":
            threading.Thread(target=self.shutdown, daemon=True).start()
            manager.shutdown()
            return {"ok": True, "data": True}
        raise ValueError(f"Unknown runtime action: {action}")

    def start_background(self) -> None:
        ensure_app_dir()
        RUNTIME_FILE.write_text(json.dumps({"host": self.server_address[0], "port": self.server_address[1],
                                            "token": self.token, "pid": os.getpid()}), encoding="utf-8")
        self.thread = threading.Thread(target=self.serve_forever, name="ECL-Control", daemon=True)
        self.thread.start()
        self.manager.log("ECL runtime control server ready.")

    def serve_until_stopped(self) -> None:
        ensure_app_dir()
        RUNTIME_FILE.write_text(json.dumps({"host": self.server_address[0], "port": self.server_address[1],
                                            "token": self.token, "pid": os.getpid()}), encoding="utf-8")
        try:
            self.serve_forever()
        finally:
            self.manager.shutdown()
            self.server_close()

    def server_close(self) -> None:
        super().server_close()
        try: RUNTIME_FILE.unlink(missing_ok=True)
        except OSError: pass


def runtime_request(action: str, **arguments: Any) -> Any:
    try:
        info = json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))
        with socket.create_connection((info["host"], int(info["port"])), timeout=2) as connection:
            connection.sendall((json.dumps({"action": action, "token": info["token"], **arguments}) + "\n").encode("utf-8"))
            with connection.makefile("rb") as response_file:
                response = json.loads(response_file.readline(1_000_000).decode("utf-8"))
        if not response.get("ok"):
            raise RuntimeError(response.get("error", "Runtime request failed."))
        return response.get("data")
    except FileNotFoundError as exc:
        raise RuntimeError("The ECL runtime is not running.") from exc
    except (OSError, KeyError, json.JSONDecodeError) as exc:
        raise RuntimeError("Could not contact the ECL runtime.") from exc
