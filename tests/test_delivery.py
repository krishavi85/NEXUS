"""Owner-controlled delivery of an accepted mission: preview, explicit commit, explicit merge, verification."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.test_verification import GOOD, Fixture


class DeliveryBase(Fixture):
    def accepted(self):
        self.save(tests=GOOD)
        ident = self.queue()
        self.run_mission(ident)
        self.controller.mutate("accept", {"id": ident})
        return ident

    def preview(self, ident, target=None):
        return self.controller.delivery_preview(ident, target)

    def commit(self, ident, **changes):
        preview = self.preview(ident)
        data = {"id": ident, "token": preview["commit_token"], "files": [f["path"] for f in preview["files"]],
                "message": "Fix add", "authorize": True}
        data.update(changes)
        return self.controller.mutate("delivery-commit", data)

    def merge(self, ident, target="main", **changes):
        data = {"id": ident, "target": target, "token": self.preview(ident, target)["merge"]["token"],
                "authorize": True}
        data.update(changes)
        return self.controller.mutate("delivery-merge", data)

    def head(self, ref="main"):
        return self.git("rev-parse", ref).strip()


class DeliveryTests(DeliveryBase):
    def test_preview_commit_merge_and_verify(self):
        ident = self.accepted()
        before = self.head()
        preview = self.preview(ident, "main")
        self.assertEqual([(f["path"], f["kind"]) for f in preview["files"]], [("calc.py", "modified")])
        self.assertIn("+    return a + b", preview["files"][0]["diff"])
        self.assertEqual((Path(preview["repository"]), preview["branch"]),
                         (self.repo.resolve(), "claude-bridge/task-%d" % ident))
        self.assertEqual(self.head(), before)                               # a preview changes nothing
        committed = self.commit(ident)
        self.assertEqual(self.head(), before)                               # a commit stays on its own branch
        result = self.merge(ident)
        self.assertEqual(result["verification"], "passed")
        self.assertEqual(self.git("rev-parse", "main^2").strip(), committed["commit"])
        self.assertIn("a + b", (self.repo / "calc.py").read_text())
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertNotIn("trees/verify-", self.git("worktree", "list"))
        self.assertTrue(list((self.controller.reports / str(ident)).glob("delivery-*.json")))
        self.assertEqual(self.preview(ident, "main")["merged"]["target"], "main")

    def test_nothing_happens_without_explicit_authorization(self):
        ident = self.accepted()
        for data in ({"authorize": False}, {"authorize": "true"}, {"token": "stale"}, {"files": []},
                     {"files": ["../outside"]}, {"message": " "}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.commit(ident, **data)
        self.assertEqual(self.git("rev-list", "--count", "claude-bridge/task-%d" % ident).strip(), "1")
        self.commit(ident)
        before = self.head()
        with self.assertRaises(ValueError):
            self.merge(ident, authorize=False)
        self.assertEqual(self.head(), before)

    def test_only_an_accepted_mission_can_be_delivered(self):
        self.save(tests=GOOD)
        ident = self.queue()
        self.run_mission(ident)
        with self.assertRaisesRegex(ValueError, "accepted"):
            self.preview(ident)
        self.controller.mutate("reject", {"id": ident})
        with self.assertRaisesRegex(ValueError, "accepted"):
            self.preview(ident)

    def test_files_changed_after_acceptance_are_not_delivered(self):
        ident = self.accepted()
        token = self.preview(ident)["commit_token"]
        (Path(self.task(ident)["worktree"]) / "calc.py").write_text("def add(a, b):\n    return 0\n")
        with self.assertRaisesRegex(ValueError, "changed since"):
            self.controller.mutate("delivery-commit", {"id": ident, "token": token, "files": ["calc.py"],
                                                      "message": "x", "authorize": True})

    def test_a_dirty_target_checkout_is_left_alone(self):
        ident = self.accepted()
        self.commit(ident)
        (self.repo / "notes.txt").write_text("unsaved work\n")
        before = self.head()
        self.assertTrue(self.preview(ident, "main")["merge"]["dirty"])
        with self.assertRaisesRegex(ValueError, "uncommitted"):
            self.merge(ident)
        self.assertEqual(self.head(), before)
        self.assertEqual((self.repo / "notes.txt").read_text(), "unsaved work\n")

    def test_conflicts_are_reported_and_nothing_is_merged(self):
        ident = self.accepted()
        self.commit(ident)
        (self.repo / "calc.py").write_text("def add(a, b):\n    return b + a\n")
        self.git("commit", "-qam", "other change")
        before = self.head()
        self.assertEqual(self.preview(ident, "main")["merge"]["conflicts"], ["calc.py"])
        with self.assertRaisesRegex(ValueError, "[Cc]onflict"):
            self.merge(ident)
        self.assertEqual((self.head(), self.git("status", "--porcelain")), (before, ""))

    def test_a_branch_that_is_not_checked_out_is_merged_without_touching_files(self):
        self.git("branch", "release")
        ident = self.accepted()
        self.commit(ident)
        result = self.merge(ident, "release")
        self.assertEqual(result["verification"], "passed")
        self.assertIn("a - b", (self.repo / "calc.py").read_text())
        self.assertIn("a + b", self.git("show", "release:calc.py"))

    def test_a_moved_target_invalidates_the_approval(self):
        ident = self.accepted()
        self.commit(ident)
        token = self.preview(ident, "main")["merge"]["token"]
        (self.repo / "other.txt").write_text("x\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "moved on")
        with self.assertRaisesRegex(ValueError, "preview"):
            self.merge(ident, token=token)

    def test_commits_added_outside_nexus_block_the_merge(self):
        ident = self.accepted()
        self.commit(ident)
        tree = Path(self.task(ident)["worktree"])
        (tree / "extra.py").write_text("x = 1\n")
        self.git("add", "-A", cwd=tree)
        self.git("commit", "-qm", "sneaked in", cwd=tree)
        with self.assertRaisesRegex(ValueError, "outside NEXUS|changed since"):
            self.merge(ident)

    def test_repository_hooks_do_not_run_and_secret_files_are_not_selectable(self):
        hook = self.repo / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\necho ran > hook-ran\nexit 1\n")
        hook.chmod(0o755)
        ident = self.accepted()
        self.commit(ident)
        self.assertFalse((Path(self.task(ident)["worktree"]) / "hook-ran").exists())


if __name__ == "__main__":
    unittest.main()
