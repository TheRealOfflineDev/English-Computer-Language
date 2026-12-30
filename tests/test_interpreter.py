import io
import os
import threading
import unittest
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from interpreter import ECLInterpreter, ECLError, Parser
from runtime import RuntimeManager
from ecl_icon import render_icon, save_icon_files
from cli_style import colorize


class InterpreterTests(unittest.TestCase):
    def run_source(self, source, inputs=()):
        output = []
        input_values = iter(inputs)
        interpreter = ECLInterpreter(output=output.append, input_func=lambda _prompt: next(input_values))
        interpreter.run(source)
        return interpreter, output

    def test_variables_conditions_loops_and_functions(self):
        interpreter, output = self.run_source('''
create variable age = 15
create variable greeting = "Hi"
if age >= 18:
    say("adult")
else:
    say(greeting + " there")
repeat 2 times:
    say("again")
create function greet(name):
    say("Hello " + name)
run greet("ECL")
''')
        self.assertEqual(output, ["Hi there", "again", "again", "Hello ECL"])
        self.assertEqual(interpreter.variables["age"], 15)

    def test_input_and_random_range_assignment(self):
        source = '''
add lib random
random.number(1 - 10) and write output to chosen
ask "Guess" and write output to guess
if guess = chosen:
    say("matched")
'''
        with patch("interpreter._random.randint", return_value=5):
            interpreter, output = self.run_source(source, inputs=["5"])
        self.assertIn("chosen", interpreter.variables)
        self.assertEqual(interpreter.variables["chosen"], 5)
        self.assertEqual(interpreter.variables["guess"], 5)
        self.assertEqual(output, ["matched"])

    def test_while_break_continue(self):
        _interpreter, output = self.run_source('''
create variable n = 0
while n < 5:
    change n to n + 1
    if n = 2:
        continue
    if n = 4:
        break
    say(n)
''')
        self.assertEqual(output, ["1", "3"])

    def test_else_if_chain_and_english_comparisons(self):
        _interpreter, output = self.run_source('''
create variable score = 75
if score is greater than 90:
    say("A")
else if score is greater than or equal to 70:
    say("B")
else:
    say("C")
''')
        self.assertEqual(output, ["B"])

    def test_missing_library_and_undefined_variable_report_source(self):
        with self.assertRaises(ECLError) as caught:
            self.run_source('random.number(1, 3)')
        self.assertIn("Library 'random' has not been added", str(caught.exception))
        self.assertIn("Line 1", str(caught.exception))
        with self.assertRaises(ECLError) as caught:
            self.run_source('say(player)')
        self.assertIn("Variable 'player' was not found", str(caught.exception))
        self.assertIn("say(player)", str(caught.exception))

    def test_diagnostics_suggest_similar_names(self):
        interpreter = ECLInterpreter(output=lambda _message: None)
        with self.assertRaises(ECLError) as caught:
            interpreter.run('create variable score = 10\nsay(scor)')
        self.assertIn("Did you mean 'score'?", str(caught.exception))
        with self.assertRaises(ECLError) as caught:
            self.run_source("add lib math\nsay(math.squrt(9))")
        self.assertIn("Did you mean 'math.sqrt'?", str(caught.exception))
        with self.assertRaises(ECLError) as caught:
            self.run_source("add lib maths")
        self.assertIn("Did you mean 'add lib math'?", str(caught.exception))

    def test_path_and_validation_libraries_are_safe(self):
        interpreter, output = self.run_source('''
add lib path
add lib validate
say(path.name("reports/summary.csv"))
say(path.stem("reports/summary.csv"))
say(path.extension("reports/summary.csv"))
say(validate.is_number("12.5"))
say(validate.is_integer("12.0"))
say(validate.is_integer("12.5"))
say(validate.is_email("hello@example.com"))
say(validate.is_https_url("https://example.com/path"))
say(validate.is_https_url("http://example.com"))
''')
        self.assertEqual(output, [
            "summary.csv", "summary", ".csv", "True", "True",
            "False", "True", "True", "False",
        ])
        with tempfile.TemporaryDirectory() as directory:
            sandboxed = ECLInterpreter(file_root=directory, output=lambda _message: None)
            with self.assertRaises(ECLError) as caught:
                sandboxed.run('''
add lib path
add lib files
files.write(path.join("..", "outside.txt"), "blocked")
''')
            self.assertIn("outside the program's working folder", str(caught.exception))

    def test_library_apis_and_file_sandbox(self):
        interpreter, _output = self.run_source('''
add lib math
add lib json
add lib text
create variable value = math.sqrt(81)
create variable data = json.stringify([1, 2])
create variable upper = text.upper("ecl")
''')
        self.assertEqual(interpreter.variables["value"], 9)
        self.assertEqual(interpreter.variables["data"], "[1, 2]")
        self.assertEqual(interpreter.variables["upper"], "ECL")

    def test_custom_ecl_library(self):
        output = []
        with tempfile.TemporaryDirectory() as directory:
            library_folder = Path(directory) / "libraries"
            library_folder.mkdir()
            (library_folder / "greetings.ecllib").write_text(
                'create function greet(name):\n    return "Hello " + name\n', encoding="utf-8")
            interpreter = ECLInterpreter(output=output.append, libraries_root=library_folder)
            interpreter.run('''
add lib greetings
create variable message = greetings.greet("Copilot")
say(message)
''')
        self.assertEqual(output, ["Hello Copilot"])

    def test_extended_standard_libraries(self):
        interpreter, _output = self.run_source('''
add lib statistics
add lib collections
add lib csv
add lib hash
add lib base64
create variable average = statistics.mean([2, 4, 6])
create variable unique_values = collections.unique([1, 1, 2])
create variable rows = csv.parse("name,score\\nAda,10")
create variable encoded = base64.encode("ECL")
create variable decoded = base64.decode(encoded)
create variable digest = hash.sha256("test")
''')
        self.assertEqual(interpreter.variables["average"], 4)
        self.assertEqual(interpreter.variables["unique_values"], [1, 2])
        self.assertEqual(interpreter.variables["rows"], [["name", "score"], ["Ada", "10"]])
        self.assertEqual(interpreter.variables["decoded"], "ECL")
        self.assertEqual(len(interpreter.variables["digest"]), 64)

    def test_runtime_sleep_can_be_stopped_promptly(self):
        stop_event = threading.Event()
        interpreter = ECLInterpreter(
            output=lambda _message: None,
            stop_event=stop_event,
        )
        errors = []

        def execute():
            try:
                interpreter.run("add lib time\ntime.sleep(60)")
            except ECLError as exc:
                errors.append(exc)

        worker = threading.Thread(target=execute)
        worker.start()
        deadline = time.monotonic() + 2
        while interpreter.steps < 3 and worker.is_alive() and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertGreaterEqual(interpreter.steps, 3, "sleep should have entered its interruptible wait")
        stop_event.set()
        worker.join(timeout=1)
        self.assertFalse(worker.is_alive(), "runtime stop should interrupt time.sleep promptly")
        self.assertTrue(errors)
        self.assertIn("Program was stopped", str(errors[0]))

    def test_raw_python_requires_opt_in_and_runs_in_child(self):
        with self.assertRaises(ECLError) as caught:
            self.run_source('''
add lib raw
say(raw.python("print(1 + 1)"))
''')
        self.assertIn("Raw Python is disabled", str(caught.exception))
        output = []
        interpreter = ECLInterpreter(output=output.append, allow_raw_python=True)
        interpreter.run('''
add lib raw
say(raw.python("print(1 + 1)"))
''')
        self.assertEqual(output, ["2"])

    def test_no_python_execution_escape(self):
        with self.assertRaises(ECLError):
            self.run_source('__import__("os")')

    def test_ecl_icon_assets_are_reproducible(self):
        image = render_icon(64)
        self.assertEqual(image.size, (64, 64))
        with tempfile.TemporaryDirectory() as directory:
            png_path, ico_path = save_icon_files(directory)
            self.assertTrue(Path(png_path).is_file())
            self.assertTrue(Path(ico_path).is_file())

    def test_explorer_terminal_mode_runs_and_waits(self):
        import main
        with patch("main._run_file", return_value=3) as run_file, \
             patch("builtins.input", return_value="") as terminal_input:
            self.assertEqual(main._run_terminal_file("sample.ecl"), 3)
        run_file.assert_called_once_with("sample.ecl")
        terminal_input.assert_called_once()

    def test_cli_colors_and_short_options(self):
        class InteractiveStream(io.StringIO):
            def isatty(self):
                return True

        stream = InteractiveStream()
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(colorize("ok", "green", io.StringIO()), "ok")
            self.assertEqual(colorize("ok", "green", stream), "\x1b[32mok\x1b[0m")
        with patch.dict(os.environ, {"NO_COLOR": ""}):
            self.assertEqual(colorize("ok", "green", stream), "ok")

        import main
        parser = main.build_argument_parser()
        for option, attribute in (
            ("-cp", "control_panel"),
            ("-c", "console"),
            ("-rt", "runtime"),
            ("-sr", "start_runtime"),
            ("-st", "stop_runtime"),
            ("-rr", "restart_runtime"),
        ):
            with self.subTest(option=option):
                self.assertTrue(getattr(parser.parse_args([option]), attribute))

    def test_gui_source_parses_all_initial_widgets(self):
        tree = Parser('''
add lib gui
create window "Widgets":
    size 800 x 500
    background white
    resizable true
    layout horizontal
    add text "Label"
    add button "Click":
        when clicked:
            say("Clicked")
    add input "Name" and write output to name
    add checkbox "Remember" and write output to remember
    add dropdown ["One", "Two"] and write output to choice
    add image "logo.png"
show window
''').parse()
        self.assertEqual([item.kind for item in tree], ["library", "window", "show_window"])

    def test_control_panel_fits_small_windows_and_scrolls_pages(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QScrollArea
        from control_panel import ECLControlPanel

        app = QApplication.instance() or QApplication([])
        panel = ECLControlPanel(install_tray=False)
        panel.resize(640, 460)
        panel.show()
        app.processEvents()
        self.assertLessEqual(panel.minimumWidth(), 640)
        self.assertEqual(panel.size().width(), 640)
        self.assertEqual(panel.pages.count(), 7)
        self.assertTrue(all(
            isinstance(panel.pages.widget(index), QScrollArea)
            and panel.pages.widget(index).widgetResizable()
            for index in range(panel.pages.count())
        ))
        actions = []
        with patch.object(panel, "_refresh") as refresh:
            panel._ensure_runtime(lambda: actions.append("run"))
            refresh.assert_called_once()
        self.assertEqual(actions, [])
        panel._apply_status({
            "active_applications": 0,
            "cpu_percent": None,
            "memory_mb": None,
            "uptime": 0,
            "logs": [],
            "programs": [],
        })
        self.assertEqual(actions, ["run"])
        self.assertIsNotNone(panel.console_highlighter)
        self.assertTrue(panel.console_input.document().firstBlock().layout().formats())
        self.assertFalse(panel.windowIcon().isNull())
        notice = panel.findChild(QLabel, "copyrightNotice")
        self.assertIsNotNone(notice)
        self.assertEqual(notice.text(), "Copyright. 2025 - 2027 Offline Gaming Studios INC.")
        panel.refresh_combo.setCurrentIndex(panel.refresh_combo.findData(5000))
        panel.close_to_tray_check.setChecked(False)
        panel.confirm_stop_check.setChecked(True)
        with patch("control_panel.save_settings"), \
             patch("control_panel.set_windows_startup"), \
             patch("control_panel.QMessageBox.information"):
            panel._save_settings()
        self.assertEqual(panel._refresh_timer.interval(), 5000)
        self.assertFalse(panel.close_to_tray)
        self.assertTrue(panel.confirm_stop_runtime)
        with patch("control_panel.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
            self.assertFalse(panel._confirm_runtime_stop())
        panel.snippet_combo.setCurrentText("Function")
        panel._insert_snippet()
        self.assertIn("create function greet(name):", panel.console_input.toPlainText())
        with patch("pystray.Icon") as tray_icon:
            panel._install_tray()
        tray_icon.assert_called_once()
        panel._refresh_timer.stop()
        panel._closed = True
        panel.hide()
        panel.deleteLater()
        app.processEvents()

    def test_runtime_executes_program_without_ui(self):
        manager = RuntimeManager()
        program_id = manager.start_program(source='say("runtime output")', name="test")
        program = manager._find_program(program_id)
        assert program is not None
        assert program.thread is not None
        program.thread.join(timeout=2)
        self.assertEqual(program.state, "completed")
        self.assertTrue(any("runtime output" in entry["message"] for entry in manager.get_logs()))
        self.assertGreaterEqual(manager.clear_logs(), 2)
        self.assertEqual(manager.get_logs(), [])
        manager.shutdown()

    def test_runtime_runs_ecl_and_python_files(self):
        manager = RuntimeManager()
        with tempfile.TemporaryDirectory() as directory:
            ecl_path = Path(directory) / "managed.ecl"
            ecl_path.write_text('say("Managed ECL output")', encoding="utf-8")
            ecl_id = manager.start_program(path=str(ecl_path))
            ecl_program = manager._find_program(ecl_id)
            assert ecl_program is not None
            assert ecl_program.thread is not None
            ecl_program.thread.join(timeout=3)
            self.assertEqual(ecl_program.state, "completed")
            self.assertTrue(any("Managed ECL output" in entry["message"] for entry in ecl_program.logs))
            py_path = Path(directory) / "managed.py"
            py_path.write_text('print("Python managed output")', encoding="utf-8")
            py_id = manager.start_program(path=str(py_path))
            py_program = manager._find_program(py_id)
            assert py_program is not None
            assert py_program.thread is not None
            py_program.thread.join(timeout=5)
            self.assertEqual(py_program.state, "completed")
            self.assertTrue(any("Python managed output" in entry["message"] for entry in py_program.logs))
        manager.shutdown()


if __name__ == "__main__":
    unittest.main()
