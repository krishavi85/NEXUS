import json
import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

import nexus_backup as nb
from supervisor_core import Store
from supervisor_lock import WorkerLock


def make_home(tmp):
    home = Path(tmp) / "home"
    home.mkdir()
    store = Store(home / "supervisor.sqlite3")
    for i in range(5):
        store.queue("proj", "objective %d" % i)
    store.close()
    (home / "projects.json").write_text(json.dumps(
        {"schema": 1, "projects": {"proj": {"path": "C:\\x"}}}))
    (home / "preferences.json").write_text('{"accent": "gold"}')
    (home / "reports" / "1").mkdir(parents=True)
    (home / "reports" / "1" / "round-1.json").write_text('{"round": 1}')
    return home


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = make_home(self.tmp.name)

    def tasks(self, path):
        db = sqlite3.connect(path)
        try:
            return db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
        finally:
            db.close()

    def test_backup_contains_everything_and_verifies(self):
        b = nb.create_backup(self.home, label="manual")
        for name in ("supervisor.sqlite3", "projects.json", "preferences.json",
                     "reports/1/round-1.json", "manifest.json"):
            self.assertTrue((b / name).is_file(), name)
        report = nb.verify_backup(b)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["manifest"]["database"]["tasks"], 5)
        self.assertEqual(report["manifest"]["database"]["integrity"], "ok")
        self.assertEqual(self.tasks(b / "supervisor.sqlite3"), 5)

    def next_task_id(self):
        store = Store(self.home / "supervisor.sqlite3")
        try:
            return store.queue("proj", "after restore")
        finally:
            store.close()

    def restore(self, backup):
        nb.restore_backup(backup, self.home, confirm="RESTORE " + backup.name, check_instance=False)

    def test_restoring_an_older_backup_never_reissues_task_numbers(self):
        older = nb.create_backup(self.home, label="older")          # tasks 1-5
        store = Store(self.home / "supervisor.sqlite3")
        store.queue("proj", "six")
        store.queue("proj", "seven")                                # their branches and worktrees stay on disk
        store.close()
        self.restore(older)
        self.assertEqual(self.next_task_id(), 8)

    def test_restore_after_losing_the_database_skips_numbers_still_on_disk(self):
        older = nb.create_backup(self.home, label="older")
        (self.home / "supervisor.sqlite3").unlink()
        (self.home / "worktrees" / "my-proj-9").mkdir(parents=True)
        (self.home / "reports" / "11").mkdir()
        self.restore(older)
        self.assertEqual(self.next_task_id(), 12)

    def test_backup_consistent_while_database_is_being_written(self):
        stop = threading.Event()

        def writer():
            store = Store(self.home / "supervisor.sqlite3")
            n = 0
            while not stop.is_set():
                store.queue("proj", "live %d" % n)
                n += 1
            store.close()

        t = threading.Thread(target=writer)
        t.start()
        try:
            backups = [nb.create_backup(self.home, label="live%d" % i) for i in range(3)]
        finally:
            stop.set()
            t.join()
        for b in backups:
            self.assertTrue(nb.verify_backup(b)["ok"])

    def test_tampered_file_detected(self):
        b = nb.create_backup(self.home)
        (b / "projects.json").write_text('{"schema":1,"projects":{}}')
        r = nb.verify_backup(b)
        self.assertFalse(r["ok"])
        self.assertTrue(any("projects.json" in p for p in r["problems"]))

    def test_corrupt_database_detected_not_trusted(self):
        b = nb.create_backup(self.home)
        db = b / "supervisor.sqlite3"
        data = bytearray(db.read_bytes())
        data[2000:2100] = b"\xff" * 100
        db.write_bytes(bytes(data))
        self.assertFalse(nb.verify_backup(b)["ok"])

    def test_symlinked_reports_not_followed(self):
        outside = Path(self.tmp.name) / "outside.txt"
        outside.write_text("do not copy")
        try:
            os.symlink(outside, self.home / "reports" / "1" / "evil.txt")
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not permitted")
        b = nb.create_backup(self.home)
        self.assertFalse((b / "reports" / "1" / "evil.txt").exists())

    @unittest.skipUnless(os.name == "nt", "Windows junctions")
    def test_junction_in_reports_not_followed(self):
        import subprocess
        outside = Path(self.tmp.name) / "outside_dir"
        outside.mkdir()
        (outside / "leak.txt").write_text("must not be copied")
        junction = self.home / "reports" / "jct"
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(outside)],
                              capture_output=True, text=True)
        self.assertEqual(made.returncode, 0, made.stderr)
        self.addCleanup(lambda: os.rmdir(junction) if junction.exists() else None)
        b = nb.create_backup(self.home)
        self.assertFalse((b / "reports" / "jct").exists())
        self.assertTrue(nb.verify_backup(b)["ok"])

    def test_restore_requires_exact_confirmation_and_changes_nothing_otherwise(self):
        b = nb.create_backup(self.home)
        s = Store(self.home / "supervisor.sqlite3"); s.queue("proj", "after"); s.close()
        with self.assertRaises(nb.ConfirmationRequired):
            nb.restore_backup(b, self.home, confirm="yes")
        self.assertEqual(self.tasks(self.home / "supervisor.sqlite3"), 6)

    def test_restore_roundtrip_keeps_safety_backup_and_trash(self):
        b = nb.create_backup(self.home)
        s = Store(self.home / "supervisor.sqlite3"); s.queue("proj", "after"); s.close()
        (self.home / "projects.json").write_text('{"schema":1,"projects":{}}')
        result = nb.restore_backup(b, self.home, confirm="RESTORE " + b.name,
                                   check_instance=False)
        self.assertEqual(self.tasks(self.home / "supervisor.sqlite3"), 5)
        self.assertIn("proj", json.loads((self.home / "projects.json").read_text())["projects"])
        safety = Path(result["safety_backup"])
        self.assertTrue(nb.verify_backup(safety)["ok"])
        self.assertEqual(self.tasks(safety / "supervisor.sqlite3"), 6)  # pre-restore state kept
        self.assertTrue(Path(result["trash"]).exists())  # nothing deleted

    def test_restore_refused_while_worker_active(self):
        b = nb.create_backup(self.home)
        with WorkerLock(self.home / "worker.lock"):
            with self.assertRaises(nb.WorkersActive):
                nb.restore_backup(b, self.home, confirm="RESTORE " + b.name,
                                  check_instance=False)
        self.assertEqual(self.tasks(self.home / "supervisor.sqlite3"), 5)

    def test_restore_refused_with_running_task_row(self):
        b = nb.create_backup(self.home)
        db = sqlite3.connect(self.home / "supervisor.sqlite3")
        db.execute("UPDATE tasks SET state='running' WHERE id=1"); db.commit(); db.close()
        self.assertTrue(nb.workers_active(self.home)["active"])
        with self.assertRaises(nb.WorkersActive):
            nb.restore_backup(b, self.home, confirm="RESTORE " + b.name,
                              check_instance=False)

    def test_restore_rejects_corrupt_backup_before_touching_data(self):
        b = nb.create_backup(self.home)
        (b / "supervisor.sqlite3").write_bytes(b"not a database")
        with self.assertRaises(nb.BackupInvalid):
            nb.restore_backup(b, self.home, confirm="RESTORE " + b.name,
                              check_instance=False)
        self.assertEqual(self.tasks(self.home / "supervisor.sqlite3"), 5)

    def _reseal(self, b):
        m = json.loads((b / "manifest.json").read_text())
        for rel in [r for r in m["files"] if not (b / r).is_file()]:
            del m["files"][rel]
        for rel in m["files"]:
            m["files"][rel] = {"bytes": (b / rel).stat().st_size, "sha256": nb._sha256(b / rel)}
        (b / "manifest.json").write_text(json.dumps(m))

    def test_restore_revalidates_tampered_but_resealed_registry(self):
        b = nb.create_backup(self.home)
        (b / "projects.json").write_text(json.dumps(
            {"schema": 1, "projects": {"proj": {"tests": ["powershell -c evil"]}}}))
        self._reseal(b)
        self.assertTrue(nb.verify_backup(b)["ok"])  # hashes alone cannot catch this
        with self.assertRaises(nb.BackupInvalid):
            nb.restore_backup(b, self.home, confirm="RESTORE " + b.name, check_instance=False)
        self.assertEqual(self.tasks(self.home / "supervisor.sqlite3"), 5)

    def test_restore_never_brings_back_preapproved_tasks(self):
        db = sqlite3.connect(self.home / "supervisor.sqlite3")
        db.execute("UPDATE tasks SET state='approved', max_rounds=3 WHERE id=2"); db.commit(); db.close()
        b = nb.create_backup(self.home)
        db = sqlite3.connect(self.home / "supervisor.sqlite3")
        db.execute("UPDATE tasks SET state='awaiting_approval' WHERE id=2"); db.commit(); db.close()
        nb.restore_backup(b, self.home, confirm="RESTORE " + b.name, check_instance=False)
        db = sqlite3.connect(self.home / "supervisor.sqlite3")
        self.assertEqual(db.execute("SELECT state FROM tasks WHERE id=2").fetchone()[0], "awaiting_approval")
        db.close()

    def test_malformed_manifest_never_raises(self):
        b = nb.create_backup(self.home)
        (b / "manifest.json").write_text('{"files": [1,2,3]}')
        self.assertFalse(nb.verify_backup(b)["ok"])

    def test_restore_of_backup_without_database_refused(self):
        b = nb.create_backup(self.home)
        (b / "supervisor.sqlite3").unlink()
        self._reseal(b)
        with self.assertRaises(nb.BackupInvalid):
            nb.restore_backup(b, self.home, confirm="RESTORE " + b.name, check_instance=False)
        self.assertEqual(self.tasks(self.home / "supervisor.sqlite3"), 5)

    def test_restore_rejects_invalid_launch_policy(self):
        b = nb.create_backup(self.home)
        (b / "projects.json").write_text(json.dumps({"schema": 1, "projects": {"proj": {
            "tests": [], "launch": {"argv": ["powershell", "-c", "x"], "port_arg": "", "ready_path": "/", "timeout": 5}}}}))
        self._reseal(b)
        with self.assertRaises(nb.BackupInvalid):
            nb.restore_backup(b, self.home, confirm="RESTORE " + b.name, check_instance=False)

    def test_list_backups_and_no_automatic_deletion(self):
        a = nb.create_backup(self.home, label="a")
        b = nb.create_backup(self.home, label="b")
        names = [x["name"] for x in nb.list_backups(self.home)]
        self.assertIn(a.name, names)
        self.assertIn(b.name, names)

    def test_label_cannot_escape_backup_directory(self):
        b = nb.create_backup(self.home, label="..\\..\\evil/../x")
        self.assertEqual(b.parent, (self.home / "backups").resolve())

    def test_backups_do_not_recursively_include_backups(self):
        nb.create_backup(self.home, label="one")
        two = nb.create_backup(self.home, label="two")
        self.assertFalse((two / "backups").exists())

    def test_the_configuration_history_is_backed_up_and_restored_with_its_registry(self):
        history = self.home / "config-history" / "proj.jsonl"
        history.parent.mkdir()
        history.write_text("first\n")
        backup = nb.create_backup(self.home, label="manual")
        history.write_text("first\nsecond\n")
        self.restore(backup)
        self.assertEqual(history.read_text(), "first\n")

    def test_restoring_a_backup_without_history_drops_the_newer_history(self):
        backup = nb.create_backup(self.home, label="old")
        history = self.home / "config-history" / "proj.jsonl"
        history.parent.mkdir()
        history.write_text("newer\n")
        self.restore(backup)
        self.assertFalse(history.exists())

class MigrationTests(unittest.TestCase):
    def test_new_db_gets_schema_version_and_legacy_db_migrates_with_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "supervisor.sqlite3"
            legacy = sqlite3.connect(db_path)
            legacy.executescript("""
              CREATE TABLE tasks(id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT NOT NULL,
                objective TEXT NOT NULL, state TEXT NOT NULL, max_rounds INTEGER NOT NULL DEFAULT 0,
                round_number INTEGER NOT NULL DEFAULT 0, worktree TEXT, branch TEXT, session TEXT,
                verdict TEXT, created TEXT, updated TEXT);
              CREATE TABLE events(id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER NOT NULL,
                kind TEXT, message TEXT, time TEXT);
              INSERT INTO tasks(project,objective,state) VALUES('p','legacy task','accepted');
            """)
            legacy.commit(); legacy.close()
            store = Store(db_path)
            version = store.db.execute("PRAGMA user_version").fetchone()[0]
            count = store.db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
            store.close()
            self.assertEqual(version, nb.SCHEMA_VERSION)
            self.assertEqual(count, 1)  # history preserved
            pre = list((Path(tmp) / "backups").glob("*pre-migration-*"))
            self.assertEqual(len(pre), 1)  # snapshot taken before migrating
            self.assertTrue(nb.verify_backup(pre[0])["ok"] or
                            (pre[0] / "supervisor.sqlite3").is_file())

    def test_database_from_newer_nexus_is_refused_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "supervisor.sqlite3"
            s = Store(db_path); s.close()
            raw = sqlite3.connect(db_path)
            raw.execute("PRAGMA user_version=%d" % (nb.SCHEMA_VERSION + 5)); raw.commit(); raw.close()
            with self.assertRaises(RuntimeError) as ctx:
                Store(db_path)
            self.assertIn("newer", str(ctx.exception))
            raw = sqlite3.connect(db_path)
            self.assertEqual(raw.execute("PRAGMA user_version").fetchone()[0], nb.SCHEMA_VERSION + 5)
            raw.close()


if __name__ == "__main__":
    unittest.main()

