"""PySide6 control panel and optional system-tray integration for ECL."""
from __future__ import annotations

import os
import subprocess
import sys
import time
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QRegularExpression, QThreadPool, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QPixmap, QSyntaxHighlighter, QTextCharFormat
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ecl_icon import render_icon
from interpreter import VERSION
from runtime import APP_DIR, SETTINGS_FILE, load_settings, runtime_request, save_settings, set_windows_startup

ROOT_DIR = Path(__file__).resolve().parent
DOC_FILE = ROOT_DIR / "docs" / "Language-Reference.md"
NAVIGATION = ("Dashboard", "Applications", "Console", "Libraries", "Utilities", "Settings", "About ECL")
PAGE_DESCRIPTIONS = {
    "Dashboard": "Runtime overview and recent activity",
    "Applications": "Manage running ECL programs",
    "Console": "Send instructions to the managed runtime",
    "Libraries": "Available standard libraries and APIs",
    "Utilities": "Safe path and input validation helpers",
    "Settings": "Runtime permissions and appearance",
    "About ECL": "About the language and installed runtime",
}
ECL_SNIPPETS = {
    "Hello world": 'say("Hello from ECL")',
    "Create a variable": 'create variable name = "ECL"\nsay(name)',
    "Condition": 'create variable score = 10\nif score >= 10:\n    say("Passed")\nelse:\n    say("Try again")',
    "Function": 'create function greet(name):\n    return "Hello " + name\nsay(greet("ECL"))',
    "Repeat": 'repeat 3 times:\n    say("Keep going")',
    "Validate an email": 'add lib validate\nif validate.is_email("hello@example.com"):\n    say("Valid email")',
}
REFRESH_INTERVALS = (1000, 1500, 3000, 5000)


class _ECLHighlighter(QSyntaxHighlighter):
    def __init__(self, document: Any, theme: str):
        super().__init__(document)
        self.set_theme(theme)

    def set_theme(self, theme: str) -> None:
        dark = theme == "dark"

        def text_format(color: str, bold: bool = False) -> QTextCharFormat:
            result = QTextCharFormat()
            result.setForeground(QColor(color))
            if bold:
                result.setFontWeight(QFont.Weight.Bold)
            return result

        keyword_format = text_format("#d9a0ff" if dark else "#773ca6", True)
        self.rules = [
            (QRegularExpression(r'"(?:\\.|[^"\\])*"'), text_format("#a8d8a8" if dark else "#16733b")),
            (QRegularExpression(r"'(?:\\.|[^'\\])*'"), text_format("#a8d8a8" if dark else "#16733b")),
            (QRegularExpression(r"\b\d+(?:\.\d+)?\b"), text_format("#e6b566" if dark else "#9a5b00")),
            (QRegularExpression(r"\b[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*(?=\s*\()"),
             text_format("#79b8ff" if dark else "#175ea8")),
            (QRegularExpression(
                r"\b(?:if|else|repeat|times|while|create|variable|function|change|to|delete|say|print|"
                r"ask|add|lib|run|return|break|continue|show|window|size|background|resizable|layout|"
                r"horizontal|vertical|true|false|nothing|null|and|or|not)\b"
            ), keyword_format),
            (QRegularExpression(r"^\s*#.*"), text_format("#82909b" if dark else "#77818b")),
        ]
        self.rehighlight()

    def highlightBlock(self, text: str) -> None:
        for pattern, text_format in self.rules:
            matches = pattern.globalMatch(text)
            while matches.hasNext():
                match = matches.next()
                self.setFormat(match.capturedStart(), match.capturedLength(), text_format)


class _PollSignals(QObject):
    status_ready = Signal(dict)
    failed = Signal(str)
    finished = Signal()


class _RuntimePoll(QRunnable):
    def __init__(self) -> None:
        super().__init__()
        self.signals = _PollSignals()

    def run(self) -> None:
        try:
            status = runtime_request("status")
            self.signals.status_ready.emit(status)
        except RuntimeError as exc:
            self.signals.failed.emit(str(exc))
        finally:
            self.signals.finished.emit()


class _TrayBridge(QObject):
    invoke = Signal(object)


class ECLControlPanel(QMainWindow):
    """Responsive desktop dashboard for the background ECL runtime."""

    def __init__(self, *, start_hidden: bool = False, install_tray: bool = True):
        super().__init__()
        self.setWindowTitle("ECL Control Panel")
        self.setMinimumSize(640, 460)
        self.resize(1100, 720)

        self.settings = load_settings()
        self.theme = str(self.settings.get("theme", "dark"))
        if self.theme not in {"dark", "light"}:
            self.theme = "dark"
        try:
            self.ui_scale = min(1.0, max(0.82, float(self.settings.get("ui_scale", 0.94))))
        except (TypeError, ValueError):
            self.ui_scale = 0.94
        try:
            self.refresh_interval_ms = int(self.settings.get("refresh_interval_ms", 1500))
        except (TypeError, ValueError):
            self.refresh_interval_ms = 1500
        if self.refresh_interval_ms not in REFRESH_INTERVALS:
            self.refresh_interval_ms = 1500
        self.auto_start_runtime = bool(self.settings.get("auto_start_runtime", False))
        self.close_to_tray = bool(self.settings.get("close_to_tray", True))
        self.confirm_stop_runtime = bool(self.settings.get("confirm_stop_runtime", False))

        self._closed = False
        self._polling = False
        self._poll_worker: _RuntimePoll | None = None
        self._runtime_starting = False
        self._runtime_start_deadline: float | None = None
        self._pending_runtime_actions: list[Callable[[], None]] = []
        self._last_console_output = ""
        self._tray: Any = None
        self._tray_bridge = _TrayBridge(self)
        self._tray_bridge.invoke.connect(self._invoke_tray_action, Qt.ConnectionType.QueuedConnection)
        self._apply_theme()
        self._set_window_icon()
        self._build_shell()
        self._build_pages()
        self._show_page("Dashboard")

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(self.refresh_interval_ms)
        self._refresh_timer.timeout.connect(self._refresh)
        self._refresh_timer.start()
        if install_tray:
            self._install_tray()
        if self.auto_start_runtime:
            QTimer.singleShot(0, lambda: self._ensure_runtime(lambda: None))
        if start_hidden:
            self.hide()

    def _apply_theme(self) -> None:
        app = QApplication.instance()
        if app:
            app.setFont(QFont("Segoe UI", max(8, round(10 * self.ui_scale))))
        dark = self.theme == "dark"
        colors = {
            "base": "#111315" if dark else "#f4f6fa",
            "surface": "#191c1f" if dark else "#ffffff",
            "raised": "#202428" if dark else "#ffffff",
            "text": "#f3f4f6" if dark else "#172033",
            "muted": "#a0a7b0" if dark else "#667085",
            "border": "#30363b" if dark else "#e1e6ed",
            "accent": "#ff7a1a" if dark else "#15803d",
            "accent_hover": "#ff9140" if dark else "#166534",
            "input": "#15181a" if dark else "#ffffff",
            "selection": "#49301f" if dark else "#dcfce7",
        }
        self.setStyleSheet(f"""
            QMainWindow, QWidget#root {{ background: {colors['base']}; color: {colors['text']}; }}
            QLabel {{ color: {colors['text']}; }}
            QLabel#mutedLabel, QLabel#copyrightNotice {{ color: {colors['muted']}; }}
            QLabel#pageTitle {{ font-size: 23px; font-weight: 700; }}
            QLabel#brand {{ color: {colors['accent']}; font-size: 20px; font-weight: 800; }}
            QFrame#surfaceCard, QFrame#metricCard {{
                background: {colors['surface']}; border: 1px solid {colors['border']};
                border-radius: 10px;
            }}
            QFrame#metricCard {{ padding: 4px; }}
            QLabel#metricValue {{ font-size: 23px; font-weight: 700; }}
            QPushButton {{
                background: {colors['raised']}; color: {colors['text']};
                border: 1px solid {colors['border']}; border-radius: 7px;
                padding: 9px 12px; min-height: 18px;
            }}
            QPushButton:hover {{ border-color: {colors['accent']}; }}
            QPushButton#primaryButton {{
                background: {colors['accent']}; color: white; border: 0; font-weight: 700;
            }}
            QPushButton#primaryButton:hover {{ background: {colors['accent_hover']}; }}
            QPushButton#navButton {{
                text-align: left; font-weight: 600; padding: 9px 10px;
            }}
            QPushButton#navButton[active="true"] {{
                color: {colors['accent']}; border-color: {colors['accent']};
                background: {colors['selection']};
            }}
            QComboBox, QPlainTextEdit, QTableWidget {{
                background: {colors['input']}; color: {colors['text']};
                border: 1px solid {colors['border']}; border-radius: 6px;
                padding: 6px;
                selection-background-color: {colors['selection']};
            }}
            QHeaderView::section {{
                background: {colors['raised']}; color: {colors['muted']};
                border: 0; border-bottom: 1px solid {colors['border']};
                padding: 8px; font-weight: 700;
            }}
            QCheckBox {{ spacing: 8px; padding: 4px 0; }}
            QScrollArea {{ border: 0; background: transparent; }}
        """)
        if hasattr(self, "console_highlighter"):
            self.console_highlighter.set_theme(self.theme)

    def _set_window_icon(self) -> None:
        image = render_icon(64).convert("RGBA")
        data = image.tobytes("raw", "RGBA")
        qimage = QImage(data, image.width, image.height, QImage.Format.Format_RGBA8888).copy()
        self.setWindowIcon(QIcon(QPixmap.fromImage(qimage)))

    def _build_shell(self) -> None:
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(18, 14, 18, 10)
        layout.setSpacing(10)

        header = QHBoxLayout()
        brand = QLabel("ECL")
        brand.setObjectName("brand")
        brand.setMinimumWidth(72)
        header.addWidget(brand)
        tagline = QLabel("English Computer Language")
        tagline.setObjectName("mutedLabel")
        header.addWidget(tagline)
        header.addStretch(1)
        self.status_badge = QLabel("CHECKING RUNTIME")
        self.status_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self.status_badge)
        self.theme_button = QPushButton("Switch theme")
        self.theme_button.clicked.connect(self._toggle_theme)
        header.addWidget(self.theme_button)
        layout.addLayout(header)

        navigation = QGridLayout()
        navigation.setSpacing(6)
        self.page_buttons: dict[str, QPushButton] = {}
        for index, page in enumerate(NAVIGATION):
            button = QPushButton(page)
            button.setObjectName("navButton")
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.clicked.connect(lambda _checked=False, name=page: self._show_page(name))
            navigation.addWidget(button, index // 3, index % 3)
            self.page_buttons[page] = button
        layout.addLayout(navigation)

        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)
        self.sidebar_runtime = QLabel("●  Checking runtime…")
        self.sidebar_runtime.setObjectName("mutedLabel")
        layout.addWidget(self.sidebar_runtime)

    def _new_page(self, name: str) -> tuple[QWidget, QVBoxLayout]:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(8, 8, 8, 16)
        page_layout.setSpacing(12)
        title = QLabel(name)
        title.setObjectName("pageTitle")
        subtitle = QLabel(PAGE_DESCRIPTIONS[name])
        subtitle.setObjectName("mutedLabel")
        subtitle.setWordWrap(True)
        page_layout.addWidget(title)
        page_layout.addWidget(subtitle)
        scroll.setWidget(page)
        self.pages.addWidget(scroll)
        return page, page_layout

    @staticmethod
    def _card(title: str, value: str) -> tuple[QFrame, QLabel]:
        card = QFrame()
        card.setObjectName("metricCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 12, 14, 12)
        caption = QLabel(title.upper())
        caption.setObjectName("mutedLabel")
        value_label = QLabel(value)
        value_label.setObjectName("metricValue")
        layout.addWidget(caption)
        layout.addWidget(value_label)
        layout.addStretch(1)
        return card, value_label

    @staticmethod
    def _surface_card(title: str = "") -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("surfaceCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(9)
        if title:
            heading = QLabel(title)
            heading.setStyleSheet("font-size: 14px; font-weight: 700;")
            layout.addWidget(heading)
        return card, layout

    @staticmethod
    def _button(text: str, command: Callable[[], None], *, primary: bool = False) -> QPushButton:
        button = QPushButton(text)
        if primary:
            button.setObjectName("primaryButton")
        button.clicked.connect(command)
        return button

    def _build_pages(self) -> None:
        self._build_dashboard_page()
        self._build_applications_page()
        self._build_console_page()
        self._build_libraries_page()
        self._build_utilities_page()
        self._build_settings_page()
        self._build_about_page()

    def _build_dashboard_page(self) -> None:
        _page, layout = self._new_page("Dashboard")
        self.metric_labels: dict[str, QLabel] = {}
        metrics = QGridLayout()
        metrics.setSpacing(10)
        for index, (name, initial) in enumerate((
            ("Runtime", "Stopped"),
            ("Active applications", "0"),
            ("CPU usage", "—"),
            ("Memory", "—"),
        )):
            card, value = self._card(name, initial)
            metrics.addWidget(card, index // 2, index % 2)
            self.metric_labels[name] = value
        layout.addLayout(metrics)

        actions = QGridLayout()
        actions.setSpacing(8)
        buttons = (
            ("Start runtime", self.start_runtime, True),
            ("Stop runtime", self.stop_runtime, False),
            ("Run ECL file", self._choose_script, False),
            ("Run Python file", self._choose_python, False),
            ("Refresh", self._refresh, False),
        )
        for index, (text, action, primary) in enumerate(buttons):
            actions.addWidget(self._button(text, action, primary=primary), index // 2, index % 2)
        layout.addLayout(actions)

        log_card, log_layout = self._surface_card("Recent activity")
        self.dashboard_logs = QPlainTextEdit()
        self.dashboard_logs.setReadOnly(True)
        self.dashboard_logs.setMinimumHeight(130)
        self.dashboard_logs.setMaximumHeight(230)
        self.dashboard_logs.setPlaceholderText("Runtime events will appear here.")
        log_layout.addWidget(self.dashboard_logs)
        layout.addWidget(log_card)
        self.uptime_label = QLabel("Runtime uptime: —")
        self.uptime_label.setObjectName("mutedLabel")
        layout.addWidget(self.uptime_label)
        layout.addStretch(1)

    def _build_applications_page(self) -> None:
        _page, layout = self._new_page("Applications")
        toolbar = QGridLayout()
        toolbar.setSpacing(8)
        controls = (
            ("Run ECL file", self._choose_script, True),
            ("Run Python file", self._choose_python, False),
            ("Pause / resume", self._toggle_selected_pause, False),
            ("Restart selected", self._restart_selected, False),
            ("Stop selected", self._stop_selected, False),
        )
        for index, (text, action, primary) in enumerate(controls):
            toolbar.addWidget(self._button(text, action, primary=primary), index // 2, index % 2)
        layout.addLayout(toolbar)

        card, card_layout = self._surface_card("Managed applications")
        self.apps_table = QTableWidget(0, 4)
        self.apps_table.setHorizontalHeaderLabels(("Application", "State", "ID", "Source"))
        self.apps_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.apps_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.apps_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.apps_table.verticalHeader().setVisible(False)
        header = self.apps_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.apps_table.setMinimumHeight(200)
        card_layout.addWidget(self.apps_table)
        layout.addWidget(card, 1)

    def _build_console_page(self) -> None:
        _page, layout = self._new_page("Console")
        help_text = QLabel(
            "Write ECL instructions below and send them to the managed runtime. "
            "Use Applications to launch a full .ecl or .py file."
        )
        help_text.setObjectName("mutedLabel")
        help_text.setWordWrap(True)
        layout.addWidget(help_text)

        editor_card, editor_layout = self._surface_card("ECL source")
        self.console_input = QPlainTextEdit()
        self.console_input.setPlaceholderText('say("Hello from ECL")')
        self.console_input.setPlainText('say("Hello from ECL")')
        self.console_input.setMinimumHeight(150)
        self.console_input.setFont(QFont("Consolas", 10))
        self.console_input.setTabStopDistance(
            self.console_input.fontMetrics().horizontalAdvance("    ")
        )
        self.console_highlighter = _ECLHighlighter(self.console_input.document(), self.theme)
        editor_layout.addWidget(self.console_input)
        snippet_row = QHBoxLayout()
        self.snippet_combo = QComboBox()
        self.snippet_combo.addItem("Choose a snippet…")
        self.snippet_combo.addItems(ECL_SNIPPETS)
        snippet_row.addWidget(self.snippet_combo, 1)
        snippet_row.addWidget(self._button("Insert snippet", self._insert_snippet))
        editor_layout.addLayout(snippet_row)
        layout.addWidget(editor_card)
        layout.addWidget(self._button("Run in runtime", self._run_console_source, primary=True))

        output_card, output_layout = self._surface_card("Runtime output")
        self.console_output = QPlainTextEdit()
        self.console_output.setReadOnly(True)
        self.console_output.setMinimumHeight(140)
        output_layout.addWidget(self.console_output)
        layout.addWidget(output_card, 1)

    def _build_utilities_page(self) -> None:
        _page, layout = self._new_page("Utilities")
        description = QLabel(
            "Use pure path helpers and common input checks in ECL. These helpers do not read or "
            "write files; file operations remain restricted to the program folder."
        )
        description.setObjectName("mutedLabel")
        description.setWordWrap(True)
        layout.addWidget(description)
        rows = (
            ("path", "name, stem, extension, parent", "Inspect path parts without accessing the filesystem."),
            ("path", "join, normalize", "Build or clean path strings; files.* still enforces the sandbox."),
            ("path", "is_absolute", "Check whether a path string is absolute."),
            ("validate", "is_number, is_integer", "Check finite numeric values, including numeric text."),
            ("validate", "is_text, is_list, is_empty", "Check common ECL value types and emptiness."),
            ("validate", "is_email, is_https_url", "Check formats without accessing the network."),
        )
        card, card_layout = self._surface_card("Safe utility APIs")
        table = QTableWidget(len(rows), 3)
        table.setHorizontalHeaderLabels(("Library", "Functions", "Purpose"))
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        table.verticalHeader().setVisible(False)
        for row, values in enumerate(rows):
            for column, value in enumerate(values):
                table.setItem(row, column, QTableWidgetItem(value))
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        table.setMinimumHeight(240)
        card_layout.addWidget(table)
        layout.addWidget(card)

        example_card, example_layout = self._surface_card("Example")
        self.utility_example = QPlainTextEdit()
        self.utility_example.setReadOnly(True)
        self.utility_example.setPlainText(
            'add lib path\n'
            'add lib validate\n'
            'create variable file_name = path.name("reports/summary.csv")\n'
            'say(file_name)\n'
            'if validate.is_email("hello@example.com"):\n'
            '    say("Email format looks valid")\n'
        )
        self.utility_example.setMinimumHeight(150)
        self.utility_example.setFont(QFont("Consolas", 10))
        example_layout.addWidget(self.utility_example)
        layout.addWidget(example_card)
        layout.addWidget(self._button("Insert example in Console", self._insert_utility_example, primary=True))
        layout.addStretch(1)

    def _insert_snippet(self) -> None:
        snippet = ECL_SNIPPETS.get(self.snippet_combo.currentText())
        if snippet:
            self._append_console_source(snippet)

    def _insert_utility_example(self) -> None:
        self._append_console_source(self.utility_example.toPlainText())

    def _append_console_source(self, source: str) -> None:
        cursor = self.console_input.textCursor()
        existing = self.console_input.toPlainText()
        cursor.movePosition(cursor.MoveOperation.End)
        if existing and not existing.endswith("\n"):
            cursor.insertText("\n")
        cursor.insertText(source)
        self.console_input.setTextCursor(cursor)
        self._show_page("Console")

    def _build_libraries_page(self) -> None:
        _page, layout = self._new_page("Libraries")
        items = (
            ("random", "Random numbers and choice", "number(min, max), choice(list)"),
            ("math", "Mathematical operations", "sqrt, floor, ceil, round, absolute, sin, cos, tan, power, pi"),
            ("time", "Date, time, and bounded sleep", "now, timestamp, sleep(seconds)"),
            ("files", "Sandboxed UTF-8 file access under the script folder", "read, write, exists"),
            ("gui", "Tkinter windows and controls", "window, text, button, input, message"),
            ("network", "Opt-in HTTPS requests and DNS lookups", "get(url), resolve(host)"),
            ("json", "JSON serialization and parsing", "parse(text), stringify(value)"),
            ("text", "String utilities", "upper, lower, trim, length, contains, replace, split, join"),
            ("system", "Read-only system information", "platform, computer_name"),
            ("statistics", "Descriptive numeric statistics", "mean, median, mode, stdev, variance"),
            ("collections", "Common list operations", "unique, sorted, reversed, count, sum, minimum, maximum"),
            ("csv", "CSV text parsing and serialization", "parse(text), stringify(rows)"),
            ("hash", "One-way text digests", "sha256, sha512, sha1, md5"),
            ("base64", "UTF-8 Base64 text conversion", "encode(text), decode(text)"),
            ("datetime", "Local date and time strings", "now(), today()"),
            ("path", "Pure path-string helpers; no filesystem access", "name, stem, extension, parent, join, normalize, is_absolute"),
            ("validate", "Basic type, number, email, and HTTPS URL checks", "is_number, is_integer, is_text, is_list, is_empty, is_email, is_https_url"),
            ("raw", "Opt-in arbitrary Python subprocess; disabled by default", "python(source) — requires Settings permission"),
        )
        card, card_layout = self._surface_card("Built-in libraries")
        table = QTableWidget(len(items), 3)
        table.setHorizontalHeaderLabels(("Library", "Purpose", "Safe API"))
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        table.verticalHeader().setVisible(False)
        for row, values in enumerate(items):
            for column, value in enumerate(values):
                table.setItem(row, column, QTableWidgetItem(value))
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        table.setMinimumHeight(330)
        card_layout.addWidget(table)
        layout.addWidget(card)
        note = QLabel(
            "Built-ins require 'add lib name'. Custom ECL libraries use .ecllib files. "
            "Raw Python is not sandboxed and requires explicit Settings permission."
        )
        note.setObjectName("mutedLabel")
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addWidget(self._button("Open ECL libraries", lambda: self._open_folder(APP_DIR / "libraries")))
        layout.addStretch(1)

    def _build_settings_page(self) -> None:
        _page, layout = self._new_page("Settings")
        appearance, appearance_layout = self._surface_card("Appearance")
        appearance_layout.addWidget(QLabel("Choose the control panel colors and display scale."))
        appearance_row = QHBoxLayout()
        appearance_row.addWidget(QLabel("Color theme"))
        self.theme_combo = QComboBox()
        self.theme_combo.addItems(("dark", "light"))
        self.theme_combo.setCurrentText(self.theme)
        appearance_row.addWidget(self.theme_combo)
        appearance_row.addSpacing(16)
        appearance_row.addWidget(QLabel("Interface scale"))
        self.scale_combo = QComboBox()
        self.scale_combo.addItems(("82%", "88%", "94%", "100%"))
        self.scale_combo.setCurrentText(f"{round(self.ui_scale * 100)}%")
        appearance_row.addWidget(self.scale_combo)
        appearance_row.addStretch(1)
        appearance_layout.addLayout(appearance_row)
        layout.addWidget(appearance)

        behavior, behavior_layout = self._surface_card("Runtime and window behavior")
        behavior_layout.addWidget(QLabel("Tune background monitoring and control-panel startup behavior."))
        refresh_row = QHBoxLayout()
        refresh_row.addWidget(QLabel("Runtime status refresh"))
        self.refresh_combo = QComboBox()
        for interval, label in ((1000, "1 second"), (1500, "1.5 seconds"),
                                (3000, "3 seconds"), (5000, "5 seconds")):
            self.refresh_combo.addItem(label, interval)
        self.refresh_combo.setCurrentIndex(self.refresh_combo.findData(self.refresh_interval_ms))
        refresh_row.addWidget(self.refresh_combo)
        refresh_row.addStretch(1)
        behavior_layout.addLayout(refresh_row)
        self.auto_start_check = QCheckBox("Automatically start runtime when opening the control panel")
        self.auto_start_check.setChecked(self.auto_start_runtime)
        self.close_to_tray_check = QCheckBox("Keep the control panel running in the system tray when closed")
        self.close_to_tray_check.setChecked(self.close_to_tray)
        self.confirm_stop_check = QCheckBox("Ask before stopping the runtime")
        self.confirm_stop_check.setChecked(self.confirm_stop_runtime)
        behavior_layout.addWidget(self.auto_start_check)
        behavior_layout.addWidget(self.close_to_tray_check)
        behavior_layout.addWidget(self.confirm_stop_check)
        layout.addWidget(behavior)

        permissions, permissions_layout = self._surface_card("Runtime permissions")
        permissions_layout.addWidget(QLabel("Network and raw-code access stay off unless explicitly enabled."))
        self.network_check = QCheckBox("Allow restricted HTTPS and DNS access")
        self.network_check.setChecked(bool(self.settings.get("allow_network", False)))
        self.raw_python_check = QCheckBox("Allow ECL to start raw Python subprocesses")
        self.raw_python_check.setChecked(bool(self.settings.get("allow_raw_python", False)))
        permissions_layout.addWidget(self.network_check)
        permissions_layout.addWidget(self.raw_python_check)
        warning = QLabel(
            "Security: raw Python runs with your account permissions. It is not sandboxed; "
            "enable only for scripts you trust."
        )
        warning.setWordWrap(True)
        warning.setStyleSheet("color: #c77d16; padding: 6px;")
        permissions_layout.addWidget(warning)
        layout.addWidget(permissions)

        startup, startup_layout = self._surface_card("Startup")
        self.startup_check = QCheckBox("Start ECL runtime at Windows sign-in")
        self.startup_check.setChecked(bool(self.settings.get("start_with_windows", False)))
        startup_layout.addWidget(QLabel("Start the background runtime when you sign in to Windows."))
        startup_layout.addWidget(self.startup_check)
        layout.addWidget(startup)

        maintenance, maintenance_layout = self._surface_card("Maintenance")
        maintenance_layout.addWidget(self._button("Clear runtime logs", self._clear_logs))
        maintenance_layout.addWidget(self._button("Open ECL data folder", self._open_app_folder))
        maintenance_layout.addWidget(self._button("Reset settings", self._reset_settings))
        layout.addWidget(maintenance)
        layout.addWidget(self._button("Save settings", self._save_settings, primary=True))
        path_label = QLabel(f"Settings are stored per user in {SETTINGS_FILE}")
        path_label.setObjectName("mutedLabel")
        path_label.setWordWrap(True)
        layout.addWidget(path_label)
        layout.addStretch(1)

    def _build_about_page(self) -> None:
        _page, layout = self._new_page("About ECL")
        card, card_layout = self._surface_card()
        branding = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(self.windowIcon().pixmap(72, 72))
        logo.setFixedSize(72, 72)
        branding.addWidget(logo)
        details = QVBoxLayout()
        title = QLabel("English Computer Language")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        version = QLabel(f"Version {VERSION}  ·  Desktop runtime")
        version.setStyleSheet("color: #22a35a; font-weight: 700;")
        description = QLabel(
            "A readable interpreted language with its own lexer, parser, runtime, "
            "and desktop GUI support."
        )
        description.setObjectName("mutedLabel")
        description.setWordWrap(True)
        copyright_notice = QLabel("Copyright. 2025 - 2027 Offline Gaming Studios INC.")
        copyright_notice.setObjectName("copyrightNotice")
        details.addWidget(title)
        details.addWidget(version)
        details.addWidget(description)
        details.addWidget(copyright_notice)
        branding.addLayout(details, 1)
        card_layout.addLayout(branding)
        layout.addWidget(card)
        layout.addWidget(self._button("Open language reference", self.open_documentation))
        layout.addStretch(1)

    def _show_page(self, page: str) -> None:
        if page not in self.page_buttons:
            return
        index = NAVIGATION.index(page)
        self.pages.setCurrentIndex(index)
        for name, button in self.page_buttons.items():
            button.setProperty("active", name == page)
            button.style().unpolish(button)
            button.style().polish(button)

    def _toggle_theme(self) -> None:
        self.theme = "light" if self.theme == "dark" else "dark"
        self.settings["theme"] = self.theme
        try:
            save_settings(self.settings)
        except OSError as exc:
            self.theme = "dark" if self.theme == "light" else "light"
            self.settings["theme"] = self.theme
            QMessageBox.critical(self, "ECL Settings", f"Could not save the theme: {exc}")
            return
        self.theme_combo.setCurrentText(self.theme)
        self._apply_theme()

    def _refresh(self) -> None:
        if self._closed or self._polling:
            return
        self._polling = True
        worker = _RuntimePoll()
        worker.signals.status_ready.connect(self._apply_status)
        worker.signals.failed.connect(self._runtime_unavailable)
        worker.signals.finished.connect(self._poll_finished)
        self._poll_worker = worker
        QThreadPool.globalInstance().start(worker)

    def _poll_finished(self) -> None:
        self._polling = False
        self._poll_worker = None

    def _runtime_unavailable(self, _message: str) -> None:
        if self._closed:
            return
        self.status_badge.setText("RUNTIME STOPPED")
        self.status_badge.setStyleSheet("color: #d65d5d; font-weight: 700;")
        self.sidebar_runtime.setText("●  Stopped")
        self.sidebar_runtime.setStyleSheet("color: #d65d5d;")
        self.metric_labels["Runtime"].setText("Stopped")
        self.metric_labels["Active applications"].setText("0")
        self.metric_labels["CPU usage"].setText("—")
        self.metric_labels["Memory"].setText("—")
        self.uptime_label.setText("Runtime uptime: —")
        self.apps_table.setRowCount(0)
        if self._pending_runtime_actions:
            if self._runtime_start_deadline is not None and time.monotonic() >= self._runtime_start_deadline:
                self._pending_runtime_actions.clear()
                self._runtime_starting = False
                self._runtime_start_deadline = None
                QMessageBox.critical(self, "ECL Runtime", "The ECL runtime did not become available.")
            else:
                if not self._runtime_starting:
                    try:
                        self._launch_runtime_process()
                    except OSError as exc:
                        self._pending_runtime_actions.clear()
                        self._runtime_start_deadline = None
                        QMessageBox.critical(self, "ECL Runtime", f"Could not start runtime: {exc}")
                if self._pending_runtime_actions and not self._closed:
                    QTimer.singleShot(150, self._refresh)

    def _apply_status(self, status: dict[str, Any]) -> None:
        if self._closed:
            return
        self._runtime_starting = False
        self._runtime_start_deadline = None
        self.status_badge.setText("RUNTIME RUNNING")
        self.status_badge.setStyleSheet("color: #22a35a; font-weight: 700;")
        self.sidebar_runtime.setText("●  Running")
        self.sidebar_runtime.setStyleSheet("color: #22a35a;")
        self.metric_labels["Runtime"].setText("Running")
        self.metric_labels["Active applications"].setText(str(status.get("active_applications", 0)))
        cpu = status.get("cpu_percent")
        memory = status.get("memory_mb")
        self.metric_labels["CPU usage"].setText(f"{cpu:.0f}%" if cpu is not None else "n/a")
        self.metric_labels["Memory"].setText(f"{memory:.0f} MB" if memory is not None else "n/a")
        self.uptime_label.setText(f"Runtime uptime: {self._format_duration(status.get('uptime', 0))}")

        logs = status.get("logs", [])
        self.dashboard_logs.setPlainText("\n".join(
            f"{datetime.fromtimestamp(entry['time']):%H:%M:%S}  "
            f"{entry.get('level', 'INFO'):<5}  {entry['message']}"
            for entry in logs[-100:]
        ))
        programs = status.get("programs", [])
        selected_id = self._selected_program()
        self.apps_table.setRowCount(len(programs))
        for row, program in enumerate(programs):
            values = (program["name"], str(program["state"]), program["id"], program.get("path") or "ECL Console")
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, program["id"])
                self.apps_table.setItem(row, column, item)
            if program["id"] == selected_id:
                self.apps_table.selectRow(row)

        output_lines = []
        for entry in logs[-150:]:
            program_id = entry.get("program_id")
            if not program_id:
                continue
            program = next((item for item in programs if item["id"] == program_id), None)
            prefix = f"[{program['name']}] " if program else ""
            output_lines.append(prefix + entry["message"])
        output = "\n".join(output_lines)
        if output != self._last_console_output:
            self.console_output.setPlainText(output)
            self._last_console_output = output
        pending, self._pending_runtime_actions = self._pending_runtime_actions, []
        for action in pending:
            action()

    @staticmethod
    def _format_duration(seconds: float) -> str:
        hours, remainder = divmod(max(0, int(seconds)), 3600)
        minutes, seconds = divmod(remainder, 60)
        return f"{hours:02}:{minutes:02}:{seconds:02}"

    def start_runtime(self) -> None:
        try:
            runtime_request("status")
        except RuntimeError:
            pass
        else:
            QMessageBox.information(self, "ECL Runtime", "The runtime is already running.")
            return
        try:
            self._launch_runtime_process()
        except OSError as exc:
            QMessageBox.critical(self, "ECL Runtime", f"Could not start runtime: {exc}")

    def _launch_runtime_process(self) -> None:
        if getattr(sys, "frozen", False):
            args = [sys.executable, "--runtime"]
        else:
            args = [sys.executable, str(ROOT_DIR / "main.py"), "--runtime"]
        options: dict[str, Any] = {}
        if os.name == "nt":
            options["creationflags"] = subprocess.CREATE_NO_WINDOW
        subprocess.Popen(
            args, cwd=str(APP_DIR), stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=os.name != "nt", **options,
        )
        self._runtime_starting = True
        QTimer.singleShot(250, self._refresh)

    def stop_runtime(self) -> None:
        if not self._confirm_runtime_stop():
            return
        try:
            runtime_request("stop_runtime")
        except RuntimeError as exc:
            QMessageBox.information(self, "ECL Runtime", str(exc))
        self._refresh()

    def restart_runtime(self) -> None:
        if not self._confirm_runtime_stop():
            return
        try:
            runtime_request("stop_runtime")
        except RuntimeError:
            pass
        QTimer.singleShot(600, self.start_runtime)

    def _confirm_runtime_stop(self) -> bool:
        if not self.confirm_stop_runtime:
            return True
        answer = QMessageBox.question(
            self,
            "Stop ECL runtime?",
            "Running ECL applications may be interrupted. Continue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _choose_script(self) -> None:
        path, _selected_filter = QFileDialog.getOpenFileName(
            self, "Run ECL program", "", "ECL programs (*.ecl);;All files (*)"
        )
        self._run_file(path)

    def _choose_python(self) -> None:
        path, _selected_filter = QFileDialog.getOpenFileName(
            self, "Run Python script", "", "Python files (*.py);;All files (*)"
        )
        self._run_file(path)

    def _run_file(self, path: str) -> None:
        if not path:
            return
        self._ensure_runtime(lambda: self._start_file(path))

    def _start_file(self, path: str) -> None:
        try:
            runtime_request("start", path=path)
            self._show_page("Applications")
        except (RuntimeError, OSError) as exc:
            QMessageBox.critical(self, "Could not run program", str(exc))

    def _ensure_runtime(self, action: Callable[[], None]) -> None:
        self._pending_runtime_actions.append(action)
        if self._runtime_start_deadline is None:
            self._runtime_start_deadline = time.monotonic() + 8
        if not self._polling:
            self._refresh()

    def _run_console_source(self) -> None:
        source = self.console_input.toPlainText()
        self._ensure_runtime(lambda: self._start_console_source(source))

    def _start_console_source(self, source: str) -> None:
        try:
            runtime_request("start", source=source, name="Control Panel Console")
        except RuntimeError as exc:
            QMessageBox.critical(self, "ECL Console", str(exc))

    def _selected_program(self) -> str | None:
        row = self.apps_table.currentRow()
        item = self.apps_table.item(row, 0) if row >= 0 else None
        return str(item.data(Qt.ItemDataRole.UserRole)) if item else None

    def _stop_selected(self) -> None:
        self._program_action("stop")

    def _restart_selected(self) -> None:
        self._program_action("restart")

    def _program_action(self, action: str) -> None:
        program_id = self._selected_program()
        if not program_id:
            return
        try:
            runtime_request(action, id=program_id)
            self._refresh()
        except RuntimeError as exc:
            QMessageBox.critical(self, "ECL Applications", str(exc))

    def _toggle_selected_pause(self) -> None:
        program_id = self._selected_program()
        if not program_id:
            return
        try:
            status = runtime_request("status")
            program = next((item for item in status["programs"] if item["id"] == program_id), None)
            if not program:
                return
            action = "resume" if program["state"] == "paused" else "pause"
            if not runtime_request(action, id=program_id):
                QMessageBox.information(self, "ECL Applications", f"Could not {action} this application.")
            self._refresh()
        except RuntimeError as exc:
            QMessageBox.critical(self, "ECL Applications", str(exc))

    def _save_settings(self) -> None:
        values = {
            **self.settings,
            "allow_network": self.network_check.isChecked(),
            "allow_raw_python": self.raw_python_check.isChecked(),
            "start_with_windows": self.startup_check.isChecked(),
            "theme": self.theme_combo.currentText(),
            "ui_scale": int(self.scale_combo.currentText().rstrip("%")) / 100,
            "refresh_interval_ms": int(self.refresh_combo.currentData()),
            "auto_start_runtime": self.auto_start_check.isChecked(),
            "close_to_tray": self.close_to_tray_check.isChecked(),
            "confirm_stop_runtime": self.confirm_stop_check.isChecked(),
        }
        try:
            save_settings(values)
            set_windows_startup(self.startup_check.isChecked())
        except (OSError, RuntimeError) as exc:
            QMessageBox.critical(self, "ECL Settings", f"Could not save settings: {exc}")
            return
        old_appearance = (self.theme, self.ui_scale)
        start_runtime_now = values["auto_start_runtime"] and not self.auto_start_runtime
        self.settings = values
        self.theme = values["theme"]
        self.ui_scale = float(values["ui_scale"])
        self.refresh_interval_ms = values["refresh_interval_ms"]
        self.auto_start_runtime = values["auto_start_runtime"]
        self.close_to_tray = values["close_to_tray"]
        self.confirm_stop_runtime = values["confirm_stop_runtime"]
        self._refresh_timer.setInterval(self.refresh_interval_ms)
        if old_appearance != (self.theme, self.ui_scale):
            self._apply_theme()
        QMessageBox.information(self, "ECL Settings", "Settings saved and applied.")
        if start_runtime_now:
            self._ensure_runtime(lambda: None)

    def _reset_settings(self) -> None:
        answer = QMessageBox.question(
            self,
            "Reset ECL settings",
            "Restore the default theme and turn off network, raw Python, and startup permissions?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        defaults = {
            "allow_network": False,
            "allow_raw_python": False,
            "start_with_windows": False,
            "theme": "dark",
            "ui_scale": 0.94,
            "refresh_interval_ms": 1500,
            "auto_start_runtime": False,
            "close_to_tray": True,
            "confirm_stop_runtime": False,
        }
        try:
            save_settings(defaults)
            set_windows_startup(False)
        except (OSError, RuntimeError) as exc:
            QMessageBox.critical(self, "Reset ECL settings", f"Could not save the defaults: {exc}")
            return
        self.settings = defaults
        self.theme = "dark"
        self.ui_scale = 0.94
        self.theme_combo.setCurrentText("dark")
        self.scale_combo.setCurrentText("94%")
        self.network_check.setChecked(False)
        self.raw_python_check.setChecked(False)
        self.startup_check.setChecked(False)
        self.refresh_combo.setCurrentIndex(self.refresh_combo.findData(1500))
        self.auto_start_check.setChecked(False)
        self.close_to_tray_check.setChecked(True)
        self.confirm_stop_check.setChecked(False)
        self.refresh_interval_ms = 1500
        self.auto_start_runtime = False
        self.close_to_tray = True
        self.confirm_stop_runtime = False
        self._refresh_timer.setInterval(1500)
        self._apply_theme()

    def _clear_logs(self) -> None:
        try:
            count = runtime_request("clear_logs")
            QMessageBox.information(self, "Runtime logs", f"Cleared {count} runtime log entries.")
            self._refresh()
        except RuntimeError as exc:
            QMessageBox.warning(self, "Runtime logs", str(exc))

    def _open_folder(self, path: Path) -> None:
        try:
            path.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                os.startfile(str(path))
            else:
                webbrowser.open(path.as_uri())
        except OSError as exc:
            QMessageBox.critical(self, "ECL folder", f"Could not open the folder: {exc}")

    def _open_app_folder(self) -> None:
        self._open_folder(APP_DIR)

    def open_documentation(self) -> None:
        if DOC_FILE.exists():
            webbrowser.open(DOC_FILE.as_uri())
        else:
            QMessageBox.information(self, "ECL Documentation", "Documentation is not installed.")

    def _install_tray(self) -> None:
        try:
            import pystray
        except ImportError:
            self.setWindowTitle("ECL Control Panel — tray support unavailable")
            return

        actions = (
            ("Open ECL Control Panel", self.show_panel),
            ("Start Runtime", self.start_runtime),
            ("Stop Runtime", self.stop_runtime),
            ("Restart Runtime", self.restart_runtime),
            ("Running Applications", lambda: self.open_page("Applications")),
            ("Open ECL Console", lambda: self.open_page("Console")),
            ("Settings", lambda: self.open_page("Settings")),
            ("Documentation", self.open_documentation),
            ("Exit ECL", self.exit_ecl),
        )

        def tray_action(callback: Callable[[], None]) -> Callable[[Any, Any], None]:
            def invoke(_icon: Any, _item: Any) -> None:
                self._tray_bridge.invoke.emit(callback)
            return invoke

        menu = pystray.Menu(*(
            pystray.MenuItem(
                label,
                tray_action(callback),
            )
            for label, callback in actions
        ))
        self._tray = pystray.Icon("ECL", render_icon(64), "English Computer Language", menu)
        try:
            self._tray.run_detached()
        except (OSError, RuntimeError) as exc:
            self._tray = None
            self.setWindowTitle(f"ECL Control Panel — tray unavailable: {exc}")

    def _invoke_tray_action(self, callback: Callable[[], None]) -> None:
        callback()

    def show_panel(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    def open_page(self, page: str) -> None:
        self.show_panel()
        self._show_page(page)

    def exit_ecl(self) -> None:
        if not self._confirm_runtime_stop():
            return
        self._closed = True
        self._refresh_timer.stop()
        try:
            runtime_request("stop_runtime")
        except RuntimeError:
            pass
        if self._tray:
            self._tray.stop()
        app = QApplication.instance()
        if app:
            app.quit()

    def closeEvent(self, event: Any) -> None:
        if self._tray and self.close_to_tray:
            self.hide()
            event.ignore()
            return
        self._closed = True
        self._refresh_timer.stop()
        event.accept()
        app = QApplication.instance()
        if app:
            app.quit()


def run_control_panel(*, show: bool = True) -> None:
    _enable_windows_dpi_awareness()
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    panel = ECLControlPanel(start_hidden=not show)
    if show:
        panel.show()
    app.exec()


def _enable_windows_dpi_awareness() -> None:
    """Request per-monitor DPI awareness before Qt creates native widgets."""
    if os.name != "nt":
        return
    try:
        import ctypes
        if not ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        try:
            import ctypes
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


if __name__ == "__main__":
    run_control_panel()
