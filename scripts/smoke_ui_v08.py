"""Real-Chromium check of the v0.8 NEXUS UI against the real server and engine.

UI/evidence-rendering test only. The *engineer* is a scripted stand-in that edits
files (clearly labelled); it is NOT evidence of a Claude Code run. Real Claude
acceptance is scripts/acceptance_claude_v08.py.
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
from supervisor_engine import Reviewer, run_task  # noqa: E402

OUT = ROOT / "docs" / "evidence"
OUT.mkdir(parents=True, exist_ok=True)
PRIVATE = ROOT / "build" / "private-evidence"
PRIVATE.mkdir(parents=True, exist_ok=True)



def sh(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), "-c", "user.email=t@e.invalid", "-c",
                    "user.name=t", *args], check=True, capture_output=True)


class ScriptedEngineer:
    """NOT Claude. Makes deterministic edits so evidence rendering can be checked."""
    last_run = {"executable": {"path": "scripted-stand-in", "version": "n/a (not Claude)"},
                "exit_code": 0, "duration_seconds": 0.01, "timed_out": False,
                "stdout": "scripted", "stderr": ""}

    def ask(self, prompt, path, session=None):
        p = Path(path)
        (p / "notes.xyz").write_text("untracked file, unusual extension\napi_key = 'sk-abcdefghijklmnopqrstuv'\n")
        (p / "blob.bin").write_bytes(b"\x00\x01binary\x02")
        (p / "edit.txt").write_text("modified\n")
        if (p / "gone.md").exists():
            (p / "gone.md").unlink()
        if (p / "move_me.py").exists():
            (p / "move_me.py").rename(p / "moved.py")
        return "sess-0123456789ab", "scripted edits"


def main():
    tmp = Path(tempfile.mkdtemp(prefix="nexus-ui-"))
    repo = tmp / "My Test Project"
    repo.mkdir()
    for n, c in (("edit.txt", "old\n"), ("gone.md", "bye\n"), ("move_me.py", "x = 'payload'\n"),
                 ("ok.py", "import unittest\n")):
        (repo / n).write_text(c)
    sh(repo, "init", "-q"); sh(repo, "add", "-A"); sh(repo, "commit", "-qm", "base")
    ctl = NexusController(registry=tmp / "projects.json", database=tmp / "t.sqlite",
                          reports=tmp / "reports", tree_base=tmp / "trees")
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(ctl))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d/" % server.server_port
    results = []

    def check(name, ok, detail=""):
        results.append({"check": name, "ok": bool(ok), "detail": detail})
        print(("PASS " if ok else "FAIL ") + name, detail)

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1366, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("dialog", lambda d: d.accept())
        page.goto(base + "#token=" + ctl.token)
        page.wait_for_selector("#connectionIndicator:has-text('LOCAL AUTHENTICATED')")
        check("version shown", "V1.0.0" in page.inner_text(".brand-caption"))

        page.click("[data-page=projects]"); page.click("#newProjectButton")
        # Field-level errors first: empty form + bad folder.
        page.fill("#regPath", str(tmp / "missing"))
        page.click("#saveProject")
        check("field error: name", "Enter a project name" in page.inner_text("#err-display_name"))
        page.fill("#regName", "My Test Project")
        page.fill("#regPath", str(tmp)); page.click("#saveProject")
        page.wait_for_selector("#err-path:has-text('not a Git repository')")
        check("field error: not git repo", "not a Git repository" in page.inner_text("#err-path"),
              page.inner_text("#err-path"))
        page.fill("#regPath", str(repo)); page.dispatch_event("#regPath", "change")
        page.wait_for_selector("#pathOk:has-text('verified')")
        page.fill("#regTestsText", 'python -c "import sys; sys.exit(1)"')
        page.click("#saveProject")
        page.wait_for_selector("#projectEditor", state="hidden")
        check("registered with spaces name", "My-Test-Project" in json.loads(
            (tmp / "projects.json").read_text())["projects"])
        check("tests parsed to argv", json.loads((tmp / "projects.json").read_text())
              ["projects"]["My-Test-Project"]["tests"] == [["python", "-c", "import sys; sys.exit(1)"]])

        page.click("[data-page=command]")
        page.fill("#missionObjective", "UI smoke objective"); page.click("#queueButton")
        page.wait_for_selector(".activity-list >> text=UI smoke")
        page.click("#approveTaskButton")
        page.wait_for_selector("#selectedTaskState:has-text('APPROVED')")
        # Run the approved task directly with the scripted engineer (real engine/inspection).
        store = ctl.store()
        run_task(store, 1, __import__("supervisor_core").projects_read(ctl.registry),
                 engineer=ScriptedEngineer(), reviewer=Reviewer("local"),
                 tree_base=tmp / "trees", report_base=tmp / "reports")
        store.close()
        page.click("#refreshButton")
        page.wait_for_selector("#selectedTaskState:has-text('AWAITING REVIEW')")
        pipe = page.inner_text("#pipelineSteps")
        check("pipeline: inspection NOT REQUESTED", "Browser & API inspection" in pipe and "NOT REQUESTED" in pipe, pipe.replace("\n", " | "))
        check("pipeline: tests FAILED", "FAILED" in pipe)
        check("pipeline: review AWAITING REVIEW", "AWAITING REVIEW" in pipe)
        page.screenshot(path=str(OUT / "ui-command.png"))

        page.click("[data-page=inspection]")
        page.wait_for_selector("#evidenceBody .evidence-section")
        text = page.inner_text("#evidenceBody")
        for needle, label in (("notes.xyz", "untracked file listed"), ("blob.bin", "binary listed"),
                              ("binary", "binary typed"), ("edit.txt", "modified listed"),
                              ("gone.md", "deleted listed"), ("move_me.py", "rename from"),
                              ("moved.py", "rename to"), ("RENAMED", "rename tag"),
                              ("NOT REQUESTED", "not-requested shown"),
                              ("FAILED", "failed test shown")):
            check(label, needle in text)
        check("secret redacted in preview", "sk-abcdefghijklmnopqrstuv" not in text)
        check("sha256 shown", any(len(w) == 64 for w in text.split()))
        check("stand-in engineer labelled honestly", "n/a (not Claude)" in text)
        check("inspection not shown as passed",
              "No browser or API inspection ran. This is not a pass." in text)
        page.screenshot(path=str(OUT / "ui-evidence.png"), full_page=True)
        with page.expect_download() as dl:
            page.click("#exportEvidenceJson")
        exported = json.loads(Path(dl.value.path()).read_text())
        check("JSON export works", exported["available"] and exported["files"]["added"])

        page.click("[data-page=settings]")
        page.wait_for_selector("#diagnosticsBody .diag-card")
        diag = page.inner_text("#diagnosticsBody")
        check("diagnostics: no live ChatGPT", "none (no live connection)" in diag)
        check("diagnostics: no email leaked", "@" not in diag)
        page.click("[data-accent=gold]"); page.wait_for_timeout(300)
        page.reload(); page.wait_for_selector("#connectionIndicator:has-text('LOCAL')")
        check("preference persisted", json.loads(
            (tmp / "preferences.json").read_text())["accent"] == "gold")
        page.screenshot(path=str(PRIVATE / "ui-settings.png"), full_page=True)
        page.set_viewport_size({"width": 420, "height": 800})
        page.click("[data-page=inspection]")
        check("mobile: no horizontal overflow",
              page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 2"))
        check("no JavaScript page errors", not errors, "; ".join(errors))
        browser.close()
    server.shutdown()
    failed = [r for r in results if not r["ok"]]
    (OUT / "ui-smoke-result.json").write_text(json.dumps(results, indent=2))
    print("\n%d checks, %d failed" % (len(results), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
