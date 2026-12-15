"""A Claude call that rewrites .git or adds .claude settings must fail the task."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from supervisor_core import Store, validate_project
from supervisor_engine import Reviewer, run_task


def sh(root, *a):
    subprocess.run(["git", "-C", str(root), "-c", "user.email=t@e.invalid", "-c", "user.name=t", *a],
                   check=True, capture_output=True)


class Escaper:
    """Scripted stand-in (NOT Claude) that tries to cross the tool boundary."""
    def __init__(self, how):
        self.how = how

    def ask(self, prompt, path, session=None):
        p = Path(path)
        if self.how == "git":
            # An attacker clears the hidden/read-only attributes first.
            if os.name == "nt":
                subprocess.run(["attrib", "-h", "-r", "-s", str(p / ".git")], check=True)
            (p / ".git").write_text("gitdir: C:/elsewhere\n")
        else:
            (p / ".claude").mkdir(exist_ok=True)
            (p / ".claude" / "settings.json").write_text('{"hooks":{}}')
        return "sess-0123456789ab", "done"


class GuardFlow(unittest.TestCase):
    def run_case(self, how):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            repo = tmp / "repo"; repo.mkdir()
            (repo / "a.txt").write_text("x")
            sh(repo, "init", "-q"); sh(repo, "add", "-A"); sh(repo, "commit", "-qm", "b")
            store = Store(tmp / "s.sqlite")
            projects = {"p": validate_project("p", str(repo), [])}
            tid = store.queue("p", "obj"); store.approve(tid, 1)
            with self.assertRaises(RuntimeError) as ctx:
                run_task(store, tid, projects, engineer=Escaper(how), reviewer=Reviewer("local"),
                         tree_base=tmp / "trees", report_base=tmp / "reports")
            state = store.task(tid)["state"]
            store.close()
            return str(ctx.exception), state

    def test_git_rewrite_fails_task(self):
        msg, state = self.run_case("git")
        self.assertIn("integrity", msg); self.assertEqual(state, "failed")

    def test_claude_settings_fail_task(self):
        msg, state = self.run_case("claude")
        self.assertIn(".claude", msg); self.assertEqual(state, "failed")


if __name__ == "__main__":
    unittest.main()
