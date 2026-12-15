"""Offline, isolated regression tests for supervisor v0.2."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import supervisor_core as core
import supervisor_engine as engine


class FakeEngineer:
    def __init__(self, mutate=True, fail=False):
        self.calls = []
        self.mutate = mutate
        self.fail = fail

    def ask(self, prompt, path, session=None):
        self.calls.append((prompt, path, session))
        if self.fail:
            raise RuntimeError("Simulated engineer failure")
        if self.mutate:
            file = Path(path) / "mod.py"
            file.write_text(
                "answer = " + ("0" if len(self.calls) == 1 else "42") + "\n",
                encoding="utf-8")
        return "12345678-1234-1234-1234-123456789012", "Edited mod.py"


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.project = self.root / "sample"
        self.project.mkdir()
        self.store = core.Store(self.root / "state.sqlite3")
        self.registry = self.root / "projects.json"

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def prepare_git(self):
        if not shutil.which("git"):
            self.skipTest("git executable unavailable")
        subprocess.run(["git", "init", str(self.project)],
                       capture_output=True, check=True)
        (self.project / "mod.py").write_text("answer = 0\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.project), "add", "mod.py"],
                       capture_output=True, check=True)
        subprocess.run([
            "git", "-C", str(self.project), "-c", "user.name=Test",
            "-c", "user.email=test@example.invalid", "commit", "-m", "baseline"],
            capture_output=True, check=True)

    def configs(self, tests=None):
        return {"demo": core.validate_project(
            "demo", str(self.project), tests or [], None)}

    def test_project_registry_roundtrip(self):
        expected = self.configs([["python", "-V"]])
        core.projects_write(expected, self.registry)
        self.assertEqual(core.projects_read(self.registry), expected)

    def test_invalid_root(self):
        with self.assertRaises(ValueError):
            core.validate_project("bad", str(self.root / "missing"))

    def test_invalid_project_name(self):
        with self.assertRaises(ValueError):
            core.validate_project("../outside", self.project)

    def test_test_commands_must_be_argv(self):
        with self.assertRaises(ValueError):
            core.validate_project("demo", self.project, ["python -c 'rm -rf /'"])

    def test_loopback_urls_only(self):
        for url in ("https://example.com", "http://127.0.0.1",
                    "file:///etc/passwd", "http://example.com:4000"):
            with self.assertRaises(ValueError):
                core.local_url(url)
        self.assertEqual(core.local_url("http://localhost:3000"),
                         "http://localhost:3000")

    def test_source_scan_ignores_secrets(self):
        (self.project / ".env").write_text("SECRET=hello", encoding="utf-8")
        (self.project / "api_key.txt").write_text("secret", encoding="utf-8")
        (self.project / "main.py").write_text(
            "# TODO make tests\nvalue = 3\n", encoding="utf-8")
        report = core.scan(self.project)
        self.assertEqual([f["path"] for f in report["files"]], ["main.py"])
        self.assertEqual(len(report["notes"]), 1)

    def test_scan_skips_symlinks(self):
        folder = self.root / "outside"
        folder.mkdir()
        (folder / "outside.py").write_text("print('outside')\n", encoding="utf-8")
        try:
            (self.project / "external.py").symlink_to(folder / "outside.py")
        except (OSError, NotImplementedError):
            self.skipTest("Symlink privilege missing")
        self.assertEqual(core.scan(self.project)["file_count"], 0)

    def test_task_requires_approval(self):
        number = self.store.queue("demo", "Build a dashboard")
        self.assertEqual(self.store.task(number)["state"], "awaiting_approval")
        with self.assertRaises(ValueError):
            engine.run_task(self.store, number, self.configs(),
                            engineer=FakeEngineer(), reviewer=engine.Reviewer())

    def test_reject_invalid_rounds(self):
        number = self.store.queue("demo", "Build a dashboard")
        with self.assertRaises(ValueError):
            self.store.approve(number, 6)
        self.assertEqual(self.store.task(number)["state"], "awaiting_approval")

    def test_approve_transition(self):
        number = self.store.queue("demo", "Build a dashboard")
        self.store.approve(number, 3)
        self.assertEqual(self.store.task(number)["max_rounds"], 3)
        with self.assertRaises(ValueError):
            self.store.approve(number, 3)

    def test_crash_recovery_marks_failure(self):
        number = self.store.queue("demo", "Build a dashboard")
        self.store.approve(number)
        self.store.change(number, "approved", "running")
        self.store.recover()
        self.assertEqual(self.store.task(number)["state"], "failed")
        self.assertTrue(any(x["kind"] == "interrupted"
                            for x in self.store.events(number)))

    def test_local_reviewer_does_not_claim_untested_success(self):
        report = core.inspect(self.project)
        result = engine.Reviewer().review("fix", report, "Done")
        self.assertEqual(result["verdict"], "REVIEW")
        self.assertIn("unverified", result["reason"])

    def test_paid_review_requires_explicit_optin(self):
        with self.assertRaises(ValueError):
            engine.Reviewer("api")
        with self.assertRaises(ValueError):
            engine.Reviewer("unknown")

    def test_dirty_main_checkout_remains_untouched(self):
        self.prepare_git()
        original = self.project / "new.py"
        original.write_text("print('dirty')\n", encoding="utf-8")
        branch, tree = core.worktree_create(
            {"path": str(self.project), "name": "demo"},
            1, self.root / "worktrees")
        self.assertEqual(original.read_text(encoding="utf-8"), "print('dirty')\n")
        self.assertFalse((Path(tree) / "new.py").exists())
        self.assertTrue(branch.startswith("claude-bridge/task-"))

    def test_bounded_correction_rounds_and_final_manual_review(self):
        self.prepare_git()
        checks = [[sys.executable, "-c", "import mod; assert mod.answer == 42"]]
        number = self.store.queue("demo", "Set mod.answer to 42")
        self.store.approve(number, 3)
        fake = FakeEngineer()
        engine.run_task(
            self.store, number, self.configs(checks), fake, engine.Reviewer(),
            self.root / "worktrees", self.root / "reports")
        row = self.store.task(number)
        self.assertEqual(row["state"], "awaiting_review")
        self.assertEqual(row["round_number"], 2)
        self.assertEqual(row["verdict"], "REVIEW")
        self.assertEqual(len(fake.calls), 2)
        self.assertIsNone(fake.calls[0][2])
        self.assertEqual(fake.calls[1][2], "12345678-1234-1234-1234-123456789012")
        self.assertTrue((self.root / "reports" / str(number) / "round-2.json").exists())
        self.assertEqual((self.project / "mod.py").read_text(), "answer = 0\n")

    def test_failed_engineer_stays_off_main(self):
        self.prepare_git()
        number = self.store.queue("demo", "Build")
        self.store.approve(number, 1)
        with self.assertRaises(RuntimeError):
            engine.run_task(
                self.store, number, self.configs(),
                FakeEngineer(fail=True), engine.Reviewer(),
                self.root / "worktrees", self.root / "reports")
        self.assertEqual(self.store.task(number)["state"], "failed")
        self.assertEqual((self.project / "mod.py").read_text(), "answer = 0\n")

    def test_inspect_runs_only_explicit_commands(self):
        out = core.inspect(self.project, [[sys.executable, "-c", "print('test ok')"]])
        self.assertEqual(out["tests_state"], "passed")
        self.assertEqual(len(out["tests"]), 1)
        self.assertIn("test ok", out["tests"][0]["output"])

    def test_failed_test_reviewer_requires_fix(self):
        out = core.inspect(self.project, [[sys.executable, "-c", "raise SystemExit(1)"]])
        verdict = engine.Reviewer().review("Fix", out, "I finished")
        self.assertEqual(verdict["verdict"], "FIX")

    def test_publication_privacy_check_can_use_a_github_token_variable(self):
        number = self.store.queue("demo", "Build")
        self.store.approve(number, 1)
        self.store.change(number, "approved", "running", round_number=1)
        self.store.change(number, "running", "awaiting_review")
        report = {"evidence": {"tests_state": "passed", "tests": [], "browser": {"state": "not-requested"},
                               "source": {"file_count": 1}}, "review": {"verdict": "REVIEW"}}
        (self.root / "dummy.json").write_text(json.dumps(report), encoding="utf-8")
        seen = []

        def fake_run(argv, **kw):
            seen.append(kw.get("env"))
            return subprocess.CompletedProcess(argv, 0, "true\n" if len(seen) == 1 else "{}", "")

        fake = {"GH_TOKEN": "fake-gh-token", "OTHER_API_KEY": "fake-other-key"}
        with patch.dict(os.environ, fake), patch.object(engine, "file_for", return_value=self.root / "dummy.json"), \
                patch.object(subprocess, "run", fake_run):
            engine.publish_redacted(self.store, number, "owner/private", 1)
            tests_env = core.scrubbed_env()
        self.assertEqual(seen[0].get("GH_TOKEN"), "fake-gh-token")
        self.assertNotIn("OTHER_API_KEY", seen[0])           # only what gh itself needs is given back
        self.assertNotIn("GH_TOKEN", tests_env)              # project tests and launchers still never see it

    def test_report_redaction_rejects_public_repository(self):
        number = self.store.queue("demo", "Build")
        self.store.approve(number, 1)
        self.store.change(number, "approved", "running", round_number=1)
        self.store.change(number, "running", "awaiting_review")
        report = {
            "evidence": {"tests_state": "passed", "tests": [],
                         "browser": {"state": "not-requested"},
                         "source": {"file_count": 1}},
            "review": {"verdict": "REVIEW"}
        }
        with patch.object(engine, "file_for", return_value=self.root / "dummy.json"):
            (self.root / "dummy.json").write_text(json.dumps(report), encoding="utf-8")
            with patch.object(engine, "execute", return_value={
                "code": 0, "output": "false\n"}):
                with self.assertRaises(RuntimeError):
                    engine.publish_redacted(self.store, number, "owner/private", 1)


    def test_untracked_files_in_independent_evidence(self):
        self.prepare_git()
        (self.project / "new_feature.py").write_text(
            "result = 123\n", encoding="utf-8")
        report = core.inspect(self.project)
        names = [x["path"] for x in report["new_file_previews"]]
        self.assertIn("new_feature.py", names)

    def test_review_excerpt_redacts_obvious_secrets(self):
        text = 'password = "test-value"\nprint("hello")'
        clean = engine.safe_excerpt(text)
        self.assertNotIn("test-value", clean)
        self.assertIn("hello", clean)

    def test_worker_lock_is_exclusive(self):
        from supervisor_lock import WorkerLock
        file = self.root / "worker.lock"
        with WorkerLock(file):
            with self.assertRaises(RuntimeError):
                with WorkerLock(file):
                    pass
        with WorkerLock(file):
            pass



    def test_cannot_accept_unresolved_failed_review(self):
        number = self.store.queue("demo", "Test broken feature")
        self.store.approve(number, 1)
        self.store.change(number, "approved", "running", verdict="FIX")
        self.store.change(number, "running", "awaiting_review")
        with self.assertRaises(ValueError):
            self.store.change(number, "awaiting_review", "accepted")
        self.assertEqual(self.store.task(number)["state"], "awaiting_review")

    def test_valid_owner_acceptance_is_only_a_state_change(self):
        number = self.store.queue("demo", "Implement acceptable code")
        self.store.approve(number, 1)
        self.store.change(number, "approved", "running", verdict="REVIEW")
        self.store.change(number, "running", "awaiting_review")
        self.store.change(number, "awaiting_review", "accepted")
        self.assertEqual(self.store.task(number)["state"], "accepted")


if __name__ == "__main__":
    unittest.main()


class JunctionScanTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows junctions")
    def test_scan_does_not_enter_junctions(self):
        import subprocess, tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as out:
            (Path(out) / "outside.md").write_text("TODO outside tree")
            root = Path(tmp)
            (root / "ok.md").write_text("fine")
            made = subprocess.run(["cmd", "/c", "mklink", "/J", str(root / "jn"), out], capture_output=True)
            self.assertEqual(made.returncode, 0)
            try:
                result = core.scan(root)
            finally:
                os.rmdir(root / "jn")
            self.assertEqual([f["path"] for f in result["files"]], ["ok.md"])
