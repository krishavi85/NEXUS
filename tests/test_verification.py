"""Preflight, failure categories, round accounting, verification-only retry and configuration revisions."""
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import nexus_failures as failures
from nexus_evidence_view import evidence_view
from nexus_server import NexusController
from supervisor_core import Store, inspect, projects_read, projects_write
from supervisor_engine import Reviewer, latest_report, retry_verification, run_task

SESSION = "12345678-1234-1234-1234-123456789012"
GOOD = [[sys.executable, "-m", "unittest"]]


class Engineer:
    """Stand-in that fixes calc.py, like the real mission did."""
    def __init__(self):
        self.calls = 0

    def ask(self, prompt, path, session=None):
        self.calls += 1
        (Path(path) / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        self.last_run = {"executable": {}, "exit_code": 0, "timed_out": False, "duration_seconds": 1,
                         "stdout": '{"usage": {"input_tokens": 3}}', "stderr": ""}
        return SESSION, "Changed calc.py → a + b"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Fixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="nexus-verify-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        (self.repo / "calc.py").write_text("def add(a, b):\n    return a - b\n")
        (self.repo / "test_calc.py").write_text(
            "import unittest, calc\nclass T(unittest.TestCase):\n    def test_add(self): self.assertEqual(calc.add(2, 3), 5)\n")
        (self.repo / ".gitignore").write_text("__pycache__/\n")
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@example.invalid")
        self.git("add", "-A")
        self.git("commit", "-qm", "base")
        self.controller = NexusController(registry=self.base / "projects.json", database=self.base / "tasks.sqlite",
                                          reports=self.base / "reports", tree_base=self.base / "trees")
        self.engineer = Engineer()

    def git(self, *args, cwd=None):
        return subprocess.run(["git", "-C", str(cwd or self.repo), *args], check=True, capture_output=True,
                              text=True, encoding="utf-8").stdout

    def save(self, **config):
        body = {"path": str(self.repo), "browser_checks": {}, "launch": None, "discovery": None,
                "quality": None, "url": None, **config}
        return self.controller.register({"name": "calc", "config": body, "authorization": {}})

    def queue(self, rounds=2):
        ident = self.controller.mutate("queue", {"project": "calc", "objective": "fix add"})["task_id"]
        self.controller.mutate("approve", {"id": ident, "rounds": rounds})
        return ident

    def run_mission(self, ident):
        store = Store(self.controller.database)
        try:
            run_task(store, ident, projects_read(self.controller.registry), self.engineer, Reviewer("local"),
                     self.controller.tree_base, self.controller.reports)
            return store.task(ident)
        finally:
            store.close()

    def retry(self, ident):
        store = Store(self.controller.database)
        try:
            retry_verification(store, ident, projects_read(self.controller.registry),
                               self.controller.tree_base, self.controller.reports,
                               authorization={"actor": "owner"})
            return store.task(ident)
        finally:
            store.close()

    def report(self, ident, round_number):
        path = latest_report(ident, round_number, self.controller.reports)
        return json.loads(path.read_text(encoding="utf-8"))

    def task(self, ident):
        store = Store(self.controller.database)
        try:
            return store.task(ident)
        finally:
            store.close()


class PreflightTests(Fixture):
    def test_owner_paste_registers_one_command_and_passes(self):
        self.save(tests_text='[\n  ["python", "-m", "unittest"]\n]')
        self.assertEqual(projects_read(self.controller.registry)["calc"]["tests"], [["python", "-m", "unittest"]])
        ident = self.queue()
        row = self.run_mission(ident)
        self.assertEqual((row["verdict"], row["round_number"], self.engineer.calls), ("REVIEW", 1, 1))

    def test_invalid_command_blocks_before_any_provider_call(self):
        self.save(tests=[["no-such-program-nexus"]])
        ident = self.queue()
        with self.assertRaisesRegex(ValueError, "not found"):
            self.run_mission(ident)
        with self.assertRaisesRegex(ValueError, "not found"):
            self.controller.mutate("run", {"id": ident})
        self.assertEqual(self.engineer.calls, 0)
        self.assertEqual(self.task(ident)["state"], "approved")
        self.assertFalse(self.controller.tree_base.exists())

    def test_validate_action_reports_without_running(self):
        report = self.controller.mutate("validate-tests", {
            "path": str(self.repo), "tests_text": "python -c \"open('ran','w')\""})
        self.assertTrue(report["ok"], report)
        self.assertFalse((self.repo / "ran").exists())
        self.assertEqual(report["commands"][0]["arguments"], ["-c", "open('ran','w')"])
        broken = self.controller.mutate("validate-tests", {"path": str(self.repo), "tests_text": '[["a",]'})
        self.assertFalse(broken["ok"])
        self.assertIn("JSON", broken["error"])


class ClassificationTests(Fixture):
    def classify(self, *argv):
        return inspect(self.repo, [list(argv)])["tests"][0].get("category")

    def test_categories(self):
        self.assertEqual(self.classify(sys.executable, "-c", "assert False"), failures.TEST_FAILED)
        self.assertEqual(self.classify("no-such-program-nexus"), failures.NO_EXECUTABLE)
        self.assertEqual(self.classify(sys.executable, "-c", "import nexus_absent_pkg"), failures.MISSING_DEPENDENCY)
        (self.repo / "helper").mkdir()
        self.assertEqual(self.classify(sys.executable, "-c", "import helper.gone"), failures.SOURCE_DEFECT)
        self.assertEqual(self.classify(sys.executable, "missing_script.py"), failures.INVALID_CONFIG)
        self.assertEqual(inspect(self.base / "gone", [[sys.executable, "-V"]])["tests"][0]["category"],
                         failures.NO_WORKDIR)

    def test_timeout_and_permission(self):
        with patch("supervisor_core.subprocess.run", side_effect=subprocess.TimeoutExpired("x", 1)):
            self.assertEqual(self.classify(sys.executable, "-V"), failures.TIMEOUT)
        with patch("supervisor_core.subprocess.run", side_effect=PermissionError()):
            self.assertEqual(self.classify(sys.executable, "-V"), failures.PERMISSION)

    def test_child_output_keeps_non_ascii_characters(self):
        out = inspect(self.repo, [[sys.executable, "-c", "print('a \\u2192 b')"]])["tests"][0]["output"]
        self.assertIn("a → b", out)


class RoundAccountingTests(Fixture):
    def test_configuration_failure_consumes_no_extra_round(self):
        self.save(tests=[[sys.executable, "-m", "nexus_absent_pkg"]])
        ident = self.queue(rounds=3)
        row = self.run_mission(ident)
        self.assertEqual((row["state"], row["verdict"], row["round_number"], self.engineer.calls),
                         ("awaiting_review", "BLOCK", 1, 1))
        self.assertEqual(self.report(ident, 1)["failure"]["category"], failures.MISSING_DEPENDENCY)
        view = self.controller.get_evidence(ident)
        self.assertEqual(view["failure"]["title"], "Missing dependency")
        self.assertEqual(view["tests"]["counts"], {"passed": 0, "failed": 1, "skipped": 0})
        self.assertEqual(view["engineering"], {"used": 1, "approved": 3})
        self.assertEqual(view["configuration"]["revision"], 1)

    def test_failed_assertion_still_uses_the_approved_rounds(self):
        self.save(tests=[[sys.executable, "-c", "raise AssertionError"]])
        ident = self.queue(rounds=2)
        row = self.run_mission(ident)
        self.assertEqual((row["verdict"], self.engineer.calls), ("FIX", 2))


class RetryTests(Fixture):
    def blocked_mission(self):
        self.save(tests=[[sys.executable, "-m", "nexus_absent_pkg"]])
        ident = self.queue()
        self.run_mission(ident)
        return ident

    def test_retry_verifies_again_without_calling_the_engineer(self):
        ident = self.blocked_mission()
        original = self.controller.reports / str(ident) / "round-1.json"
        baseline = self.controller.reports / str(ident) / "baseline-inventory.json"
        before = digest(original), digest(baseline)
        with self.assertRaisesRegex(ValueError, "Cannot|accept|unresolved"):
            self.controller.mutate("accept", {"id": ident})
        self.save(tests=GOOD)
        row = self.retry(ident)
        self.assertEqual((row["state"], row["verdict"], row["round_number"], self.engineer.calls),
                         ("awaiting_review", "REVIEW", 1, 1))
        self.assertEqual((digest(original), digest(baseline)), before)
        newest = self.report(ident, 1)
        self.assertEqual((newest["kind"], newest["verification"]), ("verification", 1))
        self.assertEqual(newest["evidence"]["tests_state"], "passed")
        self.assertEqual([f["path"] for f in newest["evidence"]["evidence"]["changes"]["modified"]], ["calc.py"])
        self.assertEqual(newest["evidence"]["engineer_run"], json.loads(original.read_text(encoding="utf-8"))["evidence"]["engineer_run"])
        self.assertEqual(newest["configuration"]["revision"], 2)
        view = self.controller.get_evidence(ident)
        self.assertEqual(view["accept_blockers"], [])
        self.assertEqual(view["verification"]["attempts"], 1)
        self.assertEqual(self.controller.mutate("accept", {"id": ident})["state"], "accepted")

    def test_each_retry_adds_a_report_and_overwrites_nothing(self):
        ident = self.blocked_mission()
        self.retry(ident)
        first = latest_report(ident, 1, self.controller.reports)
        content = digest(first)
        self.retry(ident)
        self.assertNotEqual(latest_report(ident, 1, self.controller.reports), first)
        self.assertEqual(digest(first), content)

    def test_retry_refuses_states_and_tampering(self):
        self.save(tests=GOOD)
        ident = self.queue()
        with self.assertRaises(ValueError):
            self.retry(ident)                                   # never run
        self.run_mission(ident)
        tree = Path(self.task(ident)["worktree"])
        (tree / ".gitattributes").write_text("* filter=evil\n")
        with self.assertRaisesRegex((ValueError, RuntimeError), "integrity"):
            self.retry(ident)

    def test_accept_refused_when_files_changed_after_verification(self):
        self.save(tests=GOOD)
        ident = self.queue()
        self.run_mission(ident)
        (Path(self.task(ident)["worktree"]) / "calc.py").write_text("def add(a, b):\n    return 0\n")
        with self.assertRaisesRegex(ValueError, "changed since"):
            self.controller.mutate("accept", {"id": ident})

    def test_retry_through_the_command_center_runs_in_the_background(self):
        ident = self.blocked_mission()
        self.save(tests=GOOD)
        with patch("supervisor_engine.ClaudeEngineer", side_effect=AssertionError("provider must not be used")):
            self.assertEqual(self.controller.mutate("retry-verification", {"id": ident, "authorize": True})["state"], "starting")
            self.controller.worker.join(timeout=60)
        self.assertIsNone(self.controller.worker_error)
        self.assertEqual(self.task(ident)["verdict"], "REVIEW")

    def test_history_survives_a_restart(self):
        ident = self.blocked_mission()
        self.save(tests=GOOD)
        self.retry(ident)
        again = NexusController(registry=self.controller.registry, database=self.controller.database,
                                reports=self.controller.reports, tree_base=self.controller.tree_base)
        view = again.get_evidence(ident)
        self.assertEqual((view["verification"]["attempts"], view["review"]["verdict"]), (1, "REVIEW"))
        self.assertEqual([r["revision"] for r in again.get_project("calc")["revisions"]], [1, 2])


class RevisionTests(Fixture):
    def test_saving_revokes_pending_approval_and_records_the_revision(self):
        self.save(tests=GOOD)
        ident = self.queue()
        saved = self.save(tests=[[sys.executable, "-m", "unittest", "-v"]])
        self.assertEqual((saved["revision"], saved["approvals_revoked"]), (2, [ident]))
        self.assertEqual(self.task(ident)["state"], "awaiting_approval")

    def test_configuration_edited_behind_nexus_is_not_executed(self):
        self.save(tests=GOOD)
        ident = self.queue()
        projects = projects_read(self.controller.registry)
        projects["calc"]["tests"] = [[sys.executable, "-c", "print('swapped')"]]
        projects_write(projects, self.controller.registry)
        with self.assertRaisesRegex(ValueError, "changed after"):
            self.run_mission(ident)
        self.assertEqual(self.engineer.calls, 0)

    def test_running_mission_cannot_be_reconfigured(self):
        self.save(tests=GOOD)
        ident = self.queue()
        store = Store(self.controller.database)
        store.change(ident, "approved", "running")
        store.close()
        with self.assertRaisesRegex(ValueError, "running"):
            self.save(tests=GOOD)

    def test_a_project_saved_by_080_keeps_its_history(self):
        projects_write({"calc": {"path": str(self.repo), "tests": [["["]], "url": None, "launch": None}},
                       self.controller.registry)
        self.save(tests=GOOD)
        history = self.controller.get_project("calc")["revisions"]
        self.assertEqual([r["tests"] for r in history], [[["["]], GOOD])


if __name__ == "__main__":
    unittest.main()
