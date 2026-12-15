"""Test-command configuration and preflight (v0.8.1)."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import nexus_commands as cmd

OWNER_PASTE = '[\n  ["python", "-m", "unittest"]\n]'      # what the owner typed into v0.8.0


class ParseTests(unittest.TestCase):
    def test_multiline_json_is_one_command_not_three(self):
        self.assertEqual(cmd.parse_commands(OWNER_PASTE), [["python", "-m", "unittest"]])

    def test_json_with_several_commands_keeps_arguments_exactly(self):
        text = '[["node", "-e", "a && b"], ["C:\\\\Program Files\\\\x\\\\y.exe", "a b", "\\"q\\""]]'
        self.assertEqual(cmd.parse_commands(text),
                         [["node", "-e", "a && b"], ["C:\\Program Files\\x\\y.exe", "a b", '"q"']])

    def test_malformed_json_names_the_problem(self):
        with self.assertRaisesRegex(ValueError, "JSON.*line 2"):
            cmd.parse_commands('[\n ["python",]\n]')

    def test_ambiguous_json_shapes_are_rejected(self):
        for text in ('["python", "-m", "unittest"]', "[]", "[[]]", '[["python", 3]]', '[[""]]',
                     '{"tests": []}', '[["a"]] trailing', 'python -V\n["python"]'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                cmd.parse_commands(text)

    def test_plain_lines(self):
        self.assertEqual(cmd.parse_commands("python -m unittest\n\n  npm test  \n"),
                         [["python", "-m", "unittest"], ["npm", "test"]])

    def test_windows_quoting_and_backslashes(self):
        line = '"C:\\Program Files\\Py\\python.exe" --name="a b" C:\\tmp\\x "say ""hi""" ""'
        self.assertEqual(cmd.parse_commands(line),
                         [["C:\\Program Files\\Py\\python.exe", "--name=a b", "C:\\tmp\\x", 'say "hi"', ""]])

    def test_rejected_lines(self):
        for line in ('npm test && del x', 'a | b', 'echo %PATH%', 'a > b', '"unterminated', "python -c 'print(1)'"):
            with self.subTest(line=line), self.assertRaises(ValueError):
                cmd.parse_commands(line)

    def test_operators_inside_quotes_are_ordinary_text(self):
        self.assertEqual(cmd.parse_commands('python -c "assert 1 < 2"'), [["python", "-c", "assert 1 < 2"]])

    def test_formatting_round_trips(self):
        for commands in ([["python", "-m", "unittest"]], [["a b", 'c"d', "e\\", "", "x && y"]], [["["], ["]"]],
                         [["python", "-c", "line1\nline2"]]):
            with self.subTest(commands=commands):
                self.assertEqual(cmd.parse_commands(cmd.format_commands(commands)), commands)


class ResolveAndPreflightTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def check(self, *commands):
        return cmd.preflight([list(c) for c in commands], self.root)

    def test_found_executable_is_shown_with_full_path_and_arguments(self):
        result = self.check([sys.executable, "-m", "unittest"])
        self.assertTrue(result["ok"], result)
        row = result["commands"][0]
        self.assertEqual(Path(row["executable"]), Path(sys.executable))
        self.assertEqual(row["arguments"], ["-m", "unittest"])

    def test_missing_executable(self):
        result = self.check(["no-such-program-nexus"])
        self.assertEqual((result["ok"], result["commands"][0]["category"]), (False, "executable_not_found"))

    def test_broken_saved_configuration_from_v080_is_explained(self):
        result = self.check(["["], ['["python",', "-m", ",", "unittest", "]"], ["]"])
        self.assertEqual(result["commands"][0]["category"], "invalid_configuration")
        self.assertIn("JSON", result["commands"][0]["message"])

    def test_bare_names_never_resolve_inside_the_project(self):
        (self.root / "planted-tool.exe").write_bytes(b"MZ")
        with patch.object(os, "getcwd", return_value=str(self.root)):
            self.assertIsNone(cmd.resolve("planted-tool", self.root, path=os.environ.get("PATH", "") + os.pathsep + "."))

    def test_relative_path_resolves_inside_the_project(self):
        (self.root / "tools").mkdir()
        tool = self.root / "tools" / "t.exe"
        tool.write_bytes(b"MZ")
        tool.chmod(0o755)
        self.assertEqual(Path(cmd.resolve("tools/t.exe", self.root)), tool)

    def test_missing_working_directory(self):
        result = cmd.preflight([[sys.executable]], self.root / "gone")
        self.assertEqual(result["commands"][0]["category"], "working_directory_unavailable")

    def test_script_without_interpreter(self):
        (self.root / "t.py").write_text("")
        (self.root / "t.py").chmod(0o755)
        result = self.check([str(self.root / "t.py")])
        self.assertEqual(result["commands"][0]["category"], "invalid_configuration")
        self.assertIn("python", result["commands"][0]["message"])

    @unittest.skipUnless(os.name == "nt", "cmd.exe semantics")
    def test_batch_files_never_receive_shell_metacharacters(self):
        tool = self.root / "t.cmd"
        tool.write_text("@echo %*\n")
        self.assertEqual(self.check([str(tool), "a&calc"])["commands"][0]["category"], "invalid_configuration")
        self.assertTrue(self.check([str(tool), "test", "--grep=a b"])["ok"])

    def test_preflight_never_runs_the_command(self):
        with patch.object(subprocess, "run") as run, patch.object(subprocess, "Popen") as popen:
            self.check([sys.executable, "-c", "raise SystemExit(1)"])
        run.assert_not_called()
        popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
