"""Test-command configuration: one canonical argv form, no shell, checked before anything runs.

Accepted input:
* one command per line, quoted the Windows way ("..." groups; a doubled or backslashed quote is literal), or
* a JSON array of argument arrays: [["python", "-m", "unittest"], ["npm", "test"]].
Anything ambiguous is rejected rather than guessed at.
"""
import json
import os
import subprocess
from pathlib import Path

import nexus_failures as failures

MAX_COMMANDS, MAX_ARGS = 8, 20
OPERATORS = ("&&", "||", "|", "&", ";", "<", ">", "`", "$(")
BATCH_UNSAFE = '&|<>^%!"\r\n'        # cmd.exe interprets these even inside a .cmd/.bat argument list
INTERPRETERS = {".py": "python", ".pyw": "python", ".js": "node", ".mjs": "node", ".ts": "node",
                ".ps1": "powershell -File", ".sh": "bash", ".rb": "ruby"}
EXAMPLES = ('python -m unittest discover -s tests',
            '"C:\\Program Files\\nodejs\\node.exe" test.js',
            '[["python", "-m", "unittest"], ["npm", "test"]]')


def _split(line):
    """Windows-style tokenising. Returns (argv, text that appeared outside quotes)."""
    argv, outside, token, started, quoted, i = [], [], [], False, False, 0
    while i < len(line):
        char = line[i]
        if char == "\\":
            run = len(line) - len(line[i:].lstrip("\\")) - i
            if i + run < len(line) and line[i + run] == '"':
                token.append("\\" * (run // 2))
                if run % 2:
                    token.append('"')
                    i += 1
            else:
                token.append("\\" * run)
            if not quoted:
                outside.append("\\")
            started, i = True, i + run
            continue
        if char == '"':
            if quoted and line[i + 1:i + 2] == '"':
                token.append('"')
                i += 2
                continue
            quoted, started = not quoted, True
            outside.append(" ")
        elif char in " \t" and not quoted:
            if started:
                argv.append("".join(token))
            token, started = [], False
            outside.append(" ")
        else:
            if char == "'" and not started:
                raise ValueError("Single quotes do not group arguments here; use double quotes")
            token.append(char)
            started = True
            if not quoted:
                outside.append(char)
        i += 1
    if quoted:
        raise ValueError("Unbalanced quotes in command")
    if started:
        argv.append("".join(token))
    return argv, "".join(outside)


def validate_argv_list(commands):
    """The canonical form. Raises ValueError naming the first thing wrong."""
    if not isinstance(commands, list) or len(commands) > MAX_COMMANDS:
        raise ValueError("Tests must be a list of at most %d commands" % MAX_COMMANDS)
    for number, argv in enumerate(commands, 1):
        if not isinstance(argv, list) or not 1 <= len(argv) <= MAX_ARGS:
            raise ValueError("Tests: command %d must be an array of 1-%d arguments" % (number, MAX_ARGS))
        if any(not isinstance(arg, str) or "\x00" in arg for arg in argv) or not argv[0].strip():
            raise ValueError("Tests: command %d needs a program name followed by text arguments" % number)
    return commands


def parse_commands(text):
    text = str(text or "").lstrip("\ufeff").strip()
    if not text:
        return []
    if text.startswith(("[", "{")):
        try:
            value = json.loads(text)
        except ValueError as exc:
            raise ValueError("Tests look like JSON but the JSON is invalid at line %d, column %d: %s"
                             % (exc.lineno, exc.colno, exc.msg)) from exc
        if not isinstance(value, list) or not value or not all(isinstance(item, list) for item in value):
            raise ValueError('JSON tests must be an array of argument arrays, such as '
                             '[["python", "-m", "unittest"]]')
        return validate_argv_list(value)
    commands = []
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        if line.startswith(("[", "{", "]", "}")):
            raise ValueError("Line %d looks like JSON. Use either one command per line or one JSON array "
                             "for the whole field, not both." % number)
        argv, outside = _split(line)
        if any(op in outside for op in OPERATORS) or _percent_variable(outside):
            raise ValueError("Line %d: shell operators are not allowed; enter one plain command "
                             "(program and arguments) per line" % number)
        commands.append(argv)
    return validate_argv_list(commands)


def _percent_variable(text):
    parts = text.split("%")
    return any(part.replace("_", "").isalpha() for part in parts[1:-1])


def format_commands(commands):
    """Editable text for saved commands: plain lines when that reads back identically, else JSON."""
    commands = commands or []
    lines = "\n".join(subprocess.list2cmdline(argv) for argv in commands)
    try:
        if parse_commands(lines) == commands:
            return lines
    except ValueError:
        pass
    return "[\n" + ",\n".join("  " + json.dumps(argv, ensure_ascii=False) for argv in commands) + "\n]"


def _extensions(name):
    if os.name != "nt":
        return [""]
    known = [e.lower() for e in os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if e]
    return [""] + known if Path(name).suffix else known + [""]


def _existing(candidate):
    for extension in _extensions(candidate.name):
        path = candidate.with_name(candidate.name + extension)
        # without an extension Windows cannot start a file, so a bare match only counts when it has one
        if path.is_file() and (os.name != "nt" and os.access(path, os.X_OK) or
                               os.name == "nt" and (extension or path.suffix)):
            return str(path)
    return None


def resolve(program, cwd, path=None):
    """The file that would be started. Bare names come from absolute PATH folders only: never from the
    current directory or the project, where an edited worktree could plant a look-alike."""
    if "/" in program or "\\" in program:
        candidate = Path(program)
        return _existing(candidate if candidate.is_absolute() else Path(cwd) / candidate)
    root = Path(cwd).resolve()
    for entry in (os.environ.get("PATH", "") if path is None else path).split(os.pathsep):
        folder = Path(entry.strip().strip('"'))
        if not entry.strip() or not folder.is_absolute():
            continue
        try:
            if folder.resolve().is_relative_to(root):
                continue
        except OSError:
            continue
        found = _existing(folder / program)
        if found:
            return found
    return None


def _check(argv, cwd):
    """(executable, category, message) for one command. Looks, never runs."""
    program = argv[0]
    if program in ("[", "]", "[[", "]]") or program.startswith(('["', "{")):
        return None, failures.INVALID_CONFIG, (
            "This looks like a JSON configuration that was split into separate lines. Open the project's "
            "test commands, paste the whole JSON array again (or write one command per line) and save.")
    if not Path(cwd).is_dir():
        return None, failures.NO_WORKDIR, "The folder the test would run in does not exist: %s" % cwd
    found = resolve(program, cwd)
    if found is None:
        hint = ("" if Path(program).is_absolute() else
                " Worktrees contain only committed files, so folders such as .venv are not there; "
                "use a full path." if "/" in program or "\\" in program else
                " It is not in any folder on PATH.")
        return None, failures.NO_EXECUTABLE, "Executable not found: %s.%s" % (program, hint)
    suffix = Path(found).suffix.lower()
    if suffix in INTERPRETERS:
        return found, failures.INVALID_CONFIG, ("%s is a script, not a program. Start it with its interpreter: "
                                                "%s %s" % (program, INTERPRETERS[suffix], program))
    # Windows runs a batch file through cmd.exe, which also reads the file's own path: unquoted when it
    # has no space, so these characters would start a different program.
    if suffix in (".cmd", ".bat") and (any(c in found for c in "%!") or
                                       " " not in found and any(c in found for c in "&|<>^()")):
        return found, failures.INVALID_CONFIG, ("The path %s contains characters the Windows command processor "
                                                "would interpret. Move the tool to a plainer folder." % found)
    if suffix in (".cmd", ".bat") and any(c in arg for arg in argv[1:] for c in BATCH_UNSAFE):
        return found, failures.INVALID_CONFIG, ("%s is a batch file; arguments containing any of %s would be "
                                                "interpreted by the Windows command processor and are refused."
                                                % (program, BATCH_UNSAFE.strip()))
    if "\\windowsapps\\" not in found.lower():          # app execution aliases cannot be opened for reading
        try:
            with open(found, "rb"):
                pass
        except PermissionError:
            return found, failures.PERMISSION, "Your account may not open %s" % found
        except OSError as exc:
            return found, failures.INFRASTRUCTURE, "%s cannot be read (%s)" % (found, type(exc).__name__)
    return found, None, "Found. It has not been run."


def preflight(commands, cwd):
    rows = []
    for argv in commands or []:
        executable, category, message = _check(argv, cwd)
        rows.append({"argv": argv, "executable": executable, "arguments": argv[1:],
                     "display": subprocess.list2cmdline([executable or argv[0], *argv[1:]]),
                     "ok": category is None, "category": category, "message": message})
    return {"ok": all(row["ok"] for row in rows), "commands": rows}


def problem_text(report):
    return " ".join("Test command %d: %s" % (number, row["message"])
                    for number, row in enumerate(report["commands"], 1) if not row["ok"])
