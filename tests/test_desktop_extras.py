"""Behaviors ported from the earlier v0.7 desktop candidate, reviewed and verified for v0.8."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import nexus_desktop as d


class AssetIntegrityTests(unittest.TestCase):
    def test_present_assets_verify(self):
        self.assertTrue(d.verify_assets())

    def test_missing_or_truncated_asset_fails_before_any_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in d.ASSET_FILES:
                (Path(tmp) / name).write_text("x" * 500)
            (Path(tmp) / "nexus.js").write_text("tiny")  # truncated
            with mock.patch.object(d, "ASSETS_DIR", Path(tmp)):
                with self.assertRaises(RuntimeError) as ctx:
                    d.verify_assets()
            self.assertIn("nexus.js", str(ctx.exception))
            (Path(tmp) / "nexus.js").unlink()
            with mock.patch.object(d, "ASSETS_DIR", Path(tmp)):
                with self.assertRaises(RuntimeError):
                    d.verify_assets()


class PrerequisiteTests(unittest.TestCase):
    def test_report_shape_and_no_secrets(self):
        report = d.prerequisite_report()
        for key in ("version", "windows", "webview2", "git", "claude", "desktop_ready", "data_folder"):
            self.assertIn(key, report)
        text = json.dumps(report)
        self.assertNotIn("@", text)  # no account identity
        self.assertIs(report["desktop_ready"], bool(report["webview2"]["found"]) and os.name == "nt")

    def test_cli_writes_output_file_and_exit_code_reflects_readiness(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "prereq.json"
            code = d.run(["--verify-prerequisites", "--output", str(out), "--data-dir", tmp])
            data = json.loads(out.read_text())
            self.assertEqual(code, 0 if data["desktop_ready"] else 1)

    def test_output_requires_a_report_mode(self):
        with self.assertRaises(SystemExit):
            d.run(["--output", "x.json"])


if __name__ == "__main__":
    unittest.main()
