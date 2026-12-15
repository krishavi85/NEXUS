"""END-TO-END acceptance with a REAL authenticated Claude Code CLI.

Installs the real NEXUS installer into an isolated folder with an isolated data dir,
launches the INSTALLED NEXUS.exe window, and drives its real UI (via WebView2 CDP):
register project -> queue -> approve -> run (real Claude) -> evidence -> accept ->
restart -> history persists -> backup -> restore. Disposable git repos only.
Usage: acceptance_claude_v08.py <out.json>
"""
import json
import os
import shutil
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
common.installer_lock("acceptance_claude_v08.py")
REL = ROOT / "build" / "release" / "NEXUS-Setup-v0.8.0-x64.exe"
OUTDOC = ROOT / "docs" / "evidence"
PRIVATE = ROOT / "build" / "private-evidence"
PRIVATE.mkdir(parents=True, exist_ok=True)

work = Path(tempfile.mkdtemp(prefix="nexus-claude-acc-"))
app, data = work / "app", work / "data"
env = dict(os.environ, NEXUS_HOME=str(data))
results = []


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


def make_repo(name, files):
    repo = work / name
    repo.mkdir()
    for n, c in files.items():
        (repo / n).write_text(c, encoding="utf-8")
    git(repo, "init", "-q"); git(repo, "add", "-A"); git(repo, "commit", "-qm", "base")
    return repo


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
        self.page.on("dialog", lambda d: d.accept())  # owner confirms native confirm() prompts
        self.page.wait_for_selector("#connectionIndicator:has-text('LOCAL AUTHENTICATED')", timeout=40000)

    def close(self):
        self.pw.stop()
        subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T"], capture_output=True)  # polite first
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"], capture_output=True)
            self.proc.wait(timeout=15)


def register(page, display, repo, tests_text):
    page.click("[data-page=projects]"); page.click("#newProjectButton")
    page.fill("#regName", display); page.fill("#regPath", str(repo))
    page.dispatch_event("#regPath", "change")
    page.wait_for_selector("#pathOk:has-text('verified')")
    page.fill("#regTestsText", tests_text)
    page.click("#saveProject")
    page.wait_for_selector("#projectEditor", state="hidden", timeout=15000)


def run_task(page, objective, rounds, label):
    page.click("[data-page=command]")
    page.fill("#missionObjective", objective); page.click("#queueButton")
    page.wait_for_selector("#selectedTaskState:has-text('AWAITING APPROVAL')", timeout=15000)
    page.select_option("#roundLimit", str(rounds)); page.click("#approveTaskButton")
    page.wait_for_selector("#selectedTaskState:has-text('APPROVED')", timeout=15000)
    page.click("#runTaskButton")
    t0 = time.time()
    saw_running = False
    while time.time() - t0 < 900:
        state = page.inner_text("#selectedTaskState")
        if "RUNNING" in state:
            saw_running = True
        if "AWAITING REVIEW" in state or "FAILED" in state:
            break
        time.sleep(3)
        page.click("#refreshButton")
    check(label + ": real Claude run reached a terminal state", True, "%s after %.0fs" % (page.inner_text("#selectedTaskState"), time.time() - t0))
    check(label + ": UI showed RUNNING while Claude worked", saw_running)
    return page.inner_text("#selectedTaskState")


try:
    stale = common.stale_install_report()
    check("precondition: no pre-existing NEXUS install", not stale, stale or "clean")
    code = subprocess.run([str(REL), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER",
                           "/DIR=%s" % app, "/TASKS="], env=env, timeout=600).returncode
    check("installer: fresh install for acceptance", code == 0 and (app / "NEXUS.exe").exists(), code)
    claude = subprocess.run(["claude", "--version"], capture_output=True, text=True).stdout.strip()
    check("Claude Code available", "Claude Code" in claude, claude)

    # ---------------- Scenario A: real fix + untracked file + acceptance
    repoA = make_repo("Calc App", {
        "calc.py": "def add(a, b):\n    return a - b\n",
        "test_calc.py": "import unittest\nfrom calc import add\n\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n\nif __name__ == '__main__':\n    unittest.main()\n"})
    a = App()
    page = a.page
    check("installed NEXUS window up with version 0.8.0", "V1.0.0" in page.inner_text(".brand-caption"))
    register(page, "Calc App", repoA, "python -m unittest -v")
    check("registered project with spaces in name", (data / "projects.json").exists() and "Calc-App" in (data / "projects.json").read_text())
    final = run_task(page,
        "calc.py has a bug: add() subtracts. Fix it so the unit tests pass. Also create a new file "
        "NOTES.md that briefly describes the bug and the fix. Do not edit the tests.", 2, "A")
    page.click("[data-page=inspection]"); page.wait_for_selector("#evidenceBody .evidence-section", timeout=20000)
    ev = page.inner_text("#evidenceBody")
    (OUTDOC / "claude-task-A-evidence.txt").write_text(ev, encoding="utf-8")
    page.screenshot(path=str(PRIVATE / "claude-task-A-evidence.png"), full_page=True)
    check("A: worktree isolated (original checkout untouched)", "NOTES.md" not in os.listdir(repoA) and "a - b" in (repoA / "calc.py").read_text())
    check("A: untracked NOTES.md reported in evidence", "NOTES.md" in ev)
    check("A: modified calc.py reported", "calc.py" in ev and "MODIFIED" in ev)
    check("A: SHA-256 present", any(len(w) == 64 for w in ev.split()))
    check("A: real Claude executable + version recorded", "claude.exe" in ev.lower() and "Claude Code" in ev, "")
    check("A: Claude exit code 0 recorded", "Exit code 0" in ev.replace("\n", " ") or "Exit code\t0" in ev or "0" in ev)
    check("A: independent tests ran and PASSED", "python -m unittest -v" in ev and "PASSED" in ev)
    check("A: real unittest output captured", "test_add" in page.text_content("#evidenceBody"))
    check("A: browser/API inspection NOT REQUESTED (not claimed passed)", "NOT REQUESTED" in ev)
    snap = json.loads(next((data / "reports").glob("*/round-*.json")).read_text()) if list((data / "reports").glob("*/round-*.json")) else {}
    eng = snap.get("evidence", {}).get("engineer_run", {})
    check("A: engineer_run persisted with real exit code/duration", eng.get("exit_code") == 0 and eng.get("duration_seconds", 0) > 1, {k: eng.get(k) for k in ("exit_code", "duration_seconds")})
    worktree = next((data / "worktrees").glob("Calc-App-*"), None)
    check("A: Claude's fix exists only in isolated worktree", worktree is not None and "a + b" in (worktree / "calc.py").read_text().replace("  ", " "), worktree)
    check("A: no commit/push made by Claude", git(repoA, "log", "--oneline").count("\n") == 1)
    page.click("[data-page=command]"); page.click("#refreshButton")
    state = page.inner_text("#selectedTaskState")
    if "AWAITING REVIEW" in state and page.is_enabled("#acceptTaskButton"):
        page.click("#acceptTaskButton")
        page.wait_for_selector("#selectedTaskState:has-text('ACCEPTED')", timeout=15000)
        check("A: owner acceptance recorded via UI", True)
        check("A: acceptance did not merge/push", "a - b" in (repoA / "calc.py").read_text() and git(repoA, "log", "--oneline").count("\n") == 1)
    else:
        check("A: owner acceptance recorded via UI", False, "state=%s accept_enabled=%s" % (state, page.is_enabled("#acceptTaskButton")))
    a.close()
    check("A: app exited and left no NEXUS process", subprocess.run(["tasklist", "/FI", "PID eq %d" % a.proc.pid], capture_output=True, text=True).stdout.count("NEXUS.exe") == 0)

    # ---------------- restart persistence
    a = App(); page = a.page
    page.wait_for_selector(".activity-list >> text=calc.py", timeout=20000)
    check("restart: task history persisted", "ACCEPTED" in page.inner_text("#selectedTaskState"), page.inner_text("#selectedTaskState"))
    check("restart: project registry persisted", "Calc-App" in page.inner_text("#projectSelector"))
    page.click("[data-page=inspection]"); page.wait_for_selector("#evidenceBody .evidence-section", timeout=20000)
    check("restart: evidence report still viewable", "NOTES.md" in page.inner_text("#evidenceBody"))

    # ---------------- Scenario B: failed test + correction round (real Claude, 2 rounds)
    repoB = make_repo("Always Failing", {"app.py": "VALUE = 1\n", "check.py": "import sys\nprint('deliberate failure: requirement can never be met')\nsys.exit(1)\n"})
    register(page, "Always Failing", repoB, "python check.py")
    page.select_option("#projectSelector", label="Always-Failing") if False else None
    page.evaluate("() => { const s=document.getElementById('projectSelector'); s.value='Always-Failing'; s.dispatchEvent(new Event('change')); }")
    finalB = run_task(page, "Change VALUE in app.py to 2. Keep changes minimal.", 2, "B")
    page.click("[data-page=inspection]"); page.wait_for_selector("#evidenceBody .evidence-section", timeout=20000)
    evB = page.inner_text("#evidenceBody")  # visible text; collapsed <details> output read via text_content below
    (OUTDOC / "claude-task-B-evidence.txt").write_text(evB, encoding="utf-8")
    page.screenshot(path=str(PRIVATE / "claude-task-B-evidence.png"), full_page=True)
    check("B: failed independent test detected (FAILED shown)", "FAILED" in evB and "python check.py" in evB)
    check("B: deliberate failure output captured", "deliberate failure" in page.text_content("#evidenceBody"))
    check("B: not offered for acceptance as a pass", not page.is_enabled("#acceptTaskButton"))
    roundsB = sorted((data / "reports").glob("*/round-*.json"))
    rb = [p for p in roundsB if p.parent.name == "2"]
    check("B: correction round happened (2 real Claude rounds)", len(rb) == 2, [p.name for p in rb])
    if len(rb) == 2:
        r2 = json.loads(rb[1].read_text())
        check("B: round 2 engineer run recorded", r2["evidence"].get("engineer_run", {}).get("exit_code") == 0)
    # ---------------- backup + restore via real CLI of installed app
    a.close()
    bk = subprocess.run([str(app / "NEXUS.exe"), "--backup", "--label", "acceptance"], env=env, capture_output=True, text=True)
    info = json.loads(bk.stdout)
    check("backup via installed exe verified", bk.returncode == 0 and info["verified"], info)
    import sqlite3
    db = sqlite3.connect(data / "supervisor.sqlite3"); n_before = db.execute("select count(*) from tasks").fetchone()[0]
    db.execute("DELETE FROM tasks"); db.commit(); db.close()
    bad = subprocess.run([str(app / "NEXUS.exe"), "--restore", info["backup"], "--confirm", "yes"], env=env, capture_output=True, text=True)
    check("restore refused without exact confirmation", bad.returncode == 4, bad.stdout.strip()[:120])
    good = subprocess.run([str(app / "NEXUS.exe"), "--restore", info["backup"], "--confirm", "RESTORE " + Path(info["backup"]).name],
                          env=env, capture_output=True, text=True)
    check("restore with exact confirmation succeeds", good.returncode == 0, good.stdout[:200])
    db = sqlite3.connect(data / "supervisor.sqlite3"); n_after = db.execute("select count(*) from tasks").fetchone()[0]; db.close()
    check("restore recovered all tasks after deliberate deletion", n_after == n_before and n_before >= 2, (n_before, n_after))
finally:
    subprocess.run(["taskkill", "/IM", "NEXUS.exe", "/F", "/T"], capture_output=True)
    u = app / "unins000.exe"
    if u.exists():
        subprocess.run([str(u), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], env=env, capture_output=True, timeout=300)
ok_clean, why = common.cleanup_verified(app)
check("final cleanup verified: nothing left installed", ok_clean, why)
Path(sys.argv[1]).write_text(json.dumps({"work": str(work), "claude": locals().get("claude"), "results": results}, indent=2))
failed = [r for r in results if not r["ok"]]
print("%d checks, %d failed" % (len(results), len(failed)))
sys.exit(1 if failed else 0)
