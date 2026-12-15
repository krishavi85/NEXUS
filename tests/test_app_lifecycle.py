"""Phase 1 autonomous inspection: permissions, lifecycle and worktree proof.

Unit suite uses a real local HTTP server but a STUB engineer and a synthetic
browser inspector; no real Claude is invoked. Real Playwright is separately
covered in scripts/smoke_autonomous_inspection.py and Linux CI.
"""
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

from supervisor_app_lifecycle import (
    ManagedApplication, detect_framework, validate_launch, readiness_check
)
from supervisor_core import Store, validate_project
from supervisor_engine import Reviewer, run_task
import supervisor_engine as engine

HTTP_LAUNCH = {"argv": [sys.executable, "-m", "http.server",
                        "--bind", "127.0.0.1"],
               "port_arg": "", "ready_path": "/", "timeout": 20}


class LaunchValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_explicit_launch_config_accepted(self):
        config = validate_launch(HTTP_LAUNCH)
        self.assertEqual(config, HTTP_LAUNCH)
        project = validate_project("demo", self.root, launch=HTTP_LAUNCH)
        self.assertEqual(project["launch"], HTTP_LAUNCH)
        self.assertIsNone(project["url"])

    def test_external_url_conflicts_with_managed_launch(self):
        with self.assertRaises(ValueError):
            validate_project("demo", self.root, url="http://127.0.0.1:3000",
                             launch=HTTP_LAUNCH)

    def test_invalid_launch_rejected(self):
        invalid = [
            {}, {"argv": ["cmd.exe", "/c", "notepad"], "port_arg": "",
                 "ready_path": "/", "timeout": 20},
            {"argv": ["bash", "-c", "true"], "port_arg": "",
             "ready_path": "/", "timeout": 20},
            {"argv": ["cscript.exe", "script.js"], "port_arg": "",
             "ready_path": "/", "timeout": 20},
            {"argv": ["bash.exe", "-c", "true"], "port_arg": "",
             "ready_path": "/", "timeout": 20},
            {"argv": ["python"], "port_arg": "", "ready_path": "/",
             "timeout": True},
            {"argv": ["python"], "port_arg": "--host", "ready_path": "/",
             "timeout": 20},
            {"argv": ["python"], "port_arg": "--port", "ready_path": "https://x",
             "timeout": 20},
            {"argv": ["python"], "port_arg": "", "ready_path": "//evil",
             "timeout": 20},
            {"argv": ["python"], "port_arg": "", "ready_path": "/ok",
             "timeout": 999},
            {"argv": ["run.cmd"], "port_arg": "", "ready_path": "/",
             "timeout": 20},
            {"argv": ["python"], "port_arg": "", "ready_path": "/",
             "timeout": 20, "extra": True},
        ]
        for sample in invalid:
            with self.subTest(sample=sample):
                with self.assertRaises(ValueError):
                    validate_launch(sample)

    def test_passive_framework_scan(self):
        (self.root / "package.json").write_text(
            json.dumps({"dependencies": {"react": "^19.0.0"},
                        "devDependencies": {"vite": "^7"}}), encoding="utf-8")
        (self.root / "index.html").write_text("Hello", encoding="utf-8")
        frameworks = detect_framework(self.root)
        self.assertIn("react", frameworks)
        self.assertIn("vite", frameworks)
        self.assertIn("static-html", frameworks)
        self.assertNotIn("nextjs", frameworks)


class RealApplicationLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "index.html").write_text(
            "<!doctype html><html><body>Worktree-only marker</body></html>",
            encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def test_managed_real_http_server_ready_then_terminated(self):
        with ManagedApplication(self.root, HTTP_LAUNCH) as app:
            self.assertEqual(app.process.poll(), None)
            self.assertIn("127.0.0.1:", app.url)
            with urllib.request.urlopen(app.url, timeout=3) as response:
                content = response.read().decode("utf-8")
            self.assertIn("Worktree-only marker", content)
            self.assertTrue(readiness_check(app.url))
            child = app.process
        self.assertIsNotNone(child.poll())

    def test_invalid_app_fails_closed_and_process_cleans_up(self):
        config = {"argv": [sys.executable, "-c", "raise SystemExit(3)"],
                  "port_arg": "", "ready_path": "/", "timeout": 3}
        manager = ManagedApplication(self.root, config)
        with self.assertRaises(RuntimeError):
            with manager:
                pass
        self.assertIsNone(manager.process)  # Failure cleanup cleared child handle

    def test_failure_records_exit_code_and_bounded_log(self):
        config = {"argv": [sys.executable, "-c",
                           "print('password = testfixture-secret'); raise SystemExit(4)"],
                  "port_arg": "", "ready_path": "/", "timeout": 3}
        manager = ManagedApplication(self.root, config)
        with self.assertRaises(RuntimeError):
            with manager:
                pass
        self.assertEqual(manager.last_exit_code, 4)
        self.assertIn("password = testfixture-secret", manager.last_output)
        self.assertIsNone(manager.process)

    def test_reader_rejects_external_nonlocal_url(self):
        with self.assertRaises(ValueError):
            readiness_check("https://example.com/")


class WorktreeAutoInspectTests(unittest.TestCase):
    def setUp(self):
        if not shutil.which("git"):
            self.skipTest("Git missing")
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.project = self.root / "checkout"
        self.project.mkdir()
        (self.project / "index.html").write_text(
            "<html><body>BEFORE</body></html>", encoding="utf-8")
        for argv in (
            ["git", "init", "-q"],
            ["git", "add", "index.html"],
            ["git", "-c", "user.name=Bridge Test",
             "-c", "user.email=unit@example.invalid",
             "commit", "-q", "-m", "fixture"],
        ):
            subprocess.run(argv, cwd=self.project,
                           capture_output=True, check=True)
        self.store = Store(self.root / "db.sqlite")

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_engine_runs_app_from_isolated_worktree_only(self):
        task = self.store.queue("demo", "Edit isolated index.html")
        self.store.approve(task, rounds=1)
        config = validate_project("demo", self.project, launch=HTTP_LAUNCH)
        invocations = []
        class FakeEngineer:
            def ask(self, prompt, path, session=None):
                (Path(path) / "index.html").write_text(
                    "<html><body>AFTER</body></html>", encoding="utf-8")
                return "12345678-1234-1234-1234-123456789012", "Changed file"
        def inspector(root, tests, url, image_path, browser_checks=None, before=None, runner=None):
            self.assertIsNone(runner, "a manual mission does not use the container")
            self.assertTrue(Path(root).resolve().is_relative_to(
                (self.root / "trees").resolve()))
            with urllib.request.urlopen(url, timeout=3) as response:
                body = response.read().decode("utf-8")
            invocations.append((str(root), url, body))
            return {"source": {"file_count": 1, "notes": []},
                    "tests": [], "tests_state": "not-configured",
                    "browser": {"state": "captured", "http_status": 200,
                                "body_text_length": len(body),
                                "page_errors": [], "assertions": []},
                    "diff": "", "diff_stat": "", "new_file_previews": []}
        with patch.object(engine, "inspect", side_effect=inspector):
            run_task(self.store, task, {"demo": config}, engineer=FakeEngineer(),
                     reviewer=Reviewer("local"),
                     tree_base=self.root / "trees", report_base=self.root / "reports")
        row = self.store.task(task)
        self.assertEqual(row["state"], "awaiting_review")
        self.assertEqual(row["verdict"], "REVIEW")
        self.assertEqual(len(invocations), 1)
        self.assertIn("AFTER", invocations[0][2])
        self.assertEqual((self.project / "index.html").read_text(encoding="utf-8"),
                         "<html><body>BEFORE</body></html>")
        report = json.loads(
            (self.root / "reports" / str(task) / "round-1.json")
            .read_text(encoding="utf-8"))
        self.assertEqual(report["evidence"]["application"]["state"], "ready")
        self.assertEqual(report["evidence"]["application"]["target"],
                         "isolated-worktree")

    def test_missing_managed_chromium_evidence_blocks_without_spending_a_round(self):
        evidence = {
            "application": {"state": "ready", "target": "isolated-worktree"},
            "source": {"file_count": 1, "notes": []},
            "tests": [], "tests_state": "passed",
            "browser": {"state": "missing-playwright"}}
        decision = Reviewer("local").review("Fix app", evidence, "I finished")
        self.assertEqual((decision["verdict"], decision["category"]), ("BLOCK", "infrastructure_failure"))
        self.assertIn("Chromium", decision["instruction"])

    def test_managed_failure_feedback_redacts_obvious_secrets(self):
        evidence = {
            "application": {
                "state": "failed", "error_type": "RuntimeError",
                "exit_code": 3,
                "startup_log": "password = example_sensitive_value\\nModule not found"},
            "source": {"file_count": 1, "notes": []},
            "tests": [], "tests_state": "not-configured",
            "browser": {"state": "not-requested"}}
        verdict = Reviewer("local").review("Fix server", evidence, "I finished")
        self.assertEqual(verdict["verdict"], "FIX")
        self.assertIn("Exit code: 3", verdict["instruction"])
        self.assertNotIn("example_sensitive_value", verdict["instruction"])
        self.assertIn("[REDACTED]", verdict["instruction"])

    def test_launch_failure_forces_fix_not_review(self):
        task = self.store.queue("demo", "Fix app startup")
        self.store.approve(task, rounds=1)
        failing = {"argv": [sys.executable, "-c", "raise SystemExit(7)"],
                   "port_arg": "", "ready_path": "/", "timeout": 3}
        config = validate_project("demo", self.project, launch=failing)
        class FakeEngineer:
            def ask(self, prompt, path, session=None):
                return "12345678-1234-1234-1234-123456789012", "No edits"
        run_task(self.store, task, {"demo": config},
                 engineer=FakeEngineer(), reviewer=Reviewer("local"),
                 tree_base=self.root / "trees", report_base=self.root / "reports")
        row = self.store.task(task)
        self.assertEqual(row["state"], "awaiting_review")
        self.assertEqual(row["verdict"], "FIX")
        report = json.loads(
            (self.root / "reports" / str(task) / "round-1.json")
            .read_text(encoding="utf-8"))
        self.assertEqual(report["evidence"]["application"]["state"], "failed")
        with self.assertRaises(ValueError):
            self.store.change(task, "awaiting_review", "accepted")


if __name__ == "__main__":
    unittest.main()
