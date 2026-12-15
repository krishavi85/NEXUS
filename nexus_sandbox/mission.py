"""How a supervised mission's tests run: inside the container, or not at all.

This module imports on any system; the Windows-only parts are loaded when they are used.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

import nexus_failures as failures
from supervisor_evidence import scrubbed_env

NAME = "appcontainer"
TEST_TIMEOUT = 300
OUTPUT_KEPT = 14000
NO_PACKAGES = "Installed packages are not available inside the container.\n"



def approved_files(tree, untracked=True):
    """(what is copied in, what is left out): the files Git would commit, never ones that look secret."""
    from nexus_sandbox import executor
    root = Path(tree).resolve()
    listed = subprocess.run(["git", "-C", str(root), "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null",
                             "ls-files", "-z", "--cached",
                             *(("--others", "--exclude-standard") if untracked else ())],
                            capture_output=True, stdin=subprocess.DEVNULL, env=scrubbed_env(), timeout=120, check=True)
    files, left_out = [], []
    for name in sorted(set(listed.stdout.decode("utf-8", errors="surrogateescape").split("\0"))):
        path = root / name
        if not name or not os.path.lexists(path) or path.is_dir() and not path.is_symlink():
            continue                                    # nothing, deleted by this mission, or a submodule's folder
        (files if executor.can_copy(root, name) else left_out).append(name)
    return files, left_out


def planted_repository(tree):
    """A repository below the worktree's own, or None. Git would read its settings and run its programs on the
    host while looking at the mission's files, and a fresh worktree never has one."""
    top = os.path.abspath(tree)
    for folder, folders, files in os.walk(top):
        if folder != top:
            for name in folders + files:
                if name.rstrip(" .").casefold() == ".git":
                    return Path(folder, name).relative_to(top).as_posix()
    return None


def git_programs(root):
    """Git settings that would run a program while NEXUS looks at a mission's files, outside the container."""
    listed = subprocess.run(["git", "-C", str(root), "config", "--show-scope", "--show-origin", "--list", "-z"],
                            capture_output=True, stdin=subprocess.DEVNULL, env=scrubbed_env(), timeout=60)
    fields = listed.stdout.decode("utf-8", errors="replace").split("\0")
    problems = []
    for scope, origin, pair in zip(fields[::3], fields[1::3], fields[2::3]):
        key, _, value = pair.partition("\n")
        if origin.startswith("file:"):
            source = Path(origin[5:])
            source = (source if source.is_absolute() else root / source).resolve()
            if source.is_relative_to(root) and ".git" not in source.relative_to(root).parts:
                problems.append("Git reads settings from a file inside the project: %s." % source.name)
        if value.startswith("git-lfs "):
            continue
        # These run while NEXUS looks at or merges files, and any of them can pick up a file the mission wrote.
        if re.match(r"(filter\..+\.(clean|smudge|process)|hook\..+\.command|merge\..+\.driver)$", key, re.I):
            problems.append("Git is set to run a program on the project's files (%s)." % key)
        # NEXUS compares files with these switched off, so only a repository's own are a reason to stop
        elif re.match(r"diff\.(external|.+\.(command|textconv))$", key, re.I) and (
                scope in ("local", "worktree") or any((root / part).is_file() for part in value.split())):
            problems.append("Git would run a program of the repository's (%s)." % key)
    return sorted(set(problems))


def readiness(project):
    """Why this project's tests cannot run inside, worded for the owner. Empty when they can."""
    if os.name != "nt":
        return ["The container exists only on Windows."]
    from nexus_sandbox import executor, runtime
    problems = []
    no_python = None
    if getattr(sys, "frozen", False):
        try:
            runtime.python_source()
        except OSError as exc:
            no_python = str(exc)
    if any(project.get(key) for key in ("launch", "url")) or \
            any((project.get(key) or {}).get("enabled") for key in ("discovery", "quality")):
        problems.append("This project needs a running application or browser, which the container does not "
                        "support.")
    root = Path(project["path"]).resolve()
    problems.extend(git_programs(root))
    withheld = approved_files(root, untracked=False)[1]
    if withheld:
        problems.append("These committed files cannot be copied into the container, so the tests would run "
                        "without them: %s." % ", ".join(withheld[:20]))
    exposed = executor.exposed_secrets()
    if exposed:
        problems.append("Contained code could read your saved environment variables, and these look secret: %s."
                        % ", ".join(exposed))
    for argv in project.get("tests") or []:
        if no_python and Path(argv[0]).name.lower() in executor.PYTHON_NAMES:
            if no_python not in problems:
                problems.append(no_python)
        elif not executor.supports(argv[0]):
            problems.append("'%s' cannot run inside the container: only Python and programs installed for all "
                            "users can." % argv[0])
    return problems


def run_test(argv, root):
    """One test command, shaped like supervisor_core.run_test. Never runs outside the container."""
    entry = {"argv": argv, "executable": argv[0], "executor": NAME}
    try:
        from nexus_sandbox import executor
        files, left_out = approved_files(root)
        if left_out:                                # tests without part of the project would prove nothing
            entry.update(code=126, category=failures.SANDBOX, files_left_out=left_out[:50],
                         output="Not run: these files cannot be copied into the container: %s"
                                % ", ".join(left_out[:20]))
            return entry
        record = executor.execute(argv, root, files, timeout=TEST_TIMEOUT)
    except Exception as exc:                       # whatever stopped the container, the answer is not "run it here"
        entry.update(code=126, category=failures.SANDBOX,
                     output="The container could not run this test: %s: %s" % (type(exc).__name__, str(exc)[:600]))
        return entry
    entry.update(files_copied=len(files))
    if record["status"] != "completed":
        entry.update(code=126, category=failures.SANDBOX, output=record["limitation"])
        return entry
    output = (record["stdout"] + "\n" + record["stderr"])[-OUTPUT_KEPT:]
    entry.update(code=record["exit_code"], output=output, policy=record["policy"],
                 cleaned_up=record["cleaned_up"])
    if record["timed_out"]:
        entry.update(code=124, category=failures.TIMEOUT)
    elif record["output_exceeded"]:
        entry.update(code=126, category=failures.INFRASTRUCTURE, output="Too much output.\n" + output)
    elif not record["cleaned_up"]:
        entry.update(code=126, category=failures.INFRASTRUCTURE,
                     output="The container was not fully removed: %s\n%s" % (record["cleanup_errors"][:3], output))
    elif entry["code"] != 0:
        if record.get("limitation"):
            entry.update(category=failures.SANDBOX, output=record["limitation"] + "\n" + output)
        else:
            entry["category"] = failures.classify(entry, root)
            if entry["category"] == failures.MISSING_DEPENDENCY:
                entry["output"] = NO_PACKAGES + output
    return entry
