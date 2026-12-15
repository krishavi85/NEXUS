"""Evidence bundle and real-CLI-protocol contract regression checks."""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import supervisor_core as core
import supervisor_engine as engine
from supervisor_export import build_bundle


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.store = core.Store(self.root / "state.sqlite3")
        self.task = self.store.queue("demo", "Change app navigation")
        self.store.approve(self.task, 1)
        self.store.change(self.task, "approved", "running", round_number=1)
        self.store.change(self.task, "running", "awaiting_review")
        self.reports = self.root / "reports"
        path = self.reports / str(self.task) / "round-1.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({
            "objective": "Change app navigation",
            "engineer": "Finished editing application. password=should-be-redacted",
            "review": {"verdict": "REVIEW", "reason": "Test completed"},
            "evidence": {
                "tests_state": "passed",
                "tests": [{"argv": ["python", "-m", "unittest"], "code": 0,
                           "output": "password = 'sensitive'\nOK"}],
                "source": {"file_count": 2, "notes": []},
                "browser": {"state": "captured", "http_status": 200,
                            "page_errors": ["TypeError: missing handler"],
                            "assertions": [{"kind": "click",
                                           "selector": "#run",
                                           "expect_text": "COMPLETE",
                                           "passed": False}]},
                "discovery": {
                    "state": "captured",
                    "visited_paths": ["/", "/about.html"],
                    "pages": [
                        {"path": "/", "viewport": "desktop", "status": 200},
                        {"path": "/about.html", "viewport": "mobile", "status": 404}],
                    "findings": [{"kind": "http-error",
                                  "path": "/about.html", "viewport": "mobile"}]},
                "quality": {"state": "captured",
                    "api": [{"path": "/health.json", "state": "passed"}],
                    "pages": [{"path": "/", "viewport": "mobile"}],
                    "findings": [{"kind": "accessibility-unlabeled-input",
                                  "severity": "high", "path": "/",
                                  "viewport": "mobile"}]},
                "diff": "+password='sensitive'\n+print('app changed')",
                "new_file_previews": [],
            },
        }), encoding="utf-8")
        (path.parent / "round-1.png").write_bytes(
            b"\x89PNG\r\n\x1a\n" + b"example-image-content")

    def tearDown(self):
        self.store.close()
        self.folder.cleanup()

    def test_default_zip_contains_no_source_or_screenshots(self):
        out = build_bundle(self.store, self.task, self.root / "review.zip",
                           reports_root=self.reports)
        with zipfile.ZipFile(out) as archive:
            self.assertEqual(set(archive.namelist()),
                             {"review/summary.md", "review/manifest.json"})
            content = archive.read("review/summary.md").decode("utf-8")
            self.assertNotIn("should-be-redacted", content)
            self.assertNotIn("sensitive", content)
            self.assertIn("OK", content)
            manifest = json.loads(archive.read("review/manifest.json"))
            self.assertFalse(manifest["diff_included"])
            self.assertEqual(manifest["browser_http_status"], 200)
            self.assertEqual(manifest["browser_assertions_total"], 1)
            self.assertEqual(manifest["browser_assertions_passed"], 0)
            self.assertEqual(manifest["browser_failed_assertions"][0]["selector"],
                             "#run")
            self.assertIn("TypeError", manifest["browser_page_errors"][0])
            self.assertIn("Browser checks: 0/1 passed", content)
            self.assertEqual(manifest["discovery_state"], "captured")
            self.assertEqual(manifest["discovery_pages_inspected"], 2)
            self.assertEqual(manifest["discovery_routes_visited"], 2)
            self.assertEqual(manifest["discovery_defect_count"], 1)
            self.assertEqual(manifest["discovery_findings"][0]["path"],
                             "/about.html")
            self.assertIn("Phase 2 route and responsive inspection", content)
            self.assertIn("Defects: 1", content)
            self.assertEqual(manifest["quality_state"], "captured")
            self.assertEqual(manifest["quality_findings_count"], 1)
            self.assertEqual(manifest["quality_api_checked"], 1)
            self.assertEqual(manifest["quality_pages_inspected"], 1)
            self.assertEqual(manifest["quality_findings"][0]["severity"], "high")
            self.assertIn("Phase 3 quality and accessibility checks", content)
            self.assertNotIn("SECRET", content)

    def test_source_and_screenshot_require_explicit_flags(self):
        out = build_bundle(self.store, self.task, self.root / "opted-in.zip",
                           include_diff=True, include_screenshot=True,
                           reports_root=self.reports)
        with zipfile.ZipFile(out) as archive:
            self.assertIn("review/source-changes.patch", archive.namelist())
            self.assertIn("review/application.png", archive.namelist())
            self.assertNotIn("sensitive", archive.read(
                "review/source-changes.patch").decode("utf-8"))

    def test_refuse_duplicate_zip(self):
        dest = self.root / "existing.zip"
        dest.write_bytes(b"important")
        with self.assertRaises(ValueError):
            build_bundle(self.store, self.task, dest, reports_root=self.reports)
        self.assertEqual(dest.read_bytes(), b"important")

    def test_incomplete_task_rejected(self):
        num = self.store.queue("demo", "not yet approved")
        with self.assertRaises(ValueError):
            build_bundle(self.store, num, self.root / "pending.zip",
                         reports_root=self.reports)


class ClaudeCommandContract(unittest.TestCase):
    def test_real_cli_command_shape_is_explicit_and_edit_only(self):
        fake_response = json.dumps({
            "result": "changed one file",
            "session_id": "12345678-1234-1234-1234-123456789012",
            "is_error": False,
        })
        worker = engine.ClaudeEngineer(executable="claude", timeout=5)
        with patch.object(engine.subprocess, "run", return_value=SimpleNamespace(
                returncode=0, stdout=fake_response, stderr="")) as spawn:
            sid, answer = worker.ask("Edit only check.py", str(Path.cwd()))
        self.assertEqual(sid, "12345678-1234-1234-1234-123456789012")
        self.assertEqual(answer, "changed one file")
        args, kwargs = spawn.call_args
        argv = args[0]
        self.assertIn("--strict-mcp-config", argv)
        self.assertIn("--permission-mode", argv)
        self.assertIn("Read,Glob,Grep,Edit,Write", argv)
        self.assertNotIn("Bash", argv)
        self.assertTrue(kwargs["shell"] is False)
        self.assertEqual(kwargs["input"], "Edit only check.py")
        expected_group = (getattr(engine.subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                          if engine.os.name == "nt" else 0)
        self.assertEqual(kwargs["creationflags"], expected_group)

    def test_cli_rejects_invalid_session(self):
        worker = engine.ClaudeEngineer(executable="claude")
        with self.assertRaises(ValueError):
            worker.ask("Hello", str(Path.cwd()), "bad session id")

    def test_cli_resume_uses_given_session(self):
        fake = json.dumps({
            "result": "continued", "session_id": "12345678-1234-1234-1234-123456789012"})
        worker = engine.ClaudeEngineer(executable="claude")
        with patch.object(engine.subprocess, "run", return_value=SimpleNamespace(
                returncode=0, stdout=fake, stderr="")) as spawn:
            worker.ask("Next round", str(Path.cwd()),
                       "12345678-1234-1234-1234-123456789012")
        self.assertIn("--resume", spawn.call_args.args[0])



class BrowserEvidenceTests(unittest.TestCase):
    def report(self, browser):
        return {"source": {"file_count": 1, "notes": []}, "tests_state": "passed",
                "tests": [{"argv": ["python", "-V"], "code": 0, "output": "OK"}],
                "browser": browser}

    def test_http_500_requires_fix(self):
        evidence = self.report({
            "state": "captured", "http_status": 500,
            "body_text_length": 40, "page_errors": []})
        result = engine.Reviewer().review("Build site", evidence, "Done")
        self.assertEqual(result["verdict"], "FIX")

    def test_blank_page_requires_fix(self):
        evidence = self.report({
            "state": "captured", "http_status": 200,
            "body_text_length": 0, "page_errors": []})
        result = engine.Reviewer().review("Build site", evidence, "Done")
        self.assertEqual(result["verdict"], "FIX")

    def test_browser_errors_require_fix(self):
        evidence = self.report({
            "state": "captured", "http_status": 200,
            "body_text_length": 100, "page_errors": ["Uncaught ReferenceError"]})
        result = engine.Reviewer().review("Build site", evidence, "Done")
        self.assertEqual(result["verdict"], "FIX")

    def test_unavailable_capture_is_not_reported_as_success(self):
        evidence = self.report({"state": "missing-playwright"})
        evidence["browser_warning"] = "Configured browser evidence unavailable: missing-playwright"
        result = engine.Reviewer().review("Build site", evidence, "Done")
        self.assertEqual(result["verdict"], "REVIEW")
        self.assertIn("unavailable", result["reason"])



if __name__ == "__main__":
    unittest.main()
