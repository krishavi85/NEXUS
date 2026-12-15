"""Friendly project registration helpers: safe IDs, folder/Git checks, commands."""
import datetime as dt
import hashlib
import json
import re
import subprocess
from pathlib import Path

from nexus_commands import parse_commands

MAX_ID = 49


class FieldError(ValueError):
    """Validation failure tied to named form fields."""

    def __init__(self, fields, message=None):
        self.fields = dict(fields)
        super().__init__(message or "; ".join(self.fields.values()))


def safe_id(display_name):
    text = re.sub(r"[^A-Za-z0-9_-]+", "-", str(display_name))
    text = text.strip("-_")[:MAX_ID].strip("-_")
    return text or "project"


def unique_id(display_name, existing):
    base = safe_id(display_name)
    if base not in existing:
        return base
    n = 2
    while True:
        suffix = "-%d" % n
        candidate = base[:MAX_ID - len(suffix)] + suffix
        if candidate not in existing:
            return candidate
        n += 1


def parse_command(line):
    """Split one command line into an argv list. No shell is ever involved."""
    parsed = parse_commands(str(line).strip())
    if len(parsed) != 1:
        raise ValueError("Command is empty")
    return parsed[0]


def config_hash(config):
    """Identity of what a mission would execute. Display names do not count."""
    keys = ("path", "tests", "url", "browser_checks", "launch", "discovery", "quality")
    text = json.dumps({k: config.get(k) for k in keys}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def revisions(registry, name):
    path = Path(registry).parent / "config-history" / (name + ".jsonl")
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def record_revision(registry, name, config):
    """Append *config* to the project's history unless it is already the newest entry. Returns its number."""
    history = revisions(registry, name)
    digest = config_hash(config)
    if history and history[-1]["sha256"] == digest:
        return history[-1]["revision"]
    row = {"revision": len(history) + 1, "time": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
           "sha256": digest, "tests": config.get("tests") or [], "config": config}
    path = Path(registry).parent / "config-history" / (name + ".jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row["revision"]


def _git(root, *args):
    try:
        done = subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              timeout=30, stdin=subprocess.DEVNULL, shell=False)
        return done.returncode, done.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return 127, ""


def validate_folder(path):
    result = {"path": str(path), "exists": False, "is_dir": False,
              "is_git_root": False, "suggested_name": "", "errors": {}}
    text = str(path or "").strip()
    if not text:
        result["errors"]["path"] = "Choose a project folder."
        return result
    if text.startswith(("\\\\", "//")):
        result["errors"]["path"] = "Network (UNC) paths are not supported; use a local folder."
        return result
    p = Path(text)
    if not p.is_absolute():
        result["errors"]["path"] = "Enter a full folder path such as C:\\Projects\\MyApp."
        return result
    if not p.exists():
        result["errors"]["path"] = "That folder does not exist."
        return result
    result["exists"] = True
    if not p.is_dir():
        result["errors"]["path"] = "That path is a file, not a folder."
        return result
    result["is_dir"] = True
    root = p.resolve()
    if root == root.parent:
        result["errors"]["path"] = "A drive root cannot be registered."
        return result
    code, top = _git(root, "rev-parse", "--show-toplevel")
    if code != 0:
        result["errors"]["path"] = ("This folder is not a Git repository. Run "
                                    "'git init' and make a first commit, then retry.")
        return result
    if Path(top).resolve() != root:
        result["errors"]["path"] = ("This is inside a Git repository but is not its "
                                    "repository root. Choose: " + str(Path(top)))
        result["git_toplevel"] = str(Path(top))
        return result
    code, _ = _git(root, "rev-parse", "--verify", "HEAD")
    if code != 0:
        result["errors"]["path"] = ("The repository has no commits yet. Create a first "
                                    "commit so NEXUS can make isolated worktrees.")
        return result
    result["is_git_root"] = True
    result["suggested_name"] = root.name
    return result
