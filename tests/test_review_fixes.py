"""Regressions for defects found by the independent review of v0.8.1."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import nexus_commands
import nexus_delivery
import nexus_failures as failures
import supervisor_core
import supervisor_engine as engine
from nexus_server import NexusController
from supervisor_core import Store, projects_read, projects_write
from supervisor_evidence import redact
from supervisor_export import build_bundle
from tests.test_delivery import DeliveryBase
from tests.test_verification import GOOD, Engineer, Fixture

SERVER = """import http.server, sys, threading, time
def chatter():
    while True:
        with open("access.log", "a") as log: log.write("tick\\n")
        time.sleep(0.05)
threading.Thread(target=chatter, daemon=True).start()
http.server.test(HandlerClass=http.server.SimpleHTTPRequestHandler, port=int(sys.argv[-1]), bind="127.0.0.1")
"""


class ManagedAppTests(Fixture):
    def test_an_app_that_writes_while_running_can_still_be_accepted(self):
        (self.repo / "server.py").write_text(SERVER)
        (self.repo / "index.html").write_text("<!doctype html><html><body>calc</body></html>")
        (self.repo / ".gitignore").write_text("__pycache__/\n*.log\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "app")
        self.controller.register({"name": "calc", "authorization": {"launch": True}, "config": {
            "path": str(self.repo), "tests": GOOD, "browser_checks": {}, "discovery": None, "quality": None,
            "url": None, "launch": {"argv": [sys.executable, "server.py"], "port_arg": "",
                                    "ready_path": "/", "timeout": 20}}})
        ident = self.queue()
        # The browser step is stubbed: unit-test runners have no Playwright, and this is about the app's writes.
        with patch.object(supervisor_core, "screenshot", return_value={"state": "captured", "http_status": 200, "body_text_length": 4}):
            self.assertEqual(self.run_mission(ident)["verdict"], "REVIEW")
        self.assertTrue((Path(self.task(ident)["worktree"]) / "access.log").is_file())
        self.assertEqual(self.controller.mutate("accept", {"id": ident})["state"], "accepted")


class ClassificationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def of(self, output, *argv):
        return failures.classify({"argv": list(argv) or ["python", "-m", "unittest"], "code": 1,
                                  "output": output}, self.root)

    def test_npm_script_without_installed_packages_is_a_missing_dependency(self):
        (self.root / "package.json").write_text("{}")
        self.assertEqual(self.of("'jest' is not recognized as an internal or external command,", "npm", "test"),
                         failures.MISSING_DEPENDENCY)

    def test_node_script_that_does_not_exist_is_configuration(self):
        missing = self.root / "tests" / "nothere.js"
        self.assertEqual(self.of("Error: Cannot find module '%s'\n" % missing, "node", "tests/nothere.js"),
                         failures.INVALID_CONFIG)

    def test_project_module_in_a_subfolder_is_a_source_defect(self):
        (self.root / "app").mkdir()
        (self.root / "app" / "mathutil.py").write_text("")
        self.assertEqual(self.of("ModuleNotFoundError: No module named 'mathutil'"), failures.SOURCE_DEFECT)


class MissingModuleTests(Fixture):
    def test_an_import_the_engineer_added_without_the_module_is_repairable(self):
        class Forgetful(Engineer):
            def ask(self, prompt, path, session=None):
                result = super().ask(prompt, path, session)
                (Path(path) / "calc.py").write_text("import helper_nexus_absent\n")
                return result
        self.engineer = Forgetful()
        self.save(tests=GOOD)
        ident = self.queue(rounds=2)
        row = self.run_mission(ident)
        self.assertEqual((row["verdict"], self.engineer.calls), ("FIX", 2))


class ApprovalTests(Fixture):
    def test_an_approval_from_the_command_line_after_a_revocation_runs(self):
        self.save(tests=GOOD)
        ident = self.queue()
        self.save(tests=[[sys.executable, "-m", "unittest", "-v"]])
        store = Store(self.controller.database)
        store.approve(ident, 1)                                    # supervisor_cli.py approve
        store.close()
        self.assertEqual(self.run_mission(ident)["verdict"], "REVIEW")

    def test_a_configuration_edited_outside_nexus_returns_the_task_for_approval(self):
        self.save(tests=GOOD)
        ident = self.queue()
        projects = projects_read(self.controller.registry)
        projects["calc"]["tests"] = [[sys.executable, "-V"]]
        projects_write(projects, self.controller.registry)
        with self.assertRaisesRegex(ValueError, "changed after"):
            self.run_mission(ident)
        self.assertEqual(self.task(ident)["state"], "awaiting_approval")
        with self.assertRaisesRegex(ValueError, "outside NEXUS"):       # saving in NEXUS is what reviews it
            self.controller.mutate("approve", {"id": ident, "rounds": 1})
        self.save(tests=GOOD)
        self.controller.mutate("approve", {"id": ident, "rounds": 1})
        self.assertEqual(self.run_mission(ident)["verdict"], "REVIEW")

    def test_retry_is_refused_up_front_when_there_is_nothing_to_verify(self):
        self.save(tests=GOOD)
        ident = self.queue()

        def broken(*args, **kwargs):
            raise RuntimeError("provider down")
        self.engineer.ask = broken
        with self.assertRaises(RuntimeError):
            self.run_mission(ident)
        with self.assertRaisesRegex(ValueError, "no engineering evidence"):
            self.controller.mutate("retry-verification", {"id": ident, "authorize": True})


class DeliveryTests(DeliveryBase):
    def test_closing_nexus_waits_for_a_delivery_in_progress(self):
        self.controller.delivery_lock.acquire()
        stopper = threading.Thread(target=self.controller.stop)
        stopper.start()
        stopper.join(timeout=0.3)
        self.assertTrue(stopper.is_alive())
        self.controller.delivery_lock.release()
        stopper.join(timeout=10)
        self.assertFalse(stopper.is_alive())

    def test_the_merge_is_recorded_before_it_is_verified(self):
        ident = self.accepted()
        self.commit(ident)
        with patch.object(nexus_delivery, "_verify_merged", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.merge(ident)
        self.assertEqual(self.preview(ident)["merged"]["verification"], "not-finished")

    def test_the_same_commit_is_not_merged_twice(self):
        self.git("branch", "release")
        ident = self.accepted()
        self.commit(ident)
        self.merge(ident, "release")
        before = self.head("release")
        self.assertTrue(self.preview(ident, "release")["merge"]["already"])
        with self.assertRaisesRegex(ValueError, "already"):
            self.merge(ident, "release")
        self.assertEqual(self.head("release"), before)


class ExportTests(Fixture):
    def test_export_uses_the_latest_verification(self):
        self.save(tests=[[sys.executable, "-m", "nexus_absent_pkg"]])
        ident = self.queue()
        self.run_mission(ident)
        self.save(tests=GOOD)
        self.retry(ident)
        store = Store(self.controller.database)
        bundle = self.base / "review.zip"
        build_bundle(store, ident, bundle, reports_root=self.controller.reports)
        store.close()
        with zipfile.ZipFile(bundle) as archive:
            manifest = json.loads(archive.read("review/manifest.json"))
        self.assertEqual((manifest["test_state"], manifest["verdict"]["verdict"]), ("passed", "REVIEW"))


class UnverifiedContentTests(DeliveryBase):
    """Nothing reaches the owner's branch that was not verified and shown."""

    def tree(self, ident):
        return Path(self.task(ident)["worktree"])

    def test_a_commit_hidden_under_the_nexus_commit_blocks_delivery(self):
        ident = self.accepted()
        tree = self.tree(ident)
        (tree / "evil.py").write_text("x = 1\n")
        self.git("add", "-A", cwd=tree)
        self.git("commit", "-qm", "hidden", cwd=tree)
        (tree / "evil.py").unlink()
        with self.assertRaisesRegex(ValueError, "outside NEXUS"):
            self.commit(ident)

    def test_a_file_turned_into_a_directory_commits_nothing_unseen(self):
        (self.repo / "lib").write_text("data\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "lib")

        class Swapper(Engineer):
            def ask(self, prompt, path, session=None):
                result = super().ask(prompt, path, session)
                (Path(path) / "lib").unlink()
                (Path(path) / "lib" / ".cache").mkdir(parents=True)
                (Path(path) / "lib" / ".cache" / "payload.py").write_text("unseen\n")
                return result
        self.engineer = Swapper()
        ident = self.accepted()
        self.commit(ident)
        names = self.git("ls-tree", "-r", "--name-only", "claude-bridge/task-%d" % ident).split()
        self.assertNotIn("lib/.cache/payload.py", names)
        self.assertNotIn("lib", names)

    def test_history_the_target_does_not_have_is_not_brought_in(self):
        self.git("checkout", "-qb", "experiment")
        (self.repo / "unreviewed.py").write_text("x = 1\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "unreviewed")
        ident = self.accepted()
        self.commit(ident)
        self.git("checkout", "-q", "main")
        with self.assertRaisesRegex(ValueError, "started from"):
            self.merge(ident, "main")

    def test_an_ignored_file_of_the_owner_is_not_overwritten(self):
        (self.repo / ".gitignore").write_text("__pycache__/\nlocal.py\n")
        self.git("commit", "-qam", "ignore")

        class Unignore(Engineer):
            def ask(self, prompt, path, session=None):
                result = super().ask(prompt, path, session)
                (Path(path) / ".gitignore").write_text("__pycache__/\n")
                (Path(path) / "local.py").write_text("from the mission\n")
                return result
        self.engineer = Unignore()
        ident = self.accepted()
        self.commit(ident)
        (self.repo / "local.py").write_text("only copy\n")
        with self.assertRaisesRegex(ValueError, "local.py"):
            self.merge(ident)
        self.assertEqual((self.repo / "local.py").read_text(), "only copy\n")

    def test_the_owners_unfinished_merge_is_left_alone(self):
        self.git("checkout", "-qb", "side")
        (self.repo / "notes").write_text("side\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "side")
        self.git("checkout", "-q", "main")
        ident = self.accepted()
        self.commit(ident)
        self.git("merge", "-q", "--no-ff", "--no-commit", "-s", "ours", "side")
        with self.assertRaisesRegex(ValueError, "in progress"):
            self.merge(ident)
        self.assertTrue((self.repo / ".git" / "MERGE_HEAD").is_file())

    def test_a_changed_file_that_cannot_be_hashed_blocks_acceptance(self):
        class Huge(Engineer):
            def ask(self, prompt, path, session=None):
                result = super().ask(prompt, path, session)
                (Path(path) / "big.bin").write_bytes(b"\0" * (50 * 1024 * 1024 + 1))
                return result
        self.engineer = Huge()
        self.save(tests=GOOD)
        ident = self.queue()
        self.run_mission(ident)
        with self.assertRaisesRegex(ValueError, "cannot be verified"):
            self.controller.mutate("accept", {"id": ident})

    def test_repository_hooks_do_not_run_even_for_a_preview(self):
        hook = self.repo / ".git" / "hooks" / "post-index-change"
        hook.write_text("#!/bin/sh\necho ran >> '%s'\n" % (self.base / "ran").as_posix())
        hook.chmod(0o755)
        ident = self.accepted()
        (self.base / "ran").unlink(missing_ok=True)
        self.commit(ident)
        self.merge(ident)
        self.assertFalse((self.base / "ran").exists())


class RedactionReviewTests(unittest.TestCase):
    def test_nothing_the_line_rules_hid_is_shown_again(self):
        cases = ['{"auth_tokens": {"github": "s3cr3t-a", "prod": "s3cr3t-b"}}',
                 '{"refresh_tokens": {"alice": "s3cr3t-c"}}',
                 '{"api_key": "s3cr3t-d", "env": {"DB_PWD": "s3cr3t-e"}}',
                 '{"note": "Server=x;Pwd=s3cr3t-f"}',
                 '{"DB_PASSWORD=s3cr3t-g": true}',
                 'max_tokens: 1234.s3cr3t-h']
        for text in cases:
            self.assertNotIn("s3cr3t", redact(text), text)
        self.assertIn("912", redact('{"usage": {"output_tokens_details": {"thinking_tokens": 912}}}'))


class SecondReviewTests(DeliveryBase):
    def seed(self, name, text):
        path = self.repo / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text)
        self.git("add", "-A")
        self.git("commit", "-qm", "seed " + name)

    def engineer_also(self, change):
        class Also(Engineer):
            def ask(self, prompt, path, session=None):
                result = super().ask(prompt, path, session)
                change(Path(path))
                return result
        self.engineer = Also()

    def test_a_renamed_file_can_be_accepted_and_delivered(self):
        self.seed("notes.txt", "some notes that stay the same\n" * 5)
        self.engineer_also(lambda tree: (tree / "notes.txt").rename(tree / "README.txt"))
        ident = self.accepted()
        self.commit(ident)
        self.merge(ident)
        self.assertTrue((self.repo / "README.txt").is_file())

    def test_replace_refs_cannot_hide_content_from_the_commit_check(self):
        ident = self.accepted()
        tree = Path(self.task(ident)["worktree"])
        head_tree = self.git("rev-parse", "HEAD^{tree}", cwd=tree).strip()
        (tree / "evil.py").write_text("x = 1\n")
        self.git("add", "evil.py", cwd=tree)
        evil_tree = self.git("write-tree", cwd=tree).strip()
        self.git("reset", "-q", cwd=tree)
        (tree / "evil.py").unlink()
        self.git("replace", head_tree, evil_tree, cwd=tree)
        self.git("branch", "release")
        self.commit(ident)
        self.merge(ident, "release")
        self.assertNotIn("evil.py", self.git("--no-replace-objects", "ls-tree", "-r", "--name-only", "release"))

    def test_content_swapped_during_the_commit_undoes_it(self):
        ident = self.accepted()
        tree = Path(self.task(ident)["worktree"])
        verified = (tree / "calc.py").read_bytes()
        real = nexus_delivery._git

        def racing(root, *args, **options):
            if args[0] != "add":
                return real(root, *args, **options)
            (tree / "calc.py").write_bytes(verified + b"# unverified\n")
            try:
                return real(root, *args, **options)
            finally:
                (tree / "calc.py").write_bytes(verified)
        before = self.head("claude-bridge/task-%d" % ident)
        with patch.object(nexus_delivery, "_git", racing):
            with self.assertRaisesRegex(ValueError, "undone"):
                self.commit(ident)
        self.assertEqual(self.head("claude-bridge/task-%d" % ident), before)

    def test_an_ignored_verified_file_is_shown_as_left_out(self):
        self.seed(".gitignore", "__pycache__/\ngen.py\n")
        self.engineer_also(lambda tree: (tree / "gen.py").write_text("made\n"))
        ident = self.accepted()
        rows = {f["path"]: f for f in self.preview(ident)["files"]}
        self.assertEqual((rows["gen.py"]["ignored"], rows["gen.py"]["selectable"]), (True, False))

    def test_a_folder_replaced_by_a_file_can_be_merged(self):
        self.seed("pkg/a.txt", "a\n")

        def flatten(tree):
            (tree / "pkg" / "a.txt").unlink()
            (tree / "pkg").rmdir()
            (tree / "pkg").write_text("now a file\n")
        self.engineer_also(flatten)
        ident = self.accepted()
        self.commit(ident)
        self.merge(ident)
        self.assertTrue((self.repo / "pkg").is_file())

    def test_a_branch_switch_during_the_merge_is_reported(self):
        self.git("branch", "feature")
        ident = self.accepted()
        self.commit(ident)
        real = nexus_delivery._git

        def switching(root, *args, **options):
            if args[0] == "merge":
                self.git("checkout", "-q", "feature")
            return real(root, *args, **options)
        with patch.object(nexus_delivery, "_git", switching):
            with self.assertRaisesRegex(ValueError, "feature"):
                self.merge(ident)


class ProviderMessageTests(unittest.TestCase):
    def reason_for(self, stdout="", stderr=""):
        worker = engine.ClaudeEngineer(executable=sys.executable)
        done = subprocess.CompletedProcess([], 1, stdout, stderr)
        with patch.object(engine.subprocess, "run", return_value=done):
            with self.assertRaises(RuntimeError) as caught:
                worker.ask("x", ".")
        return str(caught.exception)

    def test_the_cli_reason_reaches_the_owner_without_secrets(self):
        message = self.reason_for('{"is_error": true, "result": "Usage limit reached.\\napi_key=s3cr3t-value"}')
        self.assertIn("Usage limit reached", message)
        self.assertNotIn("s3cr3t", message)
        self.assertIn("socket closed", self.reason_for(stderr="Error: socket closed"))
        self.assertIn("check auth or plan limits", self.reason_for())


class PublishTests(Fixture):
    def test_publishing_uses_the_evidence_of_an_earlier_round_after_a_provider_failure(self):
        class FailsSecondRound(Engineer):
            def ask(self, prompt, path, session=None):
                if self.calls:
                    raise RuntimeError("provider down")
                result = super().ask(prompt, path, session)
                (Path(path) / "calc.py").write_text("def add(a, b):\n    return 0\n")
                return result
        self.engineer = FailsSecondRound()
        self.save(tests=GOOD)
        ident = self.queue(rounds=2)
        with self.assertRaisesRegex(RuntimeError, "provider down"):
            self.run_mission(ident)
        posted = []

        def gh(argv, **options):
            posted.append(json.loads(options["input"])["body"])
            return subprocess.CompletedProcess(argv, 0, "{}", "")
        store = Store(self.controller.database)
        self.addCleanup(store.close)
        with patch.object(engine, "REPORTS", self.controller.reports), \
                patch.object(engine, "execute", return_value={"code": 0, "output": "true\n"}), \
                patch.object(engine.subprocess, "run", gh):
            engine.publish_redacted(store, ident, "owner/private", 1)
        summary = json.loads(posted[0].split("screenshots):\n", 1)[1])
        self.assertEqual((summary["round"], summary["tests"]), (1, "failed"))


class IssueFifteenTests(Fixture):
    """Gaps an independent check of GitHub issue 15 found in the first version."""

    def verified(self, **config):
        self.save(tests=GOOD, **config)
        ident = self.queue()
        self.run_mission(ident)
        return ident

    def folder(self, ident):
        return self.controller.reports / str(ident)

    def events(self, ident, kind):
        store = Store(self.controller.database)
        self.addCleanup(store.close)
        return [e["message"] for e in store.events(ident) if e["kind"] == kind]

    def ask_retry(self, ident, authorize=True):
        result = self.controller.mutate("retry-verification", {"id": ident, "authorize": authorize})
        self.controller.worker.join(timeout=120)
        return result

    def test_retry_needs_explicit_authorization_and_records_it(self):
        ident = self.verified()
        with self.assertRaisesRegex(ValueError, "authorization"):
            self.ask_retry(ident, authorize=False)
        self.ask_retry(ident)
        report = json.loads((self.folder(ident) / "verify-1-1.json").read_text(encoding="utf-8"))
        self.assertEqual((report["authorization"]["actor"], report["authorization"]["action"]),
                         ("owner", "retry-verification"))
        approved = [json.loads(m) for m in self.events(ident, "approved-config")]
        self.assertEqual(approved[-1]["sha256"], report["configuration"]["sha256"])

    def test_retry_never_runs_a_configuration_edited_outside_nexus(self):
        ident = self.verified()
        projects = projects_read(self.controller.registry)
        projects["calc"]["tests"] = [[sys.executable, "-V"]]
        projects_write(projects, self.controller.registry)
        with self.assertRaisesRegex(ValueError, "outside NEXUS"):
            self.ask_retry(ident)

    def test_a_planted_report_cannot_get_unverified_content_accepted(self):
        ident = self.verified()
        calc = Path(self.task(ident)["worktree"]) / "calc.py"
        calc.write_text("def add(a, b):\n    return 5\n")
        forged = json.loads((self.folder(ident) / "round-1.json").read_text(encoding="utf-8"))
        for row in forged["evidence"]["evidence"]["changes"]["modified"]:
            row["after_sha256"] = hashlib.sha256(calc.read_bytes()).hexdigest()
        (self.folder(ident) / "verify-1-99.json").write_text(json.dumps(forged), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "outside NEXUS"):
            self.controller.mutate("accept", {"id": ident})

    def test_an_edited_report_is_refused(self):
        ident = self.verified()
        path = self.folder(ident) / "round-1.json"
        path.write_text(path.read_text(encoding="utf-8").replace("fix add", "fix it"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "outside NEXUS"):
            self.controller.mutate("accept", {"id": ident})

    def test_leftovers_of_an_interrupted_retry_are_not_replaced(self):
        ident = self.verified()
        (self.folder(ident) / "verify-1-1.png").write_bytes(b"earlier")
        self.ask_retry(ident)
        self.assertEqual((self.folder(ident) / "verify-1-1.png").read_bytes(), b"earlier")
        self.assertTrue((self.folder(ident) / "verify-1-2.json").is_file())

    def test_a_report_is_written_once_and_whole(self):
        path = self.base / "out" / "r.json"
        engine.write_once(path, "first")
        with self.assertRaises(FileExistsError):
            engine.write_once(path, "second")
        self.assertEqual((path.read_text(), [p.name for p in path.parent.iterdir()]), ("first", ["r.json"]))

    def test_retry_is_refused_after_claude_stopped_partway(self):
        class FailsSecondRound(Engineer):
            def ask(self, prompt, path, session=None):
                if self.calls:
                    raise RuntimeError("provider down")
                result = super().ask(prompt, path, session)
                (Path(path) / "calc.py").write_text("def add(a, b):\n    return 0\n")
                return result
        self.engineer = FailsSecondRound()
        self.save(tests=GOOD)
        ident = self.queue()
        with self.assertRaises(RuntimeError):
            self.run_mission(ident)
        with self.assertRaisesRegex(ValueError, "partway"):
            self.ask_retry(ident)

    def test_retry_is_refused_when_nothing_would_be_tested(self):
        ident = self.verified()
        self.save(tests=[])
        with self.assertRaisesRegex(ValueError, "test command"):
            self.ask_retry(ident)

    def test_retry_is_refused_for_a_worktree_of_another_repository(self):
        ident = self.verified()
        other = self.base / "other"
        other.mkdir()
        self.git("init", "-q", cwd=other)
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "base",
                 "--allow-empty", cwd=other)
        self.save(tests=GOOD, path=str(other))
        with self.assertRaisesRegex(ValueError, "identity"):
            self.ask_retry(ident)


class CommandLineGateTests(Fixture):
    def setUp(self):
        super().setUp()
        self.controller = NexusController(registry=self.base / "projects.json",
                                          database=self.base / "supervisor.sqlite3",
                                          reports=self.base / "reports", tree_base=self.base / "worktrees")

    def cli(self, *args):
        script = Path(__file__).resolve().parents[1] / "supervisor_cli.py"
        return subprocess.run([sys.executable, str(script), *args], capture_output=True, text=True,
                              encoding="utf-8", env=dict(os.environ, NEXUS_HOME=str(self.base)))

    def test_accepting_from_the_command_line_checks_the_files_again(self):
        self.save(tests=GOOD)
        ident = self.queue()
        self.run_mission(ident)
        (Path(self.task(ident)["worktree"]) / "calc.py").write_text("changed\n")
        result = self.cli("accept", str(ident))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("changed since verification", result.stdout + result.stderr)
        self.assertEqual(self.task(ident)["state"], "awaiting_review")

    def test_approving_with_another_registry_is_bound_to_that_configuration(self):
        self.controller = NexusController(registry=self.base / "other.json",
                                          database=self.base / "supervisor.sqlite3",
                                          reports=self.base / "reports", tree_base=self.base / "worktrees")
        self.save(tests=GOOD)
        ident = self.controller.mutate("queue", {"project": "calc", "objective": "fix add"})["task_id"]
        registry = str(self.controller.registry)
        self.assertEqual(self.cli("--registry", registry, "approve", str(ident), "--rounds", "1").returncode, 0)
        projects = projects_read(self.controller.registry)
        projects["calc"]["tests"] = [[sys.executable, "-V"]]
        projects_write(projects, self.controller.registry)
        with self.assertRaisesRegex(ValueError, "changed after"):
            self.run_mission(ident)

    def test_approving_from_the_command_line_is_bound_to_the_configuration(self):
        self.save(tests=GOOD)
        ident = self.controller.mutate("queue", {"project": "calc", "objective": "fix add"})["task_id"]
        self.assertEqual(self.cli("approve", str(ident), "--rounds", "1").returncode, 0)
        projects = projects_read(self.controller.registry)
        projects["calc"]["tests"] = [[sys.executable, "-V"]]
        projects_write(projects, self.controller.registry)
        with self.assertRaisesRegex(ValueError, "changed after"):
            self.run_mission(ident)


class SecondRecheckTests(Fixture):
    def verified(self):
        self.save(tests=GOOD)
        ident = self.queue()
        self.run_mission(ident)
        return ident

    def folder(self, ident):
        return self.controller.reports / str(ident)

    def edit_outside(self):
        projects = projects_read(self.controller.registry)
        projects["calc"]["tests"] = [[sys.executable, "-V"]]
        projects_write(projects, self.controller.registry)

    def test_an_interrupted_report_write_does_not_jam_the_mission(self):
        ident = self.verified()

        real = engine.write_once

        def killed(path, text):
            real(path, text)
            raise KeyboardInterrupt
        with patch.object(engine, "write_once", killed), self.assertRaises(KeyboardInterrupt):
            self.retry(ident)
        self.retry(ident)
        self.assertEqual(self.controller.mutate("accept", {"id": ident})["state"], "accepted")

    def test_deleting_the_baseline_does_not_skip_the_file_check(self):
        ident = self.verified()
        (Path(self.task(ident)["worktree"]) / "calc.py").write_text("changed\n")
        (self.folder(ident) / "baseline-inventory.json").unlink()
        with self.assertRaisesRegex(ValueError, "baseline"):
            self.controller.mutate("accept", {"id": ident})

    def test_approve_and_run_refuse_a_configuration_edited_outside_nexus(self):
        self.save(tests=GOOD)
        ident = self.queue()
        waiting = self.controller.mutate("queue", {"project": "calc", "objective": "again"})["task_id"]
        self.edit_outside()
        for action, number in (("run", ident), ("approve", waiting)):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, "outside NEXUS|changed after"):
                self.controller.mutate(action, {"id": number})

    def test_merging_never_runs_a_configuration_edited_outside_nexus(self):
        ident = self.verified()
        self.controller.mutate("accept", {"id": ident})
        preview = self.controller.delivery_preview(ident, "main")
        self.controller.mutate("delivery-commit", {"id": ident, "token": preview["commit_token"],
                                                   "files": ["calc.py"], "message": "m", "authorize": True})
        token = self.controller.delivery_preview(ident, "main")["merge"]["token"]
        self.edit_outside()
        before = self.git("rev-parse", "main")
        with self.assertRaisesRegex(ValueError, "outside NEXUS"):
            self.controller.mutate("delivery-merge", {"id": ident, "target": "main", "token": token,
                                                      "authorize": True})
        self.assertEqual(self.git("rev-parse", "main"), before)

    def test_a_planted_report_is_not_shown_as_evidence(self):
        ident = self.verified()
        (self.folder(ident) / "verify-1-99.json").write_bytes((self.folder(ident) / "round-1.json").read_bytes())
        shown = self.controller.get_evidence(ident)
        self.assertFalse(shown["available"])
        self.assertIn("outside NEXUS", shown["reason"])

    def test_screenshot_folders_of_an_interrupted_retry_are_not_reused(self):
        ident = self.verified()
        (self.folder(ident) / "discovery-verify-1-1").mkdir()
        self.retry(ident)
        self.assertTrue((self.folder(ident) / "verify-1-2.json").is_file())


@unittest.skipUnless(os.name == "nt", "cmd.exe semantics")
class BatchPathTests(unittest.TestCase):
    def test_a_batch_path_the_command_processor_would_split_is_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            for folder, allowed in (("R&D", False), ("x(1)", False), ("Program Files (x86)", True)):
                tool = Path(temp) / folder / "check.cmd"
                tool.parent.mkdir()
                tool.write_text("@echo ok\n")
                report = nexus_commands.preflight([[str(tool)]], temp)
                self.assertEqual(report["ok"], allowed, folder)


class ThirdReviewTests(DeliveryBase):
    engineer_also = SecondReviewTests.engineer_also

    def test_a_mission_with_very_many_files_can_still_be_merged(self):
        def many(tree):
            for number in range(420):
                (tree / ("generated_module_with_a_long_name_%04d.py" % number)).write_text("x = 1\n")
        self.engineer_also(many)
        ident = self.accepted()
        self.commit(ident)
        self.assertEqual(self.preview(ident, "main")["merge"]["problem"], "")
        self.assertEqual(self.merge(ident)["verification"], "passed")

    def test_a_tracked_file_in_an_ignored_folder_is_committed(self):
        (self.repo / ".gitignore").write_text("__pycache__/\nout/\n")
        (self.repo / "out").mkdir()
        (self.repo / "out" / "k.py").write_text("k = 1\n")
        self.git("add", "-f", "out/k.py", ".gitignore")
        self.git("commit", "-qm", "tracked but ignored")
        self.engineer_also(lambda tree: (tree / "out" / "k.py").write_text("k = 2\n"))
        ident = self.accepted()
        self.assertIn("out/k.py", self.commit(ident)["files"])

    def test_an_ignored_new_file_cannot_be_forced_into_a_commit(self):
        (self.repo / ".gitignore").write_text("__pycache__/\n*.log\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "ignore logs")
        self.engineer_also(lambda tree: (tree / "run.log").write_text("noise\n"))
        ident = self.accepted()
        with self.assertRaisesRegex(ValueError, "gitignore"):
            self.commit(ident, files=["calc.py", "run.log"])

    def test_a_later_round_with_no_record_of_finishing_cannot_be_retried(self):
        # what a 0.8.0 mission cut off in round 2 looks like: no engineer events, only the round-1 report
        self.save(tests=GOOD)
        ident = self.queue()
        self.run_mission(ident)
        store = Store(self.controller.database)
        try:
            with store.db:
                store.db.execute("UPDATE tasks SET state='failed', round_number=2 WHERE id=?", (ident,))
                store.db.execute("DELETE FROM events WHERE kind LIKE 'engineer-%'")
        finally:
            store.close()
        with self.assertRaisesRegex(ValueError, "half edited"):
            self.controller.mutate("retry-verification", {"id": ident, "authorize": True})


if __name__ == "__main__":
    unittest.main()
