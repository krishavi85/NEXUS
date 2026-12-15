"""Why a verification did not pass, and who has to act.

Only the categories in CODE_CATEGORIES justify another AI engineering round: they rest on evidence that the
project's code is what failed. Everything else needs the owner, so spending a round on it would be waste.
"""
import os
import re
from pathlib import Path

SOURCE_DEFECT = "source_defect"
TEST_FAILED = "test_assertion_failed"
INVALID_CONFIG = "invalid_configuration"
NO_EXECUTABLE = "executable_not_found"
MISSING_DEPENDENCY = "missing_dependency"
PERMISSION = "permission_denied"
NO_WORKDIR = "working_directory_unavailable"
TIMEOUT = "test_timeout"
PROVIDER = "provider_failure"
INFRASTRUCTURE = "infrastructure_failure"
CANCELLED = "cancelled"
SANDBOX = "sandbox_unsupported"

CODE_CATEGORIES = (SOURCE_DEFECT, TEST_FAILED)

# category: (title, what the owner should do)
GUIDE = {
    SOURCE_DEFECT: ("Source code defect",
                    "Read the test output. Fix the code yourself, or reject this mission and queue a new one."),
    TEST_FAILED: ("Test failed", "Read the test output to see which assertion failed."),
    INVALID_CONFIG: ("Invalid test configuration",
                     "Edit the project's test commands, press Validate Test Configuration, then Retry Verification."),
    NO_EXECUTABLE: ("Executable not found",
                    "Install the program or give its full path in the test command, then Retry Verification."),
    MISSING_DEPENDENCY: ("Missing dependency",
                         "Install the missing package for the interpreter the test uses, then Retry Verification."),
    PERMISSION: ("Permission denied", "Allow your account to run the program or read the files, then Retry Verification."),
    NO_WORKDIR: ("Working directory unavailable", "Restore the project or worktree folder, then Retry Verification."),
    TIMEOUT: ("Test timed out", "Check for a hang or a slow test, then Retry Verification."),
    PROVIDER: ("AI provider failure", "Check Claude Code sign-in and plan limits, then queue the mission again."),
    INFRASTRUCTURE: ("Infrastructure failure", "Check the diagnostics, fix the tool that failed, then Retry Verification."),
    SANDBOX: ("Cannot run inside the container",
              "Nothing was run on your account. Change the test or the project so it works inside, or verify "
              "the work yourself."),
    CANCELLED: ("Cancelled or interrupted", "Review the worktree, then Retry Verification or queue the mission again."),
}


def describe(category):
    title, action = GUIDE.get(category, ("Unclassified failure", "Read the evidence before deciding."))
    return {"category": category, "title": title, "action": action}


_PY_MODULE = re.compile(r"(?:ModuleNotFoundError: No module named ['\"]|: No module named )([A-Za-z0-9_.]+)")
_NODE_MODULE = re.compile(r"Cannot find (?:module|package) ['\"]([^'\"]+)['\"]")


_SKIP = {".git", "node_modules", "__pycache__", ".venv", "venv", ".tox"}


def _in_tree(name, root, limit=20000):
    """Is there a module of this name anywhere in the project, not only at the usual import roots?"""
    seen = 0
    for _, folders, files in os.walk(root):
        folders[:] = [f for f in folders if f not in _SKIP]
        if name in folders or name + ".py" in files:
            return True
        seen += len(folders) + len(files)
        if seen > limit:
            break
    return False


def _local_module(name, root):
    """A module the project itself should provide: its absence is a code problem, not a missing install."""
    if root is None:
        return False
    if name.startswith((".", "/")) or (len(name) > 1 and name[1] == ":"):
        return True
    head = name.split(".")[0].split("/")[0]
    return _in_tree(head, root)


def _missing_script(found, argv, root):
    """The module Node could not find is the very script the test command names."""
    if root is None:
        return False
    wanted = os.path.normcase(os.path.abspath(found))
    return any(os.path.normcase(os.path.abspath(os.path.join(root, a))) == wanted for a in argv[1:])


def _packages_not_installed(argv, output, root):
    if root is None or not argv or Path(argv[0]).stem.lower() not in ("npm", "npx", "yarn", "pnpm"):
        return False
    return (Path(root, "package.json").is_file() and not Path(root, "node_modules").is_dir() and
            bool(re.search(r"is not recognized|command not found|: not found", output)))


def reclassify(tests, changes, root):
    """An absent module that this mission's own edits import or deleted is for the engineer to repair."""
    edited = [item.get("path") or item.get("to") for kind in ("added", "modified", "renamed")
              for item in changes.get(kind, [])]
    removed = [item.get("path") or item.get("from") for kind in ("deleted", "renamed")
               for item in changes.get(kind, [])]
    for entry in tests:
        if entry.get("category") != MISSING_DEPENDENCY:
            continue
        found = _PY_MODULE.search(str(entry.get("output", ""))) or _NODE_MODULE.search(str(entry.get("output", "")))
        if not found:
            continue
        head = found[1].split(".")[0].split("/")[0]
        imports = re.compile(r"^\s*(?:import|from)\s+%s\b|(?:require\(|from\s+)['\"]%s\b" %
                             (re.escape(head), re.escape(head)), re.M)
        if any(Path(p).stem == head for p in removed if p):
            entry["category"] = SOURCE_DEFECT
            continue
        if entry.get("executor"):
            continue                    # no packages exist in the container, whoever imports them
        for path in edited:
            try:
                if imports.search(Path(root, path).read_text(encoding="utf-8", errors="replace")[:200000]):
                    entry["category"] = SOURCE_DEFECT
                    break
            except (OSError, TypeError):
                continue


def classify(entry, root=None):
    """Category of one executed test command that did not exit 0."""
    if entry.get("category"):
        return entry["category"]               # decided where the failure happened (start-up, timeout)
    code, output = entry.get("code"), str(entry.get("output", ""))
    if code == 0:
        return None
    argv = [str(a) for a in entry.get("argv", [])]
    if _packages_not_installed(argv, output, root):
        return MISSING_DEPENDENCY
    for pattern in (_PY_MODULE, _NODE_MODULE):
        found = pattern.search(output)
        if found:
            if pattern is _NODE_MODULE and _missing_script(found[1], argv, root):
                return INVALID_CONFIG
            return SOURCE_DEFECT if _local_module(found[1], root) else MISSING_DEPENDENCY
    if re.search(r"can't open file .*\[Errno 2\]|Ran 0 tests|no tests ran|NO TESTS RAN|Missing script:|"
                 r"is not recognized as an internal or external command", output):
        return INVALID_CONFIG
    if re.search(r"PermissionError: \[(?:Errno 13|WinError 5)\]|EACCES|running scripts is disabled", output):
        return PERMISSION
    if re.search(r"^(?:SyntaxError|IndentationError|TabError)\b", output, re.M):
        return SOURCE_DEFECT
    return TEST_FAILED                          # the command ran and reported failure
