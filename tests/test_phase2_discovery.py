"""Phase 2: bounded route discovery, consent and deterministic review tests.

Real Chromium and HTTP/desktop/tablet/mobile integration is exercised by
scripts/smoke_phase2_discovery.py. These unit tests are offline and safe.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from supervisor_core import validate_project, projects_write, projects_read
from supervisor_discovery import validate_discovery, _route_path, inspect_routes
from supervisor_engine import Reviewer


ALLOW = {"enabled": True, "allowed_paths": ["/", "/about.html", "/broken.html"],
         "max_pages": 3, "viewports": ["desktop", "tablet", "mobile"],
         "screenshots": True}
LAUNCH = {"argv": ["python", "-m", "http.server", "--bind", "127.0.0.1"],
          "port_arg": "", "ready_path": "/index.html", "timeout": 20}


class DiscoveryConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_default_disabled_and_requires_authorized_launch(self):
        self.assertFalse(validate_discovery(None)["enabled"])
        with self.assertRaises(ValueError):
            validate_project("demo", self.root, discovery=ALLOW)
        config = validate_project("demo", self.root, launch=LAUNCH,
                                  discovery=ALLOW)
        self.assertEqual(config["discovery"], ALLOW)
        self.assertEqual(config["launch"], LAUNCH)
        file = self.root / "projects.json"
        projects_write({"demo": config}, file)
        self.assertEqual(projects_read(file)["demo"]["discovery"], ALLOW)

    def test_validation_rejects_malformed_or_overbroad(self):
        cases = [
            42, [], {"enabled": "yes", "allowed_paths": ["/"]},
            {"enabled": True, "allowed_paths": []},
            {"enabled": True, "allowed_paths": ["/about.html"]},
            {"enabled": True, "allowed_paths": ["/", "/"], "max_pages": 2},
            {"enabled": True, "allowed_paths": ["/", "https://evil.test"]},
            {"enabled": True, "allowed_paths": ["/", "//evil.test/foo"]},
            {"enabled": True, "allowed_paths": ["/", "/%2e%2e/private"]},
            {"enabled": True, "allowed_paths": ["/", "/foo?delete=1"]},
            {"enabled": True, "allowed_paths": ["/", "/\\server"]},
            {"enabled": True, "allowed_paths": ["/"], "max_pages": 0},
            {"enabled": True, "allowed_paths": ["/"], "max_pages": 50},
            {"enabled": True, "allowed_paths": ["/"], "max_pages": True},
            {"enabled": True, "allowed_paths": ["/"], "viewports": []},
            {"enabled": True, "allowed_paths": ["/"],
             "viewports": ["desktop", "desktop"]},
            {"enabled": True, "allowed_paths": ["/"], "viewports": ["4k"]},
            {"enabled": True, "allowed_paths": ["/"], "eval": "alert(1)"},
            {"enabled": True, "allowed_paths": ["/"], "screenshots": "yes"},
            {"enabled": True, "allowed_paths": ["/"] * 21},
        ]
        for invalid in cases:
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    validate_discovery(invalid)

    def test_strict_route_normalization(self):
        origin = "http://127.0.0.1:41111/index.html"
        self.assertEqual(_route_path(origin, "/about.html#section"), "/about.html")
        self.assertEqual(_route_path(origin, "about.html"), "/about.html")
        self.assertEqual(_route_path(origin, "#top"), "/index.html")
        for href in ("https://elsewhere.test/", "http://localhost:41111/",
                     "/about.html?submit=true", "/%2e%2e/private",
                     "//external.test/", "/\\bad", "ftp://127.0.0.1:41111/a"):
            with self.subTest(href=href):
                self.assertIsNone(_route_path(origin, href))

    def test_disabled_inspector_does_not_access_browser(self):
        with patch("supervisor_discovery.local_url", side_effect=AssertionError):
            result = inspect_routes("http://127.0.0.1:40000/", None,
                                    self.root / "evidence")
        self.assertEqual(result["state"], "not-configured")
        self.assertFalse((self.root / "evidence").exists())

    def test_rejects_non_managed_browser_origin(self):
        result = inspect_routes("http://localhost:40000/",
                                ALLOW, self.root / "out")
        self.assertEqual(result["state"], "unsupported-origin")

    def test_consent_does_not_enable_unsafe_browser_clicks(self):
        project = validate_project("demo", self.root, launch=LAUNCH,
                                   discovery=ALLOW)
        self.assertFalse(project["browser_checks"]["allow_clicks"])
        self.assertEqual(project["browser_checks"]["click_checks"], [])


def report(discovery):
    return {"source": {"file_count": 1, "notes": []},
            "tests": [], "tests_state": "passed",
            "browser": {"state": "captured", "http_status": 200,
                        "body_text_length": 120,
                        "page_errors": [], "assertions": []},
            "application": {"state": "ready"},
            "discovery": discovery}


class DiscoveryReviewerTests(unittest.TestCase):
    def test_broken_route_js_and_mobile_overflow_force_fix(self):
        details = [
            {"kind": "http-error", "path": "/missing.html",
             "viewport": "desktop", "http_status": 404},
            {"kind": "javascript-error", "path": "/about.html",
             "viewport": "tablet", "detail": "Fixture runtime failed"},
            {"kind": "horizontal-overflow", "path": "/about.html",
             "viewport": "mobile"},
        ]
        result = Reviewer("local").review("Repair UI",
                                          report({"state": "captured",
                                                  "findings": details}), "Done")
        self.assertEqual(result["verdict"], "FIX")
        self.assertIn("/missing.html", result["instruction"])
        self.assertIn("mobile", result["instruction"])
        self.assertIn("horizontal-overflow", result["instruction"])

    def test_missing_required_discovery_proof_forces_fix(self):
        for state in ("failed", "missing-playwright", "unsupported-origin"):
            with self.subTest(state=state):
                verdict = Reviewer("local").review(
                    "Inspect app", report({"state": state, "findings": []}), "")
                # missing tooling is ours to fix, so it blocks instead of asking the engineer for another round
                self.assertEqual(verdict["verdict"], "BLOCK" if state == "missing-playwright" else "FIX")

    def test_clean_route_discovery_requires_human_review(self):
        decision = Reviewer("local").review(
            "Inspect app", report({"state": "captured", "findings": [],
                                   "pages": [{"path": "/", "viewport": "desktop",
                                              "status": 200}]}), "Done")
        self.assertEqual(decision["verdict"], "REVIEW")

    def test_api_cannot_waive_route_failure(self):
        result = report({"state": "captured", "findings": [
            {"kind": "http-error", "path": "/missing.html",
             "viewport": "mobile", "http_status": 404}]})
        reviewer = Reviewer("api", paid=True, data_consent=True)
        fake = {"output_text": json.dumps(
            {"verdict": "REVIEW", "reason": "No problems", "instruction": ""})}
        from unittest.mock import MagicMock
        from io import BytesIO
        with patch.dict("os.environ", {"OPENAI_API_KEY": "TEST_ONLY_NOT_REAL",
                                       "OPENAI_MODEL": "fake-model"}), \
                patch("supervisor_engine.urllib.request.urlopen") as mock:
            mock.return_value.__enter__.return_value = BytesIO(
                json.dumps(fake).encode())
            verdict = reviewer.review("Inspect", result, "All good")
        self.assertEqual(verdict["verdict"], "FIX")
        self.assertIn("/missing.html", verdict["instruction"])


if __name__ == "__main__":
    unittest.main()
