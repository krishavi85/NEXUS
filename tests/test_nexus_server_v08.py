import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_nexus_server as _server_tests
_Base = _server_tests.NexusTests
import nexus_version


class V08ServerTests(unittest.TestCase):
    setUp, tearDown, http, post = (_Base.setUp, _Base.tearDown, _Base.http, _Base.post)

    def body(self, name=None, display="My Cool App", **config):
        cfg = {"path": str(self.proj), "tests": [], "browser_checks": {},
               "launch": None, "discovery": None, "quality": None, "url": None}
        cfg.update(config)
        data = {"display_name": display, "config": cfg, "authorization": {}}
        if name:
            data["name"] = name
        return data

    def test_version_has_single_source_and_reaches_ui_and_headers(self):
        status, page, headers = self.http("/")
        self.assertIn(("V" + nexus_version.__version__).encode(), page)
        self.assertNotIn(b"{{VERSION}}", page)
        self.assertNotIn(b"0.6", page)
        self.assertEqual(headers["Server"].strip(), "NEXUS/" + nexus_version.__version__)
        status, raw, _ = self.http("/api/state", headers=self.auth)
        self.assertEqual(json.loads(raw)["version"], nexus_version.__version__)

    def test_display_name_with_spaces_gets_safe_unique_id(self):
        status, raw, _ = self.post("register", self.body())
        self.assertEqual(status, 200, raw)
        self.assertEqual(json.loads(raw)["name"], "My-Cool-App")
        status, raw, _ = self.post("register", self.body())
        self.assertEqual(json.loads(raw)["name"], "My-Cool-App-2")
        _, state, _ = self.http("/api/state", headers=self.auth)
        self.assertEqual(sorted(json.loads(state)["project_names"]),
                         ["My-Cool-App", "My-Cool-App-2"])
        _, proj, _ = self.http("/api/project/My-Cool-App", headers=self.auth)
        self.assertEqual(json.loads(proj)["config"]["display_name"], "My Cool App")

    def test_field_level_errors_name_every_bad_field(self):
        data = self.body(display="", path=str(self.proj) + "-missing",
                         tests_text='npm test && del x')
        status, raw, _ = self.post("register", data)
        self.assertEqual(status, 400)
        fields = json.loads(raw)["fields"]
        self.assertEqual(set(fields), {"display_name", "path", "tests"})
        self.assertIn("does not exist", fields["path"])

    def test_non_git_folder_rejected_with_path_field(self):
        plain = self.proj.parent / "plain"
        plain.mkdir()
        status, raw, _ = self.post("register", self.body(path=str(plain)))
        self.assertEqual(status, 400)
        self.assertIn("not a Git repository", json.loads(raw)["fields"]["path"])

    def test_friendly_test_commands_become_argv_arrays(self):
        status, raw, _ = self.post("register", self.body(
            tests_text='python -m unittest\n"C:\\Program Files\\x\\y.exe" --flag'))
        self.assertEqual(status, 200, raw)
        name = json.loads(raw)["name"]
        _, proj, _ = self.http("/api/project/" + name, headers=self.auth)
        self.assertEqual(json.loads(proj)["config"]["tests"],
                         [["python", "-m", "unittest"],
                          ["C:\\Program Files\\x\\y.exe", "--flag"]])

    def test_validate_folder_requires_authorization_and_intent(self):
        status, _, _ = self.post("validate-folder", {"path": str(self.proj)},
                                 authorized=False)
        self.assertEqual(status, 403)
        status, raw, _ = self.post("validate-folder", {"path": str(self.proj)})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(raw)["is_git_root"])

    def test_pick_folder_unavailable_without_desktop_shell(self):
        status, raw, _ = self.post("pick-folder", {})
        self.assertEqual(status, 400)
        self.assertIn("desktop window", json.loads(raw)["error"])

    def test_pick_folder_uses_desktop_hook_and_validates(self):
        self.controller.folder_picker = lambda: str(self.proj)
        status, raw, _ = self.post("pick-folder", {})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(raw)["is_git_root"])
        self.controller.folder_picker = lambda: None
        self.assertTrue(json.loads(self.post("pick-folder", {})[1])["cancelled"])

    def test_diagnostics_authorized_only_and_never_leaks_account_identity(self):
        self.assertEqual(self.http("/api/diagnostics")[0], 403)
        status, raw, _ = self.http("/api/diagnostics", headers=self.auth)
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertEqual(data["version"], nexus_version.__version__)
        self.assertFalse(data["supervisor"]["chatgpt_connected"])
        self.assertNotIn("@", raw.decode())  # no e-mail addresses
        self.assertIn("database", data["storage"])

    def test_evidence_endpoint_without_round_says_unavailable(self):
        self.post("register", self.body(name="trusted"))
        _, q, _ = self.post("queue", {"project": "trusted", "objective": "x"})
        tid = json.loads(q)["task_id"]
        status, raw, _ = self.http("/api/evidence/%d" % tid, headers=self.auth)
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(raw)["available"])
        self.assertEqual(self.http("/api/evidence/abc", headers=self.auth)[0], 400)
        self.assertEqual(self.http("/api/evidence/%d" % tid)[0], 403)

    def test_evidence_endpoint_serves_saved_round_with_honest_states(self):
        self.post("register", self.body(name="trusted"))
        _, q, _ = self.post("queue", {"project": "trusted", "objective": "x"})
        tid = json.loads(q)["task_id"]
        store = self.controller.store()
        store.approve(tid, 1)
        store.change(tid, "approved", "running")
        with store.db:
            store.db.execute("UPDATE tasks SET round_number=1 WHERE id=?", (tid,))
        store.change(tid, "running", "awaiting_review")
        store.close()
        rd = self.controller.reports / str(tid)
        rd.mkdir(parents=True)
        (rd / "round-1.json").write_text(json.dumps({
            "round": 1, "review": {"verdict": "REVIEW", "reason": "r", "reviewer": "local"},
            "evidence": {"tests": [], "tests_state": "not-configured",
                         "browser": {"state": "not-requested"}}}))
        status, raw, _ = self.http("/api/evidence/%d" % tid, headers=self.auth)
        data = json.loads(raw)
        stages = {s["key"]: s["state"] for s in data["pipeline"]}
        self.assertEqual(stages["inspection"], "NOT REQUESTED")
        self.assertEqual(stages["tests"], "NOT CONFIGURED")
        self.assertEqual(stages["engineering"], "SKIPPED")
        self.assertEqual(stages["review"], "AWAITING REVIEW")

    def test_non_ascii_token_is_rejected_cleanly(self):
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=4)
        c.request("GET", "/api/state", headers={"X-Nexus-Token": "tést".encode("latin-1").decode("latin-1")})
        self.assertEqual(c.getresponse().status, 403)
        c.close()

    def test_preferences_persist_server_side_and_reject_junk(self):
        defaults = json.loads(self.http("/api/preferences", headers=self.auth)[1])
        self.assertEqual(defaults["accent"], "cyan")
        status, raw, _ = self.post("preferences", {"accent": "gold", "motion": False})
        self.assertEqual(status, 200)
        again = json.loads(self.http("/api/preferences", headers=self.auth)[1])
        self.assertEqual((again["accent"], again["motion"]), ("gold", False))
        for bad in ({"accent": "<script>"}, {"refresh_ms": 1}, {"motion": "yes"},
                    {"unknown": 1}, {"refresh_ms": True}):
            self.assertEqual(self.post("preferences", bad)[0], 400, bad)
        self.assertEqual(self.http("/api/preferences")[0], 403)

    def _review_task(self, evidence):
        self.post("register", self.body(name="trusted"))
        _, q, _ = self.post("queue", {"project": "trusted", "objective": "x"})
        tid = json.loads(q)["task_id"]
        store = self.controller.store()
        store.approve(tid, 1); store.change(tid, "approved", "running", round_number=1, verdict="REVIEW")
        store.change(tid, "running", "awaiting_review"); store.close()
        rd = self.controller.reports / str(tid); rd.mkdir(parents=True)
        (rd / "round-1.json").write_text(json.dumps({"round": 1, "evidence": evidence,
            "review": {"verdict": "REVIEW", "reason": "", "reviewer": "local"}}))
        return tid

    def test_accept_refused_when_nothing_was_verified(self):
        tid = self._review_task({"tests_state": "not-configured", "tests": [], "browser": {"state": "not-requested"}})
        status, raw, _ = self.post("accept", {"id": tid})
        self.assertEqual(status, 400)
        self.assertIn("No automated verification", json.loads(raw)["error"])
        # but the owner can close it out explicitly
        status, _, _ = self.post("reject", {"id": tid})
        self.assertEqual(status, 200)

    def test_corrupt_registry_degrades_instead_of_dropping_connection(self):
        self.controller.registry.write_text('{"projects": ["not", "a", "dict"]}')
        status, raw, _ = self.http("/api/state", headers=self.auth)
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertEqual(data["project_names"], [])
        self.assertTrue(data["errors"])

    def test_concurrent_preference_writes_all_succeed(self):
        import threading
        codes = []
        def hit(i):
            codes.append(self.post("preferences", {"refresh_ms": [3000, 6000, 15000][i % 3]})[0])
        ts = [threading.Thread(target=hit, args=(i,)) for i in range(30)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(set(codes), {200})

    def test_unexpected_server_error_is_a_clean_500(self):
        original = self.controller.get_state
        self.controller.get_state = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
        try:
            status, raw, _ = self.http("/api/state", headers=self.auth)
        finally:
            self.controller.get_state = original
        self.assertEqual(status, 500)
        self.assertNotIn("boom", raw.decode())


del _Base  # keep the loader from re-collecting the shared harness


if __name__ == "__main__":
    unittest.main()
