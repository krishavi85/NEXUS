"""Real localhost NEXUS interface: token, CSRF, approval and redaction tests."""
import http.client
import json
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from supervisor_core import Store
from supervisor_lock import WorkerLock
from nexus_server import (NexusController, make_handler, compact,
                          summary_report, ASSETS)


class NexusTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.proj = self.base / "trusted"
        self.proj.mkdir()
        (self.proj / "README.md").write_text("fixture\n")
        for args in (("init", "-q"), ("add", "-A"), ("-c", "user.email=t@e.invalid",
                     "-c", "user.name=t", "commit", "-qm", "base")):
            subprocess.run(["git", "-C", str(self.proj), *args], check=True,
                           capture_output=True)
        self.controller = NexusController(
            registry=self.base / "projects.json",
            database=self.base / "tasks.sqlite",
            reports=self.base / "reports",
            tree_base=self.base / "trees")
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), make_handler(self.controller))
        self.server.daemon_threads = True
        self.controller.server = self.server
        self.worker = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.worker.start()
        self.origin = "http://127.0.0.1:%d" % self.server.server_port
        self.auth = {"X-Nexus-Token": self.controller.token}

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.worker.join(timeout=3)
        self.temp.cleanup()

    def http(self, path, data=None, headers=None, method=None):
        hdr = dict(headers or {})
        if data is not None:
            hdr["Content-Type"] = hdr.get("Content-Type", "application/json")
            payload = json.dumps(data).encode("utf-8")
        else:
            payload = None
        request = urllib.request.Request(
            self.origin + path, data=payload, headers=hdr,
            method=method or ("POST" if data is not None else "GET"))
        try:
            with urllib.request.urlopen(request, timeout=4) as resp:
                return resp.status, resp.read(), dict(resp.headers)
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, exc.read(), dict(exc.headers)
            finally:
                exc.close()

    def post(self, action, data, authorized=True, headers=None):
        h = dict(headers or {})
        if authorized:
            h.update(self.auth)
        h.setdefault("X-Nexus-Action", "owner-intent")
        return self.http("/api/" + action, data=data, headers=h)

    def register(self):
        body = {"name": "trusted", "config": {
            "path": str(self.proj), "tests": [], "browser_checks": {},
            "launch": None, "discovery": None, "quality": None,
            "url": None}, "authorization": {}}
        status, raw, _ = self.post("register", body)
        self.assertEqual(status, 200, raw)
        return body

    def test_static_app_loads_with_strict_security_headers(self):
        for path, expected in (
            ("/", "text/html"), ("/nexus.css", "text/css"),
            ("/nexus.js", "text/javascript")):
            status, data, headers = self.http(path)
            self.assertEqual(status, 200)
            self.assertTrue(data)
            self.assertIn(expected, headers["Content-Type"])
            self.assertIn("no-store", headers["Cache-Control"])
            self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
            self.assertEqual(headers["X-Frame-Options"], "DENY")
            self.assertEqual(headers["Referrer-Policy"], "no-referrer")

    def test_endpoint_never_sends_fake_project_count(self):
        status, raw, _ = self.http("/api/state", headers=self.auth)
        self.assertEqual(status, 200)
        value = json.loads(raw)
        self.assertEqual(value["project_names"], [])
        self.assertEqual(value["tasks"], [])
        self.assertFalse(value["cloud_supervisor"])
        self.assertFalse(value["api_costs_enabled"])

    def test_api_not_readable_without_bearer(self):
        for path in ("/api/state", "/api/task/1", "/api/project/trusted",
                     "/api/screenshot/1"):
            status, _, _ = self.http(path)
            self.assertEqual(status, 403, path)
        status, _, _ = self.post("queue", {"project": "test", "objective": "Hi"},
                                 authorized=False)
        self.assertEqual(status, 403)

    def test_cross_origin_get_and_post_are_denied(self):
        for method in ("GET", "POST"):
            headers = {**self.auth, "Origin": "https://attacker.invalid"}
            if method == "POST":
                status, _, _ = self.post("queue", {
                    "project": "trusted", "objective": "Test"}, headers=headers)
            else:
                status, _, _ = self.http("/api/state", headers=headers)
            self.assertEqual(status, 403)

    def test_cross_origin_preflight_is_always_denied(self):
        status, _, headers = self.http(
            "/api/queue", headers={
                "Origin": "http://evil.invalid",
                "Access-Control-Request-Headers": "x-nexus-token"},
            method="OPTIONS")
        self.assertEqual(status, 403)
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_post_requires_owner_action_header_and_json(self):
        self.register()
        status, _, _ = self.http(
            "/api/queue",
            data={"project": "trusted", "objective": "Build"},
            headers=self.auth)
        self.assertEqual(status, 403)
        status, _, _ = self.http("/api/queue", data={
            "project": "trusted", "objective": "Build"},
            headers={**self.auth, "X-Nexus-Action": "owner-intent",
                     "Content-Type": "text/plain"})
        self.assertEqual(status, 403)

    def test_register_queue_approve_and_acceptance_boundaries(self):
        self.register()
        status, raw, _ = self.post("queue", {
            "project": "trusted", "objective": "Real objective"}, True)
        self.assertEqual(status, 200, raw)
        ident = json.loads(raw)["task_id"]
        status, _, _ = self.post("accept", {"id": ident})
        self.assertEqual(status, 400)
        status, raw, _ = self.post("approve", {"id": ident, "rounds": 2})
        self.assertEqual(status, 200, raw)
        status, _, _ = self.post("approve", {"id": ident, "rounds": 2})
        self.assertEqual(status, 400)
        store = Store(self.controller.database)
        try:
            row = store.task(ident)
            self.assertEqual(row["state"], "approved")
            self.assertEqual(row["max_rounds"], 2)
            # Neither approval nor queue invokes Claude.
            self.assertFalse(self.controller.worker and self.controller.worker.is_alive())
            store.change(ident, "approved", "running", round_number=1, verdict="REVIEW")
            store.change(ident, "running", "awaiting_review")
        finally:
            store.close()
        # No evidence at all -> acceptance is refused by the backend.
        status, raw, _ = self.post("accept", {"id": ident})
        self.assertEqual(status, 400)
        self.assertIn("no inspection evidence", json.loads(raw)["error"])
        rd = self.controller.reports / str(ident)
        rd.mkdir(parents=True)
        (rd / "round-1.json").write_text(json.dumps({
            "round": 1, "review": {"verdict": "REVIEW", "reason": "", "reviewer": "local"},
            "evidence": {"tests_state": "passed", "tests": [{"argv": ["t"], "code": 0, "output": ""}],
                         "browser": {"state": "not-requested"},
                         "evidence": {"complete": True, "skipped": [], "inspection_failures": [], "previews": [],
                                      "git": {"status": ""}, "summary": {},
                                      "changes": {"added": [{"path": "a", "bytes": 1, "sha256": "x",
                                                             "binary": False, "secret": False}],
                                                  "modified": [], "deleted": [], "renamed": []}}}}))
        status, raw, _ = self.post("accept", {"id": ident})
        self.assertEqual(status, 200, raw)
        status, raw, _ = self.http("/api/task/" + str(ident), headers=self.auth)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["task"]["state"], "accepted")

    def test_reject_waiting_task(self):
        self.register()
        _, raw, _ = self.post("queue", {
            "project": "trusted", "objective": "Not approved"})
        ident = json.loads(raw)["task_id"]
        status, raw, _ = self.post("reject", {"id": ident})
        self.assertEqual(status, 200, raw)
        status, _, _ = self.post("run", {"id": ident})
        self.assertEqual(status, 400)

    def test_preflight_without_claude_does_not_execute(self):
        self.register()
        _, raw, _ = self.post("queue", {
            "project": "trusted", "objective": "Test run"})
        ident = json.loads(raw)["task_id"]
        self.post("approve", {"id": ident, "rounds": 1})
        with patch("nexus_server.shutil.which", return_value=None):
            status, _, _ = self.post("run", {"id": ident})
        self.assertEqual(status, 400)
        store = self.controller.store()
        try:
            self.assertEqual(store.task(ident)["state"], "approved")
        finally:
            store.close()
        self.assertIsNone(self.controller.worker)

    def test_registration_rejects_unapproved_execution_features(self):
        base = {"name": "trusted", "config": {
            "path": str(self.proj), "tests": [], "browser_checks": {},
            "launch": None, "discovery": None, "quality": None},
                "authorization": {}}
        cases = (
            ("browser_checks", {"click_checks": [
                {"selector": "#ok", "expect_text": "Done"}],
                "allow_clicks": True}),
            ("launch", {"argv": ["python", "-m", "http.server"],
                        "port_arg": "", "ready_path": "/", "timeout": 20}),
            ("discovery", {"enabled": True, "allowed_paths": ["/"],
                           "max_pages": 1, "viewports": ["desktop"],
                           "screenshots": False}),
            ("quality", {"enabled": True, "accessibility": True}),
        )
        for key, value in cases:
            data = json.loads(json.dumps(base))
            data["config"][key] = value
            status, _, _ = self.post("register", data)
            self.assertEqual(status, 400, key)

    def test_saving_a_new_configuration_revokes_the_pending_approval(self):
        config = self.register()
        _, raw, _ = self.post("queue", {
            "project": "trusted", "objective": "Approved objective"})
        ident = json.loads(raw)["task_id"]
        self.post("approve", {"id": ident, "rounds": 1})
        config["config"]["tests"] = [["python", "-V"]]
        status, raw, _ = self.post("register", config)
        self.assertEqual(status, 200, raw)
        self.assertEqual(json.loads(raw)["approvals_revoked"], [ident])
        status, raw, _ = self.post("run", {"id": ident})
        self.assertEqual(status, 400, raw)                  # the old approval cannot execute the new commands
        self.assertIn("approved", raw.decode("utf-8"))

    def test_malformed_nested_config_is_cleanly_rejected(self):
        base = self.register()
        for key, invalid in (
            ("browser_checks", ["not-an-object"]),
            ("quality", ["not-an-object"]),
            ("discovery", ["not-an-object"])):
            data = json.loads(json.dumps(base))
            data["name"] = "another"
            data["config"][key] = invalid
            status, raw, _ = self.post("register", data)
            self.assertEqual(status, 400, (key, raw))

    def test_task_totals_come_from_sqlite(self):
        self.register()
        for index in range(3):
            self.post("queue", {
                "project": "trusted", "objective": "Task %s" % index})
        status, raw, _ = self.http("/api/state", headers=self.auth)
        data = json.loads(raw)
        self.assertEqual(status, 200)
        self.assertEqual(data["task_total"], 3)
        self.assertEqual(data["awaiting_owner_total"], 3)
        self.assertEqual(len(data["tasks"]), 3)

    def test_report_projection_rejects_source_diffs_and_secrets(self):
        snapshot = {"round": 2, "engineer": "private notes",
                    "review": {"verdict": "FIX", "reason": "bad API"},
                    "evidence": {"source": {
                        "file_count": 21,
                        "files": [{"path": "private.py", "content": "SECRET"}]},
                        "tests_state": "failed",
                        "tests": [{"argv": ["python"], "code": 1,
                                   "output": "password=very-secret"}],
                        "browser": {"state": "captured", "http_status": 200},
                        "quality": {"state": "captured",
                                    "findings": [{"kind": "api-http-error",
                                                  "detail": "password=very-secret",
                                                  "severity": "high",
                                                  "path": "/health"}]},
                        "discovery": {"state": "captured", "findings": []},
                        "diff": "private long diff"}}
        result = summary_report(snapshot)
        encoded = json.dumps(result)
        self.assertNotIn("private.py", encoded)
        self.assertNotIn("private long diff", encoded)
        self.assertNotIn("very-secret", encoded)
        self.assertIn("api-http-error", encoded)
        self.assertEqual(result["tests_passed"], 0)

    def test_unsafe_paths_and_options_cannot_reach_filesystem(self):
        for path in ("/api/task/../../secret",
                     "/api/screenshot/%2e%2e/etc",
                     "/../../supervisor_core.py",
                     "/admin"):
            status, _, _ = self.http(path, headers=self.auth)
            self.assertNotEqual(status, 200, path)

    def test_crash_recovery_fails_interrupted_task_and_preserves_worktree(self):
        self.register()
        _, raw, _ = self.post("queue", {
            "project": "trusted", "objective": "Owner-approved task"})
        ident = json.loads(raw)["task_id"]
        self.post("approve", {"id": ident, "rounds": 2})
        worktree = self.base / "trees" / "keep-for-review"
        worktree.mkdir(parents=True)
        marker = worktree / "uncommitted.txt"
        marker.write_text("preserve evidence", encoding="utf-8")
        store = self.controller.store()
        try:
            store.change(ident, "approved", "running",
                         worktree=str(worktree))
        finally:
            store.close()
        self.assertEqual(self.controller.recover_interrupted(), 1)
        self.assertIn("1 interrupted", self.controller.get_state()["recovery"])
        store = self.controller.store()
        try:
            self.assertEqual(store.task(ident)["state"], "failed")
            self.assertTrue(any(x["kind"] == "interrupted"
                                for x in store.events(ident)))
        finally:
            store.close()
        self.assertEqual(marker.read_text(encoding="utf-8"),
                         "preserve evidence")
        self.assertEqual(self.controller.recover_interrupted(), 0)

    def test_recovery_never_marks_other_locked_worker_failed(self):
        self.register()
        _, raw, _ = self.post("queue", {
            "project": "trusted", "objective": "In-flight task"})
        ident = json.loads(raw)["task_id"]
        self.post("approve", {"id": ident, "rounds": 1})
        store = self.controller.store()
        try:
            store.change(ident, "approved", "running")
        finally:
            store.close()
        with WorkerLock(self.controller.database.parent / "worker.lock"):
            self.assertIsNone(self.controller.recover_interrupted())
            self.assertIn("deferred", self.controller.get_state()["recovery"])
            store = self.controller.store()
            try:
                self.assertEqual(store.task(ident)["state"], "running")
            finally:
                store.close()
        self.assertEqual(self.controller.recover_interrupted(), 1)

    def test_graceful_shutdown_drains_active_worker_and_refuses_commands(self):
        self.register()
        _, raw, _ = self.post("queue", {
            "project": "trusted", "objective": "Safe edit"})
        ident = json.loads(raw)["task_id"]
        self.post("approve", {"id": ident, "rounds": 1})
        started = threading.Event()
        allow_finish = threading.Event()

        def harmless_worker(store, task_id, projects, **kwargs):
            store.change(task_id, "approved", "running")
            started.set()
            if not allow_finish.wait(timeout=8):
                raise RuntimeError("Fixture worker release timeout")
            store.change(task_id, "running", "awaiting_review",
                         verdict="REVIEW")

        with (patch("nexus_server.shutil.which", return_value="claude"),
              patch("nexus_server.ClaudeEngineer", return_value=object()),
              patch("nexus_server.run_task", side_effect=harmless_worker)):
            status, raw, _ = self.post("run", {"id": ident})
            self.assertEqual(status, 200, raw)
            self.assertTrue(started.wait(timeout=4))
            self.assertFalse(self.controller.worker.daemon)
            finished = threading.Event()
            stopper = threading.Thread(
                target=lambda: (self.controller.stop(), finished.set()),
                daemon=True)
            stopper.start()
            try:
                for _ in range(30):
                    if self.controller.get_state()["worker"]["stopping"]:
                        break
                    threading.Event().wait(.02)
                self.assertTrue(self.controller.get_state()["worker"]["stopping"])
                self.assertFalse(finished.is_set(),
                                 "Shutdown abandoned an active worker")
                status, raw, _ = self.post("queue", {
                    "project": "trusted", "objective": "Should be refused"})
                self.assertEqual(status, 400)
                self.assertIn(b"shutting down", raw)
            finally:
                allow_finish.set()
                stopper.join(timeout=6)
            self.assertTrue(finished.is_set())
            self.assertFalse(self.controller.worker.is_alive())
            store = self.controller.store()
            try:
                self.assertEqual(store.task(ident)["state"], "awaiting_review")
            finally:
                store.close()
            self.assertEqual(self.controller.recover_interrupted(), 0)

    def test_real_app_source_is_present_and_no_simulated_success(self):
        html = (ASSETS / "index.html").read_text(encoding="utf-8")
        js = (ASSETS / "nexus.js").read_text(encoding="utf-8")
        self.assertIn("Neural operations link", html)
        self.assertIn("Claude Code", html)
        self.assertIn("Inspection laboratory", html)
        self.assertIn("AUTHORIZATION", html)
        self.assertIn('"/api/state"', js)
        self.assertIn('"/api/task/"', js)
        self.assertIn('"/api/" + action', js)
        self.assertIn("No screenshot available", html)
        self.assertNotIn("LIVE_PHASE3_QUALITY_OK", html)


if __name__ == "__main__":
    unittest.main()
