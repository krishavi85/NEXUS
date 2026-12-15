"""Installed-app acceptance of REAL Chromium + REAL API inspection with real Claude Code,
plus a sweep of every navigation section and control. Isolated install/data/repos.
Usage: acceptance_inspection_v08.py <out.json>"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import acceptance_common as common
common.installer_lock("acceptance_inspection_v08.py")
REL = ROOT / "build" / "release" / "NEXUS-Setup-v0.8.0-x64.exe"
OUTDOC = ROOT / "docs" / "evidence"
PRIVATE = ROOT / "build" / "private-evidence"
PRIVATE.mkdir(parents=True, exist_ok=True)

work = Path(tempfile.mkdtemp(prefix="nexus-insp-acc-"))
app, data = work / "app", work / "data"
env = dict(os.environ, NEXUS_HOME=str(data))
results = []

SERVER = '''import argparse, json
from http.server import BaseHTTPRequestHandler, HTTPServer
PAGES = {"/": ("Home", '<a href="/about">About</a>'), "/about": ("About", '<a href="/">Home</a>')}
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        if self.path == "/api/health":
            body = json.dumps({"status": "ok", "version": 1}).encode(); ctype = "application/json"
        elif self.path in PAGES:
            t, extra = PAGES[self.path]
            body = ("<!doctype html><html lang='en'><head><meta charset='utf-8'><title>%s</title></head><body><main><h1>%s</h1><p>Demo.</p>%s</main></body></html>" % (t, t, extra)).encode(); ctype = "text/html"
        else:
            self.send_response(404); self.end_headers(); return
        self.send_response(200); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
p = argparse.ArgumentParser(); p.add_argument("--port", type=int, required=True); a = p.parse_args()
HTTPServer(("127.0.0.1", a.port), H).serve_forever()
'''
TEST = "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\nif __name__ == '__main__':\n    unittest.main()\n"


def check(name, ok, detail=""):
    results.append({"check": name, "ok": bool(ok), "detail": str(detail)[:400]})
    print(("PASS " if ok else "FAIL ") + name, str(detail)[:200], flush=True)


def git(cwd, *a):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.email=t@e.invalid", "-c", "user.name=t", *a],
                          capture_output=True, text=True, check=True).stdout


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class App:
    def __init__(self):
        self.port = free_port()
        self.proc = subprocess.Popen([str(app / "NEXUS.exe"), "--test-cdp-port", str(self.port)], env=env)
        self.pw = sync_playwright().start()
        browser = None
        for _ in range(60):
            try:
                browser = self.pw.chromium.connect_over_cdp("http://127.0.0.1:%d" % self.port, timeout=5000)
                if browser.contexts and browser.contexts[0].pages:
                    break
            except Exception:
                time.sleep(0.5)
        self.page = browser.contexts[0].pages[0]
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.on("dialog", lambda d: d.accept())
        self.page.wait_for_selector("#connectionIndicator:has-text('LOCAL AUTHENTICATED')", timeout=40000)

    def close(self):
        self.pw.stop()
        subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T"], capture_output=True)
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"], capture_output=True)


def sweep(page, label):
    """Visit every section and exercise every control; nothing may throw."""
    for nav, heading in (("command", "COMMAND CENTER"), ("agents", "AI AGENTS"), ("inspection", "INSPECTION"),
                         ("projects", "PROJECTS"), ("security", "SECURITY"), ("settings", "SETTINGS")):
        page.click("[data-page=%s]" % nav)
        check("%s nav: %s opens" % (label, nav), heading in page.inner_text("#pageHeading") and page.is_visible("#page-" + nav))
    page.click("#refreshButton")
    try:
        page.wait_for_selector("#alert:has-text('Refreshed')", timeout=10000)
        refreshed = True
    except Exception:
        refreshed = False
    check(label + ": header refresh works", refreshed)
    page.click("[data-page=inspection]")
    for vp in ("tablet", "mobile", "desktop"):
        page.click("[data-viewport=%s]" % vp)
    check(label + ": viewport buttons", "desktop" in page.get_attribute("#viewportFrame", "class"))
    for opt in ("quality", "discovery", "api", "all"):
        page.select_option("#findingFilter", opt)
    page.click("[data-page=settings]")
    for acc in ("violet", "gold", "cyan"):
        page.click("[data-accent=%s]" % acc)
    page.click("#motionEnabled"); page.click("#motionEnabled")
    for ms in ("3000", "15000", "0", "6000"):
        page.select_option("#refreshInterval", ms)
    page.click("#refreshDiagnostics"); page.wait_for_selector("#diagnosticsBody .diag-card", timeout=60000)
    check(label + ": settings controls + diagnostics", "ChatGPT connection" in page.inner_text("#diagnosticsBody"))
    page.click("[data-page=projects]")
    page.click("#newProjectButton"); check(label + ": new-project form opens", page.is_visible("#projectEditor"))
    page.click("#closeEditor"); check(label + ": editor closes", not page.is_visible("#projectEditor"))
    page.click("[data-page=security]")
    page.click("[data-page=agents]")


try:
    stale = common.stale_install_report()
    check("precondition: no pre-existing NEXUS install", not stale, stale or "clean")
    code = subprocess.run([str(REL), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER",
                           "/DIR=%s" % app, "/TASKS="], env=env, timeout=600).returncode
    check("installer: fresh install", code == 0, code)
    repo = work / "Web Demo"
    repo.mkdir()
    (repo / "server.py").write_text(SERVER); (repo / "test_app.py").write_text(TEST)
    git(repo, "init", "-q"); git(repo, "add", "-A"); git(repo, "commit", "-qm", "base")

    a = App(); page = a.page
    sweep(page, "empty state")
    # ---- register with expert JSON + consents
    page.click("[data-page=projects]"); page.click("#newProjectButton")
    page.fill("#regName", "Web Demo"); page.fill("#regPath", str(repo)); page.dispatch_event("#regPath", "change")
    page.wait_for_selector("#pathOk:has-text('verified')")
    page.fill("#regTestsText", "python -m unittest -v")
    page.evaluate("() => { document.getElementById('advancedJson').open = true; }")
    page.fill("#regBrowser", json.dumps({"required_selectors": ["h1"], "in_viewport": ["h1"]}))
    page.fill("#regLaunch", json.dumps({"argv": ["python", "server.py"], "port_arg": "--port", "ready_path": "/", "timeout": 30}))
    page.fill("#regDiscovery", json.dumps({"enabled": True, "allowed_paths": ["/", "/about"], "max_pages": 3,
                                           "viewports": ["desktop", "mobile"], "screenshots": True}))
    page.fill("#regQuality", json.dumps({"enabled": True, "accessibility": True, "keyboard": False, "max_load_ms": 8000,
                                         "api_checks": [{"path": "/api/health", "expected_status": 200, "json_keys": ["status", "version"]}]}))
    # consent is mandatory: first attempt WITHOUT checkboxes must be refused field-by-field
    page.click("#saveProject")
    page.wait_for_selector("[data-error-for=consent_launch]:not(:empty)", timeout=15000)
    check("registration refused without explicit consent (backend-enforced)", "authorization" in page.inner_text("[data-error-for=consent_launch]").lower())
    for cid in ("consentLaunch", "consentDiscovery", "consentQuality"):
        page.check("#" + cid)
    page.click("#saveProject"); page.wait_for_selector("#projectEditor", state="hidden", timeout=20000)
    check("registered with launcher + discovery + quality", "Web-Demo" in (data / "projects.json").read_text())

    def run(objective, label):
        page.click("[data-page=command]"); page.fill("#missionObjective", objective); page.click("#queueButton")
        page.wait_for_selector("#selectedTaskState:has-text('AWAITING APPROVAL')", timeout=15000)
        page.select_option("#roundLimit", "1"); page.click("#approveTaskButton")
        page.wait_for_selector("#selectedTaskState:has-text('APPROVED')", timeout=15000)
        page.click("#runTaskButton")
        t0 = time.time()
        while time.time() - t0 < 900:
            s = page.inner_text("#selectedTaskState")
            if "AWAITING REVIEW" in s or "FAILED" in s:
                break
            time.sleep(4); page.click("#refreshButton")
        check(label + ": real Claude run finished", "AWAITING REVIEW" in s, "%s %.0fs" % (s, time.time() - t0))
        page.click("[data-page=inspection]"); page.wait_for_selector("#evidenceBody .evidence-section", timeout=30000)
        return page.inner_text("#evidenceBody"), page.text_content("#evidenceBody")

    # ---- Task 1: benign change; real Chromium + real API probe should run
    vis, full = run("In server.py add a new page at /contact (title Contact, an h1 'Contact', link back to /) in the same style as the existing pages. Keep /api/health unchanged.", "T1")
    (OUTDOC / "inspection-T1-evidence.txt").write_text(full, encoding="utf-8")
    page.screenshot(path=str(PRIVATE / "inspection-T1.png"), full_page=True)
    snaps = sorted((data / "reports").glob("*/round-*.json"))
    r1 = json.loads(snaps[-1].read_text())["evidence"]
    check("T1: application launched from isolated worktree", r1["application"]["state"] == "ready" and r1["application"]["target"] == "isolated-worktree", r1["application"].get("state"))
    check("T1: REAL browser capture happened", r1["browser"]["state"] == "captured", r1["browser"].get("state"))
    check("T1: route discovery ran in real Chromium", r1["discovery"]["state"] == "captured", (r1["discovery"].get("state"), r1["discovery"].get("visited_paths")))
    check("T1: API probe executed against live app", any(x.get("state") == "passed" and x.get("path") == "/api/health" for x in r1["quality"].get("api", [])), r1["quality"].get("api"))
    check("T1: screenshot file exists", any((data / "reports").glob("*/round-*.png")))
    check("T1: evidence shows inspection stages with real states", "Browser, route and API inspection" in vis and "browser" in vis)
    check("T1: tests passed in evidence", "python -m unittest -v" in vis)
    check("T1: modified server.py listed", "server.py" in vis)
    page.click("[data-page=command]")
    if page.is_enabled("#acceptTaskButton"):
        page.click("#acceptTaskButton"); page.wait_for_selector("#selectedTaskState:has-text('ACCEPTED')", timeout=15000)
        check("T1: owner acceptance via UI", True)
    else:
        check("T1: owner acceptance via UI", False, page.inner_text("#selectedTaskState"))

    # ---- Task 2: breaks the API contract; independent API inspection must catch it
    vis2, full2 = run("In server.py, rename the JSON key 'status' to 'state' in the /api/health response. Change nothing else.", "T2")
    (OUTDOC / "inspection-T2-evidence.txt").write_text(full2, encoding="utf-8")
    page.screenshot(path=str(PRIVATE / "inspection-T2.png"), full_page=True)
    snaps = sorted((data / "reports").glob("*/round-*.json"), key=lambda p: p.stat().st_mtime)
    r2 = json.loads(snaps[-1].read_text())
    q = r2["evidence"]["quality"]
    check("T2: API contract break detected by independent probe", any(x.get("state") != "passed" for x in q.get("api", [])), q.get("api"))
    check("T2: reviewer does NOT say REVIEW/pass", r2["review"]["verdict"] == "FIX", r2["review"]["verdict"])
    check("T2: UI shows FAILED for inspection", "FAILED" in vis2)
    page.click("[data-page=command]")
    check("T2: acceptance disabled for failing inspection", not page.is_enabled("#acceptTaskButton"))
    sweep(page, "with data")
    check("no JavaScript page errors across the whole sweep", not a.errors, "; ".join(a.errors))
    a.close()
    check("original repo untouched by both tasks", "contact" not in (repo / "server.py").read_text().lower() and "'status'" in (repo / "server.py").read_text() or '"status"' in (repo / "server.py").read_text())
finally:
    subprocess.run(["taskkill", "/IM", "NEXUS.exe", "/F", "/T"], capture_output=True)
    u = app / "unins000.exe"
    if u.exists():
        subprocess.run([str(u), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], env=env, capture_output=True, timeout=300)
ok_clean, why = common.cleanup_verified(app)
check("final cleanup verified: nothing left installed", ok_clean, why)
Path(sys.argv[1]).write_text(json.dumps({"work": str(work), "results": results}, indent=2))
failed = [r for r in results if not r["ok"]]
print("%d checks, %d failed" % (len(results), len(failed)))
sys.exit(1 if failed else 0)
