import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import supervisor_core
from nexus_sandbox import mission
from nexus_loop import Loop
from nexus_memory import Memory
from supervisor_core import Store, projects_read, projects_write
from tests.test_verification import GOOD, Engineer, Fixture

PLAN = {"phases": [
    {"title": "Fix add", "instructions": "Make add return the sum.", "acceptance": ["add(2,3)==5"], "depends_on": []},
    {"title": "Add subtract", "instructions": "Add subtract().", "acceptance": ["subtract(3,2)==1"],
     "depends_on": [0]}]}
ACCEPT = {"verdict": "accept", "findings": [], "instruction": "", "unmet": [], "suggestions": []}
OBJECT = {"verdict": "correct", "findings": ["No docstring"], "instruction": "Add a docstring to add().",
          "unmet": ["add() is documented"], "suggestions": []}
IDEA = {"verdict": "correct", "findings": ["Huge numbers overflow"], "instruction": "Handle huge numbers.",
        "unmet": [], "suggestions": ["Name the accepted range"]}


class Supervisor:
    """Stand-in for the supervisor model: answers from a script and keeps what it was shown."""
    name = "scripted"

    def __init__(self, *answers):
        self.answers = list(answers)
        self.prompts = []

    def ask(self, prompt, schema):
        self.prompts.append(prompt)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class Remembering(Engineer):
    def __init__(self):
        super().__init__()
        self.prompts = []

    def ask(self, prompt, path, session=None):
        self.prompts.append(prompt)
        return super().ask(prompt, path, session)


class LoopBase(Fixture):
    in_container = False            # these tests are about the loop; tests/sandbox covers the real container

    def setUp(self):
        super().setUp()
        if not self.in_container:
            for name, value in (("readiness", lambda project: []), ("run_test", supervisor_core.run_test)):
                patcher = patch.object(mission, name, value)
                patcher.start()
                self.addCleanup(patcher.stop)
        self.save(tests=GOOD)
        self.engineer = Remembering()

    def loop(self, *answers, level=2, share=True):
        self.supervisor = Supervisor(*answers)
        loop = Loop(self.controller.database, self.controller.registry, self.controller.reports,
                    self.controller.tree_base, self.supervisor, self.engineer, level=level, share=share)
        self.addCleanup(loop.close)
        return loop

    def deliver(self, task):
        preview = self.controller.delivery_preview(task, "main")
        self.controller.mutate("delivery-commit", {"id": task, "token": preview["commit_token"],
                                                   "files": [f["path"] for f in preview["files"]],
                                                   "message": "m", "authorize": True})
        token = self.controller.delivery_preview(task, "main")["merge"]["token"]
        self.controller.mutate("delivery-merge", {"id": task, "target": "main", "token": token,
                                                  "authorize": True})

    def planned(self, *answers):
        loop = self.loop(PLAN, *answers)
        return loop, loop.plan("calc", "A correct little calculator")


class LoopTests(LoopBase):
    def test_a_correction_that_names_no_unmet_requirement_is_only_a_suggestion(self):
        loop, ids = self.planned(IDEA)
        result = loop.run_phase(ids[0], owner_approved=True)
        self.assertEqual((result["state"], result["verdict"], self.engineer.calls),
                         ("awaiting_acceptance", "REVIEW", 1), result)
        told = [m["instructions"] for m in loop.memory.conversation(result["conversation"])
                if m["recipient"] == "owner"][-1]
        for idea in ("Handle huge numbers.", "Huge numbers overflow", "Name the accepted range"):
            self.assertIn(idea, told)
        self.assertIn("Handle huge numbers.", result["reason"])

    def test_the_supervisor_is_told_what_counts_as_a_correction(self):
        loop, ids = self.planned(ACCEPT)
        loop.run_phase(ids[0], owner_approved=True)
        asked = self.supervisor.prompts[-1]
        self.assertIn("unmet", asked)
        self.assertIn("suggestions", asked)
        self.assertNotIn("introduces a defect", asked)

    def test_a_moved_file_is_shown_to_the_supervisor_with_where_it_moved_from(self):
        class Mover(Remembering):
            def ask(self, prompt, path, session=None):
                (Path(path) / "test_calc.py").rename(Path(path) / "test_calc_moved.py")     # contents unchanged
                return super().ask(prompt, path, session)
        self.engineer = Mover()
        loop, ids = self.planned(ACCEPT)
        loop.run_phase(ids[0], owner_approved=True)
        asked = self.supervisor.prompts[-1]
        self.assertIn("RENAMED", asked)
        self.assertIn("test_calc.py", asked)
        self.assertIn("--- test_calc_moved.py ---", asked)              # the moved file's contents, not just its name
        self.assertIn("self.assertEqual(calc.add(2, 3), 5)", asked)

    def test_the_supervisor_inspects_the_project_and_stores_a_roadmap(self):
        loop, ids = self.planned()
        self.assertIn("return a - b", self.supervisor.prompts[0])
        self.assertEqual([p["state"] for p in loop.memory.phases("calc")], ["planned", "planned"])
        self.assertEqual(loop.memory.phase(ids[1])["depends_on"], [ids[0]])

    def test_an_objection_becomes_a_correction_round_without_copying_anything(self):
        loop, ids = self.planned(OBJECT, ACCEPT)
        result = loop.run_phase(ids[0], owner_approved=True)
        self.assertEqual((self.engineer.calls, result["state"]), (2, "awaiting_acceptance"))
        self.assertIn("Add a docstring", self.engineer.prompts[1])
        self.assertIn("return a + b", self.supervisor.prompts[1])              # it saw the changed file
        senders = [m["sender"] for m in loop.memory.conversation(result["conversation"])]
        self.assertEqual(senders[:4], ["supervisor", "engineer", "verifier", "supervisor"])

    def test_the_supervisor_cannot_overrule_failing_tests(self):
        class Wrong(Remembering):
            def ask(self, prompt, path, session=None):
                sid, reply = super().ask(prompt, path, session)
                (Path(path) / "calc.py").write_text("def add(a, b):\n    return 0\n")
                return sid, reply
        self.engineer = Wrong()
        loop, ids = self.planned(ACCEPT, ACCEPT)
        result = loop.run_phase(ids[0], owner_approved=True, rounds=2)
        self.assertEqual(result["state"], "correction_required")
        self.assertEqual(len(self.supervisor.prompts), 1)                      # only the plan: tests decided

    def test_objections_that_remain_leave_the_phase_uncompleted(self):
        loop, ids = self.planned(OBJECT, OBJECT)
        self.assertEqual(loop.run_phase(ids[0], owner_approved=True, rounds=2)["state"], "correction_required")

    def test_an_unavailable_supervisor_blocks_the_phase(self):
        loop, ids = self.planned(RuntimeError("Codex failed: usage limit"))
        self.assertEqual(loop.run_phase(ids[0], owner_approved=True)["state"], "blocked")
        self.assertTrue(any("usage limit" in k["text"] for k in loop.memory.recall("calc")))

    def test_nothing_runs_without_the_owner_and_nothing_is_sent_without_consent(self):
        with self.assertRaisesRegex(ValueError, "consent"):
            self.loop(PLAN, share=False).plan("calc", "x")
        self.assertEqual(self.supervisor.prompts, [])
        loop, ids = self.planned()
        with self.assertRaisesRegex(ValueError, "approval"):
            loop.run_phase(ids[0])
        with self.assertRaisesRegex(ValueError, "Advisory"):
            self.loop(level=1).run_phase(ids[0], owner_approved=True)
        self.assertEqual(self.engineer.calls, 0)

    def test_levels_that_run_unattended_are_refused(self):
        for level in (3, 4):
            with self.assertRaisesRegex(ValueError, "isolation"):
                self.loop(level=level)

    def test_a_configuration_edited_outside_nexus_stops_the_phase(self):
        loop, ids = self.planned()
        projects = projects_read(self.controller.registry)
        projects["calc"]["tests"] = [[sys.executable, "-V"]]
        projects_write(projects, self.controller.registry)
        with self.assertRaisesRegex(ValueError, "outside NEXUS"):
            loop.run_phase(ids[0], owner_approved=True)

    def test_the_next_phase_follows_only_accepted_and_merged_work(self):
        loop, ids = self.planned(ACCEPT)
        loop.run_phase(ids[0], owner_approved=True)
        task = loop.memory.phase(ids[0])["mission"]
        with self.assertRaisesRegex(ValueError, "accept"):
            loop.finish_phase(ids[0])
        self.controller.mutate("accept", {"id": task})
        with self.assertRaisesRegex(ValueError, "merge"):
            loop.finish_phase(ids[0])
        preview = self.controller.delivery_preview(task, "main")
        self.controller.mutate("delivery-commit", {"id": task, "token": preview["commit_token"],
                                                   "files": ["calc.py"], "message": "m", "authorize": True})
        token = self.controller.delivery_preview(task, "main")["merge"]["token"]
        self.controller.mutate("delivery-merge", {"id": task, "target": "main", "token": token, "authorize": True})
        self.assertEqual(loop.finish_phase(ids[0])["next"], ids[1])
        self.assertEqual(loop.memory.phase(ids[0])["state"], "completed")


class NoChange(Engineer):
    def ask(self, prompt, path, session=None):
        self.calls += 1
        self.last_run = None
        return "12345678-1234-1234-1234-123456789012", "Nothing needed changing."


class HoleTests(LoopBase):
    """Found by an independent review of the first version of the loop."""

    def test_work_changed_after_the_review_does_not_complete_the_phase(self):
        loop, ids = self.planned(ACCEPT)
        task = loop.run_phase(ids[0], owner_approved=True)["mission"]
        (Path(self.task(task)["worktree"]) / "calc.py").write_text(
            "def add(a, b):\n    return a + b  # edited later\n")
        self.retry(task)
        self.controller.mutate("accept", {"id": task})
        self.deliver(task)
        with self.assertRaisesRegex(ValueError, "not what the supervisor reviewed"):
            loop.finish_phase(ids[0])
        loop.finish_phase(ids[0], owner_reviewed=True)                  # the owner can still decide
        self.assertEqual(loop.memory.phase(ids[0])["state"], "completed")
        self.assertTrue(any("owner's own review" in k["text"] for k in loop.memory.recall("calc")))

    def test_the_supervisor_cannot_accept_what_it_was_not_shown(self):
        class Long(Engineer):
            def ask(self, prompt, path, session=None):
                result = super().ask(prompt, path, session)
                (Path(path) / "big.py").write_text("x = 1\n" * 20000)
                return result
        self.engineer = Long()
        loop, ids = self.planned(ACCEPT)
        result = loop.run_phase(ids[0], owner_approved=True)
        self.assertEqual(result["state"], "blocked")
        self.assertIn("big.py", result["reason"])
        self.assertEqual(len(self.supervisor.prompts), 1)

    def test_only_committed_files_without_secrets_are_sent(self):
        (self.repo / "api").mkdir()
        (self.repo / "api" / ".env").write_text("DB_PASS=nested-secret\n")
        (self.repo / ".netrc").write_text("machine x password netrc-secret\n")
        (self.repo / "settings.py").write_text("DB_PASS = 'line-secret'\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "files")
        (self.repo / "scratch.txt").write_text("untracked-note\n")
        self.planned()
        for hidden in ("nested-secret", "netrc-secret", "line-secret", "untracked-note"):
            self.assertNotIn(hidden, self.supervisor.prompts[0])
        self.assertIn("return a - b", self.supervisor.prompts[0])

    def test_a_phase_needing_no_change_can_be_closed_by_the_owner(self):
        (self.repo / "calc.py").write_text("def add(a, b):\n    return a + b\n")
        self.git("commit", "-qam", "already right")
        self.engineer = NoChange()
        loop, ids = self.planned(ACCEPT)
        self.assertEqual(loop.run_phase(ids[0], owner_approved=True)["state"], "awaiting_acceptance")
        self.assertEqual(loop.finish_phase(ids[0])["next"], ids[1])

    def test_an_interrupted_or_refused_run_can_be_run_again(self):
        loop, ids = self.planned(ACCEPT)
        with self.assertRaisesRegex(ValueError, "1"):
            loop.run_phase(ids[0], owner_approved=True, rounds=6)
        real, self.engineer.ask = self.engineer.ask, None

        def killed(*args, **kwargs):
            raise KeyboardInterrupt
        self.engineer.ask = killed
        with self.assertRaises(KeyboardInterrupt):
            loop.run_phase(ids[0], owner_approved=True)
        self.assertEqual(loop.memory.phase(ids[0])["state"], "blocked")
        loop.memory.set_phase(ids[0], "authorized")
        loop.memory.set_phase(ids[0], "in_development")                 # as a killed process leaves it
        self.engineer.ask = real
        self.assertEqual(loop.run_phase(ids[0], owner_approved=True)["state"], "awaiting_acceptance")

    def test_a_rejected_mission_can_be_redone_within_a_limit(self):
        loop, ids = self.planned(OBJECT, ACCEPT, ACCEPT)
        first = loop.run_phase(ids[0], owner_approved=True, rounds=1)
        self.assertEqual(first["state"], "correction_required")
        second = loop.run_phase(ids[0], owner_approved=True, rounds=1)
        self.assertIn("No docstring", self.engineer.prompts[1])          # the objection is not forgotten
        self.controller.mutate("reject", {"id": second["mission"]})
        self.assertEqual(loop.run_phase(ids[0], owner_approved=True, rounds=1)["state"], "awaiting_acceptance")
        self.controller.mutate("reject", {"id": loop.memory.phase(ids[0])["mission"]})
        with self.assertRaisesRegex(ValueError, "3 attempts"):
            loop.run_phase(ids[0], owner_approved=True)


class CommandTests(Fixture):
    def test_status_and_the_consent_refusal_work_from_the_command_line(self):
        self.save(tests=GOOD)
        script = Path(__file__).resolve().parents[1] / "supervisor_cli.py"

        stub = self.base / "stub-bin"                      # a file named claude: the command line only looks for it
        stub.mkdir()
        fake = stub / ("claude.cmd" if os.name == "nt" else "claude")
        fake.write_text("exit 0\n")
        fake.chmod(0o755)

        def cli(*args):
            return subprocess.run(
                [sys.executable, str(script), "--registry", str(self.controller.registry),
                 "--database", str(self.controller.database), *args],
                capture_output=True, text=True, encoding="utf-8",
                env=dict(os.environ, NEXUS_HOME=str(self.base), PATH=str(stub) + os.pathsep + os.environ["PATH"]))
        refused = cli("supervise-plan", "calc", "make it right")
        self.assertIn("consent", refused.stderr)
        status = cli("supervise-status", "calc")
        self.assertEqual(json.loads(status.stdout), {"phases": [], "conversations": []})


if __name__ == "__main__":
    unittest.main()
