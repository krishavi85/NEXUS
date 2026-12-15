"""Regressions for the findings of the independent review of PR 17 (head 588fc51). Windows only."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

if os.name != "nt":
    raise unittest.SkipTest("Windows only: it needs the Windows container code")

from nexus_sandbox import executor as ex
from supervisor_core import Store


class StagingTests(unittest.TestCase):
    def test_digests_never_follow_a_junction_out_of_the_staged_copy(self):
        with tempfile.TemporaryDirectory() as base:
            stage, outside = Path(base, "stage"), Path(base, "outside")
            stage.mkdir()
            outside.mkdir()
            (stage / "a.txt").write_text("inside")
            (outside / "secret.txt").write_text("outside the approved copy")
            subprocess.run(["cmd", "/c", "mklink", "/J", str(stage / "lnk"), str(outside)], check=True,
                           capture_output=True)
            seen = ex._digests(stage)
            self.assertEqual(sorted(seen), ["a.txt"])
            self.assertTrue((outside / "secret.txt").exists())          # and nothing there was touched

    def test_a_committed_editor_folder_is_reported_up_front_not_after_the_work(self):
        with tempfile.TemporaryDirectory() as base:
            tree = Path(base).resolve()
            (tree / ".vscode").mkdir()
            (tree / ".vscode" / "settings.json").write_text("{}")
            (tree / "a.py").write_text("x = 1\n")
            self.assertFalse(ex.can_copy(tree, ".vscode/settings.json"))
            self.assertTrue(ex.can_copy(tree, "a.py"))


class SavedVariableGuardTests(unittest.TestCase):
    def flagged(self, saved):
        with patch.object(ex, "_saved_environment", lambda: saved):
            return ex.exposed_secrets()

    def test_ordinary_secret_names_and_connection_strings_are_caught(self):
        saved = {"DB_PASS": "x", "PWD": "x", "MYSQL_PWD": "x", "DATABASE_URL": "postgres-host-only",
                 "COOKIE": "x", "CONN_STR": "x", "REPORTING": "Server=db;Password=hunter2;User=a",
                 "PGPASSWORD": "x"}
        self.assertEqual(sorted(self.flagged(saved)), sorted(saved))

    def test_ordinary_variables_are_not_flagged(self):
        saved = {"PATH": r"C:\Windows", "TEMP": r"C:\Temp", "USERNAME": "a", "ComSpec": r"C:\Windows\cmd.exe",
                 "PATHEXT": ".EXE", "NUMBER_OF_PROCESSORS": "8", "PYTHONUTF8": "1", "PASSTHRU_MODE": "on",
                 "DESCRIPTION": "a plain sentence about a compass"}
        self.assertEqual(self.flagged(saved), [])


class ApprovalOrderTests(unittest.TestCase):
    def test_the_executor_is_recorded_before_the_approval_takes_effect(self):
        import supervisor_engine as engine
        order = []

        class FakeStore:
            def approve(self, task, rounds):
                order.append("approve")

            def log(self, task, kind, message):
                order.append(kind)
        engine.approve_task(FakeStore(), 1, 2, None, executor="appcontainer")
        self.assertEqual(order[:2], ["executor", "approve"])
