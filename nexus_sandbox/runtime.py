"""A private copy of this Python for contained runs.

A container can only read what grants "ALL APPLICATION PACKAGES" access. Changing the installed Python's
permissions needs administrator rights and would be a change to the machine, so NEXUS keeps its own copy of
the interpreter and standard library (no installed packages) and grants read on that folder only.
"""
import hashlib
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import uuid
from pathlib import Path

ALL_APPLICATION_PACKAGES = "*S-1-15-2-1"
SKIP = {"__pycache__", "site-packages", "test", "tests", "idlelib", "turtledemo"}
REPARSE_POINT = 0x400                                  # a junction, symlink or mount point


def cache_root():
    home = Path(os.environ.get("NEXUS_HOME") or Path.home() / ".claude-chatgpt-bridge")
    return home / "sandbox-runtime"


def _installation(folder):
    """((major, minor), folder) when folder holds a whole Python installation, else None."""
    folder = Path(folder)
    exe = folder / "python.exe"
    if not exe.is_file() or exe.stat().st_size < 10000 or not (folder / "Lib").is_dir() \
            or not (folder / "DLLs").is_dir():
        return None
    for dll in folder.glob("python3*.dll"):
        found = re.fullmatch(r"python(3)(\d+)\.dll", dll.name, re.I)
        if found:
            return (int(found[1]), int(found[2])), folder
    return None


def _registered():
    """Installations the Python installers register (PEP 514), for this user and for the machine."""
    import winreg
    found = []
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, r"Software\Python\PythonCore") as core:
                for index in range(winreg.QueryInfoKey(core)[0]):
                    name = winreg.EnumKey(core, index)
                    version = re.match(r"(\d+)\.(\d+)", name)
                    try:
                        with winreg.OpenKey(core, name + r"\InstallPath") as key:
                            where = winreg.QueryValue(key, None)
                    except OSError:
                        continue
                    if version and where:
                        found.append((int(version[1]), int(version[2]), Path(where)))
        except OSError:
            continue
    return found


def _from_path():
    """Absolute PATH entries only: a relative one would mean whatever folder the app was started from."""
    folders = []
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        entry = entry.strip().strip('"')
        if entry and Path(entry).is_absolute():
            folders.append(Path(entry))
    return folders


def find_installed_python(registered=None, path_dirs=None):
    """(folder, (major, minor)) of the newest real Python installation on this machine, or None.

    The installed app has no interpreter of its own, so the container's private copy comes from one the owner
    already has. The Microsoft Store stub is not a Python, and a virtual environment points at its base.
    """
    candidates = []
    for major, minor, folder in (_registered() if registered is None else registered):
        candidates.append(_installation(folder))
    for folder in (_from_path() if path_dirs is None else path_dirs):
        folder = Path(folder)
        if "windowsapps" in (part.lower() for part in folder.parts):
            continue
        config = folder.parent / "pyvenv.cfg"
        if config.is_file():
            try:
                home = re.search(r"^home\s*=\s*(.+)$", config.read_text(encoding="utf-8", errors="replace"),
                                 re.M | re.I)
            except OSError:
                home = None
            where = Path(home[1].strip()) if home else None
            if where and where.is_absolute() and "windowsapps" not in (p.lower() for p in where.parts):
                candidates.append(_installation(where))
        else:
            candidates.append(_installation(folder))
    candidates = [c for c in candidates if c]
    if not candidates:
        return None
    version, folder = max(candidates, key=lambda c: c[0])          # the first of equals: registered ones come first
    return folder, version


def python_source():
    """(folder to copy, name for the copy). Source runs copy the Python they run on; the installed app finds one."""
    if not getattr(sys, "frozen", False):
        return Path(sys.base_prefix), "%d.%d.%d" % sys.version_info[:3]
    found = find_installed_python()
    if found is None:
        raise OSError("Install Python for all projects that need it (python.org, any 3.x). The installed NEXUS app "
                      "has no Python of its own to give the container.")
    folder, version = found
    dll = next(folder.glob("python%d%d.dll" % version))
    stamp = hashlib.sha256(("%s|%d|%d" % (folder, dll.stat().st_size, dll.stat().st_mtime_ns)).encode()).hexdigest()
    return folder, "%d.%d-%s" % (version + (stamp[:8],))


def _link(entry):
    """True for a junction, symlink or mount point: whatever it points at is not part of the installation."""
    info = entry.stat(follow_symlinks=False)
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & REPARSE_POINT)


def _copy_installation(source, target):
    """Copy what a contained Python needs. A link anywhere in it stops the copy: following one could put files
    from elsewhere on the machine where contained code can read them."""
    def refuse(entry):
        raise OSError("The Python at %s contains a link (%s), so NEXUS will not copy it for the container. Use "
                      "an ordinary Python installation." % (source, entry.path))

    def tree(here, there):
        there.mkdir()
        for entry in os.scandir(here):
            if entry.name in SKIP:
                continue
            if _link(entry):
                refuse(entry)
            if entry.is_dir(follow_symlinks=False):
                tree(Path(entry.path), there / entry.name)
            elif entry.is_file(follow_symlinks=False):
                shutil.copy2(entry.path, there / entry.name, follow_symlinks=False)

    for entry in os.scandir(source):
        if entry.is_file(follow_symlinks=False) and entry.name.lower().endswith((".exe", ".dll", ".zip")):
            if _link(entry):
                refuse(entry)
            shutil.copy2(entry.path, target / entry.name, follow_symlinks=False)
    for folder in ("DLLs", "Lib"):
        entry = next(e for e in os.scandir(source) if e.name == folder)
        if _link(entry):
            refuse(entry)
        tree(source / folder, target / folder)


def python_runtime():
    """Path of python.exe in the private copy, made once per Python version.

    Built beside the final folder and moved into place in one step, so a second run starting at the same time
    either finds it complete or builds its own and gives way: nobody ever sees half a copy.
    """
    source, tag = python_source()
    root = cache_root()
    target = root / ("python-" + tag)
    if (target / "nexus-runtime-ready").is_file():
        return target / "python.exe"
    root.mkdir(parents=True, exist_ok=True)
    for old in root.glob("python-*.building-*"):                    # left by a run that was killed
        try:
            if time.time() - old.stat().st_mtime > 86400:
                shutil.rmtree(old, ignore_errors=True)
        except OSError:
            pass
    building = root / ("python-%s.building-%d-%s" % (tag, os.getpid(), uuid.uuid4().hex[:8]))
    try:
        building.mkdir()
        done = subprocess.run([os.path.join(os.environ["SystemRoot"], "System32", "icacls.exe"), str(building),
                               "/grant", ALL_APPLICATION_PACKAGES + ":(OI)(CI)(RX)"], capture_output=True, text=True)
        if done.returncode:
            raise OSError("cannot grant read access to the sandbox runtime: " + done.stderr.strip()[:200])
        _copy_installation(source, building)
        (building / "nexus-runtime-ready").write_text("ready\n", encoding="utf-8")
        for attempt in range(2):
            try:
                os.rename(building, target)
                break
            except OSError:
                if (target / "nexus-runtime-ready").is_file():       # another run finished first
                    break
                if attempt:
                    raise
                shutil.rmtree(target, ignore_errors=True)             # an unfinished copy from an older version
    finally:
        shutil.rmtree(building, ignore_errors=True)
    return target / "python.exe"
