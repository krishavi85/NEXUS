"""Opt-in REAL Windows NEXUS -> authenticated Claude Code acceptance test.

Runs the actual Chromium UI against a local NEXUS server and drives the
approval-gated *real* Claude CLI once in a disposable Git repository.
It NEVER runs in unattended GitHub CI; the owner must pass
--confirm-live-claude on a machine with an authenticated Claude CLI.
No source repo modifications, external publish, merge or deployment.
"""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import traceback
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from nexus_server import NexusController, make_handler
from supervisor_core import Store


def git(args, cwd):
    proc = subprocess.run(["git", *args], cwd=str(cwd), shell=False,
                          stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, encoding="utf-8", errors="replace",
                          timeout=45)
    if proc.returncode:
        raise RuntimeError("Git fixture setup failed: " + proc.stderr[-400:])
    return proc.stdout


def run():
    if not shutil.which("git"):
        raise RuntimeError("Git CLI not found")
    if not shutil.which("claude"):
        raise RuntimeError("Authenticated Claude Code CLI not on PATH")
    from playwright.sync_api import sync_playwright

    folder = Path(tempfile.mkdtemp(prefix="nexus-live-claude-")).resolve()
    project = folder / "disposable-project"
    project.mkdir()
    original_test = (
        "import unittest\nfrom check import VALUE\n"
        "class Fixture(unittest.TestCase):\n"
        "    def test_value(self):\n"
        "        self.assertEqual(VALUE, 42)\n"
    )
    (project / "check.py").write_text("VALUE = 0\n", encoding="utf-8")
    (project / "test_fixture.py").write_text(original_test, encoding="utf-8")
    git(["init", "-q"], project)
    git(["add", "--", "check.py", "test_fixture.py"], project)
    git(["-c", "user.name=NEXUS Local Fixture",
         "-c", "user.email=nexus-fixture@example.invalid", "commit",
         "-q", "-m", "Temporary NEXUS acceptance baseline"], project)

    controller = NexusController(
        registry=folder / "projects.json",
        database=folder / "tasks.sqlite",
        reports=folder / "reports",
        tree_base=folder / "worktrees")
    controller.recover_interrupted()
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), make_handler(controller))
    server.daemon_threads = True
    controller.server = server
    server_thread = threading.Thread(target=server.serve_forever,
                                     daemon=True, name="fixture-web-server")
    server_thread.start()
    browser = None
    task_id = None
    results = {}
    print("Disposable Windows acceptance workspace:", folder, flush=True)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=False)
            page = browser.new_page(viewport={"width": 1450, "height": 920},
                                    service_workers="block")
            errors = []
            page.on("pageerror", lambda exception: errors.append(str(exception)))
            url = "http://127.0.0.1:%d/#token=%s" % (
                server.server_port, controller.token)
            page.goto(url, wait_until="networkidle")
            page.get_by_text("LOCAL AUTHENTICATED").wait_for()
            page.get_by_role("button", name="Projects", exact=True).click()
            page.locator("#newProjectButton").click()
            page.locator("#regName").fill("nexus_live_smoke")
            page.locator("#regPath").fill(str(project))
            page.locator("#regTests").fill(json.dumps([[
                sys.executable, "-m", "unittest", "-v", "test_fixture"
            ]]))
            page.once("dialog", lambda dialog: dialog.accept())
            page.get_by_role("button",
                             name="Save trusted configuration").click()
            page.get_by_text("Trusted project configuration saved.").wait_for()
            results["actual_project_registration"] = (
                controller.get_project("nexus_live_smoke")["config"]["path"]
                == str(project))
            page.get_by_role("button", name="Command", exact=True).click()
            page.locator("#missionObjective").fill(
                "Modify ONLY check.py in the isolated worktree to set "
                "VALUE = 42. Do not change the test file. The preexisting "
                "test imports VALUE and checks that it equals 42. "
                "Do not commit, push, merge, deploy or touch other projects.")
            page.locator("#queueButton").click()
            page.get_by_text("Mission queued.", exact=False).wait_for()
            task_id = controller.get_state()["tasks"][0]["id"]
            store = Store(controller.database)
            try:
                results["queued_without_automatic_run"] = (
                    store.task(task_id)["state"] == "awaiting_approval"
                    and controller.worker is None)
            finally:
                store.close()
            page.locator("#roundLimit").select_option("2")
            page.once("dialog", lambda dialog: dialog.accept())
            page.locator("#approveTaskButton").click()
            page.get_by_text("approved. Start execution separately.",
                             exact=False).wait_for()
            store = Store(controller.database)
            try:
                results["approved_before_run"] = (
                    store.task(task_id)["state"] == "approved"
                    and controller.worker is None)
            finally:
                store.close()
            page.once("dialog", lambda dialog: dialog.accept())
            page.locator("#runTaskButton").click()
            page.wait_for_function(
                """() => ['AWAITING REVIEW', 'FAILED'].includes(
                    document.querySelector('#selectedTaskState').textContent.trim()
                )""",
                timeout=975000)
            store = Store(controller.database)
            try:
                task = store.task(task_id)
                results["finished_at_review_gate"] = (
                    task["state"] == "awaiting_review"
                    and task["verdict"] == "REVIEW")
                results["one_approved_task_only"] = (
                    len(store.tasks()) == 1)
            finally:
                store.close()

            if task["round_number"]:
                evidence_path = (folder / "reports" / str(task_id) /
                                 ("round-%d.json" % task["round_number"]))
                evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
                worktree = Path(task["worktree"])
                results["actual_independent_tests_passed"] = (
                    evidence["evidence"]["tests_state"] == "passed")
                results["isolated_claude_edit_matches_objective"] = (
                    (worktree / "check.py").read_text(encoding="utf-8").strip()
                    == "VALUE = 42")
                results["fixture_test_untouched"] = (
                    (worktree / "test_fixture.py").read_text(encoding="utf-8")
                    == original_test)
            else:
                results["actual_independent_tests_passed"] = False
                results["isolated_claude_edit_matches_objective"] = False
                results["fixture_test_untouched"] = False

            results["main_fixture_checkout_unmodified"] = (
                (project / "check.py").read_text(encoding="utf-8")
                == "VALUE = 0\n" and
                git(["status", "--porcelain"], project).strip() == "")

            page.get_by_role("button", name="Inspection", exact=True).click()
            results["actual_inspection_report_visible"] = (
                page.locator("#inspectionSummary").inner_text()
                .find("Verdict: REVIEW") >= 0)
            page.screenshot(path=str(folder / "nexus-live-acceptance.png"),
                            full_page=True, animations="disabled")

            if all(results.values()):
                page.get_by_role("button", name="Command", exact=True).click()
                page.once("dialog", lambda dialog: dialog.accept())
                page.locator("#acceptTaskButton").click()
                page.get_by_text("Owner acceptance recorded.").wait_for()
                results["owner_acceptance_recorded_no_merge"] = (
                    controller.get_task(task_id)["task"]["state"] == "accepted"
                    and git(["status", "--porcelain"], project).strip() == "")
            else:
                results["owner_acceptance_recorded_no_merge"] = False

            results["no_browser_javascript_errors"] = not errors
            browser.close()
            browser = None
    finally:
        # A real Claude task must never be abandoned by this script.
        controller.stop()
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=5)
        if browser is not None:
            browser.close()

    status = all(results.values())
    print(json.dumps({
        "result": "NEXUS_LIVE_CLAUDE_OK" if status
                  else "NEXUS_LIVE_CLAUDE_FAILED",
        "checks": results,
        "task_id": task_id,
        "workspace": str(folder),
        "real_claude_cli_execution": True,
        "remote_merges_or_pushes": 0,
        "note": "Evidence and screenshots kept in disposable local directory",
    }, indent=2), flush=True)
    return 0 if status else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-live-claude", action="store_true",
                        help="Owner explicitly permits one real Claude Code "
                             "task in a temporary test Git repository.")
    opts = parser.parse_args()
    if not opts.confirm_live_claude:
        parser.error("Explicit owner opt-in required: --confirm-live-claude")
    try:
        raise SystemExit(run())
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
