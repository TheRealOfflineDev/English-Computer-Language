# ECL Language Reference

## Program structure

Programs are UTF-8 text files with a `.ecl` extension. Indented statements form blocks; use four spaces consistently. Blank lines and lines beginning with `#` are ignored. The parser reports source line numbers for syntax and execution errors.

```ecl
create variable username = "Player"
change username to "Offline"
say("Hello " + username)
```

Variable names begin with a letter or underscore and may contain letters, digits, and underscores. Values include text, numbers, `true`, `false`, `nothing`/`null`, and lists.

## Input and output

```ecl
say("Hello")
write "Hello" to output
print username
ask "What is your name?" and write output to username
```

The direct CLI runner prompts through standard input. Runtime-managed ECL files display an input dialog; the background console accepts source text but is not an interactive terminal session. Output from managed programs is captured in runtime logs.

## Expressions

Numeric operators: `+`, `-`, `*`, `/`, `%`; comparisons: `=`, `==`, `!=`, `<`, `>`, `<=`, `>=`; boolean operators: `and`, `or`, `not`. Text concatenation with `+` converts operands to text if either side is text. Parentheses group expressions. Calls and list literals are supported.

English comparisons include `equals`, `is equal to`, `is greater than`, `is less than`, `is greater than or equal to`, and `is less than or equal to`.

## Conditions

```ecl
if age >= 18:
    say("Adult")
else if age >= 13:
    say("Teen")
else:
    say("Child")
```

## Loops

```ecl
repeat 3 times:
    say("Again")

while username != "admin":
    ask "Enter username" and write output to username
    if username = "stop":
        break
```

`break` exits the closest loop and `continue` begins its next iteration. Repeat counts and while loops are bounded to protect the runtime.

## Functions

```ecl
create function greet(name):
    say("Hello " + name)

run greet("Offline")
```

Functions support positional arguments and `return expression`. An omitted return value is `nothing`.

## Standard libraries

A library must be enabled before use with `add lib name`. Library APIs are deliberately allowlisted; no Python modules or arbitrary host functions are exposed.

| Library | Calls |
|---|---|
| `random` | `random.number(min, max)`, `random.choice(list)` |
| `math` | `math.sqrt`, `floor`, `ceil`, `round`, `absolute`, `sin`, `cos`, `tan`, `power`, and `pi()` |
| `time` | `time.now()`, `time.timestamp()`, `time.sleep(seconds)` (maximum 60 seconds; responds promptly to runtime stop/pause) |
| `files` | `files.read(path)`, `files.write(path, text)`, `files.exists(path)`; restricted to the script's directory |
| `gui` | Tkinter window statements and `gui.message(text)` |
| `network` | `network.get(https_url)`, `network.resolve(host)`; additionally requires runtime network permission |
| `json` | `json.parse(text)`, `json.stringify(value)` |
| `text` | `upper`, `lower`, `trim`, `length`, `contains`, `replace`, `split`, `join` |
| `system` | Read-only: `platform()`, `computer_name()` |
| `statistics` | Numeric lists: `mean`, `median`, `mode`, `stdev`, `variance` |
| `collections` | Sequences: `unique`, `sorted`, `reversed`, `count`, `sum`, `minimum`, `maximum` |
| `csv` | CSV text: `parse(text)`, `stringify(rows)` |
| `hash` | Text digests: `sha256`, `sha512`, `sha1`, `md5` |
| `base64` | UTF-8 conversion: `encode(text)`, `decode(text)` |
| `datetime` | Local date/time: `now()`, `today()` |
| `path` | Pure path-string helpers: `name`, `stem`, `extension`, `parent`, `join`, `normalize`, `is_absolute`; no filesystem access |
| `validate` | Basic checks: `is_number`, `is_integer`, `is_text`, `is_list`, `is_empty`, `is_email`, `is_https_url` |
| `raw` | Arbitrary Python subprocess, explicit opt-in required: `python(source)` |

```ecl
add lib path
add lib validate
create variable extension = path.extension("reports/summary.csv")
say(extension)
if validate.is_email("hello@example.com"):
    say("Email format looks valid")
```

`path` only manipulates path strings; it does not inspect files or resolve symlinks. Actual file access still goes through `files` and remains restricted to the program folder. `validate.is_https_url` checks URL syntax and does not make a network request.

### Custom ECL libraries

Place a `.ecllib` file in the project `libraries/` folder or `%APPDATA%\ECL\libraries`. A custom library may contain function definitions and `add lib` declarations only; its exported functions are called with the library prefix.

```ecl
add lib greetings
say(greetings.greet("ECL"))
```

Create a file named `greetings.ecllib` in one of those folders containing a function declaration to provide a library with that name.

### Raw Python permissions

Raw Python is disabled by default. An administrator/user must explicitly enable it in Control Panel → Settings before an ECL file can `add lib raw`. Calls run as a separate Python child process, limited to five seconds and 100 KB of input, and return standard output. This is **not a sandbox**; the code has the user's normal access to installed Python modules, files, and network. Never enable it for untrusted ECL source.

## Desktop GUI

```ecl
add lib gui

create window "My Application":
    size 800 x 500
    background white
    resizable true
    layout vertical
    add text "Welcome to ECL"
    add button "Click Me":
        when clicked:
            say("Button clicked!")
    add input "Your name" and write output to username
    add checkbox "Remember me" and write output to remember
    add dropdown ["English", "French"] and write output to language
    add image "logo.png"

show window
```

The initial backend is Tkinter. Window sizing/resizing, vertical or horizontal packing, backgrounds, labels, buttons, click handlers, text inputs, checkboxes, dropdowns, local PNG/GIF images, and modal information dialogs are supported. GUI creation requires an available desktop display.

## Runtime and control panel

`main.py --start-runtime` launches the background service; `--stop-runtime` and `--restart-runtime` control it. Run a file as an application with `main.py --run-in-runtime program.ecl` or `main.py --run-in-runtime script.py`; the dashboard has separate ECL/Python file buttons. File-based ECL apps and Python scripts each get managed child processes, captured output, and stop/restart support. ECL child processes get the main thread needed by Tk GUI programs. Closing the dashboard does not terminate the runtime. Settings live under `%APPDATA%\ECL` on Windows.

On Windows, `build_runtime.py --install` installs a versioned one-folder runtime under `%APPDATA%\ECL`, registers its `ecl.exe` first on the user `PATH`, and associates `.ecl` files with a terminal launch that waits for Enter after completion. Versioned installs allow upgrades while an older executable is still open. The ECL logo and `.ico` file are generated at install/build time from `ecl_icon.py`.

The PySide6 control panel uses responsive layouts and scroll areas to remain usable in smaller windows. Its Console has ECL syntax highlighting and reusable snippets, while Utilities documents safe path and validation functions. The About page includes the ECL icon and copyright notice. Settings include theme, interface scale, runtime refresh rate, runtime auto-start, close-to-tray behavior, stop confirmations, network/raw-Python permissions, and Windows sign-in startup. The Maintenance section can clear runtime logs and open the AppData directory. The Applications page supports pausing/resuming as well as stopping/restarting programs. Runtime status polling and runtime startup waits run without blocking the window. The repository retains Icons8 image assets; keep `assets/icons/ATTRIBUTION.md` when redistributing them.

## Errors

Errors include the ECL line number and original source line. Undefined variables and misspelled library or function names include close-match suggestions when available. Missing libraries identify the required `add lib` declaration. File/network policy failures are reported rather than silently relaxed.
