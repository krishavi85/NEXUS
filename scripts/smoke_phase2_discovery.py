"""Phase 2 acceptance: real Chromium route discovery across three viewports.

--worktree-stub: real app + Chromium + bounded supervisor; STUB engineer.
--confirm-live-claude: owner-consented two genuine Claude Code CLI rounds.

Harness deliberately injects defects AFTER engineer round one. The known
fault is not Claude's mistake. Disposable Git fixture only; no pushes.
"""
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from supervisor_core import Store, validate_project
from supervisor_engine import ClaudeEngineer, Reviewer, run_task
from supervisor_discovery import inspect_routes

INDEX = """<!doctype html><html><head><title>Discovery dashboard</title>
</head><body><main><h1>Dashboard ready</h1>
<a href="/about.html">About page</a>
<a href="/missing.html">Help page</a>
<a href="/logout">Do not visit logout</a>
<a href="https://example.com/">External is not allowed</a>
<a href="/about.html?danger=yes">Query is not allowed</a>
</main></body></html>"""
ABOUT = """<!doctype html><html><head><title>About page</title></head>
<body><h1>About ready</h1><p>All viewport sizes supported.</p></body></html>"""
HELP = """<!doctype html><html><head><title>Help page</title></head>
<body><h1>Help ready</h1></body></html>"""
BROKEN_ABOUT = """<!doctype html><html><head><title>About page</title>
<style>.wide { width: 1150px; height: 50px; background: silver; }</style></head>
<body><h1>About broken</h1><div class="wide">Overflow on small screens</div>
<script>throw new Error('BROKEN_PHASE2_JAVASCRIPT')</script></body></html>"""

POLICY = {"enabled": True,
          "allowed_paths": ["/", "/about.html", "/missing.html"],
          "max_pages": 3, "viewports": ["desktop", "tablet", "mobile"],
          "screenshots": True}
BROWSER_CHECKS = {"required_selectors": ["body"]}


def shell(argv, path):
    result = subprocess.run(
        ["git", *argv], cwd=str(path), shell=False,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        stdin=subprocess.DEVNULL, timeout=60)
    if result.returncode:
        raise RuntimeError("Git failed: " + result.stderr[-400:])
    return result.stdout


class StubEngineer:
    """Fake engineer ONLY for CI; never claim real Claude was invoked."""
    def ask(self, prompt, path, session=None):
        if session:
            (Path(path) / "about.html").write_text(ABOUT, encoding="utf-8")
            (Path(path) / "missing.html").write_text(HELP, encoding="utf-8")
        return "12345678-1234-1234-1234-123456789012", (
            "Stub repaired pages" if session else "Stub initial response")


class InjectFirstRoundDefects:
    def __init__(self, delegate):
        self.delegate = delegate
        self.calls = 0
        self.resumed = False
        self.feedback = False

    def ask(self, prompt, path, session=None):
        self.calls += 1
        if self.calls == 2:
            self.resumed = bool(session)
            self.feedback = ("Independent review feedback:" in prompt and
                             ("/missing.html" in prompt or
                              "horizontal-overflow" in prompt))
        sid, reply = self.delegate.ask(prompt, path, session)
        if self.calls == 1:
            (Path(path) / "about.html").write_text(BROKEN_ABOUT, encoding="utf-8")
            (Path(path) / "missing.html").unlink(missing_ok=True)
        return sid, reply


def run(live):
    if not shutil.which("git"):
        raise RuntimeError("Git CLI is required")
    if live and not shutil.which("claude"):
        raise RuntimeError("Authenticated Claude Code CLI not found")
    try:
        import playwright.sync_api
    except ImportError as exc:
        raise RuntimeError("Install playwright and Chromium first") from exc
    root = Path(tempfile.mkdtemp(prefix="bridge-phase2-discovery-")).resolve()
    checkout = root / "checkout"
    checkout.mkdir()
    for name, content in (("index.html", INDEX), ("about.html", ABOUT),
                          ("missing.html", HELP)):
        (checkout / name).write_text(content, encoding="utf-8")
    print("Evidence directory:", root, flush=True)
    try:
        shell(["init", "-q"], checkout)
        shell(["add", "--", "index.html", "about.html", "missing.html"], checkout)
        shell(["-c", "user.name=Discovery fixture",
               "-c", "user.email=fixture@example.invalid",
               "commit", "-q", "-m", "Approved passive discovery pages"], checkout)
        launch = {"argv": [sys.executable, "-m", "http.server",
                           "--bind", "127.0.0.1"],
                  "port_arg": "", "ready_path": "/index.html", "timeout": 20}
        config = validate_project(
            "phase2", checkout, browser_checks=BROWSER_CHECKS,
            launch=launch, discovery=POLICY)
        store = Store(root / "tasks.sqlite")
        try:
            task = store.queue(
                "phase2",
                "Repair the isolated test application's HTML files. Keep the "
                "index page and links intact. About page /about.html must not "
                "overflow horizontally on desktop, tablet or mobile; remove "
                "the BROKEN_PHASE2_JAVASCRIPT error. The linked /missing.html "
                "help page must exist and return HTTP 200 with readable content. "
                "Only modify about.html and missing.html. No shell, networks, "
                "commits, pushes, deployments or changes outside the worktree.")
            store.approve(task, rounds=2)
            engineer = InjectFirstRoundDefects(
                ClaudeEngineer() if live else StubEngineer())
            run_task(store, task, {"phase2": config},
                     engineer=engineer, reviewer=Reviewer("local"),
                     tree_base=root / "trees", report_base=root / "reports")
            row = store.task(task)
            records = [
                json.loads((root / "reports" / str(task) /
                            f"round-{n}.json").read_text(encoding="utf-8"))
                for n in (1, 2)]
            first = records[0]["evidence"]["discovery"]
            second = records[1]["evidence"]["discovery"]
            findings1 = {f["kind"] for f in first.get("findings", [])}
            findings2 = second.get("findings", [])
            visited = set(second.get("visited_paths", []))
            tree = Path(row["worktree"]).resolve()
            changed = shell(["status", "--porcelain"], tree).splitlines()
            # Git porcelain has two status columns followed by a path.
            # Do not accept unrelated paths that merely end in about.html.
            changes_safe = all(
                len(line) >= 4 and
                line[3:] in {"about.html", "missing.html"} and
                line[:2] in {" M", "M ", "??", " D", "D "}
                for line in changed)
            checks = {
                "two_real_claude_rounds" if live else "two_stub_rounds":
                    engineer.calls == 2,
                "same_engineer_session_resumed": engineer.resumed,
                "second_round_received_inspection_feedback": engineer.feedback,
                "both_rounds_real_chromium_discovery":
                    first["state"] == second["state"] == "captured",
                "three_allowed_pages_visited": visited == {
                    "/", "/about.html", "/missing.html"},
                "all_three_viewports_exercised": (
                    len(second.get("pages", [])) == 9 and
                    {p["viewport"] for p in second["pages"]} ==
                    {"desktop", "tablet", "mobile"}),
                "first_round_missing_route_http_error": "http-error" in findings1,
                "first_round_javascript_error": "javascript-error" in findings1,
                "first_round_responsive_overflow": "horizontal-overflow" in findings1,
                "first_round_verdict_FIX": records[0]["review"]["verdict"] == "FIX",
                "second_round_no_discovered_defects": len(findings2) == 0,
                "second_round_all_routes_http_200": all(
                    p["status"] == 200 for p in second["pages"]),
                "second_round_verdict_REVIEW": records[1]["review"]["verdict"] == "REVIEW",
                "excluded_logout_not_visited": "/logout" not in visited,
                "navigation_map_marks_unapproved": any(
                    link["to"] == "/logout" and not link["approved"]
                    for link in second.get("navigation", [])),
                "only_expected_worktree_changes": changes_safe,
                "original_checkout_clean": not shell(
                    ["status", "--porcelain"], checkout).strip(),
                "original_fixture_files_unchanged": all(
                    (checkout / name).read_text(encoding="utf-8") == content
                    for name, content in (("index.html", INDEX),
                                          ("about.html", ABOUT),
                                          ("missing.html", HELP))),
                "screenshots_bounded": (1 <= first.get("screenshots", 0) <= 6
                                        and 1 <= second.get("screenshots", 0) <= 6),
                "task_awaiting_owner_review": row["state"] == "awaiting_review",
                "no_auto_acceptance": row["verdict"] == "REVIEW",
            }
            good = all(checks.values())
            result = {"result": (
                "LIVE_PHASE2_DISCOVERY_OK" if live and good else
                "LIVE_PHASE2_DISCOVERY_FAILED" if live else
                "PHASE2_DISCOVERY_STUB_OK" if good else
                "PHASE2_DISCOVERY_STUB_FAILED"),
                "mode": "real-Claude-Code" if live else "stub-NO-Claude",
                "checks": checks, "first_findings": first.get("findings", [])[:15],
                "second_findings": findings2[:15],
                "visited_paths": sorted(visited),
                "evidence_directory": str(root),
                "no_openai_api_or_github_push": True}
            (root / "acceptance.json").write_text(
                json.dumps(result, indent=2), encoding="utf-8")
            print(json.dumps(result, indent=2), flush=True)
            return 0 if good else 1
        finally:
            store.close()
    except Exception:
        print("PHASE 2 ACCEPTANCE FAILED; evidence kept at:", root,
              file=sys.stderr)
        traceback.print_exc()
        return 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--worktree-stub", action="store_true")
    modes.add_argument("--confirm-live-claude", action="store_true")
    args = parser.parse_args()
    return run(args.confirm_live_claude)


if __name__ == "__main__":
    raise SystemExit(main())
