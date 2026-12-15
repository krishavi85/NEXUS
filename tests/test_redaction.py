"""Redaction keeps credentials out without blanking ordinary output; text stays UTF-8."""
import json
import time
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from supervisor_core import _decode
from supervisor_engine import safe_excerpt
from supervisor_evidence import redact

CLAUDE_STDOUT = json.dumps({
    "type": "result", "result": "Changed calc.py → a + b", "session_id": "abc",
    "total_cost_usd": 0.1,
    "usage": {"input_tokens": 4, "output_tokens": 912, "cache_read_input_tokens": 77, "cache_creation_input_tokens": 5},
    "modelUsage": {"claude": {"inputTokens": 4, "outputTokens": 912, "maxOutputTokens": 32000}}})


class RedactionTests(unittest.TestCase):
    def test_a_very_long_line_is_handled_quickly_and_still_redacted(self):
        line = "x" * 100000 + " api_key=hunter2 " + "y" * 100000
        plain = "abc" * 40000
        started = time.monotonic()
        self.assertNotIn("hunter2", redact(line))
        self.assertEqual(redact(plain), plain)
        self.assertNotIn("pw@", redact(plain + " postgres://me:pw@db/x"))
        self.assertLess(time.monotonic() - started, 5)

    def test_claude_result_stays_readable(self):
        shown = redact(CLAUDE_STDOUT)
        self.assertIn("Changed calc.py → a + b", shown)
        self.assertIn('"output_tokens": 912', shown)
        self.assertEqual(redact(shown).count("912"), 2)          # still readable when redacted a second time

    def test_secrets_inside_json_are_still_removed(self):
        secret = "hunter2-value"
        shown = redact(json.dumps({
            "access_token": secret, "tokens": secret, "api_key": {"v": secret}, "password": 1234567,
            "auth_token": 7654321, "note": "password: " + secret, "log": "ok\nAuthorization: Bearer " + secret,
            "sk-ant-api03-ABCDEFGHIJKLMNOPQRSTUVWX": 1, "usage": {"input_tokens": secret}}))
        for leaked in (secret, "1234567", "7654321", "sk-ant-api03"):
            self.assertNotIn(leaked, shown)

    def test_token_counters_do_not_hide_a_secret_on_the_same_line(self):
        for line in ('{"input_tokens": 4, "password": "hunter2"', "output_tokens: 9 api_key=hunter2",
                     "token: 123456", '"auth_tokens": 99887'):
            self.assertNotRegex(redact(line), "hunter2|123456|99887", line)
        self.assertIn("912", redact('"output_tokens": 912, "total_tokens": 99'))

    def test_every_view_uses_the_same_rules(self):
        line = "API_TOKEN=abc123\nclient_secret: xyz\n" + "github_pat_" + "A" * 24
        for shown in (safe_excerpt(line), redact(line)):
            for leaked in ("abc123", "xyz", "github_pat_A"):
                self.assertNotIn(leaked, shown)
        self.assertIn("912", safe_excerpt(CLAUDE_STDOUT))


class EncodingTests(unittest.TestCase):
    def test_utf8_survives_a_stray_console_codepage_line(self):
        raw = "a → b\r\n".encode("utf-8") + b"caf\x82\r\n"
        shown = _decode(raw)
        self.assertIn("a → b\n", shown)
        self.assertIn("caf", shown)

    def test_report_publishing_sends_utf8(self):
        import supervisor_engine
        source = Path(supervisor_engine.__file__).read_text(encoding="utf-8")
        self.assertNotRegex(source, r"text=True, capture_output=True")
        script = (Path(supervisor_engine.__file__).parent / "nexus" / "nexus.js").read_text(encoding="utf-8")
        self.assertIn(chr(92) + "ufeff", script)       # Windows editors otherwise read the Markdown export as ANSI


if __name__ == "__main__":
    unittest.main()
