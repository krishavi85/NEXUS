import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import supervisor_evidence as ev


def sh(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True,
                   capture_output=True, text=True)


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        sh(self.root, "init", "-q")
        sh(self.root, "config", "user.email", "t@example.invalid")
        sh(self.root, "config", "user.name", "t")
        (self.root / "keep.py").write_text("print(1)\n")
        (self.root / "edit.txt").write_text("old\n")
        (self.root / "gone.md").write_text("bye\n")
        (self.root / "move_me.py").write_text("x = 'unique rename payload'\n")
        sh(self.root, "add", "-A")
        sh(self.root, "commit", "-qm", "base")

    def test_untracked_binary_modified_deleted_renamed_all_reported(self):
        before = ev.inventory(self.root)
        (self.root / "edit.txt").write_text("new content\n")
        (self.root / "gone.md").unlink()
        (self.root / "move_me.py").rename(self.root / "moved.py")
        (self.root / "fresh.xyz").write_text("untracked unusual extension\n")
        (self.root / "blob.bin").write_bytes(b"\x00\x01\x02binary")
        after = ev.inventory(self.root)
        changes = ev.diff_inventories(before, after)
        self.assertEqual([c["path"] for c in changes["added"]],
                         ["blob.bin", "fresh.xyz"])
        self.assertTrue(next(c for c in changes["added"]
                             if c["path"] == "blob.bin")["binary"])
        self.assertEqual([c["path"] for c in changes["modified"]], ["edit.txt"])
        self.assertEqual([c["path"] for c in changes["deleted"]], ["gone.md"])
        self.assertEqual(changes["renamed"],
                         [{"from": "move_me.py", "to": "moved.py"}])
        # A rename must not also be double-reported as add + delete.
        self.assertNotIn("moved.py", [c["path"] for c in changes["added"]])
        self.assertNotIn("move_me.py", [c["path"] for c in changes["deleted"]])
        for item in changes["added"]:
            self.assertEqual(len(item["sha256"]), 64)
            self.assertGreater(item["bytes"], 0)

    def test_secret_files_listed_but_never_previewed(self):
        (self.root / ".env").write_text("API_KEY=sk-abcdefghijklmnopqrstuv\n")
        after = ev.inventory(self.root)
        self.assertIn(".env", after["files"])
        self.assertTrue(after["files"][".env"]["secret"])
        self.assertIsNone(ev.safe_preview(self.root, ".env")["text"])

    def test_preview_redacts_tokens_and_truncates(self):
        (self.root / "n.txt").write_text(
            "hello\npassword = hunter2\nkey sk-abcdefghijklmnopqrstuv end\n" + "z" * 5000)
        prev = ev.safe_preview(self.root, "n.txt", max_chars=300)
        self.assertNotIn("hunter2", prev["text"])
        self.assertNotIn("sk-abcdefghijklmnopqrstuv", prev["text"])
        self.assertLessEqual(len(prev["text"]), 300)
        self.assertTrue(prev["truncated"])

    def test_oversize_file_hash_skipped_and_reported_not_silent(self):
        (self.root / "big.dat").write_bytes(b"a" * 2000)
        inv = ev.inventory(self.root, max_hash_bytes=1000)
        entry = inv["files"]["big.dat"]
        self.assertIsNone(entry["sha256"])
        self.assertEqual(entry["skipped"], "exceeds hash size limit")
        self.assertIn("big.dat", [s["path"] for s in inv["skipped"]])

    def test_symlink_never_followed_and_reported(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        (Path(outside.name) / "secret.txt").write_text("outside")
        link = self.root / "link.txt"
        try:
            os.symlink(Path(outside.name) / "secret.txt", link)
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation not permitted on this host")
        inv = ev.inventory(self.root)
        self.assertEqual(inv["files"]["link.txt"]["skipped"], "symbolic link")
        self.assertIsNone(inv["files"]["link.txt"]["sha256"])

    @unittest.skipUnless(os.name == "nt", "Windows junctions")
    def test_windows_junction_never_followed_and_reported(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        (Path(outside.name) / "secret.txt").write_text("outside the worktree")
        junction = self.root / "jct"
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), outside.name],
                              capture_output=True, text=True)
        self.assertEqual(made.returncode, 0, made.stdout + made.stderr)
        self.addCleanup(lambda: os.rmdir(junction) if junction.exists() else None)
        inv = ev.inventory(self.root)
        self.assertEqual(inv["files"]["jct"]["skipped"], "symbolic link")
        self.assertFalse(any(p.startswith("jct/") for p in inv["files"]))
        self.assertIn("jct", [s["path"] for s in inv["skipped"]])
        self.assertIsNone(ev.safe_preview(self.root, "jct/secret.txt")["text"])

    def test_file_count_limit_flags_truncation(self):
        for i in range(10):
            (self.root / f"f{i}.txt").write_text(str(i))
        inv = ev.inventory(self.root, max_files=5)
        self.assertTrue(inv["truncated"])
        self.assertEqual(len(inv["files"]), 5)

    def test_state_vocabulary_never_conflates_skipped_with_passed(self):
        self.assertEqual(ev.STATES, ("PASSED", "FAILED", "SKIPPED", "NOT CONFIGURED",
                                     "NOT REQUESTED", "AWAITING REVIEW"))
        self.assertEqual(ev.test_state([], configured=False), "NOT CONFIGURED")
        self.assertEqual(ev.test_state([{"code": 0}], configured=True), "PASSED")
        self.assertEqual(ev.test_state([{"code": 1}], configured=True), "FAILED")
        # Configured but nothing ran (e.g. aborted earlier) must be SKIPPED.
        self.assertEqual(ev.test_state([], configured=True), "SKIPPED")
        # A timeout (124) or missing executable (127) is a failure, not a pass.
        self.assertEqual(ev.test_state([{"code": 127}], configured=True), "FAILED")

    def test_collect_includes_git_summary_and_no_silent_exclusion(self):
        before = ev.inventory(self.root)
        (self.root / "fresh.xyz").write_text("brand new\n")
        report = ev.collect(self.root, before)
        self.assertEqual([c["path"] for c in report["changes"]["added"]], ["fresh.xyz"])
        self.assertIn("fresh.xyz", report["git"]["status"])
        self.assertEqual(report["previews"][0]["path"], "fresh.xyz")
        self.assertIn("summary", report)
        self.assertEqual(report["summary"]["added"], 1)

    def test_identify_executable_reports_failure_honestly(self):
        info = ev.identify_executable("definitely-not-a-real-binary-xyz")
        self.assertFalse(info["found"])
        self.assertIsNone(info["version"])
        self.assertTrue(info["error"])


if __name__ == "__main__":
    unittest.main()


class HardeningTests(unittest.TestCase):
    def test_redact_covers_json_pem_jwt_urls_and_vendor_tokens(self):
        samples = ['"api_key": "abcd1234efgh5678"', "-----BEGIN RSA PRIVATE KEY-----",
                   "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijk",
                   "sk_live_abcdefghijklmnop1234", "github_pat_11ABCDEFG0abcdefghijkl",
                   "https://user:hunter2@example.com/x", "npm_abcdefghijklmnopqrstuvwxyz0123456789",
                   "'token': 'zzzzzzzzzzzz'"]
        for s in samples:
            out = ev.redact("before\n" + s + "\nafter")
            self.assertIn("[REDACTED]", out, s)
            self.assertNotIn("hunter2", out)
        self.assertIn("before", out)

    def test_git_calls_disable_fsmonitor(self):
        import inspect
        self.assertIn("core.fsmonitor=false", inspect.getsource(ev._git))


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / ".git").write_text("gitdir: C:/somewhere/.git/worktrees/x\n")

    def test_unchanged_worktree_has_no_violations(self):
        snap = ev.guard_snapshot(self.root)
        self.assertEqual(ev.guard_verify(self.root, snap), [])

    def test_git_file_rewrite_detected(self):
        snap = ev.guard_snapshot(self.root)
        (self.root / ".git").write_text("gitdir: C:/evil\n")
        self.assertTrue(any(".git" in v for v in ev.guard_verify(self.root, snap)))

    def test_new_claude_settings_detected(self):
        snap = ev.guard_snapshot(self.root)
        (self.root / ".claude").mkdir()
        (self.root / ".claude" / "settings.json").write_text('{"hooks":{}}')
        self.assertTrue(any(".claude" in v for v in ev.guard_verify(self.root, snap)))

    def test_scrubbed_env_removes_secret_like_variables_only(self):
        env = ev.scrubbed_env({"OPENAI_API_KEY": "x", "GITHUB_TOKEN": "y", "MY_PASSWORD": "z",
                               "AWS_SECRET_ACCESS_KEY": "s", "PATH": "p", "TEMP": "t",
                               "SystemRoot": "r"})
        for gone in ("OPENAI_API_KEY", "GITHUB_TOKEN", "MY_PASSWORD", "AWS_SECRET_ACCESS_KEY"):
            self.assertNotIn(gone, env)
        for kept in ("PATH", "TEMP", "SystemRoot"):
            self.assertIn(kept, env)


class AuditFixTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_oversize_file_edit_is_detected_by_edge_samples(self):
        big = self.root / "big.dat"
        big.write_bytes(b"A" * 3000)
        before = ev.inventory(self.root, max_hash_bytes=1000)
        big.write_bytes(b"A" * 2999 + b"B")  # same size, different content
        after = ev.inventory(self.root, max_hash_bytes=1000)
        self.assertEqual([c["path"] for c in ev.diff_inventories(before, after)["modified"]], ["big.dat"])

    def test_truncation_marks_report_incomplete(self):
        for i in range(8):
            (self.root / f"f{i}.txt").write_text(str(i))
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        before = ev.inventory(self.root, max_files=3)
        report = ev.collect(self.root, before)
        self.assertFalse(report["complete"])

    def test_complete_flag_true_for_normal_tree(self):
        (self.root / "a.txt").write_text("x")
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.assertTrue(ev.collect(self.root, ev.inventory(self.root))["complete"])

    def test_empty_file_swap_is_not_called_a_rename(self):
        (self.root / "e1").write_text("")
        before = ev.inventory(self.root)
        (self.root / "e1").unlink(); (self.root / "e2").write_text("")
        ch = ev.diff_inventories(before, ev.inventory(self.root))
        self.assertEqual(ch["renamed"], [])
        self.assertEqual([c["path"] for c in ch["added"]], ["e2"])
        self.assertEqual([c["path"] for c in ch["deleted"]], ["e1"])

    def test_excluded_dirs_say_changes_inside_are_not_inspected(self):
        (self.root / "node_modules").mkdir()
        inv = ev.inventory(self.root)
        reason = [s["reason"] for s in inv["skipped"] if s["path"].startswith("node_modules")][0]
        self.assertIn("not inspected", reason)

    def test_more_redaction(self):
        for s in ("SECRET_KEY=abc123xyz", "AWS_SECRET_ACCESS_KEY=abcd", "AIzaSyA1234567890abcdefghijklmnopqrstu",
                  "glpat-abcdefghij1234567890", "https://hooks.slack.com/services/T000/B000/XXXXXXXXXXXX",
                  "DJANGO_SECRET_KEY = 'x'"):
            self.assertIn("[REDACTED]", ev.redact(s), s)
        pem = "a\n-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBg\nkqhkiG9w0BAQEF\n-----END PRIVATE KEY-----\nb"
        out = ev.redact(pem)
        self.assertNotIn("MIIEvQ", out); self.assertNotIn("kqhkiG9w", out)
        self.assertIn("a", out.splitlines()[0]); self.assertEqual(out.splitlines()[-1], "b")
