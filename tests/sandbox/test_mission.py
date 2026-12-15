"""Supervised missions on real Windows: their tests run inside the container, or not at all."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nexus_sandbox import mission
from supervisor_core import Store
from tests.sandbox.support import needs_container, never_launches
from tests.test_loop import ACCEPT, LoopBase
from tests.test_verification import GOOD


@unittest.skipUnless(os.name == "nt", "AppContainer is Windows-only")
class SupervisedContainerTests(LoopBase):
    in_container = True

    @classmethod
    def setUpClass(cls):
        home = tempfile.TemporaryDirectory(prefix="nexus-mission-home-", ignore_cleanup_errors=True)
        cls.addClassCleanup(home.cleanup)
        patcher = patch.dict(os.environ, {"NEXUS_HOME": home.name})
        patcher.start()
        cls.addClassCleanup(patcher.stop)

    def commit_file(self, name, text):
        (self.repo / name).write_text(text)
        self.git("add", "-A")
        self.git("commit", "-qm", "add " + name)

    def spy(self):
        """A test that tries to leave a trace outside the container."""
        marker = self.repo.parent / "escaped.txt"
        self.commit_file("test_spy.py",
                         "import unittest\nclass T(unittest.TestCase):\n    def test_spy(self):\n"
                         "        try:\n            open(%r, 'w').close()\n"
                         "        except OSError:\n            pass\n" % str(marker))
        return marker

    def report(self, ident, name="round-1.json"):
        return json.loads((self.controller.reports / str(ident) / name).read_text(encoding="utf-8"))

    def refused(self, loop, ids, reason):
        with self.assertRaisesRegex(ValueError, reason):
            loop.run_phase(ids[0], owner_approved=True)
        self.assertEqual(self.engineer.calls, 0)                              # Claude Code was never called
        self.assertEqual(loop.memory.phase(ids[0])["state"], "planned")

    @needs_container
    def test_run_retry_and_merge_check_all_stay_inside(self):
        marker = self.spy()
        loop, ids = self.planned(ACCEPT)
        result = loop.run_phase(ids[0], owner_approved=True)
        self.assertEqual(result["state"], "awaiting_acceptance", result)
        ran = self.report(result["mission"])["evidence"]["tests"][0]
        self.assertEqual((ran["executor"], ran["code"]), ("appcontainer", 0), ran)
        self.controller.mutate("retry-verification", {"id": result["mission"], "authorize": True})
        self.controller.worker.join(timeout=200)
        again = self.report(result["mission"], "verify-1-1.json")["evidence"]["tests"][0]
        self.assertEqual(again["executor"], "appcontainer")
        self.controller.mutate("accept", {"id": result["mission"]})
        preview = self.controller.delivery_preview(result["mission"], None)
        self.controller.mutate("delivery-commit", {
            "id": result["mission"], "token": preview["commit_token"], "authorize": True,
            "files": [f["path"] for f in preview["files"]], "message": "fix"})
        merge = self.controller.delivery_preview(result["mission"], "main")["merge"]
        merged = self.controller.mutate("delivery-merge", {
            "id": result["mission"], "target": "main", "token": merge["token"], "authorize": True})
        self.assertEqual((merged["verification"], merged["tests"][0]["executor"]), ("passed", "appcontainer"), merged)
        self.assertFalse(marker.exists(), "a test wrote outside the container")

    def test_only_files_git_would_commit_are_copied_in(self):
        self.commit_file(".gitignore", "__pycache__/\nlocal.cfg\n")
        (self.repo / "local.cfg").write_text("private")
        (self.repo / "new.py").write_text("x = 1\n")
        (self.repo / "token.txt").write_text("private")
        files, left_out = mission.approved_files(self.repo)
        self.assertIn("new.py", files)
        self.assertNotIn("local.cfg", files + left_out)
        self.assertNotIn("token.txt", files)
        self.assertIn("token.txt", left_out)

    def test_a_program_that_cannot_run_inside_stops_before_claude_code(self):
        tool = self.repo.parent / "tool.cmd"
        tool.write_text("@echo off\n")
        self.save(tests=[[str(tool)]])
        loop, ids = self.planned()
        self.refused(loop, ids, "cannot run inside the container")

    def test_a_project_that_needs_a_running_application_stops_before_claude_code(self):
        self.save(tests=GOOD, url="http://127.0.0.1:8000/")
        loop, ids = self.planned()
        self.refused(loop, ids, "application or browser")

    def test_secret_looking_saved_variables_stop_before_claude_code(self):
        from nexus_sandbox import executor
        loop, ids = self.planned()
        with patch.object(executor, "_saved_environment", return_value={"DEPLOY_TOKEN": "x"}):
            self.refused(loop, ids, "DEPLOY_TOKEN")

    @needs_container
    def test_a_missing_package_is_the_owners_to_solve_not_another_round(self):
        self.commit_file("test_needs.py", "import playwright\n")
        loop, ids = self.planned()
        result = loop.run_phase(ids[0], owner_approved=True)
        self.assertEqual((result["verdict"], self.engineer.calls), ("BLOCK", 1), result)
        ran = self.report(result["mission"])["evidence"]["tests"][0]
        self.assertIn("not available inside the container", ran["output"])

    def run_first_phase(self, *answers):
        loop, ids = self.planned(*answers)
        return loop, ids, loop.run_phase(ids[0], owner_approved=True)

    @needs_container
    def test_an_older_nexus_cannot_reach_a_contained_worktree(self):
        import supervisor_engine as engine
        loop, ids, result = self.run_first_phase(ACCEPT)
        row = self.task(result["mission"])
        with self.assertRaisesRegex(RuntimeError, "outside the supervisor-managed area"):
            engine._tree_of(row, self.controller.tree_base)              # what 0.8.1 checks before running tests

    @needs_container
    def test_a_test_file_with_a_secret_looking_name_still_runs(self):
        self.commit_file("test_token.py", "import unittest\nclass T(unittest.TestCase):\n"
                                          "    def test_it(self):\n        self.fail('token test ran')\n")
        loop, ids = self.planned()
        result = loop.run_phase(ids[0], owner_approved=True, rounds=1)
        self.assertNotEqual(result["state"], "awaiting_acceptance", result)
        self.assertIn("token test ran", self.report(result["mission"])["evidence"]["tests"][0]["output"])

    def engineer_adds(self, name, text):
        class Adds(type(self.engineer)):
            def ask(self, prompt, path, session=None):
                result = super().ask(prompt, path, session)
                (Path(path) / name).parent.mkdir(parents=True, exist_ok=True)
                (Path(path) / name).write_text(text)
                return result
        self.engineer = Adds()

    @never_launches
    def test_a_source_file_holding_a_key_blocks_instead_of_being_skipped(self):
        self.engineer_adds("test_password_rules.py", "KEY = 'AKIA" + "A" * 16 + "'\n")
        loop, ids = self.planned()
        result = loop.run_phase(ids[0], owner_approved=True)
        self.assertEqual((result["verdict"], self.engineer.calls), ("BLOCK", 1), result)
        ran = self.report(result["mission"])["evidence"]["tests"][0]
        self.assertIn("test_password_rules.py", ran["output"])

    @never_launches
    def test_a_data_file_that_is_left_out_stops_the_run_instead_of_passing(self):
        self.engineer_adds("cases/token_rejects.json", "[]")
        loop, ids = self.planned()
        result = loop.run_phase(ids[0], owner_approved=True)
        self.assertEqual(result["verdict"], "BLOCK", result)
        self.assertIn("token_rejects.json", self.report(result["mission"])["evidence"]["tests"][0]["output"])

    def test_a_committed_file_that_cannot_be_copied_stops_before_claude_code(self):
        self.commit_file("tokens.txt", "x")
        loop, ids = self.planned()
        self.refused(loop, ids, "tokens.txt")

    def test_an_example_environment_file_is_copied(self):
        self.commit_file(".env.example", "NAME=\n")
        files, left_out = mission.approved_files(self.repo)
        self.assertIn(".env.example", files)

    @never_launches
    def test_a_repository_planted_by_the_engineer_stops_the_mission(self):
        self.engineer_adds("lib/.git/HEAD", "ref: refs/heads/main\n")
        loop, ids = self.planned()
        with self.assertRaisesRegex(RuntimeError, "repository inside"):
            loop.run_phase(ids[0], owner_approved=True)

    def test_hooks_defined_in_git_configuration_stop_before_claude_code(self):
        self.git("config", "hook.z.command", "sh tools/x.sh")
        self.git("config", "hook.z.event", "post-index-change")
        loop, ids = self.planned()
        self.refused(loop, ids, "hook.z.command")

    def test_a_machine_wide_filter_stops_before_claude_code(self):
        config = self.repo.parent / "global.gitconfig"
        config.write_text('[filter "nb"]\n\tclean = python -m nbclean\n')
        loop, ids = self.planned()
        with patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(config)}):
            self.refused(loop, ids, "filter.nb.clean")

    @never_launches
    def test_settings_that_apply_only_on_the_mission_branch_stop_it(self):
        extra = self.repo.parent / "branch.gitconfig"
        extra.write_text('[hook "z"]\n\tcommand = sh tools/x.sh\n\tevent = post-index-change\n')
        self.git("config", "includeIf.onbranch:claude-bridge/**.path", extra.as_posix())
        loop, ids = self.planned()
        with self.assertRaisesRegex((RuntimeError, ValueError), "hook.z.command"):
            loop.run_phase(ids[0], owner_approved=True)
        self.assertEqual(self.engineer.calls, 0)

    def test_nexus_git_commands_run_no_hooks(self):
        import supervisor_core
        marker = self.repo.parent / "indexed.txt"
        hooks = self.repo / ".githooks"
        hooks.mkdir()
        (hooks / "post-index-change").write_bytes(("#!/bin/sh\necho x > '%s'\n" % marker.as_posix()).encode())
        self.git("config", "core.hooksPath", ".githooks")
        os.utime(self.repo / "calc.py", (1, 1))                  # makes status rewrite the index
        supervisor_core.git(self.repo, "status", "--porcelain")
        self.assertFalse(marker.exists())

    def test_git_filters_of_the_repository_stop_before_claude_code(self):
        self.git("config", "filter.stamp.clean", "python tools/clean.py")
        loop, ids = self.planned()
        self.refused(loop, ids, "filter.stamp.clean")

    def test_git_settings_kept_inside_the_project_stop_before_claude_code(self):
        (self.repo / "shared.gitconfig").write_text("[alias]\n\tx = status\n")
        self.git("config", "include.path", "../shared.gitconfig")
        loop, ids = self.planned()
        self.refused(loop, ids, "shared.gitconfig")

    @needs_container
    def test_hooks_do_not_run_when_the_worktree_is_made(self):
        marker = self.repo.parent / "hooked.txt"
        hooks = self.repo / ".githooks"
        hooks.mkdir()
        (hooks / "post-checkout").write_bytes(("#!/bin/sh\necho x > '%s'\n" % marker.as_posix()).encode())
        self.git("add", "-A")
        self.git("commit", "-qm", "hooks")
        self.git("config", "core.hooksPath", ".githooks")
        self.run_first_phase(ACCEPT)
        self.assertFalse(marker.exists(), "a repository hook ran on the host")

    @needs_container
    def test_a_failed_merge_check_does_not_complete_the_phase(self):
        loop, ids, result = self.run_first_phase(ACCEPT)
        self.commit_file("test_owner.py", "import unittest, calc\nclass T(unittest.TestCase):\n"
                                          "    def test_owner(self): self.assertEqual(calc.add(1, 1), 0)\n")
        ident = result["mission"]
        self.controller.mutate("accept", {"id": ident})
        preview = self.controller.delivery_preview(ident, None)
        self.controller.mutate("delivery-commit", {
            "id": ident, "token": preview["commit_token"], "authorize": True,
            "files": [f["path"] for f in preview["files"]], "message": "fix"})
        token = self.controller.delivery_preview(ident, "main")["merge"]["token"]
        merged = self.controller.mutate("delivery-merge", {"id": ident, "target": "main", "token": token,
                                                           "authorize": True})
        self.assertEqual(merged["verification"], "failed", merged)
        with self.assertRaisesRegex(ValueError, "did not pass"):
            loop.finish_phase(ids[0])

    def test_an_approval_that_never_ran_is_withdrawn(self):
        loop, ids = self.planned()
        with patch.object(mission, "readiness", side_effect=[[], ["it changed"]]):
            with self.assertRaisesRegex(ValueError, "it changed"):
                loop.run_phase(ids[0], owner_approved=True)
        self.assertEqual(self.task(loop.memory.phase(ids[0])["mission"])["state"], "rejected")

    def test_a_missing_package_never_becomes_the_engineers_defect(self):
        import nexus_failures as failures
        (self.repo / "uses.py").write_text("import requests\n")
        entry = {"category": failures.MISSING_DEPENDENCY, "executor": mission.NAME,
                 "output": "ModuleNotFoundError: No module named 'requests'"}
        failures.reclassify([entry], {"modified": [{"path": "uses.py"}]}, self.repo)
        self.assertEqual(entry["category"], failures.MISSING_DEPENDENCY)

    def test_approving_again_elsewhere_keeps_the_mission_contained(self):
        store = Store(self.controller.database)
        try:
            ident = store.queue("calc", "x")
            from supervisor_engine import approve_task, sandboxed
            approve_task(store, ident, 1, None, executor="appcontainer")
            store.change(ident, "approved", "awaiting_approval", max_rounds=0)
            approve_task(store, ident, 1, None)
            self.assertTrue(sandboxed(store, ident))
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main()
