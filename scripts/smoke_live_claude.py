"""Real Claude Code smoke test in a disposable, locally initialized Git repository.

This is deliberately NOT a GitHub Actions unit test: it uses the actual local
Claude Code CLI, an authenticated account, and an owner-authorized editing
cycle. Nothing is merged, pushed, published or deployed.
"""
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

from supervisor_core import Store, validate_project
from supervisor_engine import ClaudeEngineer, Reviewer, run_task


def command(argv, cwd):
    result = subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True,
                            encoding="utf-8", errors="replace", shell=False,
                            stdin=subprocess.DEVNULL, timeout=60)
    if result.returncode:
        raise RuntimeError(f"Command failed ({argv[0]}): {result.stderr[-300:]} ")
    return result.stdout


def run(keep=False):
    if not shutil.which("git"):
        raise RuntimeError("Git not found on PATH")
    if not shutil.which("claude"):
        raise RuntimeError("Claude Code CLI not found on PATH")
    tempdir = Path(tempfile.mkdtemp(prefix="bridge-v02-live-")).resolve()
    project = tempdir / "fixture"
    project.mkdir()
    test_file = project / "test_fixture.py"
    original_test = (
        "import unittest\n"
        "from check import VALUE\n\n"
        "class Acceptance(unittest.TestCase):\n"
        "    def test_value(self):\n"
        "        self.assertEqual(VALUE, 42)\n"
    )
    (project / "check.py").write_text("VALUE = 0\n", encoding="utf-8")
    test_file.write_text(original_test, encoding="utf-8")
    try:
        command(["git", "init", "-q"], project)
        command(["git", "add", "--", "check.py", "test_fixture.py"], project)
        command(["git", "-c", "user.name=Bridge Smoke",
                 "-c", "user.email=bridge-smoke@example.invalid",
                 "commit", "-m", "Disposable acceptance fixture", "-q"], project)
        config = validate_project(
            "smoke", str(project),
            [[sys.executable, "-m", "unittest", "-v", "test_fixture"]])
        store = Store(tempdir / "supervisor-smoke.sqlite")
        try:
            task_id = store.queue(
                "smoke",
                "Modify ONLY check.py in the current isolated worktree to set "
                "VALUE = 42. Do not modify test_fixture.py. The acceptance test "
                "imports VALUE and checks it equals 42.")
            store.approve(task_id, rounds=2)
            run_task(
                store, task_id, {"smoke": config}, engineer=ClaudeEngineer(),
                reviewer=Reviewer("local"), tree_base=tempdir / "worktrees",
                report_base=tempdir / "reports")
            task = store.task(task_id)
            evidence = json.loads((
                tempdir / "reports" / str(task_id) /
                f"round-{task['round_number']}.json"
            ).read_text(encoding="utf-8"))
            worktree = Path(task["worktree"])
            pass_criteria = {
                "state_awaiting_owner_review": task["state"] == "awaiting_review",
                "tests_passed": evidence["evidence"]["tests_state"] == "passed",
                "code_changed_in_isolated_worktree":
                    (worktree / "check.py").read_text(encoding="utf-8").strip() != "VALUE = 0",
                "test_unchanged": (worktree / "test_fixture.py").read_text(
                    encoding="utf-8") == original_test,
                "primary_checkout_unmodified":
                    (project / "check.py").read_text(encoding="utf-8") == "VALUE = 0\n",
                "no_primary_checkout_changes": not command(
                    ["git", "status", "--porcelain"], project).strip(),
            }
            ok = all(pass_criteria.values())
            print(json.dumps({
                "result": "LIVE_CLAUDE_BRIDGE_OK" if ok else "LIVE_CLAUDE_BRIDGE_FAILED",
                "checks": pass_criteria,
                "rounds": task["round_number"],
                "reviewer": "deterministic",
                "workspace": str(tempdir),
                "note": "No ChatGPT Plus autonomous call, merge, push or deployment.",
            }, indent=2))
            if not ok:
                raise RuntimeError("One or more real Claude acceptance checks failed")
            if not keep:
                # Preserve all evidence by default; passing test uses a disposable
                # temp folder and may be deleted manually after inspection.
                print("Evidence preserved. Remove the temporary fixture manually "
                      "after checking its reports.")
            return 0
        finally:
            store.close()
    except Exception:
        print("LIVE SMOKE FAILED; evidence retained at:", tempdir, file=sys.stderr)
        traceback.print_exc()
        return 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-live-claude", action="store_true",
                        help="Owner authorizes one bounded edit in a disposable fixture")
    args = parser.parse_args()
    if not args.confirm_live_claude:
        parser.error("Add --confirm-live-claude to authorize this local acceptance test")
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
