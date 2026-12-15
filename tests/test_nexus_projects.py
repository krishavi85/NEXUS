import subprocess
import tempfile
import unittest
from pathlib import Path

import nexus_projects as np_


class SlugTests(unittest.TestCase):
    def test_spaces_and_symbols_become_safe_ids(self):
        self.assertEqual(np_.safe_id("My Cool App!"), "My-Cool-App")
        self.assertEqual(np_.safe_id("  --weird__name--  "), "weird__name")
        self.assertEqual(np_.safe_id("日本語"), "project")
        self.assertLessEqual(len(np_.safe_id("a" * 200)), 49)

    def test_unique_suffix_when_taken(self):
        self.assertEqual(np_.unique_id("My App", {"My-App"}), "My-App-2")
        self.assertEqual(np_.unique_id("My App", {"My-App", "My-App-2"}), "My-App-3")
        self.assertEqual(np_.unique_id("My App", set()), "My-App")


class CommandLineTests(unittest.TestCase):
    def test_parse_respects_quotes_and_windows_paths(self):
        self.assertEqual(np_.parse_command('python -m unittest discover -s tests'),
                         ["python", "-m", "unittest", "discover", "-s", "tests"])
        self.assertEqual(np_.parse_command(r'"C:\Program Files\nodejs\npm.cmd" test'),
                         [r"C:\Program Files\nodejs\npm.cmd", "test"])

    def test_shell_operators_rejected_not_interpreted(self):
        for bad in ("npm test && del *", "a | b", "a > out", "echo `x`", "x; y"):
            with self.assertRaises(ValueError, msg=bad):
                np_.parse_command(bad)

    def test_blank_and_unbalanced_rejected(self):
        with self.assertRaises(ValueError):
            np_.parse_command('"unterminated')
        with self.assertRaises(ValueError):
            np_.parse_command("   ")

    def test_multiline_commands(self):
        self.assertEqual(np_.parse_commands("a b\n\n c \n"), [["a", "b"], ["c"]])


class FolderTests(unittest.TestCase):
    def test_non_git_folder_reports_field_error(self):
        with tempfile.TemporaryDirectory() as d:
            r = np_.validate_folder(d)
            self.assertTrue(r["is_dir"])
            self.assertFalse(r["is_git_root"])
            self.assertIn("path", r["errors"])

    def test_git_root_ok_and_subfolder_flagged(self):
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(["git", "-C", d, "init", "-q"], check=True)
            (Path(d) / "sub").mkdir()
            (Path(d) / "f.txt").write_text("x")
            subprocess.run(["git", "-C", d, "add", "-A"], check=True)
            subprocess.run(["git", "-C", d, "-c", "user.email=t@e.invalid", "-c",
                            "user.name=t", "commit", "-qm", "c"], check=True)
            ok = np_.validate_folder(d)
            self.assertTrue(ok["is_git_root"])
            self.assertEqual(ok["errors"], {})
            self.assertEqual(ok["suggested_name"], Path(d).name)
            sub = np_.validate_folder(str(Path(d) / "sub"))
            self.assertIn("path", sub["errors"])
            self.assertIn("repository root", sub["errors"]["path"])

    def test_empty_repo_without_commits_reported(self):
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(["git", "-C", d, "init", "-q"], check=True)
            self.assertIn("no commits", np_.validate_folder(d)["errors"]["path"])

    def test_missing_relative_and_drive_root(self):
        self.assertIn("path", np_.validate_folder(r"C:\definitely\missing\folder")["errors"])
        self.assertIn("path", np_.validate_folder("relative/dir")["errors"])
        self.assertIn("path", np_.validate_folder("")["errors"])


class FieldErrorTests(unittest.TestCase):
    def test_field_error_carries_field_map(self):
        e = np_.FieldError({"name": "bad"})
        self.assertEqual(e.fields, {"name": "bad"})


if __name__ == "__main__":
    unittest.main()


class UncTests(unittest.TestCase):
    def test_unc_paths_rejected(self):
        self.assertIn("path", np_.validate_folder(r"\server\share\repo")["errors"])
