"""Run one command of untrusted project code inside an AppContainer, and say what happened.

Only the approved files are copied into a throw-away folder; nothing is copied back. There is no fallback:
what cannot run inside is reported as unsupported.
"""
import hashlib
import os
import re
import shutil
import tempfile
from pathlib import Path

from nexus_sandbox import acl, broker, runtime
from supervisor_evidence import PEM_BLOCK, SECRET_ENV, SECRET_NAME, SECRET_TOKEN, inventory, redact

NETWORK = ("none", "internet-unrestricted")     # the second also reaches the local network; there is no narrower one
ALTERNATIVES = ("Nothing was run. To run this another way you must authorize a different executor "
                "(Windows Sandbox when enabled, or your normal account).")
SECRET_PARTS = (".git", ".claude", ".codex", ".vscode", ".ssh", ".aws", ".netrc", "_netrc", ".npmrc", ".pypirc",
                ".git-credentials")        # .vscode: host tools read and run it later, so it is never staged
# Saved variables whose names or values say "credential" more plainly than the shared pattern catches
SAVED_NAME_WORDS = {"PASS", "PWD", "PASSWD", "PASSWORD", "COOKIE", "COOKIES", "DSN"}
SAVED_NAME_PARTS = ("DATABASEURL", "DBURL", "CONNSTR", "CONNECTIONSTRING")
SAVED_VALUE = re.compile(r"(?i)\b(?:password|pwd)\s*=\s*[^;\s]+")
OUTPUT_KEPT = 200_000
EXAMPLE_FILES = (".env.example", ".env.sample", ".env.template")
SOURCE_SUFFIXES = (".py", ".pyw", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx")


class Refused(ValueError):
    """The request itself is not allowed."""


def _refusal(tree, name):
    """Why this file may not be copied in, or None."""
    relative = Path(name)
    parts = [p.lower() for p in relative.parts]
    if relative.anchor or ".." in parts or ":" in name:           # ':' names a hidden NTFS stream
        return "Only files inside the project may be approved: %s" % name
    source = tree / relative
    code = relative.suffix.lower() in SOURCE_SUFFIXES or bool(parts) and parts[-1] in EXAMPLE_FILES
    # a word like "token" in a source file's name says what the code is about, not that it holds one
    if any(p in SECRET_PARTS or p.startswith(".env") and p not in EXAMPLE_FILES
           or not code and SECRET_NAME.search(p) for p in parts):
        return "That file name usually holds secrets and is never copied in: %s" % name
    if not source.is_file() or not source.resolve().is_relative_to(tree) or source.stat().st_nlink > 1:
        return "Not an ordinary file of the project: %s" % name
    if code:
        text = source.read_bytes().decode("utf-8", errors="replace")
        if SECRET_TOKEN.search(text) or PEM_BLOCK.search(text):
            return "The file holds what looks like a real key and is never copied in: %s" % name
    return None


def can_copy(tree, name):
    return _refusal(Path(tree).resolve(), name) is None


def _approved(tree, files):
    """{relative name: absolute source} for files that may be copied in."""
    chosen = {}
    for name in files:
        refusal = _refusal(tree, name)
        if refusal:
            raise Refused(refusal)
        chosen[Path(name).as_posix()] = tree / name
    return chosen


def _digests(root):
    """Hashes of the ordinary files in the staged copy. Contained code can make links in it, so a link is
    skipped, never followed: what it points at is not part of the approved copy."""
    found, pending = {}, [Path(root)]
    while pending:
        here = pending.pop()
        try:
            entries = list(os.scandir(here))
        except OSError:
            continue
        for entry in entries:
            if entry.name == "__pycache__" or acl.is_reparse(entry.path):
                continue
            if entry.is_dir(follow_symlinks=False):
                pending.append(Path(entry.path))
            elif entry.is_file(follow_symlinks=False):
                try:
                    found[Path(entry.path).relative_to(root).as_posix()] = \
                        hashlib.sha256(Path(entry.path).read_bytes()).hexdigest()
                except OSError:
                    continue
    return dict(sorted(found.items()))


def _saved_environment():
    """Saved user and machine variables. A contained process can read these from the registry."""
    import winreg
    found = {}
    for root, path in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                       (winreg.HKEY_CURRENT_USER, "Environment")):
        with winreg.OpenKey(root, path) as key:
            for number in range(winreg.QueryInfoKey(key)[1]):
                name, value, _ = winreg.EnumValue(key, number)
                found[name] = str(value)
    return found


def _looks_secret(name, value):
    words = {w.upper() for w in re.split(r"[^A-Za-z0-9]+", name) if w}
    squashed = re.sub(r"[^A-Za-z0-9]", "", name).upper()
    return bool(SECRET_ENV.search(name) or SECRET_TOKEN.search(value) or SAVED_VALUE.search(value)
                or words & SAVED_NAME_WORDS or any(part in squashed for part in SAVED_NAME_PARTS))


def exposed_secrets():
    return sorted(name for name, value in _saved_environment().items() if _looks_secret(name, value))


def _digest_project(tree):
    return {path: row["sha256"] for path, row in inventory(tree)["files"].items()}


PYTHON_NAMES = ("python", "python.exe", "py", "py.exe", "python3", "python3.exe")


def _program(name):
    """What to run inside for argv[0], or None when the container could not run it."""
    # any Python, however it is named: the private copy runs it, never the file the command points at
    if Path(name).name.lower() in PYTHON_NAMES:
        return str(runtime.python_runtime())
    found = shutil.which(name)
    if not found or not found.lower().endswith(".exe"):
        return None
    path = Path(found).resolve()
    shared = [Path(os.environ[k]).resolve() for k in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)")
              if os.environ.get(k)]
    return str(path) if any(path.is_relative_to(root) for root in shared) else None


def supports(name):
    """Whether the container could run this program. Asking copies nothing: a Python is only found, not built."""
    if Path(name).name.lower() in PYTHON_NAMES:
        try:
            runtime.python_source()
        except OSError:
            return False
        return True
    return _program(name) is not None


def execute(argv, tree, files, *, network="none", timeout=600, memory_mb=1024, max_processes=32,
            allow_readable_environment=False):
    if network not in NETWORK:
        raise Refused("Network access is either 'none' or 'internet-unrestricted'")
    if not argv or not all(isinstance(a, str) for a in argv):
        raise Refused("A command is a list of text arguments")
    tree = Path(tree).resolve(strict=True)
    approved = _approved(tree, files)
    record = {"executor": "appcontainer", "argv": list(argv), "status": "unsupported", "exit_code": None,
              "policy": {"network": network, "timeout": timeout, "memory_mb": memory_mb,
                         "max_processes": max_processes}}
    exposed = [] if allow_readable_environment is True else exposed_secrets()
    if exposed:
        record["limitation"] = ("Contained code could read your saved environment variables, and these look "
                                "secret: %s. Remove them, or explicitly allow it. %s"
                                % (", ".join(exposed), ALTERNATIVES))
        return record
    program = _program(argv[0])
    if program is None:
        record["limitation"] = ("'%s' cannot run inside the container: only Python and programs installed "
                                "for all users can. %s" % (argv[0], ALTERNATIVES))
        return record
    before = {name: hashlib.sha256(source.read_bytes()).hexdigest() for name, source in approved.items()}
    untouched = _digest_project(tree)
    staging = Path(tempfile.mkdtemp(prefix="nexus-stage-"))
    try:
        for name, source in approved.items():
            (staging / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, staging / name)
        result = broker.run([program, *argv[1:]], broker.Policy(
            workspace=staging, network="internet" if network != "none" else "none", timeout=timeout,
            memory_mb=memory_mb, max_processes=max_processes,
            env={"PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8", "PYTHONNOUSERSITE": "1"}))
        after = _digests(staging)
    finally:
        broker.remove_tree(staging)
    record.update(
        status="completed", exit_code=result.exit_code, timed_out=result.timed_out,
        duration_seconds=result.duration, files=before, project_unchanged=untouched == _digest_project(tree),
        stdout=redact(result.stdout)[-OUTPUT_KEPT:], stderr=redact(result.stderr)[-OUTPUT_KEPT:],
        changed_in_container=sorted(k for k in set(after) | set(before) if after.get(k) != before.get(k)),
        orphans_terminated=result.orphans_terminated, output_exceeded=result.output_exceeded,
        quarantined=result.quarantined, cleanup_errors=result.cleanup_errors,
        cleaned_up=result.acl_revoked and result.profile_deleted and result.private_dir_removed)
    if result.exit_code and re.search(r"WinError 10013|ECONNREFUSED|EACCES|getaddrinfo failed",
                                      result.stdout + result.stderr):
        record["limitation"] = ("The command failed on network access, which the container denies. "
                                + ALTERNATIVES)
    return record
