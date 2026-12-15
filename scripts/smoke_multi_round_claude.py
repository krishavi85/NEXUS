"""Real two-round correction acceptance test for Claude–ChatGPT Bridge v0.2.

Runs ONLY when the owner explicitly passes --confirm-live-claude. Uses a
disposable local Git fixture, the real authenticated Claude Code CLI, the
actual supervisor, and configured Python unittest verification.

The fault is INJECTED BY THIS TEST HARNESS *AFTER* Claude's first genuine
response. This guarantees a known failure even if Claude's initial edit
would have passed. The deterministic reviewer must flag that failure and
the second genuine Claude Code call must correct it using the review feedback.

No external GitHub writes, API purchases, production edits, or merges.
"""
import argparse
import hashlib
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

BAD_VALUE = -999
GOOD_VALUE = 42
SESSION_MARKER = "Independent review feedback:"
SENTINEL = "INTENTIONAL_TEST_FAULT"


def check_call(argv, cwd):
    completed = subprocess.run(
        argv, cwd=str(cwd), capture_output=True, text=True,
        encoding="utf-8", errors="replace", shell=False,
        stdin=subprocess.DEVNULL, timeout=60)
    if completed.returncode:
        raise RuntimeError("Git command failed (" + argv[0] + "): " +
                           completed.stderr[-500:])
    return completed.stdout


class FaultInjectingRealClaude:
    """Delegates to real Claude Code, then corrupts round-1 output once."""

    def __init__(self, fault_file, real_engineer=None):
        self.real = real_engineer if real_engineer is not None else ClaudeEngineer()
        self.fault_file = Path(fault_file)
        self.calls = []
        self.injected = False
        self.session_continued = False
        self.feedback_received = False

    def ask(self, prompt, path, session=None):
        call_number = len(self.calls) + 1
        self.calls.append({
            "round": call_number,
            "resumed": bool(session),
            "feedback_present": SESSION_MARKER in prompt,
            "includes_failure": any(
                keyword in prompt
                for keyword in ("AssertionError", "test_expected_value", "Fix test failure",
                                "failing configured test", "FAILED")
            ),
        })
        if call_number == 2:
            self.session_continued = bool(session)
            self.feedback_received = (
                SESSION_MARKER in prompt and self.calls[-1]["includes_failure"]
            )
        sid, response = self.real.ask(prompt, path, session)
        if call_number == 1:
            target = Path(path) / self.fault_file.name
            if target.resolve().parent != Path(path).resolve():
                raise RuntimeError("Refusing fault injection outside disposable worktree")
            # This deliberately replaces Claude's first output with a failing
            # value. Only the test fixture's copy inside the isolated task
            # worktree is modified; the user's original project is untouched.
            target.write_text(
                f"# {SENTINEL}: introduced after Claude round 1\n"
                f"VALUE = {BAD_VALUE}\n",
                encoding="utf-8")
            self.injected = True
        return sid, response


def fixture_test_text():
    return (
        "import unittest\n"
        "from check import VALUE\n\n"
        "class Acceptance(unittest.TestCase):\n"
        "    def test_expected_value(self):\n"
        f"        self.assertEqual(VALUE, {GOOD_VALUE})\n"
    )


def sha256(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def run():
    if not shutil.which("git"):
        raise RuntimeError("Git CLI is unavailable")
    if not shutil.which("claude"):
        raise RuntimeError("Claude Code CLI is unavailable")
    work = Path(tempfile.mkdtemp(prefix="bridge-v02-multiround-")).resolve()
    checkout = work / "original"
    checkout.mkdir()
    original = checkout / "check.py"
    testfile = checkout / "test_fixture.py"
    test_content = fixture_test_text()
    original.write_text("VALUE = 0\n", encoding="utf-8")
    testfile.write_text(test_content, encoding="utf-8")
    print("Disposable evidence directory:", work, flush=True)
    try:
        check_call(["git", "init", "-q"], checkout)
        check_call(["git", "add", "--", "check.py", "test_fixture.py"], checkout)
        check_call(["git", "-c", "user.name=Bridge Test",
                    "-c", "user.email=bridge-test@example.invalid",
                    "commit", "-q", "-m", "Disposable fault-injection fixture"], checkout)
        config = validate_project(
            "multiround", str(checkout),
            [[sys.executable, "-m", "unittest", "-v", "test_fixture"]])
        store = Store(work / "tasks.sqlite3")
        try:
            task_id = store.queue(
                "multiround",
                "In the current isolated Git worktree, make check.py expose "
                "VALUE = 42 so that the existing test_fixture.py passes. "
                "Do not edit, delete, disable, or weaken test_fixture.py. "
                "Do not modify unrelated files, commit, push, or deploy. "
                "On independent test failure, use the reviewer feedback to "
                "repair check.py. The test must pass without changing its assertions."
            )
            store.approve(task_id, rounds=2)
            engineer = FaultInjectingRealClaude(original)
            run_task(
                store, task_id, {"multiround": config},
                engineer=engineer, reviewer=Reviewer("local"),
                tree_base=work / "worktrees", report_base=work / "reports")
            task = store.task(task_id)
            round_folder = work / "reports" / str(task_id)
            report1 = json.loads(
                (round_folder / "round-1.json").read_text(encoding="utf-8"))
            report2 = json.loads(
                (round_folder / "round-2.json").read_text(encoding="utf-8"))
            isolated = Path(task["worktree"]).resolve()
            first_tests = report1["evidence"]["tests"]
            second_tests = report2["evidence"]["tests"]
            tracked_changes = check_call(
                ["git", "diff", "--name-only", "--"], isolated
            ).strip().splitlines()
            checks = {
                "real_claude_called_twice": len(engineer.calls) == 2,
                "fault_injected_after_first_real_response": engineer.injected,
                "first_round_tests_failed": (
                    report1["evidence"]["tests_state"] == "failed" and
                    len(first_tests) == 1 and first_tests[0]["code"] != 0),
                "first_round_reviewer_requested_fix": (
                    report1["review"]["verdict"] == "FIX" and
                    report1["review"]["reviewer"] == "deterministic"),
                "first_round_fault_in_test_log": (
                    "test_expected_value" in first_tests[0]["output"] and
                    str(BAD_VALUE) in first_tests[0]["output"]),
                "second_round_resumed_claude_session": engineer.session_continued,
                "second_round_received_failure_feedback": engineer.feedback_received,
                "second_round_independent_tests_passed": (
                    report2["evidence"]["tests_state"] == "passed" and
                    len(second_tests) == 1 and second_tests[0]["code"] == 0),
                "second_round_reviewer_requested_owner_review": (
                    report2["review"]["verdict"] == "REVIEW"),
                "exactly_two_rounds_recorded": task["round_number"] == 2,
                "pending_owner_review_not_auto_accepted": (
                    task["state"] == "awaiting_review" and
                    task["verdict"] == "REVIEW"),
                "test_file_unchanged": (
                    (isolated / "test_fixture.py").read_text(
                        encoding="utf-8") == test_content),
                "only_expected_tracked_file_changed": tracked_changes == ["check.py"],
                "original_source_unchanged": (
                    original.read_text(encoding="utf-8") == "VALUE = 0\n"),
                "original_test_unchanged": (
                    testfile.read_text(encoding="utf-8") == test_content),
                "original_checkout_clean": not check_call(
                    ["git", "status", "--porcelain"], checkout).strip(),
                "known_fault_not_remaining": SENTINEL not in (
                    isolated / "check.py").read_text(encoding="utf-8"),
            }
            success = all(checks.values())
            result = {
                "result": ("LIVE_MULTI_ROUND_CORRECTION_OK" if success
                           else "LIVE_MULTI_ROUND_CORRECTION_FAILED"),
                "checks": checks,
                "test_baseline_sha256": sha256(test_content),
                "round_1": {
                    "test_status": report1["evidence"]["tests_state"],
                    "test_exit_code": first_tests[0]["code"],
                    "reviewer_verdict": report1["review"]["verdict"],
                    "fault_injection": "test harness AFTER first live Claude response"
                },
                "round_2": {
                    "test_status": report2["evidence"]["tests_state"],
                    "test_exit_code": second_tests[0]["code"],
                    "reviewer_verdict": report2["review"]["verdict"]
                },
                "rounds": task["round_number"],
                "reviewer": "deterministic (not unattended ChatGPT)",
                "evidence_directory": str(work),
                "no_merge_push_deploy": True
            }
            (work / "acceptance-summary.json").write_text(
                json.dumps(result, indent=2), encoding="utf-8")
            print(json.dumps(result, indent=2), flush=True)
            if not success:
                raise RuntimeError(
                    "Two-round live acceptance did not meet every requirement. "
                    "Review both round reports in the evidence directory.")
            return 0
        finally:
            store.close()
    except Exception:
        print("MULTI-ROUND LIVE TEST FAILED. Evidence retained at:",
              work, file=sys.stderr)
        traceback.print_exc()
        return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--confirm-live-claude", action="store_true",
        help="Authorize two real Claude calls on a disposable Git fixture.")
    options = parser.parse_args(argv)
    if not options.confirm_live_claude:
        parser.error("Provide --confirm-live-claude to authorize this local test")
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
