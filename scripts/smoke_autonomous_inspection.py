"""Phase 1 integrated acceptance: launch a real app from the isolated worktree.

--worktree-stub: real Playwright Chromium + real server lifecycle, stub engineer.
--confirm-live-claude: same fixture with two authenticated Claude Code calls.

The harness deliberately introduces broken HTML/JS after the first engineer
reply. Claude's first response is NOT blamed for this injected defect.
No registered apps, default branch, production processes or external APIs.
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

from scripts.smoke_browser_inspection import GOOD, BROKEN, CHECKS, acceptable
from supervisor_app_lifecycle import detect_framework, readiness_check
from supervisor_core import Store, validate_project
from supervisor_engine import ClaudeEngineer, Reviewer, run_task


def git(argv, cwd):
    response = subprocess.run(
        ["git", *argv], cwd=str(cwd), shell=False, capture_output=True,
        text=True, encoding="utf-8", errors="replace",
        stdin=subprocess.DEVNULL, timeout=60)
    if response.returncode:
        raise RuntimeError("Git command failed: " + response.stderr[-500:])
    return response.stdout


class StubEngineer:
    """Explicitly fake CI-only engineer; NOT a live Claude test."""
    def ask(self, prompt, path, session=None):
        if session:
            (Path(path) / "index.html").write_text(GOOD, encoding="utf-8")
        return "12345678-1234-1234-1234-123456789012", (
            "Stub repair" if session else "Stub first response")


class InjectDefectAfterFirstRound:
    """Delegates to real Claude or fake engineer, then injects known defect."""

    def __init__(self, engineer):
        self.delegate = engineer
        self.calls = 0
        self.resumed = False
        self.feedback = False

    def ask(self, prompt, path, session=None):
        self.calls += 1
        if self.calls == 2:
            self.resumed = bool(session)
            self.feedback = (
                "Independent review feedback:" in prompt and
                ("#action" in prompt or "click" in prompt or
                 "no_overlap" in prompt or "JavaScript" in prompt))
        sid, response = self.delegate.ask(prompt, path, session)
        if self.calls == 1:
            (Path(path) / "index.html").write_text(BROKEN, encoding="utf-8")
        return sid, response


def run(mode):
    if not shutil.which("git"):
        raise RuntimeError("Git CLI unavailable")
    if mode == "live" and not shutil.which("claude"):
        raise RuntimeError("Claude Code CLI unavailable")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright missing: python -m pip install playwright; "
            "python -m playwright install chromium") from exc
    root = Path(tempfile.mkdtemp(prefix="bridge-autonomous-inspection-")).resolve()
    checkout = root / "checkout"
    checkout.mkdir()
    (checkout / "index.html").write_text(GOOD, encoding="utf-8")
    (checkout / "blank.html").write_text(
        "<html><body></body></html>", encoding="utf-8")
    print("Evidence directory:", root, flush=True)
    try:
        git(["init", "-q"], checkout)
        git(["add", "index.html", "blank.html"], checkout)
        git(["-c", "user.name=Bridge Probe",
             "-c", "user.email=bridge@example.invalid",
             "commit", "-q", "-m", "Disposable browser fixture"], checkout)
        launch = {
            "argv": [sys.executable, "-m", "http.server",
                     "--bind", "127.0.0.1"],
            "port_arg": "", "ready_path": "/index.html", "timeout": 30}
        config = validate_project(
            "autonomous_fixture", checkout, browser_checks=CHECKS, launch=launch)
        store = Store(root / "task.sqlite3")
        try:
            task = store.queue(
                "autonomous_fixture",
                "Fix the isolated index.html browser application so its action "
                "button displays COMPLETED, its navigation button reveals "
                "Details opened, #header and #content do not overlap, no "
                "JavaScript console/page errors remain, and all interactive "
                "controls remain inside the 1440x900 viewport. Keep blank.html "
                "and all acceptance assertions unchanged. Do not commit, "
                "push, deploy, run shell, access secrets or external networks.")
            store.approve(task, rounds=2)
            selected = ClaudeEngineer() if mode == "live" else StubEngineer()
            engineer = InjectDefectAfterFirstRound(selected)
            run_task(
                store, task, {"autonomous_fixture": config},
                engineer=engineer, reviewer=Reviewer("local"),
                tree_base=root / "trees", report_base=root / "reports")
            state = store.task(task)
            rounds = [
                json.loads((root / "reports" / str(task) /
                            f"round-{number}.json").read_text(encoding="utf-8"))
                for number in (1, 2)]
            first, second = rounds
            first_browser = first["evidence"]["browser"]
            second_browser = second["evidence"]["browser"]
            app1 = first["evidence"]["application"]
            app2 = second["evidence"]["application"]
            tree = Path(state["worktree"]).resolve()
            tracked = git(["diff", "--name-only"], tree).strip().splitlines()
            untracked = git(["ls-files", "--others", "--exclude-standard"], tree).strip()
            checks = {
                "configured_framework_detected": (
                    "static-html" in detect_framework(tree)),
                "two_actual_engineer_calls" if mode == "live" else
                "two_stub_engineer_calls": engineer.calls == 2,
                "same_session_resumed": engineer.resumed,
                "second_round_received_independent_feedback": engineer.feedback,
                "both_apps_launched_from_isolated_worktree": (
                    app1["state"] == app2["state"] == "ready" and
                    app1["target"] == app2["target"] == "isolated-worktree"),
                "dynamic_ports_recorded": (
                    isinstance(app1.get("port"), int) and app1["port"] > 1024 and
                    isinstance(app2.get("port"), int) and app2["port"] > 1024),
                "round_1_javascript_error_detected": (
                    bool(first_browser.get("page_errors"))),
                "round_1_broken_click_detected": any(
                    a["kind"] == "click" and not a["passed"]
                    for a in first_browser.get("assertions", [])),
                "round_1_layout_overlap_detected": any(
                    a["kind"] == "no_overlap" and not a["passed"]
                    for a in first_browser.get("assertions", [])),
                "round_1_supervisor_requested_FIX": (
                    first["review"]["verdict"] == "FIX"),
                "round_2_browser_passed_all_11_assertions": (
                    acceptable(second_browser)),
                "round_2_supervisor_requested_REVIEW": (
                    second["review"]["verdict"] == "REVIEW"),
                "servers_stopped_after_inspection": (
                    not readiness_check(
                        "http://127.0.0.1:" + str(app1["port"]) + "/index.html")
                    and not readiness_check(
                        "http://127.0.0.1:" + str(app2["port"]) + "/index.html")),
                "original_checkout_untouched": (
                    (checkout / "index.html").read_text(encoding="utf-8") == GOOD and
                    not git(["status", "--porcelain"], checkout).strip()),
                "original_acceptance_blank_page_unchanged": (
                    (checkout / "blank.html").read_text(encoding="utf-8")
                    == (tree / "blank.html").read_text(encoding="utf-8")),
                "no_unexpected_worktree_changes": (
                    not untracked and
                    (not tracked or tracked == ["index.html"])),
                "round_1_and_2_png_evidence": all(
                    (root / "reports" / str(task) /
                     f"round-{n}.png").is_file() for n in (1, 2)),
                "owner_approval_not_automatically_granted": (
                    state["state"] == "awaiting_review" and
                    state["verdict"] == "REVIEW" and state["round_number"] == 2),
            }
            success = all(checks.values())
            result = {
                "result": (
                    "LIVE_AUTONOMOUS_INSPECTION_OK" if mode == "live" and success
                    else "LIVE_AUTONOMOUS_INSPECTION_FAILED" if mode == "live"
                    else "AUTONOMOUS_WORKTREE_STUB_OK" if success
                    else "AUTONOMOUS_WORKTREE_STUB_FAILED"),
                "mode": "real-Claude-Code" if mode == "live" else "stub-engineer-NO-Claude",
                "checks": checks,
                "reports": [str(root / "reports" / str(task) /
                                f"round-{n}.json") for n in (1, 2)],
                "evidence_directory": str(root),
                "no_production_or_main_changes": True,
                "reviewer": "deterministic (not ChatGPT API)",
            }
            (root / "acceptance.json").write_text(
                json.dumps(result, indent=2), encoding="utf-8")
            print(json.dumps(result, indent=2), flush=True)
            return 0 if success else 1
        finally:
            store.close()
    except Exception:
        print("AUTONOMOUS INSPECTION FAILED; evidence retained at:",
              root, file=sys.stderr)
        traceback.print_exc()
        return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--worktree-stub", action="store_true",
                        help="Real Chromium, real launched server, STUB engineer")
    choice.add_argument("--confirm-live-claude", action="store_true",
                        help="Authorize two real authenticated Claude Code calls")
    args = parser.parse_args(argv)
    return run("stub" if args.worktree_stub else "live")


if __name__ == "__main__":
    raise SystemExit(main())
