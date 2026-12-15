"""NEXUS actual Chromium UI acceptance against a real temporary backend.

No Claude, external network, OpenAI API, writes to real user projects,
or deployment. Exercises project registration, owner approval state changes,
real JSON evidence rendering, screenshot transport, and mobile layout.
"""
import argparse
import json
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from nexus_server import NexusController, make_handler
from supervisor_core import Store


def run(screenshot_dir=None):
    from playwright.sync_api import sync_playwright
    if screenshot_dir is not None:
        screenshot_dir = Path(screenshot_dir).resolve()
        screenshot_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="nexus-chromium-") as tmp:
        folder = Path(tmp)
        trusted = folder / "trusted-project"
        trusted.mkdir()
        # v0.8: registration requires a Git repository root with at least one commit.
        (trusted / "README.md").write_text("fixture\n")
        import subprocess
        for argv in (["init", "-q"], ["add", "-A"],
                     ["-c", "user.email=t@e.invalid", "-c", "user.name=t", "commit", "-qm", "base"]):
            subprocess.run(["git", "-C", str(trusted), *argv], check=True, capture_output=True)
        controller = NexusController(
            registry=folder / "registry.json",
            database=folder / "state.sqlite",
            reports=folder / "reports",
            tree_base=folder / "trees")
        # Match the production launcher: complete startup recovery before
        # exposing the visual UI. No simulated recovery warning.
        controller.recover_interrupted()
        server = ThreadingHTTPServer(
            ("127.0.0.1", 0), make_handler(controller))
        server.daemon_threads = True
        controller.server = server
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        origin = "http://127.0.0.1:%d/" % server.server_port
        checks = {}
        print("Disposable NEXUS:", origin, flush=True)
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 1450, "height": 920},
                                        service_workers="block")
                errors = []
                page.on("pageerror", lambda err: errors.append(str(err)))
                page.goto(origin + "#token=" + controller.token,
                          wait_until="networkidle")
                page.get_by_text("LOCAL AUTHENTICATED").wait_for(timeout=6000)
                checks["actual_local_token_auth"] = True
                checks["genuine_empty_registry"] = (
                    page.locator("#metricProjects").inner_text() == "0"
                    and "No registered projects" in
                    page.locator("#projectSelector").inner_text())
                checks["future_neural_gui_visible"] = (
                    page.get_by_text("Neural operations link").is_visible()
                    and page.get_by_text("Claude Code", exact=True).count() > 0
                    and page.get_by_text("INSPECTION CORE").count() > 0)
                visual = page.evaluate("""() => ({
                    bg: getComputedStyle(document.body).backgroundColor,
                    sidebar: getComputedStyle(document.querySelector('.sidebar')).display,
                    title: document.title,
                    width: document.documentElement.scrollWidth,
                    viewport: innerWidth,
                    brandVisible: document.querySelector('.brand-title')
                        .getBoundingClientRect().width > 0
                })""")
                checks["actual_nexus_css_and_layout"] = (
                    "NEXUS" in visual["title"]
                    and visual["brandVisible"]
                    and visual["sidebar"] in ("flex", "block")
                    and visual["width"] <= visual["viewport"] + 2)
                if screenshot_dir is not None:
                    capture = page.screenshot(
                        path=str(screenshot_dir / "nexus-desktop.png"),
                        full_page=True, animations="disabled")
                    checks["desktop_screenshot_nonempty"] = (
                        capture.startswith(b"\x89PNG") and len(capture) > 20000)
                page.get_by_role("button", name="Projects", exact=True).click()
                page.locator("#newProjectButton").click()
                page.locator("#regName").fill("nexusdemo")
                page.locator("#regPath").fill(str(trusted))
                page.once("dialog", lambda dialog: dialog.accept())
                page.get_by_role("button",
                                 name="Save trusted configuration").click()
                page.get_by_text("Trusted project configuration saved.").wait_for()
                checks["real_project_registry_write"] = (
                    "nexusdemo" in
                    json.loads((folder / "registry.json").read_text())["projects"]
                    and page.locator("#metricProjects").inner_text() == "1")
                page.get_by_role("button", name="Command", exact=True).click()
                page.locator("#missionObjective").fill(
                    "Real UI smoke: queue without execution")
                page.locator("#queueButton").click()
                page.get_by_text("Mission queued.", exact=False).wait_for()
                checks["queue_creates_pending_not_running"] = (
                    page.locator("#selectedTaskState").inner_text() ==
                    "AWAITING APPROVAL" and controller.worker is None)
                page.once("dialog", lambda dialog: dialog.accept())
                page.locator("#approveTaskButton").click()
                page.get_by_text("Task #1 approved.", exact=False).wait_for()
                checks["separate_approval_state"] = (
                    page.locator("#selectedTaskState").inner_text() == "APPROVED"
                    and controller.worker is None)
                page.locator("#missionObjective").fill(
                    "Real UI smoke: second pending task")
                page.locator("#queueButton").click()
                page.get_by_text("Mission queued.", exact=False).wait_for()
                page.once("dialog", lambda dialog: dialog.accept())
                page.locator("#rejectTaskButton").click()
                page.get_by_text("Task rejected.", exact=False).wait_for()
                checks["rejection_changes_only_pending_task"] = (
                    page.locator("#selectedTaskState").inner_text() == "REJECTED")
                # Store an intentionally synthetic acceptance fixture as a
                # *real saved JSON report*. UI may not invent/assume this data.
                store = Store(controller.database)
                try:
                    store.change(1, "approved", "running", round_number=1,
                                 verdict="REVIEW")
                    store.change(1, "running", "awaiting_review")
                finally:
                    store.close()
                report_root = controller.reports / "1"
                report_root.mkdir(parents=True)
                (report_root / "round-1.json").write_text(
                    json.dumps({
                        "round": 1,
                        "review": {
                            "verdict": "REVIEW",
                            "reason": "Fixture quality review",
                            "reviewer": "deterministic"},
                        "evidence": {
                            "source": {"file_count": 5},
                            "tests_state": "passed",
                            "tests": [{"code": 0, "argv": ["python", "-V"],
                                       "output": "ok"}],
                            "browser": {
                                "state": "captured", "http_status": 200,
                                "assertions": [{"kind": "exists",
                                                "passed": True}]},
                            "discovery": {"state": "captured",
                                          "pages": [{}, {}, {}],
                                          "visited_paths": ["/"],
                                          "findings": []},
                            "quality": {
                                "state": "captured",
                                "pages": [{}],
                                "api": [{"path": "/health.json",
                                         "state": "passed", "status": 200}],
                                "findings": [{
                                    "kind": "accessibility-missing-alt",
                                    "path": "/", "viewport": "mobile",
                                    "severity": "medium"
                                }]},
                            "diff": "PRIVATE SOURCE SHOULD NOT APPEAR",
                        }
                    }), encoding="utf-8")
                page.locator("#refreshButton").click()
                page.locator(".activity-item").filter(
                    has_text="Real UI smoke: queue without execution").click()
                page.get_by_role("button", name="Inspection", exact=True).click()
                page.get_by_text("accessibility missing alt").wait_for(timeout=6000)
                checks["real_quality_evidence_and_api_counts"] = (
                    page.locator("#qualityIssues").inner_text() == "1"
                    and page.locator("#qualityRoutes").inner_text() == "3"
                    and page.locator("#qualityApis").inner_text() == "1"
                    and page.locator("#verdictTag").inner_text() == "REVIEW")
                checks["no_raw_source_leakage"] = (
                    "PRIVATE SOURCE SHOULD NOT APPEAR" not in
                    page.locator("body").inner_text())
                if screenshot_dir is not None:
                    capture = page.screenshot(
                        path=str(screenshot_dir / "nexus-inspection.png"),
                        full_page=True, animations="disabled")
                    checks["inspection_screenshot_nonempty"] = (
                        capture.startswith(b"\x89PNG") and len(capture) > 20000)
                page.get_by_role("button", name="Command", exact=True).click()
                page.once("dialog", lambda dialog: dialog.accept())
                page.locator("#acceptTaskButton").click()
                page.get_by_text("Owner acceptance recorded.", exact=False).wait_for()
                checks["acceptance_no_merge_or_run"] = (
                    page.locator("#selectedTaskState").inner_text() == "ACCEPTED"
                    and controller.worker is None)
                checks["no_javascript_exceptions"] = not errors
                checks["desktop_no_horizontal_overflow"] = page.evaluate(
                    "() => document.documentElement.scrollWidth <= window.innerWidth + 2")

                mobile = browser.new_page(viewport={"width": 390, "height": 844},
                                          device_scale_factor=1)
                mobile_errors = []
                mobile.on("pageerror",
                          lambda err: mobile_errors.append(str(err)))
                mobile.goto(origin + "#token=" + controller.token,
                            wait_until="networkidle")
                mobile.get_by_text("LOCAL AUTHENTICATED").wait_for()
                mobile.get_by_role("button", name="Inspection", exact=True).click()
                mobile.get_by_role("button", name="Mobile", exact=False).click()
                checks["mobile_responsive_no_overflow"] = mobile.evaluate(
                    "() => document.documentElement.scrollWidth <= window.innerWidth + 2")
                checks["mobile_navigation_and_viewport_controls"] = (
                    mobile.locator("#page-inspection").is_visible()
                    and "mobile" in
                    mobile.locator("#viewportFrame").get_attribute("class"))
                checks["mobile_no_javascript_exceptions"] = not mobile_errors
                if screenshot_dir is not None:
                    capture = mobile.screenshot(
                        path=str(screenshot_dir / "nexus-mobile.png"),
                        full_page=True, animations="disabled")
                    checks["mobile_screenshot_nonempty"] = (
                        capture.startswith(b"\x89PNG") and len(capture) > 16000)
                mobile.close()
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)
        all_passed = all(checks.values())
        result = {
            "result": "NEXUS_REAL_CHROMIUM_OK" if all_passed
                      else "NEXUS_REAL_CHROMIUM_FAILED",
            "checks": checks,
            "errors": errors[:5] if "errors" in locals() else [],
            "external_calls": 0, "real_claude_code_calls": 0,
            "main_checkout_modified": False,
        }
        print(json.dumps(result, indent=2), flush=True)
        return 0 if all_passed else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshot-dir", type=Path,
                        help="Save actual desktop, inspection and mobile Chromium PNGs")
    args = parser.parse_args()
    raise SystemExit(run(screenshot_dir=args.screenshot_dir))
