"""Shared hygiene for acceptance suites that install NEXUS.

All installer-based suites share ONE per-user registry key (the installer's fixed AppId) plus the Start Menu entry,
so two suites must never overlap and a leftover install from an earlier run would contaminate the next one.
* installer_lock(): exclusive cross-process lock (second suite waits up to a timeout, then fails loudly);
* stale_install_report(): describes any pre-existing install (location, whether its files/process exist);
* cleanup_verified(): after uninstall, proves the registry key, shortcut and files are gone.
"""
import atexit
import os
import subprocess
import sys
import tempfile
import time
import winreg
from pathlib import Path

KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{9D4B2C6E-6B1A-4C7E-8E43-5A1F0B7A2C11}_is1"
START = Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/NEXUS.lnk"
LOCK = Path(tempfile.gettempdir()) / "nexus-acceptance-installer.lock"
INFO = LOCK.with_suffix(".info")
_handle = None


def installer_lock(name, timeout=900):
    """Hold an exclusive lock for this process's lifetime (msvcrt byte-range lock on a shared file)."""
    import msvcrt
    global _handle
    deadline = time.time() + timeout
    _handle = open(LOCK, "a+b")
    while True:
        try:
            _handle.seek(0)
            msvcrt.locking(_handle.fileno(), msvcrt.LK_NBLCK, 1)
            INFO.write_text("%s pid=%d\n" % (name, os.getpid()))  # side file: the locked byte range cannot be read
            break
        except OSError:
            if time.time() > deadline:
                try:
                    holder = INFO.read_text(errors="replace").strip()
                except OSError:
                    holder = "unknown"
                raise SystemExit("another installer-based acceptance suite holds the lock (%s)" % holder)
            time.sleep(5)

    def release():
        try:
            _handle.seek(0)
            msvcrt.locking(_handle.fileno(), msvcrt.LK_UNLCK, 1)
            _handle.close()
        except (OSError, ValueError):
            pass
    atexit.register(release)


def reg_value(name="DisplayVersion"):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def stale_install_report():
    """Empty string if clean; otherwise a human-readable description of what is installed and why it matters."""
    version = reg_value()
    if version is None and not START.exists():
        return ""
    loc = reg_value("InstallLocation")
    parts = ["registry DisplayVersion=%r" % version, "InstallLocation=%r" % loc, "start-menu shortcut=%s" % START.exists()]
    if loc:
        exe = Path(loc) / "NEXUS.exe"
        parts.append("NEXUS.exe present=%s" % exe.exists())
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq NEXUS.exe", "/NH"], capture_output=True, text=True).stdout
        parts.append("NEXUS processes running=%s" % ("NEXUS.exe" in out))
    return "; ".join(parts)


def cleanup_verified(app_dir):
    """True only if no registration, shortcut or program files remain. Returns (ok, detail)."""
    problems = []
    if reg_value() is not None:
        problems.append("registry key still present (%r)" % reg_value("InstallLocation"))
    if START.exists():
        problems.append("Start Menu shortcut still present")
    if (Path(app_dir) / "NEXUS.exe").exists():
        problems.append("NEXUS.exe still present")
    return (not problems, "; ".join(problems) or "registry, shortcut and files all removed")
