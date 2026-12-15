"""Independent, honest evidence collection for NEXUS task worktrees.

Design rules:
* Nothing is silently excluded. Anything not inspected is listed with a reason.
* The inventory is taken by walking the filesystem, not from git, so untracked,
  ignored-by-extension and binary files are all visible.
* Symbolic links and junctions are never followed.
* Secrets are listed by name/size but never previewed; previews are redacted.
* Check states use one fixed vocabulary; SKIPPED is never PASSED.
"""
import hashlib
import json
import os
import re
import stat
import subprocess
from pathlib import Path

STATES = ("PASSED", "FAILED", "SKIPPED", "NOT CONFIGURED", "NOT REQUESTED",
          "AWAITING REVIEW")

# Directories that are inventoried as a single skipped entry, never descended.
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".tox",
             ".mypy_cache", ".pytest_cache", ".cache"}
SECRET_NAME = re.compile(
    r"(^\.env($|\.)|secret|credential|password|private|token|api[_-]?key|"
    r"\.(pem|p12|pfx|key)$)", re.I)
SECRET_LINE = re.compile(
    # no leading [\w-]*: a search finds the word anywhere, and that prefix made long lines take quadratic time
    r"((api[_-]?key|[_-]pass(?![a-z])|password|passwd|pwd|secret|credential|token|private[_-]?key)[\w-]*|bearer|authorization)"
    r"[\"']?\s*[:=]|"
    r"-----BEGIN [A-Z ]*(PRIVATE KEY|CERTIFICATE)", re.I)
SECRET_TOKEN = re.compile(
    r"(sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16}|"
    r"xox[abp]-[A-Za-z0-9-]{10,}|sk_(live|test)_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{12,}|"
    r"npm_[A-Za-z0-9]{20,}|eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{5,}|"
    r"AIza[0-9A-Za-z_-]{30,}|glpat-[A-Za-z0-9_-]{15,}|hooks\.slack\.com/services/[A-Za-z0-9/]+|"
    r"[a-z][a-z0-9+.-]{0,40}://[^/\s:@]+:[^/\s@]+@)")
SECRET_KEY = re.compile(
    r"api[_-]?key|password|passwd|pwd|secret|credential|token|private[_-]?key|connection[_-]?string|"
    r"bearer|authorization", re.I)
# Usage counters such as "input_tokens": 912 are numbers, not credentials.
_COUNTER = r"(?:\w*?(?:input|output)_?tokens|(?:total|max|prompt|completion|reasoning|thinking)_?tokens)"
COUNTER_KEY = re.compile(_COUNTER + r"\Z", re.I)
COUNTER_PAIR = re.compile(r"(?<![\w-])" + _COUNTER + r"[\"']?\s*[:=]\s*(?:\d+|null)(?=\s*(?:[,}\]]|$))", re.I)
PEM_BLOCK = re.compile(r"-----BEGIN [A-Z ]*(PRIVATE KEY|CERTIFICATE)-----.*?(-----END [A-Z ]*(PRIVATE KEY|CERTIFICATE)-----|\Z)", re.S)
MAX_FILES = 50000
MAX_HASH_BYTES = 50 * 1024 * 1024
MAX_PREVIEW_BYTES = 250_000
MAX_PREVIEW_FILES = 12
PREVIEW_CHARS = 1500


def _is_reparse(path):
    """True for symlinks and Windows junctions / other reparse points."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool(getattr(st, "st_file_attributes", 0) &
                getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _edges(path, size):
    """SHA-256 over first and last 1 MiB + size: detects edits to files too big to hash."""
    digest = hashlib.sha256(str(size).encode())
    with open(path, "rb") as handle:
        digest.update(handle.read(1 << 20))
        if size > (1 << 20):
            handle.seek(max(0, size - (1 << 20)))
            digest.update(handle.read(1 << 20))
    return digest.hexdigest()


def _hash(path, limit):
    digest, total = hashlib.sha256(), 0
    sample = b""
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            if not sample:
                sample = chunk[:8192]
            total += len(chunk)
            if total > limit:
                total = os.path.getsize(path)
                return None, sample, total
            digest.update(chunk)
    return digest.hexdigest(), sample, total


def inventory(root, max_files=MAX_FILES, max_hash_bytes=MAX_HASH_BYTES):
    """Walk *root* and describe every file. Returns files, skipped, truncated."""
    root = Path(root).resolve(strict=True)
    files, skipped = {}, []
    truncated = False

    def skip(rel, reason, **extra):
        skipped.append({"path": rel, "reason": reason})
        try:
            extra.setdefault("link_target", os.readlink(root / rel))
        except (OSError, ValueError):
            pass
        files[rel] = dict({"bytes": None, "sha256": None, "binary": None,
                           "secret": bool(SECRET_NAME.search(rel)),
                           "skipped": reason}, **extra)

    for directory, dirs, names in os.walk(root, followlinks=False):
        base = Path(directory)
        keep = []
        for d in sorted(dirs):
            rel = (base / d).relative_to(root).as_posix()
            if d in SKIP_DIRS:
                skipped.append({"path": rel + "/", "reason": "excluded directory (changes inside are not inspected)"})
            elif _is_reparse(base / d):
                skip(rel, "symbolic link")
            else:
                keep.append(d)
        dirs[:] = keep
        for name in sorted(names):
            path = base / name
            rel = path.relative_to(root).as_posix()
            if len(files) >= max_files:
                truncated = True
                break
            if _is_reparse(path):
                skip(rel, "symbolic link")
                continue
            try:
                sha, sample, size = _hash(path, max_hash_bytes)
            except OSError as exc:
                skip(rel, "unreadable: " + type(exc).__name__)
                continue
            entry = {"bytes": size, "sha256": sha, "binary": b"\0" in sample,
                     "secret": bool(SECRET_NAME.search(rel)), "skipped": None}
            if sha is None:
                entry["skipped"] = "exceeds hash size limit"
                entry["edge_sha256"] = _edges(path, size)
                skipped.append({"path": rel, "reason": entry["skipped"]})
            files[rel] = entry
        if truncated:
            break
    return {"root": str(root), "files": files, "skipped": skipped,
            "truncated": truncated}


def diff_inventories(before, after):
    """Classify differences. A deleted+added pair with equal SHA is a rename."""
    b, a = before["files"], after["files"]
    added = {p: a[p] for p in a if p not in b}
    deleted = {p: b[p] for p in b if p not in a}
    def changed(p):
        x, y = a[p], b[p]
        if x["sha256"] is not None or y["sha256"] is not None:
            return x["sha256"] != y["sha256"]
        return (x.get("edge_sha256"), x.get("link_target"), x["bytes"]) != \
               (y.get("edge_sha256"), y.get("link_target"), y["bytes"])
    modified = [p for p in a if p in b and changed(p)]
    renamed, by_hash = [], {}
    for path, info in deleted.items():
        if info["sha256"] and info["bytes"]:
            by_hash.setdefault(info["sha256"], []).append(path)
    for path in sorted(list(added)):
        candidates = by_hash.get(added[path]["sha256"])
        if added[path]["sha256"] and added[path]["bytes"] and candidates:
            old = candidates.pop(0)
            renamed.append({"from": old, "to": path})
            del added[path]
            del deleted[old]

    def rows(mapping):
        return [dict(path=p, **{k: v[k] for k in ("bytes", "sha256", "binary", "secret")})
                for p, v in sorted(mapping.items())]

    return {"added": rows(added),
            "modified": [dict(path=p, before_sha256=b[p]["sha256"],
                              after_sha256=a[p]["sha256"], bytes=a[p]["bytes"],
                              binary=a[p]["binary"], secret=a[p]["secret"])
                         for p in sorted(modified)],
            "deleted": rows(deleted),
            "renamed": sorted(renamed, key=lambda r: r["to"])}


def _counts(key, item):
    """True when a secret-looking key only carries usage numbers."""
    def number(x):
        return x is None or isinstance(x, (int, float))
    if COUNTER_KEY.match(key):
        return number(item)
    return key.lower().endswith("tokens_details") and isinstance(item, dict) and all(map(number, item.values()))


def _redact_value(value):
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            key = str(key)
            name = "[REDACTED]" if SECRET_LINE.search(key) else SECRET_TOKEN.sub("[REDACTED]", key)
            if SECRET_KEY.search(key) and not _counts(key, item):
                out[name] = "[REDACTED]"
            else:
                out[name] = _redact_value(item)
        return out
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    if isinstance(value, str):
        return redact(value)
    return value


def _redact_line(line):
    # A whole JSON document (Claude Code prints one on a single line) is judged field by field, so one
    # counter named "input_tokens" no longer blanks the entire output.
    if line.lstrip().startswith(("{", "[")) and line.rstrip().endswith(("}", "]")):
        try:
            value = json.loads(line)
            if isinstance(value, (dict, list)):
                return json.dumps(_redact_value(value), indent=1, ensure_ascii=False)
        except (ValueError, RecursionError):
            pass
    if SECRET_LINE.search(COUNTER_PAIR.sub("", line)):
        return "[REDACTED]"
    return SECRET_TOKEN.sub("[REDACTED]", line)


def redact(text):
    return "\n".join(_redact_line(line) for line in PEM_BLOCK.sub("[REDACTED]", str(text)).splitlines())


def safe_preview(root, rel, max_chars=PREVIEW_CHARS):
    """Return {'text': str|None, 'truncated': bool, 'reason': str|None}."""
    root = Path(root).resolve(strict=True)
    if SECRET_NAME.search(rel):
        return {"path": rel, "text": None, "truncated": False,
                "reason": "secret-like file name; content withheld"}
    path = root / rel
    try:
        if _is_reparse(path) or not path.resolve().is_relative_to(root):
            return {"path": rel, "text": None, "truncated": False,
                    "reason": "outside worktree or symbolic link"}
        if path.stat().st_size > MAX_PREVIEW_BYTES:
            return {"path": rel, "text": None, "truncated": False,
                    "reason": "file exceeds preview size limit"}
        raw = path.read_bytes()
    except OSError as exc:
        return {"path": rel, "text": None, "truncated": False,
                "reason": "unreadable: " + type(exc).__name__}
    if b"\0" in raw[:8192]:
        return {"path": rel, "text": None, "truncated": False,
                "reason": "binary file; no text preview"}
    text = redact(raw.decode("utf-8", errors="replace"))
    return {"path": rel, "text": text[:max_chars],
            "truncated": len(text) > max_chars, "reason": None}


def test_state(results, configured):
    """Map executed test results to the fixed state vocabulary."""
    if not configured:
        return "NOT CONFIGURED"
    if not results:
        return "SKIPPED"
    return "PASSED" if all(r["code"] == 0 for r in results) else "FAILED"


def identify_executable(name_or_path, version_args=("--version",), timeout=20):
    """Resolve an executable and ask it for its version; never guess."""
    import shutil
    info = {"requested": str(name_or_path), "found": False, "path": None,
            "version": None, "exit_code": None, "error": None}
    resolved = shutil.which(str(name_or_path))
    if not resolved:
        info["error"] = "executable not found on PATH"
        return info
    info.update(found=True, path=resolved)
    try:
        done = subprocess.run([resolved, *version_args], capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              timeout=timeout, stdin=subprocess.DEVNULL, shell=False)
        info["exit_code"] = done.returncode
        out = (done.stdout or done.stderr).strip().splitlines()
        info["version"] = out[0][:120] if out and done.returncode == 0 else None
        if done.returncode:
            info["error"] = "version command exited " + str(done.returncode)
    except (OSError, subprocess.TimeoutExpired) as exc:
        info["error"] = type(exc).__name__
    return info


def _git(root, *args):
    try:
        done = subprocess.run(["git", "-C", str(root), "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", *args], capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              timeout=120, stdin=subprocess.DEVNULL, shell=False)
        return done.returncode, done.stdout
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, type(exc).__name__


SECRET_ENV = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH)", re.I)


def scrubbed_env(environ=None):
    """Environment for test commands/launchers: secret-looking variables removed."""
    source = os.environ if environ is None else environ
    return {k: v for k, v in source.items() if not SECRET_ENV.search(k)}


GUARDED = (".git", ".claude/settings.json", ".claude/settings.local.json",
           ".gitattributes", ".gitmodules")


def guard_snapshot(root):
    """Hashes of files whose modification would change how git/Claude behave."""
    root = Path(root)
    snap = {}
    for rel in GUARDED:
        p = root / rel
        snap[rel] = (hashlib.sha256(p.read_bytes()).hexdigest()
                     if p.is_file() and not _is_reparse(p) else
                     "directory" if p.exists() else None)
    claude = root / ".claude"
    snap[".claude/"] = sorted(x.name for x in claude.iterdir()) if claude.is_dir() else None
    return snap


def guard_verify(root, snap):
    """Return human-readable violations (empty list = untouched)."""
    now = guard_snapshot(root)
    return ["%s changed after the Claude call" % k for k in snap if now.get(k) != snap[k]]


def failures_blocking(failures):
    return any("git status unavailable" in f for f in failures)


def collect(root, before, max_previews=MAX_PREVIEW_FILES):
    """Compare the current tree with *before* and build the evidence block."""
    after = inventory(root)
    changes = diff_inventories(before, after)
    failures = []
    complete = True
    for label, inv in (("before", before), ("after", after)):
        if inv["truncated"]:
            complete = False
            failures.append(f"{label} inventory truncated at file limit; added/deleted results are unreliable")
    code, status = _git(root, "status", "--porcelain=v1", "--untracked-files=all")
    git = {"available": code == 0, "status": redact(status) if code == 0 else ""}
    if code != 0:
        failures.append("git status unavailable: " + status[:80])
    else:
        _, stat_out = _git(root, "diff", "--stat", "HEAD")
        git["diff_stat"] = stat_out[:3000]
    previews = []
    for item in changes["added"] + changes["modified"]:
        if len(previews) >= max_previews:
            failures.append("preview limit reached; remaining files not previewed")
            break
        previews.append(safe_preview(root, item["path"]))
    summary = {k: len(v) for k, v in changes.items()}
    summary["skipped_inspection"] = len(after["skipped"])
    return {"complete": complete and not failures_blocking(failures), "changes": changes, "git": git, "previews": previews,
            "summary": summary, "skipped": after["skipped"],
            "inspection_failures": failures,
            "after_file_count": len(after["files"])}
