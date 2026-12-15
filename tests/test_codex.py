import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from nexus_codex import CodexSupervisor, find_codex

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["answer"],
          "properties": {"answer": {"type": "string"}}}


class Runner:
    """Stands in for the codex process; records what would have been sent."""
    def __init__(self, login="Logged in using ChatGPT", answer='{"answer": "ok"}', code=0, events=""):
        self.login, self.answer, self.code, self.events, self.calls = login, answer, code, events, []

    def __call__(self, argv, **options):
        self.calls.append((argv, options))
        if argv[1:3] == ["login", "status"]:
            return subprocess.CompletedProcess(argv, 0, self.login, "")
        if self.answer is not None:
            Path(argv[argv.index("--output-last-message") + 1]).write_text(self.answer, encoding="utf-8")
        self.cwd_contents = list(Path(argv[argv.index("-C") + 1]).iterdir())
        return subprocess.CompletedProcess(argv, self.code, self.events, "")


class CodexTests(unittest.TestCase):
    def test_the_codex_program_is_found_not_its_helper(self):
        with tempfile.TemporaryDirectory() as folder:
            bin_dir = Path(folder) / "@openai/codex/node_modules/@openai/codex-x/vendor/t/bin"
            bin_dir.mkdir(parents=True)
            name = "codex.exe" if os.name == "nt" else "codex"
            for each in (name.replace("codex", "codex-code-mode-host"), name):
                (bin_dir / each).write_bytes(b"")
            done = subprocess.CompletedProcess([], 0, folder + "\n", "")
            with patch("shutil.which", return_value="npm"), patch("subprocess.run", return_value=done):
                self.assertEqual(Path(find_codex()).name, name)

    def ask(self, runner, prompt="review this"):
        return CodexSupervisor("codex.exe", run=runner).ask(prompt, SCHEMA)

    def test_the_call_cannot_reach_a_gateway_or_a_paid_key(self):
        runner = Runner()
        secrets = {"OPENAI_API_KEY": "x", "CODEX_API_KEY": "x", "OPENAI_BASE_URL": "http://localhost:1",
                   "FREELLMAPI_KEY": "x"}
        with patch.dict("os.environ", secrets):
            self.assertEqual(self.ask(runner), {"answer": "ok"})
        argv, options = runner.calls[-1]
        for flag in ("--ignore-user-config", "--ephemeral", "--skip-git-repo-check"):
            self.assertIn(flag, argv)
        self.assertIn('model_provider="openai"', argv)
        disabled = [argv[i + 1] for i, a in enumerate(argv) if a == "--disable"]
        self.assertTrue({"shell_tool", "unified_exec", "apps", "plugins"} <= set(disabled))
        self.assertIn('web_search="disabled"', argv)
        self.assertEqual(argv[argv.index("--sandbox") + 1], "read-only")
        self.assertEqual(set(secrets) & set(options["env"]), set())
        self.assertEqual(runner.cwd_contents, [])                        # nothing to read in its folder

    def test_the_prompt_goes_through_standard_input_without_secrets(self):
        runner = Runner()
        self.ask(runner, "look\ntoken = sk-abcdefghijklmnopqrstuvwxyz012345\n" + "x" * 40000)
        argv, options = runner.calls[-1]
        self.assertEqual(argv[-1], "-")
        self.assertNotIn("sk-abcdefghij", options["input"])
        self.assertGreater(len(options["input"]), 40000)

    def test_nothing_is_sent_unless_signed_in_with_chatgpt(self):
        runner = Runner(login="Logged in using an API key")
        with self.assertRaisesRegex(RuntimeError, "ChatGPT"):
            self.ask(runner)
        self.assertEqual(len(runner.calls), 1)

    def test_a_failed_call_says_why(self):
        event = json.dumps({"type": "turn.failed", "error": {"message": "usage limit reached"}})
        with self.assertRaisesRegex(RuntimeError, "usage limit reached"):
            self.ask(Runner(code=1, answer=None, events=event))

    def test_an_answer_outside_the_schema_is_refused(self):
        for answer in ("not json", '{"other": 1}', None):
            with self.assertRaises(RuntimeError, msg=answer):
                self.ask(Runner(answer=answer))


if __name__ == "__main__":
    unittest.main()
