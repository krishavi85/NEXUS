"""Live Playwright browser inspection, controlled breakage and optional real Claude repair.

--probe-only: real Chromium checks twice; test harness repairs its own fixture.
--confirm-live-claude: same broken fixture, but real Claude Code repairs it in
an isolated Git worktree after the first independent FIX verdict.

The fixture's web server is bound to 127.0.0.1 and serves EXACTLY the editable
worktree when Claude is running. Source checkout is never edited. No uploads.
"""
import argparse
import functools
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import traceback
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
from supervisor_core import Store, inspect, screenshot, validate_project
from supervisor_engine import ClaudeEngineer, Reviewer, run_task

GOOD = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Bridge Browser Acceptance</title>
<style>
body { margin:0; font-family:Arial,sans-serif; }
#header { height:80px; box-sizing:border-box; padding:20px; background:#224466; color:white; }
#content { margin-top:16px; padding:20px; background:#eef3fa; min-height:200px; }
button { padding:12px; margin-right:14px; }
</style></head><body>
<header id="header">Browser Acceptance Dashboard</header>
<main id="content">
<button id="action" type="button">Complete task</button>
<span id="result">Ready</span>
<button id="nav" type="button">Open details</button>
<section id="details" hidden>Details opened</section>
</main>
<script>
document.getElementById("action").addEventListener("click", () => {
  document.getElementById("result").textContent = "COMPLETED";
});
document.getElementById("nav").addEventListener("click", () => {
  document.getElementById("details").hidden = false;
});
</script>
</body></html>
"""
BROKEN = (GOOD.replace("margin-top:16px; padding:20px;",
                       "position:absolute; top:0; left:0; padding:20px;")
          .replace('getElementById("action").addEventListener',
                   'getElementById("MISSING_ACTION").addEventListener'))
CHECKS = {
    "required_selectors": ["#header", "#content", "#action", "#nav"],
    "click_checks": [
        {"selector": "#action", "expect_text": "COMPLETED"},
        {"selector": "#nav", "expect_text": "Details opened"},
    ],
    "no_overlap": [["#header", "#content"]],
    "in_viewport": ["#header", "#content", "#action", "#nav"],
    "allow_clicks": True,  # Owner explicitly authorized disposable fixture clicks.
}


class QuietHandler(SimpleHTTPRequestHandler):
    """Serves a swappable trusted temp directory; no directory outside it."""
    root_ref = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(self.root_ref["root"]), **kwargs)

    def log_message(self, *_args):
        pass

    def translate_path(self, path):
        # The standard SimpleHTTPRequestHandler resolves '..' into the base
        # directory. This explicit override forbids symlink escapes as well.
        resolved = Path(super().translate_path(path)).resolve()
        root = Path(self.root_ref["root"]).resolve()
        if not resolved.is_relative_to(root):
            return str(root / "__invalid_outside_root__")
        return str(resolved)


def shell(argv, cwd):
    result = subprocess.run(
        argv, cwd=str(cwd), capture_output=True, text=True, encoding="utf-8",
        errors="replace", shell=False, stdin=subprocess.DEVNULL, timeout=60)
    if result.returncode:
        raise RuntimeError(argv[0] + " failed: " + result.stderr[-500:])
    return result.stdout


def basic_report(browser):
    return {"source": {"file_count": 1, "notes": []}, "tests": [],
            "tests_state": "not-configured", "browser": browser}


def review(browser):
    return Reviewer("local").review(
        "Browser acceptance: working buttons and navigation, no JS errors, "
        "non-overlapping visible layout", basic_report(browser), "Inspection fixture")


def acceptable(browser):
    return (browser.get("state") == "captured" and
            browser.get("http_status") == 200 and
            browser.get("body_text_length", 0) > 0 and
            not browser.get("page_errors") and
            len(browser.get("assertions", [])) ==
            (len(CHECKS["required_selectors"]) + len(CHECKS["click_checks"]) +
             len(CHECKS["no_overlap"]) + len(CHECKS["in_viewport"])) and
            all(item["passed"] for item in browser["assertions"]))


class StubEngineer:
    """CI-only engineer: deterministic local file repair, NOT real Claude."""

    def ask(self, prompt, path, session=None):
        if session is not None:
            (Path(path) / "index.html").write_text(GOOD, encoding="utf-8")
        return "12345678-1234-1234-1234-123456789012", (
            "Stub fixed browser fixture" if session else "Stub first pass")


class InjectAfterFirstRealClaude:
    """The test harness introduces a known defect AFTER engineer round 1."""

    def __init__(self, root_ref, delegate=None):
        self.delegate = delegate if delegate is not None else ClaudeEngineer()
        self.root_ref = root_ref
        self.calls = 0
        self.injected = False
        self.resumed = False
        self.feedback = False

    def ask(self, prompt, path, session=None):
        self.calls += 1
        if self.calls == 2:
            self.resumed = bool(session)
            self.feedback = ("Independent review feedback:" in prompt and
                             ("no_overlap" in prompt or
                              "click" in prompt or "JavaScript" in prompt))
        sid, response = self.delegate.ask(prompt, path, session)
        self.root_ref["root"] = str(Path(path).resolve())
        if self.calls == 1:
            (Path(path) / "index.html").write_text(BROKEN, encoding="utf-8")
            self.injected = True
        return sid, response


def probe_http_errors(url, temp):
    missing = screenshot(url + "/missing-page.html", temp / "missing.png")
    blank = screenshot(url + "/blank.html", temp / "blank.png")
    return {
        "http_404_detected": (missing.get("state") == "captured" and
                              missing.get("http_status") == 404 and
                              review(missing)["verdict"] == "FIX"),
        "blank_page_detected": (blank.get("state") == "captured" and
                                blank.get("body_text_length") == 0 and
                                review(blank)["verdict"] == "FIX"),
    }


def run(mode):
    if mode == "live" and not shutil.which("claude"):
        raise RuntimeError("Claude Code CLI is not on PATH")
    if not shutil.which("git"):
        raise RuntimeError("Git CLI is not on PATH")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError("Install Playwright: python -m pip install playwright; "
                           "python -m playwright install chromium") from exc
    temp = Path(tempfile.mkdtemp(prefix="bridge-browser-live-")).resolve()
    checkout = temp / "fixture"
    checkout.mkdir()
    (checkout / "index.html").write_text(GOOD, encoding="utf-8")
    (checkout / "blank.html").write_text(
        "<!doctype html><html><body></body></html>", encoding="utf-8")
    print("Evidence directory:", temp, flush=True)
    holder = {"root": str(checkout)}
    handler = type("FixtureHandler", (QuietHandler,), {"root_ref": holder})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    base_url = "http://127.0.0.1:" + str(server.server_port)
    url = base_url + "/index.html"
    try:
        shell(["git", "init", "-q"], checkout)
        shell(["git", "add", "--", "index.html", "blank.html"], checkout)
        shell(["git", "-c", "user.name=Bridge Browser Fixture",
               "-c", "user.email=browser-fixture@example.invalid",
               "commit", "-q", "-m", "Browser acceptance fixture"], checkout)
        # A genuine HTTP server plus Chromium run is verified before asking
        # Claude to edit anything. The capture is not a mock.
        baseline = screenshot(url, temp / "baseline.png", **{
            "required_selectors": CHECKS["required_selectors"],
            "click_checks": CHECKS["click_checks"],
            "no_overlap": CHECKS["no_overlap"],
            "in_viewport": CHECKS["in_viewport"],
        })
        probes = probe_http_errors(base_url, temp)
        if mode == "probe":
            (checkout / "index.html").write_text(BROKEN, encoding="utf-8")
            failing = inspect(checkout, url=url,
                              image_path=temp / "browser-failing.png",
                              browser_checks=CHECKS)["browser"]
            (checkout / "index.html").write_text(GOOD, encoding="utf-8")
            repaired = inspect(checkout, url=url,
                               image_path=temp / "browser-passing.png",
                               browser_checks=CHECKS)["browser"]
            checks = {
                "actual_chromium_baseline": acceptable(baseline),
                "injected_browser_js_error": bool(failing.get("page_errors")),
                "injected_broken_button_detected": any(
                    v["kind"] == "click" and not v["passed"]
                    for v in failing.get("assertions", [])),
                "injected_overlapping_layout_detected": any(
                    v["kind"] == "no_overlap" and not v["passed"]
                    for v in failing.get("assertions", [])),
                "browser_reviewer_requested_fix": review(failing)["verdict"] == "FIX",
                "repaired_page_passes_all_checks": acceptable(repaired),
                "repaired_page_requires_owner_review": review(repaired)["verdict"] == "REVIEW",
                "original_acceptance_page_restored": (
                    (checkout / "index.html").read_text(encoding="utf-8") == GOOD),
                **probes,
            }
            result = "LIVE_BROWSER_PROBE_OK" if all(checks.values()) else "LIVE_BROWSER_PROBE_FAILED"
        else:
            config = validate_project("browser", checkout, tests=[], url=url,
                                      browser_checks=CHECKS)
            store = Store(temp / "tasks.sqlite")
            try:
                task_id = store.queue(
                    "browser",
                    "Fix index.html in this isolated Git worktree. The independent "
                    "browser acceptance requires: #action click changes #result "
                    "text to COMPLETED; #nav click reveals #details text "
                    "'Details opened'; header #header and main #content must "
                    "NOT overlap; all controls fit within viewport; no JavaScript "
                    "errors. Repair faulty JavaScript selectors and invalid CSS "
                    "positioning. Do not change blank.html or add other files. "
                    "No network, shell, commit, push or deploy.")
                store.approve(task_id, rounds=2)
                engineer = InjectAfterFirstRealClaude(
                    holder, StubEngineer() if mode == "stub" else None)
                run_task(store, task_id, {"browser": config},
                         engineer=engineer, reviewer=Reviewer("local"),
                         tree_base=temp / "worktrees",
                         report_base=temp / "reports")
                task = store.task(task_id)
                directory = temp / "reports" / str(task_id)
                first = json.loads((directory / "round-1.json").read_text(encoding="utf-8"))
                second = json.loads((directory / "round-2.json").read_text(encoding="utf-8"))
                failing = first["evidence"]["browser"]
                repaired = second["evidence"]["browser"]
                tree = Path(task["worktree"])
                changes = shell(["git", "status", "--porcelain"], tree).splitlines()
                checks = {
                    "actual_chromium_baseline": acceptable(baseline),
                    ("stub_engineer_called_twice" if mode == "stub"
                     else "real_claude_called_twice"): engineer.calls == 2,
                    "fault_injected_after_first_claude_reply": engineer.injected,
                    "server_uses_isolated_worktree": (
                        Path(holder["root"]).resolve() == tree.resolve()),
                    "first_browser_page_captured": failing.get("state") == "captured",
                    "first_browser_js_error": bool(failing.get("page_errors")),
                    "first_broken_button_detected": any(
                        x["kind"] == "click" and not x["passed"]
                        for x in failing.get("assertions", [])),
                    "first_layout_overlap_detected": any(
                        x["kind"] == "no_overlap" and not x["passed"]
                        for x in failing.get("assertions", [])),
                    "first_browser_reviewer_FIX": first["review"]["verdict"] == "FIX",
                    "second_claude_session_resumed": engineer.resumed,
                    "second_round_received_browser_feedback": engineer.feedback,
                    "second_browser_all_checks_pass": acceptable(repaired),
                    "second_browser_reviewer_REVIEW": second["review"]["verdict"] == "REVIEW",
                    "exactly_two_rounds": task["round_number"] == 2,
                    "owner_review_required": (
                        task["state"] == "awaiting_review" and
                        task["verdict"] == "REVIEW"),
                    # A successful repair may restore byte-for-byte original
                    # HTML, leaving the worktree clean. Both are acceptable;
                    # no new/unrelated tracked or untracked files are allowed.
                    "no_unexpected_worktree_changes": (
                        not changes or changes == [" M index.html"]),
                    "original_index_unchanged": (
                        (checkout / "index.html").read_text(encoding="utf-8") == GOOD),
                    "original_checkout_clean": not shell(
                        ["git", "status", "--porcelain"], checkout).strip(),
                    "known_js_fault_removed": "MISSING_ACTION" not in (
                        tree / "index.html").read_text(encoding="utf-8"),
                    "first_and_second_screenshots_exist": all(
                        (directory / ("round-" + str(n) + ".png")).is_file()
                        for n in (1, 2)),
                    **probes,
                }
                result = (("LIVE_BROWSER_WORKTREE_STUB_OK" if mode == "stub"
                           else "LIVE_BROWSER_INSPECTION_OK")
                          if all(checks.values()) else
                          ("LIVE_BROWSER_WORKTREE_STUB_FAILED" if mode == "stub"
                           else "LIVE_BROWSER_INSPECTION_FAILED"))
            finally:
                store.close()
        summary = {
            "result": result,
            "mode": ("real-Chromium-and-Claude" if mode == "live" else
                     "real-Chromium-with-stub-engineer-NO-Claude" if mode == "stub"
                     else "real-Chromium-harness-only-NO-Claude"),
            "checks": checks,
            "first_browser": {
                "http_status": failing.get("http_status"),
                "page_errors": failing.get("page_errors", [])[:5],
                "failed_assertions": [
                    a for a in failing.get("assertions", []) if not a["passed"]]},
            "second_browser": {
                "http_status": repaired.get("http_status"),
                "page_errors": repaired.get("page_errors", [])[:5],
                "assertions": repaired.get("assertions", [])},
            "evidence_directory": str(temp),
            "no_openai_api_or_github_push": True,
        }
        (temp / "browser-acceptance.json").write_text(
            json.dumps(summary, indent=2), encoding="utf-8")
        print(json.dumps(summary, indent=2), flush=True)
        return 0 if all(checks.values()) else 1
    except Exception:
        print("LIVE BROWSER TEST FAILED; evidence retained at:", temp,
              file=sys.stderr)
        traceback.print_exc()
        return 1
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=5)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--probe-only", action="store_true",
                       help="Real Chromium with harness repair; no Claude calls")
    group.add_argument("--worktree-stub", action="store_true",
                       help="Real Chromium + supervisor loop, fake engineer, NO Claude")
    group.add_argument("--confirm-live-claude", action="store_true",
                       help="Authorize two real Claude Code calls and browser checks")
    args = parser.parse_args(argv)
    return run("probe" if args.probe_only else
               "stub" if args.worktree_stub else "live")


if __name__ == "__main__":
    raise SystemExit(main())
