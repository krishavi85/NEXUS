"""Dependency, authentication and storage diagnostics. Read-only, no secrets."""
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

import supervisor_evidence as evidence
from nexus_version import COMMIT, __version__

WEBVIEW2_KEYS = (
    (r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}", "HKLM"),
    (r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}", "HKLM"),
    (r"Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}", "HKCU"),
)
_CACHE = {}


def webview2_version():
    """Installed Evergreen WebView2 Runtime version, or None."""
    if os.name != "nt":
        return None
    import winreg
    for key, hive in WEBVIEW2_KEYS:
        try:
            root = winreg.HKEY_LOCAL_MACHINE if hive == "HKLM" else winreg.HKEY_CURRENT_USER
            with winreg.OpenKey(root, key) as handle:
                value, _ = winreg.QueryValueEx(handle, "pv")
                if value and value != "0.0.0.0":
                    return str(value)
        except OSError:
            continue
    return None


def claude_auth(executable):
    """Return only whether Claude Code is signed in and how. Never e-mail/org."""
    try:
        done = subprocess.run([executable, "auth", "status"], capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              timeout=30, stdin=subprocess.DEVNULL, shell=False)
        data = json.loads(done.stdout)
        return {"checked": True, "logged_in": bool(data.get("loggedIn")),
                "method": str(data.get("authMethod", ""))[:40] or None, "error": None}
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return {"checked": False, "logged_in": None, "method": None,
                "error": type(exc).__name__}


def _cached(key, ttl, fn):
    now = time.monotonic()
    hit = _CACHE.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    value = fn()
    _CACHE[key] = (now, value)
    return value


def collect(registry, database, reports, tree_base):
    claude = _cached("claude", 60, lambda: evidence.identify_executable("claude"))
    auth = (_cached("auth", 60, lambda: claude_auth(claude["path"]))
            if claude["found"] else {"checked": False, "logged_in": None,
                                      "method": None, "error": "Claude Code not found"})
    git = _cached("git", 60, lambda: evidence.identify_executable("git"))
    wv = webview2_version()

    def where(path):
        path = Path(path)
        return {"path": str(path), "exists": path.exists()}

    return {
        "version": __version__,
        "build_commit": COMMIT,
        "python": platform.python_version(),
        "frozen": bool(getattr(sys, "frozen", False)),
        "platform": platform.platform(),
        "claude": {**claude, "auth": auth},
        "git": git,
        "webview2": {"found": wv is not None, "version": wv},
        "storage": {"registry": where(registry), "database": where(database),
                    "reports": where(reports), "worktrees": where(tree_base),
                    "data_directory": where(Path(database).parent)},
        "supervisor": {"deterministic_inspection_core": True,
                       "chatgpt_connected": False,
                       "note": "No live ChatGPT connection exists; review is "
                               "performed by the local deterministic engine."},
    }
