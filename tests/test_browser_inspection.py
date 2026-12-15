"""Offline browser assertion and deterministic reviewer regression tests.

Actual Chromium integration is separately tested by scripts/smoke_browser_inspection.py.
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import supervisor_core as core
from supervisor_engine import Reviewer


def report(browser):
    return {"source": {"file_count": 2, "notes": []},
            "tests": [], "tests_state": "passed", "browser": browser}


class BrowserConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_valid_browser_checks_roundtrip(self):
        checks = {"required_selectors": ["#app"],
                  "click_checks": [{"selector": "#action", "expect_text": "OK"}],
                  "no_overlap": [["#header", "#content"]],
                  "in_viewport": ["#action"], "allow_clicks": True}
        project = core.validate_project("app", self.root,
                                        url="http://127.0.0.1:49221",
                                        browser_checks=checks)
        self.assertEqual(project["browser_checks"], checks)
        path = self.root / "registry.json"
        core.projects_write({"app": project}, path)
        self.assertEqual(core.projects_read(path)["app"], project)

    def test_legacy_project_without_browser_checks_remains_valid(self):
        self.assertEqual(core.validate_browser_checks(None),
                         {"required_selectors": [], "click_checks": [],
                          "no_overlap": [], "in_viewport": [],
                          "allow_clicks": False})

    def test_unknown_browser_check_rejected(self):
        with self.assertRaises(ValueError):
            core.validate_browser_checks({"eval_js": "alert(1)"})
        with self.assertRaises(ValueError):
            core.validate_browser_checks({
                "click_checks": [{"selector": "#submit", "expect_text": "Sent"}]})

    def test_invalid_click_shape_rejected(self):
        for value in (
            {"click_checks": [{"selector": "button"}]},
            {"click_checks": [{"selector": "", "expect_text": "ok"}]},
            {"no_overlap": [["#first"]]},
            {"in_viewport": [""]},
            {"required_selectors": ["x"] * 21},
            {"click_checks": [{"selector": "x", "expect_text": "y"}] * 11},
        ):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    core.validate_browser_checks(value)

    def test_inspector_dispatches_exact_configured_checks(self):
        checks = {"required_selectors": ["#header"],
                  "click_checks": [{"selector": "#action", "expect_text": "Done"}],
                  "no_overlap": [["#header", "#body"]],
                  "in_viewport": ["#action"], "allow_clicks": True}
        browser = {"state": "captured", "http_status": 200,
                   "page_errors": [], "assertions": []}
        with patch.object(core, "screenshot", return_value=browser) as mock:
            result = core.inspect(self.root, url="http://127.0.0.1:45678/",
                                  image_path=self.root / "browser.png",
                                  browser_checks=checks)
        self.assertEqual(result["browser"], browser)
        self.assertEqual(mock.call_args.kwargs, {
            key: checks[key] for key in ("required_selectors", "click_checks",
                                         "no_overlap", "in_viewport")})

    def test_screenshot_rejects_unsafe_configs_before_import(self):
        with self.assertRaises(ValueError):
            core.screenshot("http://127.0.0.1:47890/", self.root / "out.png",
                            click_checks=[{"selector": "a", "expect_text": "x",
                                           "eval_js": "alert(1)"}])


class BrowserVerdictTests(unittest.TestCase):
    def setUp(self):
        self.reviewer = Reviewer("local")

    def test_missing_action_returns_fix_with_feedback(self):
        evidence = report({
            "state": "captured", "http_status": 200, "body_text_length": 120,
            "page_errors": ["TypeError: Cannot read properties of null"],
            "assertions": [
                {"kind": "visible", "selector": "#header", "passed": True},
                {"kind": "click", "selector": "#action",
                 "expect_text": "COMPLETED", "passed": False},
                {"kind": "no_overlap", "selector": "#header <-> #content",
                 "passed": False},
            ],
        })
        verdict = self.reviewer.review("Fix browser dashboard", evidence, "Done")
        self.assertEqual(verdict["verdict"], "FIX")
        self.assertIn("#action", verdict["instruction"])
        self.assertIn("TypeError", verdict["instruction"])
        self.assertIn("no_overlap", verdict["instruction"])

    def test_browser_checks_pass_then_still_require_owner(self):
        evidence = report({
            "state": "captured", "http_status": 200, "body_text_length": 120,
            "page_errors": [],
            "assertions": [
                {"kind": "click", "selector": "#action",
                 "expect_text": "COMPLETED", "passed": True},
                {"kind": "no_overlap", "selector": "#header <-> #content",
                 "passed": True}
            ],
        })
        verdict = self.reviewer.review("Fix browser dashboard", evidence, "Done")
        self.assertEqual(verdict["verdict"], "REVIEW")

    def test_http_404_and_blank_pages_fail(self):
        for browser in (
            {"state": "captured", "http_status": 404, "body_text_length": 20,
             "page_errors": [], "assertions": []},
            {"state": "captured", "http_status": 200, "body_text_length": 0,
             "page_errors": [], "assertions": []}
        ):
            with self.subTest(browser=browser):
                self.assertEqual(
                    self.reviewer.review("Fix page", report(browser), "")["verdict"],
                    "FIX")

    def test_javascript_error_without_assertion_failure_requires_fix(self):
        evidence = report({
            "state": "captured", "http_status": 200, "body_text_length": 120,
            "page_errors": ["Uncaught Error: dashboard crashed"], "assertions": []
        })
        self.assertEqual(self.reviewer.review("Fix", evidence, "")["verdict"], "FIX")


if __name__ == "__main__":
    unittest.main()
