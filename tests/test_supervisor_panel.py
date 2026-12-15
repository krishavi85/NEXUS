"""The Supervisor page's server side, with stand-in models."""
import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import nexus_failures as failures
from nexus_sandbox import mission
from nexus_server import make_handler
from tests.test_loop import ACCEPT, LoopBase, OBJECT, PLAN, Supervisor


class PanelTests(LoopBase):
    def models(self, *answers):
        self.supervisor = Supervisor(*answers)
        self.controller.supervisor_factory = lambda: self.supervisor
        self.controller.engineer_factory = lambda: self.engineer

    def do(self, action, **data):
        return self.controller.mutate(action, data)

    def view(self, **query):
        return self.controller.supervisor_overview("calc", **query)

    def wait(self):
        self.controller.worker.join(timeout=120)
        self.assertFalse(self.controller.worker.is_alive())

    def planned_in_window(self, *answers):
        self.models(PLAN, *answers)
        self.do("supervise-plan", project="calc", goal="A correct little calculator", share=True)
        self.wait()
        return [p["id"] for p in self.view()["phases"]]

    def test_an_empty_project_offers_planning(self):
        seen = self.view()
        self.assertEqual((seen["phases"], seen["problems"], seen["busy"], seen["messages"]), ([], [], None, []))

    def test_planning_needs_the_consent_to_share(self):
        self.models(PLAN)
        for consent in (None, "yes", False):
            with self.assertRaisesRegex(ValueError, "consent"):
                self.do("supervise-plan", project="calc", goal="Fix it", share=consent)
        self.assertEqual(self.supervisor.prompts, [])

    def test_a_planned_roadmap_offers_one_next_step(self):
        self.planned_in_window()
        first, second = self.view()["phases"]
        self.assertEqual((first["title"] != "", first["state"], first["next"]), (True, "planned", "run"))
        self.assertEqual(second["next"], "waiting")
        self.assertEqual(self.view()["error"], "")

    def test_running_needs_approval_and_consent(self):
        ids = self.planned_in_window()
        with self.assertRaisesRegex(ValueError, "approval"):
            self.do("supervise-run", phase=ids[0], share=True)
        with self.assertRaisesRegex(ValueError, "consent"):
            self.do("supervise-run", phase=ids[0], approve=True)
        self.assertEqual(self.engineer.calls, 0)

    def test_a_run_shows_the_conversation_and_asks_for_review(self):
        ids = self.planned_in_window(ACCEPT)
        self.do("supervise-run", phase=ids[0], approve=True, share=True, rounds=3)
        self.wait()
        seen = self.view()
        self.assertEqual(seen["error"], "")
        first = seen["phases"][0]
        self.assertEqual((first["state"], first["next"], first["mission_state"]),
                         ("awaiting_acceptance", "review", "awaiting_review"))
        self.assertEqual(seen["shown_phase"], ids[0])
        self.assertEqual([m["sender"] for m in seen["messages"]][:3], ["supervisor", "engineer", "verifier"])
        self.assertEqual(seen["tests_ran_in"], ["owner-account"])    # this base replaces the container

    def test_after_acceptance_the_phase_can_be_closed(self):
        ids = self.planned_in_window(ACCEPT)
        self.do("supervise-run", phase=ids[0], approve=True, share=True)
        self.wait()
        mission_id = self.view()["phases"][0]["mission"]
        self.do("accept", id=mission_id)
        self.assertEqual(self.view()["phases"][0]["next"], "deliver")
        with self.assertRaisesRegex(ValueError, "Commit and merge"):
            self.do("supervise-finish", phase=ids[0])

    def test_once_the_work_is_merged_the_next_step_is_to_close_the_phase(self):
        ids = self.planned_in_window(ACCEPT)
        self.do("supervise-run", phase=ids[0], approve=True, share=True)
        self.wait()
        task = self.view()["phases"][0]["mission"]
        self.do("accept", id=task)
        token = self.controller.delivery_preview(task, "main")["commit_token"]
        self.do("delivery-commit", id=task, token=token, files=["calc.py"], message="m", authorize=True)
        self.assertEqual(self.view()["phases"][0]["next"], "deliver")      # committed, not merged yet
        token = self.controller.delivery_preview(task, "main")["merge"]["token"]
        self.do("delivery-merge", id=task, target="main", token=token, authorize=True)
        self.assertEqual(self.view()["phases"][0]["next"], "close")

    def test_a_merge_that_is_no_longer_in_the_project_does_not_offer_closing(self):
        import subprocess
        ids = self.planned_in_window(ACCEPT)
        self.do("supervise-run", phase=ids[0], approve=True, share=True)
        self.wait()
        task = self.view()["phases"][0]["mission"]
        self.do("accept", id=task)
        self.deliver(task)
        self.assertEqual(self.view()["phases"][0]["next"], "close")
        subprocess.run(["git", "-C", str(self.repo), "reset", "--hard", "-q", "HEAD~1"], check=True,
                       capture_output=True)                          # the merge is undone: not in the branch now
        self.assertEqual(self.view()["phases"][0]["next"], "deliver")
        with self.assertRaisesRegex(ValueError, "Commit and merge"):
            self.do("supervise-finish", phase=ids[0])

    def test_a_closed_phase_says_completed_and_offers_the_next_one(self):
        ids = self.planned_in_window(ACCEPT)
        self.do("supervise-run", phase=ids[0], approve=True, share=True)
        self.wait()
        task = self.view()["phases"][0]["mission"]
        self.do("accept", id=task)
        token = self.controller.delivery_preview(task, "main")["commit_token"]
        self.do("delivery-commit", id=task, token=token, files=["calc.py"], message="m", authorize=True)
        token = self.controller.delivery_preview(task, "main")["merge"]["token"]
        self.do("delivery-merge", id=task, target="main", token=token, authorize=True)
        self.do("supervise-finish", phase=ids[0])
        self.assertEqual([p["next"] for p in self.view()["phases"]], ["completed", "run"])

    def test_a_long_instruction_is_listed_from_its_start(self):
        store = self.controller.store()
        try:
            store.queue("calc", "Correct the totals. " + "and check every case " * 40)
        finally:
            store.close()
        self.assertTrue(self.controller.get_state()["tasks"][0]["objective"].startswith("Correct the totals."))

    def test_a_project_the_container_cannot_run_says_why_and_nothing_starts(self):
        ids = self.planned_in_window()
        with patch.object(mission, "readiness", lambda project: ["It needs a browser."]):
            self.controller.readiness_cache.clear()
            self.assertEqual(self.view()["problems"], ["It needs a browser."])
            with self.assertRaisesRegex(ValueError, "browser"):
                self.do("supervise-run", phase=ids[0], approve=True, share=True)
        self.assertEqual(self.engineer.calls, 0)

    def test_only_one_job_runs_at_a_time_and_it_is_named(self):
        gate = threading.Event()
        self.addCleanup(gate.set)

        class Slow(Supervisor):
            def ask(self, prompt, schema):
                gate.wait(60)
                return super().ask(prompt, schema)
        self.supervisor = Slow(PLAN)
        self.controller.supervisor_factory = lambda: self.supervisor
        self.controller.engineer_factory = lambda: self.engineer       # not the real Claude Code, which CI lacks
        self.do("supervise-plan", project="calc", goal="Fix it", share=True)
        self.assertEqual(self.view()["busy"]["kind"], "plan")
        shown = self.controller.get_state()["worker"]
        self.assertEqual((shown["running"], shown["supervised"]), (True, "plan"))
        with self.assertRaisesRegex(RuntimeError, "already running"):
            self.do("supervise-plan", project="calc", goal="Again", share=True)
        gate.set()
        self.wait()
        self.assertIsNone(self.view()["busy"])

    def test_a_failure_in_the_background_is_shown(self):
        self.models(RuntimeError("Codex is not signed in"))
        self.do("supervise-plan", project="calc", goal="Fix it", share=True)
        self.wait()
        self.assertIn("not signed in", self.view()["error"])

    def run_first(self, *answers, rounds=3):
        ids = self.planned_in_window(*answers)
        self.do("supervise-run", phase=ids[0], approve=True, share=True, rounds=rounds)
        self.wait()
        return ids

    def test_a_test_the_container_could_not_run_is_not_reported_as_run_there(self):
        def refused(argv, root):
            return {"argv": argv, "executable": argv[0], "executor": "appcontainer", "code": 126,
                    "category": failures.SANDBOX, "output": "The container could not run this test"}
        with patch.object(mission, "run_test", refused):
            self.run_first(ACCEPT, rounds=1)
        self.assertEqual(self.view()["tests_ran_in"], ["not-run"])
        self.assertEqual(self.view()["last_tests"], {"passed": 0, "total": 1})

    def test_a_phase_codex_did_not_accept_offers_its_review_until_attempts_run_out(self):
        ids = self.run_first(OBJECT, rounds=1)
        first = self.view()["phases"][0]
        self.assertEqual((first["next"], first["reviewable"]), ("run", True))
        self.assertIn("docstring", first["objection"])
        self.supervisor.answers = [OBJECT, OBJECT]
        for _ in range(2):
            self.do("supervise-run", phase=ids[0], approve=True, share=True, rounds=1)
            self.wait()
        first = self.view()["phases"][0]
        self.assertEqual((first["next"], first["reviewable"]), ("stuck", True))

    def test_planning_the_same_goal_again_replaces_the_roadmap(self):
        first = self.planned_in_window()
        second = self.planned_in_window()
        self.assertEqual(len(second), 2)
        self.assertFalse(set(first) & set(second))

    def test_work_that_changed_after_the_review_offers_only_the_owners_own_close(self):
        ids = self.run_first(ACCEPT)
        task = self.view()["phases"][0]["mission"]
        (Path(self.task(task)["worktree"]) / "calc.py").write_text("def add(a, b):\n    return a + b  # later\n")
        self.retry(task)
        self.do("accept", id=task)
        self.deliver(task)
        first = self.view()["phases"][0]
        self.assertEqual((first["next"], first["own_review"]), ("close", True))
        self.assertIn("not what the supervisor reviewed", first["objection"])
        self.do("supervise-finish", phase=ids[0], owner_reviewed=True)
        self.assertEqual(self.view()["phases"][0]["next"], "completed")

    def test_closing_needs_neither_model_and_clears_an_old_error(self):
        ids = self.run_first(ACCEPT)
        task = self.view()["phases"][0]["mission"]
        self.do("accept", id=task)
        self.deliver(task)

        def missing():
            raise RuntimeError("claude is not installed")
        self.controller.supervisor_factory = self.controller.engineer_factory = missing
        self.controller.supervise_errors["calc"] = "an earlier failure"
        with self.controller.delivery_lock:
            with self.assertRaisesRegex(RuntimeError, "already running"):
                self.do("supervise-finish", phase=ids[0])
        self.do("supervise-finish", phase=ids[0])
        self.assertEqual(self.view()["error"], "")

    def test_errors_reach_the_page_without_secrets(self):
        self.models(RuntimeError("failed: password=hunter2longvalue"))
        self.do("supervise-plan", project="calc", goal="Fix it", share=True)
        self.wait()
        self.assertIn("REDACTED", self.view()["error"])
        self.assertNotIn("hunter2", self.view()["error"])

    def test_long_test_output_keeps_the_recorded_check_readable(self):
        noisy = lambda argv, root: {"argv": argv, "executable": argv[0], "code": 1, "output": "x" * 20000}
        with patch.object(mission, "run_test", noisy):
            self.run_first(ACCEPT, rounds=1)
        said = [m for m in self.view()["messages"] if m["sender"] == "verifier"][-1]
        self.assertEqual(json.loads(said["text"])["tests"][0]["code"], 1)

    def test_the_page_and_its_actions_over_http(self):
        self.models(PLAN)
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.controller))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = "http://127.0.0.1:%d" % server.server_port

        def call(path, data=None, token=self.controller.token):
            headers = {"X-Nexus-Token": token, "Content-Type": "application/json", "X-Nexus-Action": "owner-intent"}
            body = None if data is None else json.dumps(data).encode()
            with urllib.request.urlopen(urllib.request.Request(base + path, body, headers), timeout=30) as reply:
                return reply.read()
        page = call("/").decode()
        self.assertIn('id="page-supervisor"', page)
        self.assertIn('data-page="supervisor"', page)
        self.assertIn(b"sv-relay", call("/supervisor.css"))
        self.assertIn(b"/api/supervisor/", call("/supervisor.js"))
        call("/api/supervise-plan", {"project": "calc", "goal": "Fix it", "share": True})
        self.wait()
        self.assertEqual(len(json.loads(call("/api/supervisor/calc"))["phases"]), 2)
        with self.assertRaises(urllib.error.HTTPError) as refused:
            call("/api/supervisor/calc", token="wrong" * 10)
        self.assertEqual(refused.exception.code, 403)


if __name__ == "__main__":
    unittest.main()
