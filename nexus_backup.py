"""Safe backup, verification and restore of NEXUS data.

* SQLite is copied with the online backup API (never a raw file copy of a live
  database), then integrity-checked.
* Every backup has a manifest with SHA-256 hashes; verification recomputes them.
* Restore needs an exact typed confirmation, refuses while a worker/NEXUS is
  active, snapshots the current state first, and MOVES replaced data to a
  trash folder instead of deleting it.
* Git worktrees are NOT backed up (they are real Git branches on disk and can
  be large); they are never touched by backup or restore.
"""
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sqlite3
from pathlib import Path

from nexus_version import __version__
from supervisor_evidence import _is_reparse

SCHEMA_VERSION = 1
DB_NAME = "supervisor.sqlite3"
SETTING_FILES = ("projects.json", "preferences.json", "window-state.json")
DATA_FOLDERS = ("reports", "config-history")


class BackupError(RuntimeError):
    pass


class ConfirmationRequired(BackupError):
    pass


class WorkersActive(BackupError):
    pass


class BackupInvalid(BackupError):
    pass


def _now():
    return dt.datetime.now(dt.timezone.utc)


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _label(text):
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", str(text)).strip("-.")
    return cleaned[:40] or "backup"


def backup_database(source, destination):
    """Consistent copy of a live SQLite database via the backup API."""
    src = sqlite3.connect("file:%s?mode=ro" % Path(source).as_posix(), uri=True, timeout=30)
    try:
        dst = sqlite3.connect(destination)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()


def database_report(path):
    """Open read-only; return integrity result and row counts. Never raises."""
    try:
        db = sqlite3.connect("file:%s?mode=ro" % Path(path).as_posix(), uri=True, timeout=30)
        try:
            integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
            version = db.execute("PRAGMA user_version").fetchone()[0]
            tasks = db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
            events = db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            return {"integrity": integrity, "user_version": version,
                    "tasks": tasks, "events": events}
        finally:
            db.close()
    except sqlite3.Error as exc:
        return {"integrity": "error: %s" % type(exc).__name__, "user_version": None,
                "tasks": None, "events": None}


def _new_dir(root, label):
    root.mkdir(parents=True, exist_ok=True)
    stamp = _now().strftime("%Y%m%d-%H%M%S")
    name = "%s-%s" % (stamp, _label(label))
    n = 1
    while (root / name).exists() or (root / (name + ".partial")).exists():
        n += 1
        name = "%s-%s-%d" % (stamp, _label(label), n)
    return name


def _write_manifest(folder, label, source_home, database):
    files = {}
    for path in sorted(folder.rglob("*")):
        if path.is_file() and path.name != "manifest.json":
            files[path.relative_to(folder).as_posix()] = {
                "bytes": path.stat().st_size, "sha256": _sha256(path)}
    manifest = {"format": 1, "nexus_version": __version__,
                "created": _now().isoformat(timespec="seconds"), "label": label,
                "source": str(source_home), "files": files, "database": database}
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def create_backup(home, label="manual", backups_root=None):
    """Full backup of database, registry, settings and inspection reports."""
    home = Path(home).resolve()
    root = (Path(backups_root) if backups_root else home / "backups")
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve()
    name = _new_dir(root, label)
    partial = root / (name + ".partial")
    partial.mkdir()
    try:
        db_src = home / DB_NAME
        database = None
        if db_src.is_file():
            backup_database(db_src, partial / DB_NAME)
            database = database_report(partial / DB_NAME)
            if database["integrity"] != "ok":
                raise BackupError("Database integrity check failed: %s" % database["integrity"])
        for setting in SETTING_FILES:
            src = home / setting
            if src.is_file() and not _is_reparse(src):
                shutil.copyfile(src, partial / setting)
        for kept in DATA_FOLDERS:
            folder = home / kept
            if not folder.is_dir() or _is_reparse(folder):
                continue
            for dirpath, dirs, files in os.walk(folder, followlinks=False):
                dirs[:] = [d for d in dirs if not _is_reparse(Path(dirpath) / d)]
                for f in files:
                    src = Path(dirpath) / f
                    if _is_reparse(src):
                        continue
                    target = partial / kept / src.relative_to(folder)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(src, target)
        _write_manifest(partial, label, home, database)
        final = root / name
        os.replace(partial, final)
        return final
    except Exception:
        shutil.rmtree(partial, ignore_errors=True)  # only our own half-written folder
        raise


def snapshot_database(db_path, label):
    """DB-only snapshot placed in <db dir>/backups (used before migrations)."""
    db_path = Path(db_path)
    root = db_path.parent / "backups"
    name = _new_dir(root, label)
    folder = root / name
    folder.mkdir()
    backup_database(db_path, folder / DB_NAME)
    _write_manifest(folder, label, db_path.parent, database_report(folder / DB_NAME))
    return folder


def verify_backup(path):
    try:
        return _verify_backup(path)
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
        return {"ok": False, "problems": ["backup is malformed: " + type(exc).__name__],
                "manifest": None}


def _verify_backup(path):
    folder = Path(path)
    problems = []
    manifest = None
    try:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"ok": False, "problems": ["manifest.json missing or unreadable"],
                "manifest": None}
    for rel, meta in manifest.get("files", {}).items():
        target = (folder / rel)
        if not target.is_file():
            problems.append("missing file: " + rel)
        elif _sha256(target) != meta.get("sha256"):
            problems.append("checksum mismatch: " + rel)
    listed = set(manifest.get("files", {}))
    for path_ in folder.rglob("*"):
        if path_.is_file() and path_.name != "manifest.json":
            if path_.relative_to(folder).as_posix() not in listed:
                problems.append("unlisted file: " + path_.relative_to(folder).as_posix())
    if (folder / DB_NAME).is_file():
        report = database_report(folder / DB_NAME)
        if report["integrity"] != "ok":
            problems.append("database integrity: " + str(report["integrity"]))
    registry = folder / "projects.json"
    if registry.is_file():
        try:
            data = json.loads(registry.read_text(encoding="utf-8"))
            if not isinstance(data.get("projects"), dict):
                problems.append("projects.json has no projects object")
        except (OSError, ValueError):
            problems.append("projects.json is not valid JSON")
    return {"ok": not problems, "problems": problems, "manifest": manifest}


def list_backups(home):
    root = Path(home) / "backups"
    found = []
    if root.is_dir():
        for folder in sorted(root.iterdir()):
            if folder.is_dir() and not folder.name.endswith(".partial"):
                try:
                    m = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    m = {}
                found.append({"name": folder.name, "path": str(folder),
                              "created": m.get("created"), "label": m.get("label"),
                              "nexus_version": m.get("nexus_version")})
    return found


def workers_active(home):
    """Is a worker running (lock held or a task row in 'running')?"""
    from supervisor_lock import WorkerLock
    home = Path(home)
    reasons = []
    lock = home / "worker.lock"
    if lock.exists():
        try:
            with WorkerLock(lock):
                pass
        except RuntimeError:
            reasons.append("a supervisor worker holds the worker lock")
    db = home / DB_NAME
    if db.is_file():
        try:
            conn = sqlite3.connect("file:%s?mode=ro" % db.as_posix(), uri=True, timeout=10)
            try:
                n = conn.execute("SELECT COUNT(*) FROM tasks WHERE state='running'").fetchone()[0]
            finally:
                conn.close()
            if n:
                reasons.append("%d task(s) are marked running" % n)
        except sqlite3.Error:
            reasons.append("database state could not be read")
    return {"active": bool(reasons), "reasons": reasons}


def _instance_running(home):
    import nexus_desktop
    handle = nexus_desktop.acquire_single_instance(home)
    if handle is None:
        return True
    if os.name == "nt":
        import ctypes
        ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(handle))
    return False


def _validate_staged(staging):
    """A backup is data, not trusted configuration: re-check what restore would
    reactivate. Registry entries must keep the safe argv shape, and no task may
    come back pre-approved (approval must be given again by the owner)."""
    reg = staging / "projects.json"
    if reg.is_file():
        projects = json.loads(reg.read_text(encoding="utf-8")).get("projects")
        if not isinstance(projects, dict):
            raise BackupInvalid("Restored registry is malformed")
        from supervisor_app_lifecycle import validate_launch
        from supervisor_discovery import validate_discovery
        from supervisor_quality import validate_quality
        for name, cfg in projects.items():
            try:
                validate_launch(cfg.get("launch"))
                validate_discovery(cfg.get("discovery"))
                validate_quality(cfg.get("quality"))
            except (ValueError, AttributeError, TypeError) as exc:
                raise BackupInvalid("Restored project %r fails policy validation: %s" % (name, exc))
            tests = cfg.get("tests", []) if isinstance(cfg, dict) else None
            if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,48}", str(name)) or tests is None
                    or not isinstance(tests, list) or len(tests) > 8 or any(
                        not isinstance(c, list) or not 1 <= len(c) <= 20 or
                        any(not isinstance(a, str) or not a or "\x00" in a for a in c)
                        for c in tests)):
                raise BackupInvalid("Restored project %r has an invalid configuration" % name)
    db = staging / DB_NAME
    if db.is_file():
        conn = sqlite3.connect(db)
        try:
            conn.execute("UPDATE tasks SET state='awaiting_approval', max_rounds=0 "
                         "WHERE state IN ('approved','running')")
            conn.commit()
        finally:
            conn.close()


def _highest_task_number(home):
    """The highest task number this installation is known to have used: the current database's counter, plus the
    worktrees and reports that a restore leaves on disk (all that remains if the database was lost)."""
    highest = 0
    if (home / DB_NAME).is_file():
        try:
            conn = sqlite3.connect(home / DB_NAME)
            try:
                row = conn.execute("SELECT seq FROM sqlite_sequence WHERE name='tasks'").fetchone()
                highest = int(row[0]) if row else 0
            finally:
                conn.close()
        except (sqlite3.Error, ValueError, TypeError):
            pass                                  # damaged database: the folders below still count
    for folder, pattern in ((home / "worktrees", r".*-(\d{1,12})"),
                            (home / "worktrees-contained", r".*-(\d{1,12})"), (home / "reports", r"(\d{1,12})")):
        if folder.is_dir():
            for entry in folder.iterdir():
                found = re.fullmatch(pattern, entry.name)
                if found:
                    highest = max(highest, int(found[1]))
    return highest


def _reserve_task_numbers(db, highest):
    """Task numbers name branches and worktrees, so an older database must not count from where it was."""
    conn = sqlite3.connect(db)
    try:
        if not conn.execute("UPDATE sqlite_sequence SET seq=MAX(seq, ?) WHERE name='tasks'", (highest,)).rowcount:
            conn.execute("INSERT INTO sqlite_sequence(name, seq) VALUES('tasks', ?)", (highest,))
        conn.commit()
    finally:
        conn.close()


def restore_backup(path, home, confirm, check_instance=True):
    """Replace current data with a verified backup. Destructive => guarded."""
    folder = Path(path).resolve()
    home = Path(home).resolve()
    if confirm != "RESTORE " + folder.name:
        raise ConfirmationRequired(
            'Restoring replaces the current data. Confirm by supplying exactly: '
            'RESTORE %s' % folder.name)
    report = verify_backup(folder)
    if not report["ok"]:
        raise BackupInvalid("Backup failed verification: " + "; ".join(report["problems"]))
    if (home / DB_NAME).exists() and not (folder / DB_NAME).is_file():
        raise BackupInvalid("This backup contains no task database; restoring it would "
                            "empty your task history. Choose a complete backup.")
    active = workers_active(home)
    if active["active"]:
        raise WorkersActive("Cannot restore: " + "; ".join(active["reasons"]))
    if check_instance and _instance_running(home):
        raise WorkersActive("Cannot restore while NEXUS is open. Close NEXUS first.")
    safety = create_backup(home, label="pre-restore") if (home / DB_NAME).exists() \
        or (home / "projects.json").exists() else None
    stamp = _now().strftime("%Y%m%d-%H%M%S")
    trash = home / "restore-trash" / stamp
    staging = home / ".restore-staging"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    moved = []
    try:
        if (folder / DB_NAME).is_file():
            backup_database(folder / DB_NAME, staging / DB_NAME)  # via SQLite API again
            if database_report(staging / DB_NAME)["integrity"] != "ok":
                raise BackupInvalid("Staged database failed integrity check")
        for setting in SETTING_FILES:
            if (folder / setting).is_file():
                shutil.copyfile(folder / setting, staging / setting)
        for kept in DATA_FOLDERS:
            if (folder / kept).is_dir():
                shutil.copytree(folder / kept, staging / kept)
        _validate_staged(staging)
        if (staging / DB_NAME).is_file():
            _reserve_task_numbers(staging / DB_NAME, _highest_task_number(home))
        trash.mkdir(parents=True)
        replace = [DB_NAME, DB_NAME + "-wal", DB_NAME + "-shm", *SETTING_FILES, *DATA_FOLDERS]
        for name in replace:
            current = home / name
            if current.exists():
                os.replace(current, trash / name)
                moved.append(name)
        for item in staging.iterdir():
            os.replace(item, home / item.name)
        shutil.rmtree(staging, ignore_errors=True)
    except Exception:
        for name in moved:  # roll back to the pre-restore state
            target = home / name
            if target.exists():
                if target.is_dir():
                    shutil.rmtree(target)
                else:
                    target.unlink()
            os.replace(trash / name, target)
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return {"restored_from": str(folder), "safety_backup": str(safety) if safety else None,
            "trash": str(trash), "database": database_report(home / DB_NAME)
            if (home / DB_NAME).exists() else None}
