"""Real-Chromium check of the v0.8.1 flows: configuration validation, blocked run, verification retry, delivery.

UI test against the real server and engine. The *engineer* is a scripted stand-in (clearly labelled), so this is
NOT evidence of a Claude Code run; real Claude acceptance is scripts/acceptance_claude_v081.py.
"""
import json
import subprocess
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from playwright.sync_api import sync_playwright  # noqa: E402

from nexus_server import NexusController, make_handler  # noqa: E402
from nexus_version import __version__ as VERSION  # noqa: E402
from supervisor_core import projects_read  # noqa: E402
from supervisor_engine import Reviewer, run_task  # noqa: E402

OUT = ROOT / "docs" / "evidence"
OUT.mkdir(parents=True, exist_ok=True)
SHOTS = ROOT / "build" / "private-evidence"      # screenshots show local paths: never published
SHOTS.mkdir(parents=True, exist_ok=True)

PASTE = '[\n  ["python", "-m", "unittest"]\n]'


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout


class ScriptedEngineer:
    """NOT Claude. Fixes the planted defect so the later steps have something real to verify."""
    calls = 0
    last_run = {"executable": {"path": "scripted-stand-in", "version": "n/a (not Claude)"}, "exit_code": 0,
                "duration_seconds": 0.01, "timed_out": False, "stderr": "",
                "stdout": '{"result": "scripted fix", "usage": {"input_tokens": 3, "output_tokens": 9}}'}

    def ask(self, prompt, path, session=None):
        ScriptedEngineer.calls += 1
        (Path(path) / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        return "sess-0123456789ab", "Fixed add → a + b"


def main():
    tmp = Path(tempfile.mkdtemp(prefix="nexus-ui081-"))
    repo = tmp / "calc"
    repo.mkdir()
    (repo / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (repo / "test_calc.py").write_text("import unittest, calc\nclass T(unittest.TestCase):\n"
                                       "    def test_add(self): self.assertEqual(calc.add(2, 3), 5)\n")
    (repo / ".gitignore").write_text("__pycache__/\n")
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "t")
    git(repo, "config", "user.email", "t@e.invalid")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    ctl = NexusController(registry=tmp / "projects.json", database=tmp / "t.sqlite",
                          reports=tmp / "reports", tree_base=tmp / "trees")
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(ctl))
    server.daemon_threads = True
    ctl.server = server
    threading.Thread(target=server.serve_forever, daemon=True).start()
    results = []

    def check(name, ok, detail=""):
        results.append({"check": name, "ok": bool(ok), "detail": "" if ok else str(detail).replace(str(Path.home()), "~")[:300]})
        print(("PASS " if ok else "FAIL ") + name, "" if ok else detail)

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1366, "height": 900}, accept_downloads=True)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("dialog", lambda d: d.accept())
        page.goto("http://127.0.0.1:%d/#token=%s" % (server.server_port, ctl.token))
        page.wait_for_selector("#connectionIndicator:has-text('LOCAL AUTHENTICATED')")
        check("version shown", "V" + VERSION in page.inner_text(".brand-caption"))

        def save(tests):
            page.click("[data-page=projects]")
            if page.is_enabled("#editProjectButton"):
                page.click("#editProjectButton")
                page.wait_for_selector("#editorTitle:has-text('Edit')")
            else:
                page.click("#newProjectButton")
                page.fill("#regName", "calc")
                page.fill("#regPath", str(repo))
            page.fill("#regTestsText", tests)
            page.click("#saveProject")
            page.wait_for_selector("#projectEditor", state="hidden")

        def validate(tests):
            page.fill("#regTestsText", tests)
            page.click("#validateTests")
            page.wait_for_selector("#testsValidation .check")
            return page.inner_text("#testsValidation")

        page.click("[data-page=projects]")
        page.click("#newProjectButton")
        page.fill("#regName", "calc")
        page.fill("#regPath", str(repo))
        shown = validate(PASTE)
        check("pasted JSON is one command", "Command 1" in shown and "Command 2" not in shown, shown)
        check("exact executable and arguments shown",
              "python" in shown.lower() and '["-m","unittest"]' in shown, shown)
        check("malformed JSON explained", "line 2" in validate('[\n  ["python", ]\n]'))
        check("shell operator refused", "shell operators" in validate("npm test && del x"))
        check("missing program shown", "Executable not found" in validate("no-such-program-nexus -x"))
        page.screenshot(path=str(SHOTS / "ui081-validate.png"))
        page.click("#closeEditor")

        save("no-such-program-nexus")
        page.click("[data-page=command]")
        page.fill("#missionObjective", "Fix add")
        page.click("#queueButton")
        page.wait_for_selector(".activity-list >> text=Fix add")
        page.click(".activity-list >> text=Fix add")
        page.click("#approveTaskButton")
        page.wait_for_selector("#selectedTaskState:has-text('APPROVED')")
        page.click("#runTaskButton")
        page.wait_for_selector("#alert:has-text('Claude Code was not started')")
        check("invalid configuration blocks the run", "APPROVED" in page.inner_text("#selectedTaskState")
              and ctl.worker is None)

        save('[["python", "-m", "nexus_absent_pkg"]]')
        check("changed configuration withdraws approval", "Approval withdrawn" in page.inner_text("#alert"),
              page.inner_text("#alert"))
        page.click("[data-page=command]")
        page.wait_for_selector("#selectedTaskState:has-text('AWAITING APPROVAL')")
        page.click("#approveTaskButton")
        page.wait_for_selector("#selectedTaskState:has-text('APPROVED')")
        store = ctl.store()
        run_task(store, 1, projects_read(ctl.registry), engineer=ScriptedEngineer(), reviewer=Reviewer("local"),
                 tree_base=tmp / "trees", report_base=tmp / "reports")
        store.close()
        page.click("#refreshButton")
        page.wait_for_selector("#selectedTaskState:has-text('AWAITING REVIEW')")
        check("infrastructure failure is not another round", ScriptedEngineer.calls == 1
              and "1 / 2" in page.inner_text("#progressLabel"), page.inner_text("#progressLabel"))
        check("accept refused before verification", page.is_disabled("#acceptTaskButton"))
        page.click("[data-page=inspection]")
        page.wait_for_selector("#evidenceBody .recovery")
        text = page.inner_text("#evidenceBody")
        check("category and recovery shown", "Missing dependency" in text and "Retry Verification" in text, text)
        check("counters shown", "0 passed" in text and "1 failed" in text)
        page.screenshot(path=str(SHOTS / "ui081-blocked.png"), full_page=True)

        save("python -m unittest")
        page.click("[data-page=command]")
        page.click("#retryVerifyButton")
        page.wait_for_selector("#selectedTaskSummary:has-text('Reviewer verdict: REVIEW')", timeout=60000)
        page.wait_for_selector("#acceptTaskButton:enabled")
        check("retry did not call the engineer", ScriptedEngineer.calls == 1)
        page.click("[data-page=inspection]")
        page.wait_for_selector("#evidenceBody:has-text('Claude Code was not called')")
        text = page.inner_text("#evidenceBody")
        check("retry counted and passing", "1 passed" in text and "revision 3" in text, text)
        check("earlier report kept", (tmp / "reports" / "1" / "round-1.json").is_file()
              and (tmp / "reports" / "1" / "verify-1-1.json").is_file())
        with page.expect_download() as download:
            page.click("#exportEvidenceMd")
        raw = Path(download.value.path()).read_bytes()
        check("Markdown export is marked UTF-8", raw.startswith(b"\xef\xbb\xbf") and "→".encode() in raw)
        page.screenshot(path=str(SHOTS / "ui081-verified.png"), full_page=True)

        check("delivery closed before acceptance", page.is_disabled("#openDelivery"))
        page.click("[data-page=command]")
        page.click("#acceptTaskButton")
        page.wait_for_selector("#selectedTaskState:has-text('ACCEPTED')")
        before = git(repo, "rev-parse", "main")
        page.click("[data-page=inspection]")
        page.click("#openDelivery")
        page.wait_for_selector("#deliveryCommit")
        check("preview lists the changed file", "calc.py" in page.inner_text("#deliveryBody"))
        check("preview changes nothing", git(repo, "rev-parse", "main") == before)
        page.screenshot(path=str(SHOTS / "ui081-delivery-preview.png"), full_page=True)
        page.click("#deliveryCommit")
        page.wait_for_selector("#deliveryTarget")
        check("commit leaves main alone", git(repo, "rev-parse", "main") == before)
        page.select_option("#deliveryTarget", "main")
        page.wait_for_selector("#deliveryMerge:enabled")
        page.click("#deliveryMerge")
        page.wait_for_selector("#deliveryBody:has-text('post-merge verification passed')", timeout=60000)
        check("merged and verified", "a + b" in (repo / "calc.py").read_text())
        check("repository left clean", git(repo, "status", "--porcelain") == "")
        page.screenshot(path=str(SHOTS / "ui081-delivered.png"), full_page=True)

        page.set_viewport_size({"width": 420, "height": 800})
        for name in ("command", "inspection", "projects"):
            page.click("[data-page=%s]" % name)
            check("mobile: no horizontal overflow on " + name,
                  page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 2"))
        check("no JavaScript page errors", not errors, "; ".join(errors))
        browser.close()
    server.shutdown()
    failed = [r for r in results if not r["ok"]]
    (OUT / "ui081-smoke-result.json").write_text(json.dumps(results, indent=2))
    print("\n%d checks, %d failed" % (len(results), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
