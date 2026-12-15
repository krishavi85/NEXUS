"""Phase 3 deterministic rules and strict permissions; no external API calls."""
import json
import threading
import unittest
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from io import BytesIO

from supervisor_quality import validate_quality, _api_probe, inspect_quality, add_finding
from supervisor_core import validate_project, projects_read, projects_write
from supervisor_engine import Reviewer

LAUNCH = {"argv": ["python", "-m", "http.server", "--bind", "127.0.0.1"],
          "port_arg": "", "ready_path": "/", "timeout": 20}
DISC = {"enabled": True, "allowed_paths": ["/", "/about.html"],
        "max_pages": 2, "viewports": ["desktop", "mobile"],
        "screenshots": False}
QUALITY = {"enabled": True, "api_checks": [
    {"path": "/health.json", "expected_status": 200,
     "json_keys": ["status", "ready"]}],
    "accessibility": True, "keyboard": True,
    "max_load_ms": 10000, "visual_baselines": []}


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_policy_round_trip_requires_approved_managed_discovery(self):
        config = validate_project("quality", self.root, launch=LAUNCH,
                                  discovery=DISC, quality=QUALITY)
        self.assertEqual(config["quality"], QUALITY)
        target = self.root / "registry.json"
        projects_write({"quality": config}, target)
        self.assertEqual(projects_read(target)["quality"]["quality"], QUALITY)

    def test_defaults_off(self):
        self.assertFalse(validate_quality(None)["enabled"])
        self.assertEqual(validate_quality(None)["api_checks"], [])
        self.assertFalse(validate_project("demo", self.root)["quality"]["enabled"])

    def test_must_have_managed_approved_routes(self):
        for args in (
            {"quality": QUALITY},
            {"launch": LAUNCH, "quality": QUALITY},
            {"discovery": DISC, "quality": QUALITY},
        ):
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    validate_project("demo", self.root, **args)

    def test_baseline_cannot_bypass_approved_route_or_viewport(self):
        for path, viewport in (
            ("/unapproved.html", "desktop"),
            ("/about.html", "tablet"),
        ):
            with self.subTest(path=path, viewport=viewport):
                baselines = [{
                    "path": path, "viewport": viewport, "sha256": "0"*64}]
                with self.assertRaises(ValueError):
                    validate_project(
                        "demo", self.root, launch=LAUNCH, discovery=DISC,
                        quality={"enabled": True, "visual_baselines": baselines})

    def test_invalid_policies_rejected(self):
        valid = dict(QUALITY)
        invalid = [
            [], 5,
            {"enabled": "true"},
            {"enabled": True},
            {"enabled": True, "accessibility": 1},
            {"enabled": True, "keyboard": "yes"},
            {"enabled": True, "max_load_ms": 30},
            {"enabled": True, "max_load_ms": True},
            {"enabled": True, "max_load_ms": 40000},
            {"enabled": True, "api_checks": "GET /health"},
            {"enabled": True, "unknown_action": "POST"},
            {"enabled": True, "api_checks": [{"path": "/health"}]},
            {"enabled": True, "api_checks": [{
                "path": "/bad?payment=yes", "expected_status": 200, "json_keys": []}]},
            {"enabled": True, "api_checks": [{
                "path": "//evil", "expected_status": 200, "json_keys": []}]},
            {"enabled": True, "api_checks": [{
                "path": "/%2e%2e/private", "expected_status": 200, "json_keys": []}]},
            {"enabled": True, "api_checks": [{
                "path": "/health", "expected_status": 302, "json_keys": []}]},
            {"enabled": True, "api_checks": [{
                "path": "/health", "expected_status": 200, "json_keys": ["a.b"]}]},
            {"enabled": True, "api_checks": [{
                "path": "/health", "expected_status": 200, "json_keys": ["same", "same"]}]},
            {"enabled": True, "visual_baselines": [
                {"path": "/", "viewport": "desktop", "sha256": "deadbeef"}]},
            {"enabled": True, "visual_baselines": [
                {"path": "/", "viewport": "4k", "sha256": "0"*64}]},
            {"enabled": True, "visual_baselines": [
                {"path": "/", "viewport": "desktop", "sha256": "0"*64}] * 2},
        ]
        for item in invalid:
            with self.subTest(item=item):
                with self.assertRaises(ValueError):
                    validate_quality(item)

    def test_bounded_findings_priorities(self):
        results = []
        for _ in range(40):
            add_finding(results, "accessibility-unlabeled-input", "/", "mobile")
        self.assertEqual(len(results), 30)
        self.assertEqual(results[0]["severity"], "high")

    def test_disabled_does_not_touch_network_or_browser(self):
        with patch("supervisor_quality.local_url",
                   side_effect=AssertionError("Unexpected network")):
            result = inspect_quality(
                "http://127.0.0.1:45678/", None, None, None, self.root / "out")
        self.assertEqual(result["state"], "not-configured")
        self.assertFalse((self.root / "out").exists())


class FixtureHTTP(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health.json":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"ok","ready":true,"private":"SECRET"}')
        elif self.path == "/bad.json":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"not-json")
        elif self.path == "/partial.json":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')
        elif self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/health.json")
            self.end_headers()
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, fmt, *args):
        pass


class APIHealthTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHTTP)
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()
        self.origin = f"http://127.0.0.1:{self.server.server_port}"
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.worker.join(timeout=3)
        self.tmp.cleanup()

    def check(self, path, keys=None):
        return _api_probe(self.origin, {"path": path, "expected_status": 200,
                                         "json_keys": keys or []})

    def test_valid_probe_does_not_return_sensitive_payload(self):
        result = self.check("/health.json", ["status", "ready"])
        self.assertEqual(result["state"], "passed")
        self.assertNotIn("private", str(result))
        self.assertNotIn("SECRET", str(result))

    def test_status_error_and_redirect_not_followed(self):
        self.assertEqual(self.check("/404")["state"], "http-error")
        redirect = self.check("/redirect")
        self.assertEqual(redirect["state"], "http-error")
        self.assertEqual(redirect["status"], 302)

    def test_invalid_json_and_missing_keys(self):
        self.assertEqual(self.check("/bad.json", ["status"])["state"], "invalid-json")
        partial = self.check("/partial.json", ["ready"])
        self.assertEqual(partial["state"], "schema-mismatch")
        self.assertEqual(partial["missing_keys"], ["ready"])

    def test_quality_api_only_against_captured_phase2_routes(self):
        policy = {"enabled": True, "api_checks": [
            {"path": "/health.json", "expected_status": 200, "json_keys": ["ready"]}],
                  "accessibility": False, "keyboard": False,
                  "max_load_ms": None, "visual_baselines": []}
        result = inspect_quality(
            self.origin + "/", policy, DISC,
            {"state": "captured", "visited_paths": ["/"]},
            Path(self.tmp.name) / "evidence")
        self.assertEqual(result["state"], "captured")
        self.assertEqual(result["api"][0]["state"], "passed")
        self.assertEqual(result["pages"], [])


def evidence(quality):
    return {"source": {"file_count": 1, "notes": []},
            "tests": [], "tests_state": "passed",
            "browser": {"state": "captured", "http_status": 200,
                        "body_text_length": 60, "page_errors": [],
                        "assertions": []},
            "application": {"state": "ready"},
            "discovery": {"state": "captured", "findings": [],
                          "visited_paths": ["/"]},
            "quality": quality}


class QualityReviewerTests(unittest.TestCase):
    def test_missing_phase3_inspection_fails_closed(self):
        for state in ("failed", "missing-playwright", "invalid-configuration"):
            with self.subTest(state=state):
                result = Reviewer("local").review(
                    "Fix app", evidence({"state": state, "findings": []}), "")
                # missing tooling is ours to fix, so it blocks instead of asking the engineer for another round
                self.assertEqual(result["verdict"], "BLOCK" if state == "missing-playwright" else "FIX")

    def test_accessibility_or_api_finding_drives_real_feedback(self):
        finding = {"kind": "accessibility-unlabeled-input",
                   "severity": "high", "path": "/", "viewport": "mobile"}
        verdict = Reviewer("local").review(
            "Fix app", evidence({"state": "captured", "findings": [finding]}), "")
        self.assertEqual(verdict["verdict"], "FIX")
        self.assertIn("accessibility-unlabeled-input", verdict["instruction"])

    def test_quality_clean_requires_owner_review(self):
        decision = Reviewer("local").review(
            "Fix app", evidence({"state": "captured", "findings": []}), "")
        self.assertEqual(decision["verdict"], "REVIEW")

    def test_api_reviewer_cannot_waive_quality_failure(self):
        report = evidence({"state": "captured", "findings": [
            {"kind": "api-http-error", "severity": "high",
             "path": "/health.json", "viewport": "desktop"}]})
        reply = json.dumps({"output_text": json.dumps({
            "verdict": "REVIEW", "reason": "Everything is fine",
            "instruction": ""})}).encode()
        with patch.dict("os.environ",
                        {"OPENAI_API_KEY": "TEST_DUMMY_DO_NOT_USE",
                         "OPENAI_MODEL": "fake-model"}), \
             patch("supervisor_engine.urllib.request.urlopen") as call:
            call.return_value.__enter__.return_value = BytesIO(reply)
            decision = Reviewer("api", paid=True, data_consent=True).review(
                "Fix app", report, "")
        self.assertEqual(decision["verdict"], "FIX")
        self.assertIn("api-http-error", decision["instruction"])


if __name__ == "__main__":
    unittest.main()
