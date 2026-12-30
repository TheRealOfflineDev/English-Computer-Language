"""Lexer, parser, and safe tree-walking interpreter for ECL.

ECL is deliberately interpreted from its own AST. No Python source is generated,
and neither eval() nor exec() is used.
"""
from __future__ import annotations

import datetime as _datetime
import base64 as _base64
import csv as _csv
import difflib as _difflib
import hashlib as _hashlib
import io as _io
import json as _json
import math as _math
import os
import platform
import random as _random
import re
import shutil
import socket
import statistics as _statistics
import subprocess
import sys
import time as _time
import urllib.parse as _urlparse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

VERSION = "0.2.1"


class ECLError(Exception):
    """An ECL error with source context suitable for display to users."""

    def __init__(self, message: str, line: int = 1, source: str = "", solution: str = ""):
        self.message, self.line, self.source, self.solution = message, line, source, solution
        super().__init__(message)

    def __str__(self) -> str:
        result = f"ECL Error:\nLine {self.line}: {self.message}"
        if self.source:
            result += f"\n  {self.source.strip()}"
        if self.solution:
            result += f"\n\nPossible solution:\n{self.solution}"
        return result


@dataclass
class Token:
    kind: str
    value: Any
    position: int


@dataclass
class Expr:
    kind: str
    value: Any = None
    children: list["Expr"] = field(default_factory=list)


@dataclass
class Statement:
    kind: str
    args: Any = None
    body: list["Statement"] = field(default_factory=list)
    otherwise: list["Statement"] = field(default_factory=list)
    line: int = 1
    source: str = ""


_TOKEN_RE = re.compile(
    r'''\s*(?:(\d+(?:\.\d+)?)|("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|'''
    r'''([A-Za-z_][A-Za-z0-9_.]*)|(==|!=|<=|>=|[()+\-*/%<>=,:\[\]]))'''
)


class ExpressionParser:
    """Pratt expression parser for literals, names, calls and operators."""
    PRECEDENCE = {"or": 1, "and": 2, "==": 3, "=": 3, "!=": 3, "<": 3,
                  ">": 3, "<=": 3, ">=": 3, "+": 4, "-": 4,
                  "*": 5, "/": 5, "%": 5}

    def __init__(self, text: str, line: int, source: str):
        self.text, self.line, self.source = text, line, source
        self.tokens = self._lex(text)
        self.index = 0

    def _lex(self, text: str) -> list[Token]:
        result: list[Token] = []
        pos = 0
        while pos < len(text):
            match = _TOKEN_RE.match(text, pos)
            if not match:
                if text[pos:].strip() == "":
                    break
                raise ECLError(f"Unexpected character {text[pos]!r} in expression.", self.line, self.source)
            number, quoted, identifier, operator = match.groups()
            start = pos
            pos = match.end()
            if number:
                result.append(Token("literal", float(number) if "." in number else int(number), start))
            elif quoted:
                try:
                    value = self._decode_string(quoted)
                except (ValueError, UnicodeDecodeError, _json.JSONDecodeError) as exc:
                    raise ECLError("Invalid quoted text.", self.line, self.source) from exc
                result.append(Token("literal", value, start))
            elif identifier:
                lower = identifier.lower()
                if lower in ("true", "false", "nothing", "null"):
                    result.append(Token("literal", {"true": True, "false": False, "nothing": None, "null": None}[lower], start))
                elif lower in ("and", "or", "not"):
                    result.append(Token("operator", lower, start))
                else:
                    result.append(Token("name", identifier, start))
            else:
                result.append(Token("operator", operator, start))
        result.append(Token("end", None, len(text)))
        return result

    @staticmethod
    def _decode_string(quoted: str) -> str:
        if quoted.startswith('"'):
            value = _json.loads(quoted)
            if not isinstance(value, str):
                raise ValueError("Expected text literal")
            return value
        content = quoted[1:-1]
        decoded: list[str] = []
        index = 0
        escapes = {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f",
                   "\\": "\\", "'": "'", '"': '"'}
        while index < len(content):
            char = content[index]
            if char != "\\":
                decoded.append(char)
                index += 1
                continue
            index += 1
            if index >= len(content):
                raise ValueError("Trailing string escape")
            escaped = content[index]
            if escaped == "u":
                codepoint = content[index + 1:index + 5]
                if len(codepoint) != 4:
                    raise ValueError("Invalid unicode escape")
                decoded.append(chr(int(codepoint, 16)))
                index += 5
            elif escaped in escapes:
                decoded.append(escapes[escaped])
                index += 1
            else:
                raise ValueError("Unknown string escape")
        return "".join(decoded)

    def peek(self) -> Token:
        return self.tokens[self.index]

    def take(self) -> Token:
        token = self.peek()
        self.index += 1
        return token

    def parse(self) -> Expr:
        expression = self._expression(0)
        if self.peek().kind != "end":
            raise ECLError(f"Unexpected token {self.peek().value!r}.", self.line, self.source)
        return expression

    def _expression(self, minimum: int) -> Expr:
        token = self.take()
        if token.kind == "literal":
            left = Expr("literal", token.value)
        elif token.kind == "name":
            if self.peek().value == "(":
                self.take()
                args: list[Expr] = []
                if self.peek().value != ")":
                    while True:
                        # ECL's random.number(1 - 10) spelling is a range, not subtraction.
                        if token.value.lower() == "random.number":
                            first = self._expression(6)
                            if self.peek().value == "-":
                                self.take()
                                second = self._expression(0)
                                args.append(Expr("range", children=[first, second]))
                            else:
                                args.append(first)
                        else:
                            args.append(self._expression(0))
                        if self.peek().value != ",":
                            break
                        self.take()
                if self.peek().value != ")":
                    raise ECLError("A function call is missing ')'.", self.line, self.source)
                self.take()
                left = Expr("call", token.value, args)
            else:
                left = Expr("name", token.value)
        elif token.value in ("-", "not"):
            left = Expr("unary", token.value, [self._expression(6)])
        elif token.value == "(":
            left = self._expression(0)
            if self.peek().value != ")":
                raise ECLError("An expression is missing ')'.", self.line, self.source)
            self.take()
        elif token.value == "[":
            elements: list[Expr] = []
            if self.peek().value != "]":
                while True:
                    elements.append(self._expression(0))
                    if self.peek().value != ",":
                        break
                    self.take()
            if self.peek().value != "]":
                raise ECLError("A list is missing ']'.", self.line, self.source)
            self.take()
            left = Expr("list", children=elements)
        else:
            raise ECLError(f"Expected a value, found {token.value!r}.", self.line, self.source)

        while self.peek().kind == "operator":
            op = str(self.peek().value).lower()
            precedence = self.PRECEDENCE.get(op, -1)
            if precedence < minimum:
                break
            self.take()
            right = self._expression(precedence + 1)
            left = Expr("binary", op, [left, right])
        return left


def parse_expression(text: str, line: int = 1, source: str = "") -> Expr:
    # English comparison phrases normalize to ordinary comparison operators.
    normalized = text.strip()
    for phrase, operator in ((" is equal to ", " == "), (" equals ", " == "),
                             (" is greater than or equal to ", " >= "),
                             (" is less than or equal to ", " <= "),
                             (" is greater than ", " > "), (" is less than ", " < ")):
        normalized = re.sub(re.escape(phrase), operator, normalized, flags=re.IGNORECASE)
    return ExpressionParser(normalized, line, source).parse()


class Parser:
    def __init__(self, text: str):
        self.lines = text.splitlines()
        self.index = 0

    @staticmethod
    def _indent(line: str) -> int:
        return len(line) - len(line.lstrip(" \t"))

    def parse(self) -> list[Statement]:
        statements = self._block(0)
        if self.index < len(self.lines):
            line = self.lines[self.index]
            raise ECLError("Unexpected indentation.", self.index + 1, line)
        return statements

    def _skip(self) -> None:
        while self.index < len(self.lines):
            line = self.lines[self.index]
            if not line.strip() or line.lstrip().startswith("#"):
                self.index += 1
            else:
                break

    def _block(self, indent: int) -> list[Statement]:
        result: list[Statement] = []
        while True:
            self._skip()
            if self.index >= len(self.lines):
                break
            raw = self.lines[self.index]
            current_indent = self._indent(raw)
            if current_indent < indent:
                break
            if current_indent > indent:
                raise ECLError("Unexpected indentation; indent blocks consistently.", self.index + 1, raw)
            statement = self._statement(raw.strip(), self.index + 1, raw)
            self.index += 1
            if statement.kind in {"if", "repeat", "while", "function", "window", "event", "gui_button"}:
                if not raw.rstrip().endswith(":"):
                    raise ECLError("This instruction needs ':' at the end of its line.", statement.line, raw)
                self._skip()
                if self.index >= len(self.lines) or self._indent(self.lines[self.index]) <= indent:
                    raise ECLError("Expected an indented instruction block.", statement.line, raw)
                child_indent = self._indent(self.lines[self.index])
                statement.body = self._block(child_indent)
                if statement.kind == "if":
                    cursor = statement
                    while True:
                        self._skip()
                        if self.index >= len(self.lines) or self._indent(self.lines[self.index]) != indent:
                            break
                        next_text = self.lines[self.index].strip()
                        line_no, branch_source = self.index + 1, self.lines[self.index]
                        if next_text == "else:":
                            self.index += 1
                            self._skip()
                            if self.index >= len(self.lines) or self._indent(self.lines[self.index]) <= indent:
                                raise ECLError("Expected an indented else block.", line_no, branch_source)
                            cursor.otherwise = self._block(self._indent(self.lines[self.index]))
                            break
                        if next_text.startswith("else if ") and next_text.endswith(":"):
                            condition_text = next_text[len("else if "):-1]
                        elif next_text.startswith("elif ") and next_text.endswith(":"):
                            condition_text = next_text[len("elif "):-1]
                        else:
                            break
                        self.index += 1
                        self._skip()
                        if self.index >= len(self.lines) or self._indent(self.lines[self.index]) <= indent:
                            raise ECLError("Expected an indented else-if block.", line_no, branch_source)
                        branch = Statement("if", parse_expression(condition_text, line_no, branch_source),
                                            line=line_no, source=branch_source)
                        branch.body = self._block(self._indent(self.lines[self.index]))
                        cursor.otherwise = [branch]
                        cursor = branch
            result.append(statement)
        return result

    def _statement(self, text: str, line: int, source: str) -> Statement:
        def expr(value: str) -> Expr:
            return parse_expression(value, line, source)
        if text.startswith("if ") and text.endswith(":"):
            return Statement("if", expr(text[3:-1]), line=line, source=source)
        if text.startswith("repeat ") and text.endswith(":"):
            amount = text[7:-1].strip()
            if amount.lower().endswith(" times"):
                amount = amount[:-6].strip()
            return Statement("repeat", expr(amount), line=line, source=source)
        if text.startswith("while ") and text.endswith(":"):
            return Statement("while", expr(text[6:-1]), line=line, source=source)
        match = re.fullmatch(r"create function\s+([A-Za-z_]\w*)\s*\((.*?)\)\s*:", text)
        if match:
            params = [item.strip() for item in match.group(2).split(",") if item.strip()]
            return Statement("function", (match.group(1), params), line=line, source=source)
        if text.startswith("create window ") and text.endswith(":"):
            title = expr(text[len("create window "):-1].strip())
            return Statement("window", title, line=line, source=source)
        if text.startswith("when clicked:"):
            return Statement("event", "clicked", line=line, source=source)
        if text.lower() == "add lib" or text.lower().startswith("add lib "):
            name = text[8:].strip().lower()
            if not name:
                raise ECLError("Name a library after 'add lib'.", line, source)
            return Statement("library", name, line=line, source=source)
        if text.lower().startswith("create variable "):
            assignment = text[len("create variable "):]
            return self._assignment("create", assignment, line, source)
        if text.lower().startswith("change "):
            match = re.fullmatch(r"change\s+([A-Za-z_]\w*)\s+to\s+(.+)", text, re.IGNORECASE)
            if not match:
                raise ECLError("Use 'change variable to value'.", line, source)
            return Statement("assign", (match.group(1), expr(match.group(2))), line=line, source=source)
        if text.lower().startswith("delete variable "):
            return Statement("delete", text[len("delete variable "):].strip(), line=line, source=source)
        if text.startswith("ask "):
            match = re.fullmatch(r'ask\s+(.+?)\s+and\s+write output to\s+([A-Za-z_]\w*)', text, re.IGNORECASE)
            if not match:
                raise ECLError("Use: ask \"question\" and write output to variable.", line, source)
            return Statement("input", (expr(match.group(1)), match.group(2)), line=line, source=source)
        match = re.fullmatch(r"(.+?)\s+and\s+write output to\s+([A-Za-z_]\w*)", text, re.IGNORECASE)
        if match and not text.lower().startswith("add "):
            return Statement("assign_result", (expr(match.group(1)), match.group(2)), line=line, source=source)
        if text.lower() == "do nothing":
            return Statement("noop", line=line, source=source)
        if text.lower() == "help":
            return Statement("help", line=line, source=source)
        if text.lower() == "break":
            return Statement("break", line=line, source=source)
        if text.lower() == "continue":
            return Statement("continue", line=line, source=source)
        if text.lower().startswith("return"):
            value = text[6:].strip()
            return Statement("return", expr(value) if value else None, line=line, source=source)
        if text.startswith("say(") and text.endswith(")"):
            return Statement("say", expr(text[4:-1]), line=line, source=source)
        if text.lower().startswith("write ") and " to output" in text.lower():
            value = re.sub(r"\s+to\s+output\s*$", "", text[6:], flags=re.IGNORECASE)
            return Statement("say", expr(value), line=line, source=source)
        if text.lower().startswith("print "):
            return Statement("say", expr(text[6:]), line=line, source=source)
        if text.lower() == "show window":
            return Statement("show_window", line=line, source=source)
        if text.lower().startswith("size "):
            size = re.fullmatch(r"size\s+(\d+)\s*x\s*(\d+)", text, re.IGNORECASE)
            if not size:
                raise ECLError("Use 'size width x height'.", line, source)
            return Statement("gui_size", (int(size.group(1)), int(size.group(2))), line=line, source=source)
        if text.lower().startswith("background "):
            color = text[len("background "):].strip()
            color_expr = Expr("literal", color) if re.fullmatch(r"[A-Za-z][A-Za-z0-9#]*", color) else expr(color)
            return Statement("gui_background", color_expr, line=line, source=source)
        if text.lower().startswith("add text "):
            return Statement("gui_text", expr(text[len("add text "):]), line=line, source=source)
        match = re.fullmatch(r"add button\s+(.+?)(?:\s*:\s*)?", text)
        if match:
            return Statement("gui_button", expr(match.group(1)), line=line, source=source)
        match = re.fullmatch(r"add input\s+(.+?)\s+and\s+write output to\s+([A-Za-z_]\w*)", text, re.IGNORECASE)
        if match:
            return Statement("gui_input", (expr(match.group(1)), match.group(2)), line=line, source=source)
        match = re.fullmatch(r"add checkbox\s+(.+?)\s+and\s+write output to\s+([A-Za-z_]\w*)", text, re.IGNORECASE)
        if match:
            return Statement("gui_checkbox", (expr(match.group(1)), match.group(2)), line=line, source=source)
        match = re.fullmatch(r"add dropdown\s+(.+?)\s+and\s+write output to\s+([A-Za-z_]\w*)", text, re.IGNORECASE)
        if match:
            return Statement("gui_dropdown", (expr(match.group(1)), match.group(2)), line=line, source=source)
        if text.lower().startswith("add image "):
            return Statement("gui_image", expr(text[len("add image "):]), line=line, source=source)
        if text.lower().startswith("layout "):
            direction = text[7:].strip().lower()
            if direction not in {"horizontal", "vertical"}:
                raise ECLError("Layout must be 'horizontal' or 'vertical'.", line, source)
            return Statement("gui_layout", direction, line=line, source=source)
        if text.lower().startswith("resizable "):
            value = text[10:].strip().lower()
            if value not in {"true", "false"}:
                raise ECLError("Use 'resizable true' or 'resizable false'.", line, source)
            return Statement("gui_resizable", value == "true", line=line, source=source)
        match = re.fullmatch(r"([A-Za-z_]\w*)\s*=\s*(.+)", text)
        if match:
            return Statement("assign", (match.group(1), expr(match.group(2))), line=line, source=source)
        if text.lower().startswith("run "):
            return Statement("expression", expr(text[4:]), line=line, source=source)
        return Statement("expression", expr(text), line=line, source=source)

    def _assignment(self, kind: str, content: str, line: int, source: str) -> Statement:
        match = re.fullmatch(r"([A-Za-z_]\w*)\s*=\s*(.+)", content)
        if not match:
            raise ECLError("Use 'create variable name = value'.", line, source)
        return Statement(kind, (match.group(1), parse_expression(match.group(2), line, source)), line=line, source=source)


@dataclass
class FunctionValue:
    parameters: list[str]
    body: list[Statement]
    line: int
    source: str


class _Break(Exception):
    pass


class _Continue(Exception):
    pass


class _Return(Exception):
    def __init__(self, value: Any):
        self.value = value


class ECLInterpreter:
    """Execute parsed ECL with a restricted, explicit host API."""
    LIBRARY_NAMES = {"random", "math", "time", "files", "gui", "network", "json", "text", "system",
                     "statistics", "collections", "csv", "hash", "base64", "datetime", "raw", "path",
                     "validate"}
    LIBRARY_APIS = {
        "random": ("number", "choice"),
        "math": ("sqrt", "floor", "ceil", "round", "absolute", "sin", "cos", "tan", "power", "pi"),
        "time": ("now", "timestamp", "sleep"),
        "files": ("read", "write", "exists"),
        "gui": ("message",),
        "network": ("get", "resolve"),
        "json": ("parse", "stringify"),
        "text": ("upper", "lower", "trim", "length", "contains", "replace", "split", "join"),
        "system": ("platform", "computer_name"),
        "statistics": ("mean", "median", "mode", "stdev", "variance"),
        "collections": ("unique", "sorted", "reversed", "count", "sum", "minimum", "maximum"),
        "csv": ("parse", "stringify"),
        "hash": ("sha256", "sha512", "sha1", "md5"),
        "base64": ("encode", "decode"),
        "datetime": ("now", "today"),
        "raw": ("python",),
        "path": ("name", "stem", "extension", "parent", "join", "normalize", "is_absolute"),
        "validate": ("is_number", "is_integer", "is_text", "is_list", "is_email", "is_https_url", "is_empty"),
    }

    def __init__(self, *, output: Callable[[str], None] = print,
                 input_func: Callable[[str], str] = input, file_root: str | Path | None = None,
                 allow_network: bool = False, stop_event: Any = None, pause_event: Any = None,
                 allow_raw_python: bool = False, libraries_root: str | Path | None = None):
        self.output = output
        self.input_func = input_func
        self.file_root = Path(file_root or Path.cwd()).resolve()
        self.allow_network = allow_network
        self.allow_raw_python = allow_raw_python
        self.libraries_root = Path(libraries_root or Path(__file__).resolve().with_name("libraries")).resolve()
        self.user_libraries_root = Path(os.environ.get("APPDATA", Path.home() / ".config")) / "ECL" / "libraries"
        self.stop_event = stop_event
        self.pause_event = pause_event
        self.variables: dict[str, Any] = {}
        self.functions: dict[str, FunctionValue] = {}
        self.libraries: set[str] = set()
        self.steps = 0
        self.max_steps = 1_000_000
        self._scopes: list[dict[str, Any]] = []
        self._window: Any = None
        self._window_widgets: list[Any] = []
        self._pending_button: Any = None
        self._event_functions: list[Callable[[], None]] = []
        self._layout = "vertical"
        self._images: list[Any] = []
        self._library_handlers: dict[str, Callable[[str, list[Any], Statement], Any]] = {
            "random": self._random_library, "math": self._math_library,
            "time": self._time_library, "files": self._files_library,
            "gui": self._gui_library, "network": self._network_library,
            "json": self._json_library, "text": self._text_library,
            "system": self._system_library, "statistics": self._statistics_library,
            "collections": self._collections_library, "csv": self._csv_library,
            "hash": self._hash_library, "base64": self._base64_library,
            "datetime": self._datetime_library, "raw": self._raw_library,
            "path": self._path_library, "validate": self._validate_library,
        }

    def run(self, source: str) -> None:
        try:
            tree = Parser(source).parse()
            self.execute(tree)
        except ECLError:
            raise
        except Exception as exc:
            raise ECLError(f"Runtime operation failed: {exc}", 1, solution="Check the operation and its input values.") from exc

    def execute(self, statements: list[Statement]) -> None:
        for statement in statements:
            self._tick(statement)
            try:
                self._execute_statement(statement)
            except (_Break, _Continue, _Return):
                raise
            except ECLError:
                raise
            except Exception as exc:
                raise ECLError(str(exc), statement.line, statement.source) from exc

    def _tick(self, statement: Statement) -> None:
        if self.pause_event is not None:
            while self.pause_event.is_set():
                if self.stop_event is not None and self.stop_event.is_set():
                    raise ECLError("Program was stopped by the runtime.", statement.line, statement.source)
                _time.sleep(0.05)
        self.steps += 1
        if self.steps > self.max_steps:
            raise ECLError("Program exceeded its instruction limit.", statement.line, statement.source,
                           "Use a condition that eventually ends loops.")
        if self.stop_event is not None and self.stop_event.is_set():
            raise ECLError("Program was stopped by the runtime.", statement.line, statement.source)

    def _execute_statement(self, s: Statement) -> None:
        if s.kind == "library":
            if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", s.args):
                raise ECLError("Library names must use lowercase letters, numbers, and underscores.", s.line, s.source)
            if s.args == "raw" and not self.allow_raw_python:
                raise ECLError("Raw Python is disabled by runtime policy.", s.line, s.source,
                               "Enable 'Allow raw Python' in ECL Settings. Only enable it for code you trust.")
            if s.args not in self.LIBRARY_NAMES:
                self._load_custom_library(s.args, s)
            else:
                self.libraries.add(s.args)
        elif s.kind in {"create", "assign"}:
            name, value = s.args
            if s.kind == "assign" and not self._has_variable(name):
                raise self._undefined(name, s)
            self._set_variable(name, self._evaluate(value, s))
        elif s.kind == "assign_result":
            expression, name = s.args
            self._set_variable(name, self._evaluate(expression, s))
        elif s.kind == "delete":
            if not self._has_variable(s.args):
                raise self._undefined(s.args, s)
            self._delete_variable(s.args)
        elif s.kind == "input":
            prompt, name = s.args
            value = self._coerce_input(self.input_func(str(self._evaluate(prompt, s))))
            self._set_variable(name, value)
        elif s.kind == "say":
            self.output(str(self._evaluate(s.args, s)))
        elif s.kind == "expression":
            self._evaluate(s.args, s)
        elif s.kind == "noop":
            return
        elif s.kind == "help":
            self.output("ECL instructions: create/change/delete variable, say/print, ask, if/else if/else, repeat, while, create function, run, add lib, break, continue.\n"
                        "Use 'add lib name' before calling a standard library. See the ECL language reference for details.")
        elif s.kind == "break":
            raise _Break()
        elif s.kind == "continue":
            raise _Continue()
        elif s.kind == "return":
            raise _Return(self._evaluate(s.args, s) if s.args else None)
        elif s.kind == "if":
            self.execute(s.body if self._truth(self._evaluate(s.args, s)) else s.otherwise)
        elif s.kind == "repeat":
            count = self._evaluate(s.args, s)
            if not isinstance(count, (int, float)) or count < 0 or count > 100_000:
                raise ECLError("Repeat count must be between 0 and 100000.", s.line, s.source)
            for _ in range(int(count)):
                try:
                    self.execute(s.body)
                except _Continue:
                    continue
                except _Break:
                    break
        elif s.kind == "while":
            iterations = 0
            while self._truth(self._evaluate(s.args, s)):
                iterations += 1
                if iterations > 100_000:
                    raise ECLError("While loop exceeded 100000 iterations.", s.line, s.source)
                try:
                    self.execute(s.body)
                except _Continue:
                    continue
                except _Break:
                    break
        elif s.kind == "function":
            name, params = s.args
            if len(set(params)) != len(params):
                raise ECLError("Function parameter names must be unique.", s.line, s.source)
            self.functions[name] = FunctionValue(params, s.body, s.line, s.source)
        elif s.kind == "window":
            self._require_library("gui", s)
            self._create_window(str(self._evaluate(s.args, s)), s)
            self.execute(s.body)
        elif s.kind == "event":
            if self._pending_button is None:
                raise ECLError("'when clicked' must be inside an 'add button' block.", s.line, s.source)
            callback_body = s.body
            self._pending_button.configure(command=lambda body=callback_body: self._run_gui_callback(body))
            self._pending_button = None
        elif s.kind == "show_window":
            self._require_library("gui", s)
            if self._window is None:
                raise ECLError("There is no window to show.", s.line, s.source)
            self._window.mainloop()
        elif s.kind == "gui_size":
            self._require_library("gui", s)
            self._require_window(s)
            self._window.geometry(f"{s.args[0]}x{s.args[1]}")
        elif s.kind == "gui_resizable":
            self._require_library("gui", s)
            self._require_window(s)
            self._window.resizable(s.args, s.args)
        elif s.kind == "gui_layout":
            self._require_library("gui", s)
            self._require_window(s)
            self._layout = s.args
        elif s.kind == "gui_background":
            self._require_library("gui", s)
            self._require_window(s)
            color = str(self._evaluate(s.args, s))
            self._window.configure(bg=color)
        elif s.kind == "gui_text":
            self._require_library("gui", s)
            self._require_window(s)
            self._tk().Label(self._window, text=str(self._evaluate(s.args, s)), bg=self._window["bg"]).pack(**self._pack_options())
        elif s.kind == "gui_button":
            self._require_library("gui", s)
            self._require_window(s)
            if self._pending_button is not None:
                raise ECLError("A button is missing its 'when clicked' event block.", s.line, s.source)
            self._pending_button = self._tk().Button(self._window, text=str(self._evaluate(s.args, s)))
            self._pending_button.pack(**self._pack_options())
            self.execute(s.body)
        elif s.kind == "gui_input":
            self._require_library("gui", s)
            self._require_window(s)
            prompt, name = s.args
            tk = self._tk()
            tk.Label(self._window, text=str(self._evaluate(prompt, s))).pack(padx=8, pady=(8, 2))
            entry = tk.Entry(self._window)
            entry.pack(**self._pack_options())
            self._set_variable(name, "")
            entry.bind("<FocusOut>", lambda _event, e=entry, n=name: self._set_variable(n, e.get()))
            entry.bind("<Return>", lambda _event, e=entry, n=name: self._set_variable(n, e.get()))
        elif s.kind == "gui_checkbox":
            self._require_library("gui", s)
            self._require_window(s)
            label, name = s.args
            tk = self._tk()
            value = tk.BooleanVar(value=False)
            self._set_variable(name, False)
            value.trace_add("write", lambda *_args, var=value, key=name: self._set_variable(key, bool(var.get())))
            tk.Checkbutton(self._window, text=str(self._evaluate(label, s)), variable=value,
                           bg=self._window["bg"]).pack(**self._pack_options())
        elif s.kind == "gui_dropdown":
            self._require_library("gui", s)
            self._require_window(s)
            choices_expr, name = s.args
            choices = self._evaluate(choices_expr, s)
            if not isinstance(choices, list) or not choices:
                raise ECLError("Dropdown options must be a non-empty list.", s.line, s.source)
            tk = self._tk()
            combo = tk.ttk.Combobox(self._window, values=[str(value) for value in choices], state="readonly")
            combo.current(0)
            self._set_variable(name, choices[0])
            combo.bind("<<ComboboxSelected>>", lambda _event, widget=combo, key=name: self._set_variable(key, widget.get()))
            combo.pack(**self._pack_options())
        elif s.kind == "gui_image":
            self._require_library("gui", s)
            self._require_window(s)
            image_path = self._safe_path(str(self._evaluate(s.args, s)), s)
            try:
                image = self._tk().PhotoImage(file=str(image_path))
            except Exception as exc:
                raise ECLError(f"Could not load image: {exc}.", s.line, s.source) from exc
            self._images.append(image)
            self._tk().Label(self._window, image=image, bg=self._window["bg"]).pack(**self._pack_options())
        else:
            raise ECLError(f"Unsupported instruction '{s.kind}'.", s.line, s.source)

    def _evaluate(self, expr: Expr, statement: Statement) -> Any:
        if expr.kind == "literal":
            return expr.value
        if expr.kind == "range":
            low, high = (self._evaluate(item, statement) for item in expr.children)
            return (low, high)
        if expr.kind == "list":
            return [self._evaluate(item, statement) for item in expr.children]
        if expr.kind == "name":
            if self._has_variable(expr.value):
                return self._get_variable(expr.value)
            if expr.value in ("output",):
                return None
            raise self._undefined(expr.value, statement)
        if expr.kind == "unary":
            value = self._evaluate(expr.children[0], statement)
            if expr.value == "not":
                return not self._truth(value)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return -value
            raise ECLError("The minus sign can only be used with a number.", statement.line, statement.source)
        if expr.kind == "binary":
            op = expr.value
            left = self._evaluate(expr.children[0], statement)
            if op == "and":
                return self._truth(left) and self._truth(self._evaluate(expr.children[1], statement))
            if op == "or":
                return self._truth(left) or self._truth(self._evaluate(expr.children[1], statement))
            right = self._evaluate(expr.children[1], statement)
            try:
                if op == "+":
                    if isinstance(left, str) or isinstance(right, str): return str(left) + str(right)
                    return left + right
                if op == "-": return left - right
                if op == "*": return left * right
                if op == "/": return left / right
                if op == "%": return left % right
                if op in ("=", "=="): return left == right
                if op == "!=": return left != right
                if op == "<": return left < right
                if op == ">": return left > right
                if op == "<=": return left <= right
                if op == ">=": return left >= right
            except (TypeError, ValueError, ZeroDivisionError) as exc:
                raise ECLError(f"Invalid operation '{op}': {exc}.", statement.line, statement.source) from exc
        if expr.kind == "call":
            args = [self._evaluate(arg, statement) for arg in expr.children]
            return self._call(expr.value, args, statement)
        raise ECLError("Could not evaluate this expression.", statement.line, statement.source)

    def _call(self, name: str, args: list[Any], s: Statement) -> Any:
        if name in self.functions:
            function = self.functions[name]
            if len(args) != len(function.parameters):
                raise ECLError(f"Function '{name}' expects {len(function.parameters)} argument(s), received {len(args)}.", s.line, s.source)
            local = dict(zip(function.parameters, args))
            self._scopes.append(local)
            try:
                self.execute(function.body)
            except _Return as returned:
                return returned.value
            finally:
                self._scopes.pop()
            return None
        if name == "say":
            self._check_arity(name, args, 1, s)
            self.output(str(args[0])); return None
        if "." not in name:
            raise ECLError(f"Function '{name}' was not found.", s.line, s.source,
                           "Create the function first or use a function from an added library.")
        library, method = name.split(".", 1)
        self._require_library(library, s)
        if name in self.functions:
            function = self.functions[name]
            if len(args) != len(function.parameters):
                raise ECLError(f"Function '{name}' expects {len(function.parameters)} argument(s), received {len(args)}.", s.line, s.source)
            self._scopes.append(dict(zip(function.parameters, args)))
            try:
                self.execute(function.body)
            except _Return as returned:
                return returned.value
            finally:
                self._scopes.pop()
            return None
        try:
            return self._library_call(library, method, args, s)
        except ECLError:
            raise
        except Exception as exc:
            raise ECLError(f"{library}.{method} failed: {exc}.", s.line, s.source) from exc

    @staticmethod
    def _check_arity(name: str, args: list[Any], count: int, s: Statement) -> None:
        if len(args) != count:
            raise ECLError(f"'{name}' expects {count} argument(s), received {len(args)}.", s.line, s.source)

    def _library_call(self, library: str, method: str, args: list[Any], s: Statement) -> Any:
        handler = self._library_handlers.get(library)
        if handler is None:
            raise ECLError(f"Library '{library}' has no registered safe API.", s.line, s.source)
        return handler(method, args, s)

    def _unknown_library_method(self, library: str, method: str, s: Statement) -> None:
        suggestion = _difflib.get_close_matches(
            method, self.LIBRARY_APIS.get(library, ()), n=1, cutoff=0.6
        )
        solution = (
            f"Did you mean '{library}.{suggestion[0]}'?"
            if suggestion else f"Check the {library} API names in the language reference."
        )
        raise ECLError(
            f"'{library}.{method}' is not an available safe library function.",
            s.line, s.source, solution,
        )

    def _random_library(self, method: str, args: list[Any], s: Statement) -> Any:
        if method == "number":
            if len(args) == 1 and isinstance(args[0], tuple): args = list(args[0])
            if len(args) == 1: return _random.random() * args[0]
            self._check_arity("random.number", args, 2, s)
            return _random.randint(int(args[0]), int(args[1]))
        if method == "choice":
            self._check_arity("random.choice", args, 1, s)
            if not args[0]: raise ECLError("random.choice needs a non-empty list.", s.line, s.source)
            return _random.choice(args[0])
        self._unknown_library_method("random", method, s)

    def _math_library(self, method: str, args: list[Any], s: Statement) -> Any:
        functions = {"sqrt": _math.sqrt, "floor": _math.floor, "ceil": _math.ceil,
                     "round": round, "absolute": abs, "sin": _math.sin, "cos": _math.cos,
                     "tan": _math.tan, "power": pow}
        if method == "pi":
            self._check_arity("math.pi", args, 0, s)
            return _math.pi
        if method in functions:
            expected = 2 if method == "power" else 1
            self._check_arity(f"math.{method}", args, expected, s)
            return functions[method](*args)
        self._unknown_library_method("math", method, s)

    def _time_library(self, method: str, args: list[Any], s: Statement) -> Any:
        if method == "now":
            self._check_arity("time.now", args, 0, s)
            return _datetime.datetime.now().isoformat(timespec="seconds")
        if method == "timestamp":
            self._check_arity("time.timestamp", args, 0, s)
            return _time.time()
        if method == "sleep":
            self._check_arity("time.sleep", args, 1, s)
            if args[0] < 0 or args[0] > 60:
                raise ECLError("Sleep duration must be between 0 and 60 seconds.", s.line, s.source)
            self._interruptible_sleep(float(args[0]), s)
            return None
        self._unknown_library_method("time", method, s)

    def _interruptible_sleep(self, duration: float, statement: Statement) -> None:
        remaining = duration
        while remaining > 0:
            self._tick(statement)
            interval = min(remaining, 0.05)
            started = _time.monotonic()
            if self.stop_event is not None:
                self.stop_event.wait(interval)
            else:
                _time.sleep(interval)
            remaining -= min(interval, _time.monotonic() - started)

    def _files_library(self, method: str, args: list[Any], s: Statement) -> Any:
        if method not in {"read", "write", "exists"}:
            self._unknown_library_method("files", method, s)
        required = 2 if method == "write" else 1
        self._check_arity(f"files.{method}", args, required, s)
        path = self._safe_path(str(args[0]), s)
        if method == "read": return path.read_text(encoding="utf-8")
        if method == "exists": return path.exists()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(args[1]), encoding="utf-8")
        return None

    def _path_library(self, method: str, args: list[Any], s: Statement) -> Any:
        if method not in self.LIBRARY_APIS["path"]:
            self._unknown_library_method("path", method, s)
        if method == "join":
            if len(args) < 2 or len(args) > 32:
                raise ECLError("path.join expects between 2 and 32 path parts.", s.line, s.source)
            return os.path.normpath(os.path.join(*(str(part) for part in args)))
        self._check_arity(f"path.{method}", args, 1, s)
        value = str(args[0])
        path = Path(value)
        if method == "name":
            return path.name
        if method == "stem":
            return path.stem
        if method == "extension":
            return path.suffix
        if method == "parent":
            return str(path.parent)
        if method == "normalize":
            return os.path.normpath(value)
        return path.is_absolute()

    def _validate_library(self, method: str, args: list[Any], s: Statement) -> Any:
        if method not in self.LIBRARY_APIS["validate"]:
            self._unknown_library_method("validate", method, s)
        self._check_arity(f"validate.{method}", args, 1, s)
        value = args[0]
        if method == "is_text":
            return isinstance(value, str)
        if method == "is_list":
            return isinstance(value, (list, tuple))
        if method == "is_empty":
            return value is None or isinstance(value, (str, list, tuple, dict)) and not value
        if method == "is_email":
            return isinstance(value, str) and len(value) <= 254 and bool(
                re.fullmatch(
                    r"[^@\s]+@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}",
                    value,
                )
            )
        if method == "is_https_url":
            if not isinstance(value, str) or len(value) > 2048:
                return False
            try:
                parsed = _urlparse.urlsplit(value)
                return (
                    parsed.scheme.lower() == "https"
                    and bool(parsed.hostname)
                    and parsed.username is None
                    and parsed.password is None
                    and (parsed.port is None or 1 <= parsed.port <= 65535)
                )
            except ValueError:
                return False
        if isinstance(value, bool):
            return False
        if isinstance(value, (int, float)):
            numeric_value = float(value)
        elif isinstance(value, str) and len(value) <= 128:
            try:
                numeric_value = float(value.strip())
            except ValueError:
                return False
        else:
            return False
        if not _math.isfinite(numeric_value):
            return False
        return True if method == "is_number" else numeric_value.is_integer()

    def _json_library(self, method: str, args: list[Any], s: Statement) -> Any:
        if method == "parse":
            self._check_arity("json.parse", args, 1, s)
            return _json.loads(args[0])
        if method == "stringify":
            self._check_arity("json.stringify", args, 1, s)
            return _json.dumps(args[0], ensure_ascii=False)
        self._unknown_library_method("json", method, s)

    def _text_library(self, method: str, args: list[Any], s: Statement) -> Any:
        expected = {"contains": 2, "replace": 3, "split": 2, "join": 2}.get(method, 1)
        if method not in {"upper", "lower", "trim", "length", "contains", "replace", "split", "join"}:
            self._unknown_library_method("text", method, s)
        self._check_arity(f"text.{method}", args, expected, s)
        if method == "upper": return str(args[0]).upper()
        if method == "lower": return str(args[0]).lower()
        if method == "trim": return str(args[0]).strip()
        if method == "length": return len(args[0])
        if method == "contains": return str(args[1]) in str(args[0])
        if method == "replace": return str(args[0]).replace(str(args[1]), str(args[2]))
        if method == "split": return str(args[0]).split(str(args[1]))
        return str(args[1]).join(map(str, args[0]))

    def _system_library(self, method: str, args: list[Any], s: Statement) -> Any:
        if method == "platform":
            self._check_arity("system.platform", args, 0, s)
            return platform.platform()
        if method == "computer_name":
            self._check_arity("system.computer_name", args, 0, s)
            return platform.node()
        self._unknown_library_method("system", method, s)

    def _network_library(self, method: str, args: list[Any], s: Statement) -> Any:
        if method == "get":
            self._check_arity("network.get", args, 1, s)
            if not self.allow_network:
                raise ECLError("Network access is disabled by runtime policy.", s.line, s.source,
                               "Enable network access only for scripts you trust.")
            url = str(args[0])
            if not url.startswith("https://"):
                raise ECLError("Only HTTPS network requests are allowed.", s.line, s.source)
            request = urllib.request.Request(url, headers={"User-Agent": "ECL/" + VERSION})
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.read(1_000_000).decode("utf-8", errors="replace")
        if method == "resolve":
            self._check_arity("network.resolve", args, 1, s)
            if not self.allow_network:
                raise ECLError("Network access is disabled by runtime policy.", s.line, s.source)
            return socket.gethostbyname(str(args[0]))
        self._unknown_library_method("network", method, s)

    def _gui_library(self, method: str, args: list[Any], s: Statement) -> Any:
        if method == "message":
            self._check_arity("gui.message", args, 1, s)
            self._tk().messagebox.showinfo("ECL", str(args[0]))
            return None
        self._unknown_library_method("gui", method, s)

    def _statistics_library(self, method: str, args: list[Any], s: Statement) -> Any:
        functions = {"mean": _statistics.mean, "median": _statistics.median,
                     "mode": _statistics.mode, "stdev": _statistics.stdev,
                     "variance": _statistics.variance}
        if method not in functions:
            self._unknown_library_method("statistics", method, s)
        self._check_arity(f"statistics.{method}", args, 1, s)
        if not isinstance(args[0], (list, tuple)):
            raise ECLError(f"statistics.{method} expects a list of numbers.", s.line, s.source)
        return functions[method](args[0])

    def _collections_library(self, method: str, args: list[Any], s: Statement) -> Any:
        if method in {"unique", "sorted", "reversed", "sum", "minimum", "maximum"}:
            self._check_arity(f"collections.{method}", args, 1, s)
            values = args[0]
            if not isinstance(values, (list, tuple, str)):
                raise ECLError(f"collections.{method} expects a list or text.", s.line, s.source)
            if method == "unique": return list(dict.fromkeys(values))
            if method == "sorted": return sorted(values)
            if method == "reversed": return list(reversed(values))
            if method == "sum": return sum(values)
            if method == "minimum": return min(values)
            if method == "maximum": return max(values)
        if method == "count":
            self._check_arity("collections.count", args, 2, s)
            return args[0].count(args[1])
        self._unknown_library_method("collections", method, s)

    def _csv_library(self, method: str, args: list[Any], s: Statement) -> Any:
        if method == "parse":
            self._check_arity("csv.parse", args, 1, s)
            if len(str(args[0])) > 1_000_000:
                raise ECLError("CSV input cannot exceed 1 MB.", s.line, s.source)
            return list(_csv.reader(_io.StringIO(str(args[0]))))
        if method == "stringify":
            self._check_arity("csv.stringify", args, 1, s)
            if not isinstance(args[0], (list, tuple)):
                raise ECLError("csv.stringify expects a list of rows.", s.line, s.source)
            output = _io.StringIO()
            writer = _csv.writer(output, lineterminator="\n")
            for row in args[0]:
                if not isinstance(row, (list, tuple)):
                    raise ECLError("Every CSV row must be a list.", s.line, s.source)
                writer.writerow(row)
            return output.getvalue()
        self._unknown_library_method("csv", method, s)

    def _hash_library(self, method: str, args: list[Any], s: Statement) -> Any:
        algorithms = {"sha256": _hashlib.sha256, "sha512": _hashlib.sha512,
                      "sha1": _hashlib.sha1, "md5": _hashlib.md5}
        if method not in algorithms:
            self._unknown_library_method("hash", method, s)
        self._check_arity(f"hash.{method}", args, 1, s)
        return algorithms[method](str(args[0]).encode("utf-8")).hexdigest()

    def _base64_library(self, method: str, args: list[Any], s: Statement) -> Any:
        if method == "encode":
            self._check_arity("base64.encode", args, 1, s)
            return _base64.b64encode(str(args[0]).encode("utf-8")).decode("ascii")
        if method == "decode":
            self._check_arity("base64.decode", args, 1, s)
            try:
                return _base64.b64decode(str(args[0]), validate=True).decode("utf-8")
            except (ValueError, UnicodeDecodeError) as exc:
                raise ECLError(f"Invalid Base64 UTF-8 text: {exc}.", s.line, s.source) from exc
        self._unknown_library_method("base64", method, s)

    def _datetime_library(self, method: str, args: list[Any], s: Statement) -> Any:
        if method == "now":
            self._check_arity("datetime.now", args, 0, s)
            return _datetime.datetime.now().isoformat(timespec="seconds")
        if method == "today":
            self._check_arity("datetime.today", args, 0, s)
            return _datetime.date.today().isoformat()
        self._unknown_library_method("datetime", method, s)

    def _raw_library(self, method: str, args: list[Any], s: Statement) -> Any:
        if not self.allow_raw_python or "raw" not in self.libraries:
            raise ECLError("Raw Python requires the raw library and explicit runtime permission.", s.line, s.source)
        if method != "python":
            self._unknown_library_method("raw", method, s)
        self._check_arity("raw.python", args, 1, s)
        code = str(args[0])
        if len(code) > 100_000:
            raise ECLError("Raw Python source cannot exceed 100 KB.", s.line, s.source)
        if getattr(sys, "frozen", False):
            python = shutil.which("python.exe") or shutil.which("python3.exe") or shutil.which("python")
            launcher = shutil.which("py.exe") or shutil.which("py")
            if python:
                command = [python, "-I", "-c", code]
            elif launcher:
                command = [launcher, "-3", "-I", "-c", code]
            else:
                raise ECLError("Raw Python requires a Python installation available on PATH.", s.line, s.source)
        else:
            command = [sys.executable, "-I", "-c", code]
        try:
            result = subprocess.run(command, cwd=self.file_root,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                                    timeout=5, check=False)
        except subprocess.TimeoutExpired as exc:
            raise ECLError("Raw Python exceeded its 5 second time limit.", s.line, s.source) from exc
        except OSError as exc:
            raise ECLError(f"Could not start raw Python: {exc}.", s.line, s.source) from exc
        output = (result.stdout + result.stderr)[:1_000_000]
        if result.returncode:
            raise ECLError(f"Raw Python exited with code {result.returncode}: {output.strip()}", s.line, s.source)
        return output.rstrip("\r\n")

    def _load_custom_library(self, name: str, statement: Statement) -> None:
        candidates = (self.libraries_root / f"{name}.ecllib", self.user_libraries_root / f"{name}.ecllib")
        library_path = next((path for path in candidates if path.is_file()), None)
        if library_path is None:
            suggestion = _difflib.get_close_matches(name, sorted(self.LIBRARY_NAMES), n=1, cutoff=0.6)
            hint = f" Did you mean 'add lib {suggestion[0]}'?" if suggestion else ""
            raise ECLError(f"Library '{name}' was not found.", statement.line, statement.source,
                           f"{hint} Add it to the standard libraries or create libraries/{name}.ecllib.")
        try:
            tree = Parser(library_path.read_text(encoding="utf-8")).parse()
        except OSError as exc:
            raise ECLError(f"Could not read library '{name}': {exc}.", statement.line, statement.source) from exc
        declarations = [node for node in tree if node.kind in {"function", "library"}]
        if len(declarations) != len(tree):
            raise ECLError(f"Custom library '{name}' may only declare functions and libraries.", statement.line, statement.source)
        for node in declarations:
            if node.kind == "library":
                self._execute_statement(node)
            else:
                function_name, parameters = node.args
                self.functions[f"{name}.{function_name}"] = FunctionValue(parameters, node.body, node.line, node.source)
        self.libraries.add(name)

    def _safe_path(self, name: str, s: Statement) -> Path:
        path = (self.file_root / name).resolve()
        if path != self.file_root and self.file_root not in path.parents:
            raise ECLError("File access outside the program's working folder is not allowed.", s.line, s.source)
        return path

    def _require_library(self, name: str, s: Statement) -> None:
        if name not in self.libraries:
            raise ECLError(f"Library '{name}' has not been added.", s.line, s.source,
                           f"Add it first with: add lib {name}")

    def _undefined(self, name: str, s: Statement) -> ECLError:
        names = set(self.variables)
        for scope in self._scopes:
            names.update(scope)
        suggestion = _difflib.get_close_matches(name, sorted(names), n=1, cutoff=0.65)
        hint = f" Did you mean '{suggestion[0]}'?" if suggestion else ""
        return ECLError(
            f"Variable '{name}' was not found.", s.line, s.source,
            f"{hint} Create the variable before using it.".strip(),
        )

    def _has_variable(self, name: str) -> bool:
        return any(name in scope for scope in reversed(self._scopes)) or name in self.variables

    def _get_variable(self, name: str) -> Any:
        for scope in reversed(self._scopes):
            if name in scope: return scope[name]
        return self.variables[name]

    def _set_variable(self, name: str, value: Any) -> None:
        for scope in reversed(self._scopes):
            if name in scope:
                scope[name] = value; return
        self.variables[name] = value

    def _delete_variable(self, name: str) -> None:
        for scope in reversed(self._scopes):
            if name in scope:
                del scope[name]; return
        del self.variables[name]

    @staticmethod
    def _truth(value: Any) -> bool:
        return bool(value)

    @staticmethod
    def _coerce_input(value: str) -> Any:
        text = value.strip()
        if re.fullmatch(r"[+-]?\d+", text):
            try: return int(text)
            except ValueError: pass
        if re.fullmatch(r"[+-]?(?:\d+\.\d*|\d*\.\d+)", text):
            try: return float(text)
            except ValueError: pass
        return value

    def _pack_options(self) -> dict[str, Any]:
        options: dict[str, Any] = {"padx": 12, "pady": 7}
        if self._layout == "horizontal":
            options.update(side="left", anchor="n")
        else:
            options.update(anchor="w")
        return options

    @staticmethod
    def _tk() -> Any:
        try:
            import tkinter as tk
            from tkinter import ttk
            from tkinter import messagebox
            tk.messagebox = messagebox
            tk.ttk = ttk
            return tk
        except Exception as exc:
            raise RuntimeError(f"Tkinter is unavailable: {exc}") from exc

    def _run_gui_callback(self, body: list[Statement]) -> None:
        try:
            self.execute(body)
        except ECLError as exc:
            self.output(str(exc))

    def _create_window(self, title: str, statement: Statement) -> None:
        if self._window is not None:
            raise ECLError("Only one window per ECL program is currently supported.", statement.line, statement.source)
        try:
            tk = self._tk()
            self._window = tk.Tk()
            self._window.title(title)
            self._window.geometry("640x420")
            self._window.minsize(240, 160)
        except Exception as exc:
            raise ECLError(f"Could not create GUI window: {exc}.", statement.line, statement.source) from exc

    def _require_window(self, statement: Statement) -> None:
        if self._window is None:
            raise ECLError("Create a window before adding GUI controls.", statement.line, statement.source)
