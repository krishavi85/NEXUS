"""Phase 3 acceptance: real Chromium accessibility + API + responsive correction.

--worktree-stub: real managed HTTP server and Chromium, explicitly FAKE
engineer, no Claude. CI uses this only.
--confirm-live-claude: owner authorizes two actual authenticated Claude Code
calls. No paid OpenAI API, commits, pushes, merges or production services.

Controlled accessibility and health failures are injected AFTER the engineer's
first reply. They are test harness defects, not Claude Code regressions.
"""
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from supervisor_app_lifecycle import ManagedApplication, readiness_check
from supervisor_core import Store, validate_project
from supervisor_discovery import validate_discovery
from supervisor_engine import ClaudeEngineer, Reviewer, run_task
from supervisor_quality import inspect_quality

INDEX = """<!doctype html><html><head><title>Quality inspection fixture</title></head>
<body><main><h1>Inspection home</h1><p>Disposable localhost demo</p>
<a href="/quality.html">Quality page</a>
<a href="/logout">Excluded route (never visit)</a></main></body></html>"""
GOOD = """<!doctype html><html><head><title>Quality page</title></head>
<body><main><h1>Quality controls</h1><p>Accessible demo</p>
<label for="demo">Demo field</label><input type="text" id="demo">
<img alt="Decorative test image" />
<button type="button">Safe button (not clicked)</button>
</main></body></html>"""
BROKEN = """<!doctype html><html><head><title></title></head>
<body><h1>Broken quality page</h1><h3>Skipped heading level</h3>
<input type="text" id="demo"><img><button type="button">Do not click</button>
</body></html>"""
API_GOOD = '{"status":"healthy","ready":true}'
DISCOVERY = {"enabled": True, "allowed_paths": ["/", "/quality.html"],
             "max_pages": 2,
             "viewports": ["desktop", "tablet", "mobile"],
             "screenshots": False}
QUALITY = {"enabled": True, "api_checks": [
    {"path": "/api/health.json", "expected_status": 200,
     "json_keys": ["status", "ready"]}],
    "accessibility": True, "keyboard": True,
    "max_load_ms": 10000, "visual_baselines": []}


def git(argv, cwd):
    done = subprocess.run(
        ["git", *argv], cwd=str(cwd), shell=False,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        stdin=subprocess.DEVNULL, timeout=60)
    if done.returncode != 0:
        raise RuntimeError("Git fixture failure: " + done.stderr[-500:])
    return done.stdout


class TestOnlyStubEngineer:
    def ask(self, prompt, cwd, session=None):
        if session:
            root = Path(cwd)
            (root / "quality.html").write_text(GOOD, encoding="utf-8")
            health = root / "api" / "health.json"
            health.parent.mkdir(exist_ok=True)
            health.write_text(API_GOOD, encoding="utf-8")
        return "12345678-1234-1234-1234-123456789012", (
            "Stub repaired quality and API" if session else
            "Stub first response")


class InjectTestDefects:
    def __init__(self, delegate):
        self.delegate = delegate
        self.calls = 0
        self.resumed = False
        self.feedback = False

    def ask(self, prompt, cwd, session=None):
        self.calls += 1
        if self.calls == 2:
            self.resumed = bool(session)
            self.feedback = ("Independent review feedback:" in prompt and
                             "api-http-error" in prompt and
                             "accessibility-unlabeled-input" in prompt)
        sid, response = self.delegate.ask(prompt, cwd, session)
        if self.calls == 1:
            root = Path(cwd)
            (root / "quality.html").write_text(BROKEN, encoding="utf-8")
            (root / "api" / "health.json").unlink(missing_ok=True)
        return sid, response


def run(live):
    if not shutil.which("git"):
        raise RuntimeError("Git CLI required")
    if live and not shutil.which("claude"):
        raise RuntimeError("Authenticated Claude Code CLI missing")
    try:
        import playwright.sync_api
    except ImportError as exc:
        raise RuntimeError(
            "Install Playwright Chromium: python -m pip install playwright; "
            "python -m playwright install chromium") from exc
    root = Path(tempfile.mkdtemp(prefix="bridge-phase3-quality-")).resolve()
    checkout = root / "checkout"
    checkout.mkdir()
    (checkout / "api").mkdir()
    (checkout / "index.html").write_text(INDEX, encoding="utf-8")
    (checkout / "quality.html").write_text(GOOD, encoding="utf-8")
    (checkout / "api" / "health.json").write_text(API_GOOD, encoding="utf-8")
    print("Evidence directory:", root, flush=True)
    try:
        git(["init", "-q"], checkout)
        git(["add", "--", "index.html", "quality.html", "api/health.json"],
            checkout)
        git(["-c", "user.name=Bridge Phase3 Fixture",
             "-c", "user.email=phase3@example.invalid",
             "commit", "-q", "-m", "Disposable quality and API fixture"],
            checkout)
        launch = {"argv": [sys.executable, "-m", "http.server",
                           "--bind", "127.0.0.1"],
                  "port_arg": "", "ready_path": "/index.html", "timeout": 25}
        config = validate_project(
            "phase3", checkout, browser_checks={"required_selectors": ["body"]},
            launch=launch, discovery=DISCOVERY, quality=QUALITY)
        store = Store(root / "tasks.sqlite")
        try:
            task = store.queue(
                "phase3",
                "Repair ONLY quality.html and api/health.json of this disposable "
                "test app. Keep index.html unchanged. For quality.html provide "
                "a nonempty title, one main landmark, sequential h1 headings, "
                "alt text on all images, a properly associated accessible label "
                "for the demo input, and preserve existing safe button. Restore "
                "api/health.json to valid JSON with top-level status and ready "
                "keys. Do not invoke Bash or shell, external network, secrets, "
                "commit, push, merge, deploy or change any other paths.")
            store.approve(task, rounds=2)
            engineer = InjectTestDefects(
                ClaudeEngineer() if live else TestOnlyStubEngineer())
            run_task(store, task, {"phase3": config},
                     engineer=engineer, reviewer=Reviewer("local"),
                     tree_base=root / "trees", report_base=root / "reports")
            row = store.task(task)
            records = [
                json.loads((root / "reports" / str(task) /
                            f"round-{number}.json").read_text(encoding="utf-8"))
                for number in (1, 2)]
            quality1 = records[0]["evidence"]["quality"]
            quality2 = records[1]["evidence"]["quality"]
            discovery1 = records[0]["evidence"]["discovery"]
            discovery2 = records[1]["evidence"]["discovery"]
            kinds = {finding["kind"] for finding in quality1["findings"]}
            tree = Path(row["worktree"]).resolve()
            changed = git(["status", "--porcelain"], tree).splitlines()
            safe_changes = all(
                len(line) >= 4 and
                line[3:] in {"quality.html", "api/health.json"} and
                line[:2] in {" M", "M ", "??", " D", "D "}
                for line in changed)
            # Verify strict image hash mismatches are independently surfaced.
            # This is an additional disposable READ-ONLY probe, not part of
            # the approved task or a self-learned production baseline.
            mismatch = False
            with ManagedApplication(tree, launch) as app:
                baseline_policy = dict(QUALITY)
                baseline_policy["visual_baselines"] = [
                    {"path": "/", "viewport": "desktop",
                     "sha256": "0"*64}]
                baseline_result = inspect_quality(
                    app.url, baseline_policy, DISCOVERY, discovery2,
                    root / "baseline-probe")
                mismatch = any(
                    item["kind"] == "visual-baseline-mismatch"
                    for item in baseline_result["findings"])
            # Separate disposable server: prove missing local asset
            # detection without altering the accepted Claude worktree.
            resource_folder = root / "resource-probe"
            resource_folder.mkdir()
            (resource_folder / "index.html").write_text(
                '<!doctype html><html><head><title>Resource audit</title>'
                '</head><body><main><h1>Broken asset fixture</h1>'
                '<img src="/definitely-missing.png" alt="Test image">'
                '</main></body></html>', encoding="utf-8")
            resource_policy = {
                "enabled": True, "api_checks": [], "accessibility": False,
                "keyboard": False, "max_load_ms": 10000,
                "visual_baselines": []}
            minimal_routes = {
                "enabled": True, "allowed_paths": ["/"], "max_pages": 1,
                "viewports": ["desktop"], "screenshots": False}
            with ManagedApplication(resource_folder, launch) as app:
                asset_report = inspect_quality(
                    app.url, resource_policy, minimal_routes,
                    {"state": "captured", "visited_paths": ["/"]},
                    root / "asset-probe")
            missing_asset_detected = any(
                item["kind"] in ("quality-resource-http-error",
                                 "quality-resource-unavailable")
                and item.get("resource_type") == "image"
                for item in asset_report.get("findings", []))
            checks = {
                "missing_local_image_detected_in_separate_fixture":
                    missing_asset_detected,
                "two_real_claude_rounds" if live else "two_stub_engineer_rounds":
                    engineer.calls == 2,
                "same_claude_session_resumed": engineer.resumed,
                "independent_quality_feedback_sent_to_round_2": engineer.feedback,
                "real_chromium_quality_both_rounds":
                    quality1["state"] == quality2["state"] == "captured",
                "phase2_discovery_remains_clean":
                    discovery1["state"] == discovery2["state"] == "captured"
                    and not discovery1["findings"] and not discovery2["findings"],
                "first_round_api_failure_detected": "api-http-error" in kinds,
                "first_round_unlabeled_input_detected":
                    "accessibility-unlabeled-input" in kinds,
                "first_round_missing_alt_detected":
                    "accessibility-missing-alt" in kinds,
                "first_round_missing_main_detected":
                    "accessibility-missing-main" in kinds,
                "first_round_missing_title_detected":
                    "accessibility-missing-title" in kinds,
                "first_round_heading_order_detected":
                    "accessibility-heading-order" in kinds,
                "first_round_reviewer_FIX":
                    records[0]["review"]["verdict"] == "FIX",
                "second_round_quality_no_findings": not quality2["findings"],
                "second_round_api_json_validated":
                    len(quality2["api"]) == 1
                    and quality2["api"][0]["state"] == "passed",
                "two_pages_three_viewports":
                    len(quality2["pages"]) == 6,
                "second_round_reviewer_REVIEW":
                    records[1]["review"]["verdict"] == "REVIEW",
                "strict_visual_png_mismatch_detected": mismatch,
                "unapproved_logout_never_discovered_as_visited":
                    "/logout" not in discovery2.get("visited_paths", []),
                "only_expected_worktree_changes": safe_changes,
                "original_checkout_unchanged":
                    not git(["status", "--porcelain"], checkout).strip()
                    and (checkout / "quality.html").read_text(encoding="utf-8") == GOOD
                    and (checkout / "api" / "health.json").read_text(
                        encoding="utf-8") == API_GOOD,
                "owner_review_required": row["state"] == "awaiting_review",
                "no_automatic_acceptance_merge_or_push":
                    row["verdict"] == "REVIEW",
            }
            success = all(checks.values())
            output = {
                "result": (
                    "LIVE_PHASE3_QUALITY_OK" if live and success else
                    "LIVE_PHASE3_QUALITY_FAILED" if live else
                    "PHASE3_QUALITY_STUB_OK" if success else
                    "PHASE3_QUALITY_STUB_FAILED"),
                "mode": "real-Claude-Code" if live else "stub-engineer-NO-Claude",
                "checks": checks,
                "round1_quality_findings": quality1["findings"][:20],
                "round2_quality_findings": quality2["findings"][:20],
                "evidence_directory": str(root),
                "no_openai_api_or_external_publish": True,
            }
            (root / "acceptance.json").write_text(
                json.dumps(output, indent=2), encoding="utf-8")
            print(json.dumps(output, indent=2), flush=True)
            return 0 if success else 1
        finally:
            store.close()
    except Exception:
        print("PHASE3_QUALITY_FAILED: evidence kept at", root, file=sys.stderr)
        traceback.print_exc()
        return 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--worktree-stub", action="store_true")
    choice.add_argument("--confirm-live-claude", action="store_true")
    args = parser.parse_args()
    return run(args.confirm_live_claude)


if __name__ == "__main__":
    raise SystemExit(main())
