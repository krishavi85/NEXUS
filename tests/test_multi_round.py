"""Offline regression for actual supervisor fault-injection and correction flow.

These use an explicitly fake engineer; they are NOT proof of live Claude.
The separate owner-run smoke_multi_round_claude.py invokes real Claude Code.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.smoke_multi_round_claude import (
    FaultInjectingRealClaude, fixture_test_text, BAD_VALUE, SENTINEL
)
from supervisor_core import Store, validate_project
from supervisor_engine import Reviewer, run_task


class StubClaudeEngineer:
    def __init__(self, repair=True):
        self.calls = []
        self.repair = repair

    def ask(self, prompt, path, session=None):
        self.calls.append((prompt, session))
        if len(self.calls) == 1 or self.repair:
            (Path(path) / "check.py").write_text(
                "VALUE = 42\n", encoding="utf-8")
        return "12345678-1234-1234-1234-123456789012", "Code edit complete"


class MultiRoundTests(unittest.TestCase):
    def setUp(self):
        if not shutil.which("git"):
            self.skipTest("Git unavailable")
        self.temp = tempfile.TemporaryDirectory(prefix="bridge-multi-unit-")
        self.root = Path(self.temp.name)
        self.project = self.root / "fixture"
        self.project.mkdir()
        (self.project / "check.py").write_text("VALUE = 0\n", encoding="utf-8")
        (self.project / "test_fixture.py").write_text(
            fixture_test_text(), encoding="utf-8")
        for argv in (
            ["git", "init", "-q"],
            ["git", "add", "--", "check.py", "test_fixture.py"],
            ["git", "-c", "user.name=Unit Test",
             "-c", "user.email=unit-test@example.invalid",
             "commit", "-q", "-m", "fixture"],
        ):
            subprocess.run(argv, cwd=self.project, check=True,
                           capture_output=True)
        self.store = Store(self.root / "state.sqlite")
        self.settings = validate_project(
            "fixture", str(self.project),
            [[sys.executable, "-m", "unittest", "-v", "test_fixture"]])

    def tearDown(self):
        self.store.close()
        # Windows may keep git metadata/worktree descriptors open briefly.
        self.temp.cleanup()

    def exercise(self, repair):
        task_id = self.store.queue("fixture", "Fix check.py without changing test_fixture.py")
        self.store.approve(task_id, rounds=2)
        delegate = StubClaudeEngineer(repair=repair)
        injected = FaultInjectingRealClaude(self.project / "check.py", delegate)
        run_task(
            self.store, task_id, {"fixture": self.settings},
            injected, Reviewer("local"), self.root / "worktrees",
            self.root / "reports")
        reports = []
        for n in (1, 2):
            path = self.root / "reports" / str(task_id) / f"round-{n}.json"
            reports.append(json.loads(path.read_text(encoding="utf-8")))
        return self.store.task(task_id), delegate, injected, reports

    def test_defect_detected_and_sent_back_for_real_second_iteration(self):
        row, delegate, injected, (first, second) = self.exercise(repair=True)
        self.assertTrue(injected.injected)
        self.assertEqual(len(delegate.calls), 2)
        self.assertEqual(first["evidence"]["tests_state"], "failed")
        self.assertEqual(first["review"]["verdict"], "FIX")
        self.assertIn(str(BAD_VALUE), first["evidence"]["tests"][0]["output"])
        self.assertEqual(second["evidence"]["tests_state"], "passed")
        self.assertEqual(second["review"]["verdict"], "REVIEW")
        self.assertTrue(injected.session_continued)
        self.assertTrue(injected.feedback_received)
        self.assertIn("Independent review feedback:", delegate.calls[1][0])
        self.assertIn("test_expected_value", delegate.calls[1][0])
        self.assertEqual(row["state"], "awaiting_review")
        self.assertEqual(row["round_number"], 2)
        self.assertEqual((self.project / "check.py").read_text(), "VALUE = 0\n")
        self.assertEqual(
            (Path(row["worktree"]) / "test_fixture.py").read_text(),
            fixture_test_text())
        self.assertNotIn(
            SENTINEL, (Path(row["worktree"]) / "check.py").read_text())

    def test_failure_after_round_limit_is_not_accepted(self):
        row, delegate, injected, (first, second) = self.exercise(repair=False)
        self.assertEqual(len(delegate.calls), 2)
        self.assertEqual(first["review"]["verdict"], "FIX")
        self.assertEqual(second["evidence"]["tests_state"], "failed")
        self.assertEqual(second["review"]["verdict"], "FIX")
        self.assertEqual(row["round_number"], 2)
        self.assertEqual(row["state"], "awaiting_review")
        self.assertEqual(row["verdict"], "FIX")
        with self.assertRaises(ValueError):
            self.store.change(row["id"], "awaiting_review", "accepted")
        self.assertEqual((self.project / "check.py").read_text(), "VALUE = 0\n")


if __name__ == "__main__":
    unittest.main()
