"""END-TO-END v0.8.1 acceptance: installed NEXUS.exe, its real window and a REAL authenticated Claude Code CLI.

Disposable repository with a planted arithmetic defect, isolated install folder and data directory.
Shows that an invalid test command is refused before Claude is started, that the owner's pasted JSON runs as
one command, then verification retry, acceptance, commit, merge and restart persistence.
Usage: acceptance_claude_v081.py <out.json> [path-to-portable-NEXUS.exe]
With a portable NEXUS.exe nothing is installed and only the processes started here are stopped, so it is safe
beside an installed NEXUS that is in use.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import acceptance_common as common
PORTABLE = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None
if PORTABLE is None:
    common.installer_lock("acceptance_claude_v081.py")
STARTED = []
from playwright.sync_api import sync_playwright  # noqa: E402

from nexus_version import __version__  # noqa: E402

REL = ROOT / "build" / "release" / ("NEXUS-Setup-v%s-x64.exe" % __version__)
OUTDOC = ROOT / "docs" / "evidence"
PRIVATE = ROOT / "build" / "private-evidence"
PRIVATE.mkdir(parents=True, exist_ok=True)

work = Path(tempfile.mkdtemp(prefix="nexus-claude-acc-"))
app, data = work / "app", work / "data"
env = dict(os.environ, NEXUS_HOME=str(data))
results = []
PASTE = '[\n  ["python", "-m", "unittest"]\n]'


def public(text):
    """Published evidence carries no personal paths."""
    for path, label in ((str(work), "<work>"), (str(Path.home()), "~")):
        text = text.replace(path, label).replace(path.replace("\\", "\\\\"), label).replace(path.replace("\\", "/"), label)
    return text


def check(name, ok, detail=""):
    results.append({"check": name, "ok": bool(ok), "detail": public(str(detail))[:400]})
    print(("PASS " if ok else "FAIL ") + name, public(str(detail))[:200], flush=True)


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout


def free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class App:
    def __init__(self):
        port = free_port()
        self.proc = subprocess.Popen([str(PORTABLE or app / "NEXUS.exe"), "--test-cdp-port", str(port)], env=env)
        STARTED.append(self.proc)
        self.pw = sync_playwright().start()
        browser = None
        for _ in range(60):
            try:
                browser = self.pw.chromium.connect_over_cdp("http://127.0.0.1:%d" % port, timeout=5000)
                if browser.contexts and browser.contexts[0].pages:
                    break
            except Exception:
                time.sleep(0.5)
        self.page = browser.contexts[0].pages[0]
        self.page.on("dialog", lambda d: d.accept())        # the owner's native confirm() prompts
        self.page.wait_for_selector("#connectionIndicator:has-text('LOCAL AUTHENTICATED')", timeout=40000)

    def close(self):
        self.pw.stop()
        subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T"], capture_output=True)
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"], capture_output=True)
            self.proc.wait(timeout=15)


def shot(page, name):
    page.screenshot(path=str(PRIVATE / ("v081-" + name + ".png")), full_page=True)


def save_tests(page, repo, tests):
    page.click("[data-page=projects]")
    if page.is_enabled("#editProjectButton"):
        page.click("#editProjectButton")
        page.wait_for_selector("#editorTitle:has-text('Edit')")
    else:
        page.click("#newProjectButton")
        page.fill("#regName", "Calc App")
        page.fill("#regPath", str(repo))
        page.dispatch_event("#regPath", "change")
        page.wait_for_selector("#pathOk:has-text('verified')")
    page.fill("#regTestsText", tests)
    page.click("#validateTests")
    page.wait_for_selector("#testsValidation .check")
    shown = page.inner_text("#testsValidation")
    page.click("#saveProject")
    page.wait_for_selector("#projectEditor", state="hidden", timeout=15000)
    page.wait_for_selector("#alert:has-text('Trusted project configuration saved')", timeout=30000)
    return shown


def evidence(page):
    page.click("[data-page=inspection]")
    page.wait_for_selector("#evidenceBody .evidence-section", timeout=30000)
    return page.inner_text("#evidenceBody")


def state_of(page):
    page.click("[data-page=command]")
    return page.inner_text("#selectedTaskState")


def wait_state(page, wanted, timeout=900):
    page.click("[data-page=command]")
    started = time.time()
    while time.time() - started < timeout:
        state = page.inner_text("#selectedTaskState")
        if any(w in state for w in wanted):
            return state
        time.sleep(3)
        page.click("#refreshButton")
    return page.inner_text("#selectedTaskState")


try:
    if PORTABLE is None:
        stale = common.stale_install_report()
        if stale:
            raise SystemExit("NEXUS is already installed; run against the portable build instead: " + stale)
        code = subprocess.run([str(REL), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER",
                               "/DIR=%s" % app, "/TASKS="], env=env, timeout=600).returncode
        check("installer: fresh install for acceptance", code == 0 and (app / "NEXUS.exe").exists(), code)
    else:
        check("packaged portable build under test", PORTABLE.is_file(), PORTABLE.name)
    claude = subprocess.run(["claude", "--version"], capture_output=True, text=True).stdout.strip()
    check("Claude Code available", "Claude Code" in claude, claude)

    repo = work / "Calc App"
    repo.mkdir()
    (repo / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (repo / "test_calc.py").write_text(
        "import unittest\nfrom calc import add\n\nclass T(unittest.TestCase):\n"
        "    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n", encoding="utf-8")
    (repo / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "Acceptance")
    git(repo, "config", "user.email", "acceptance@example.invalid")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    base_commit = git(repo, "rev-parse", "HEAD")

    a = App()
    page = a.page
    check("installed window reports " + __version__, "V" + __version__ in page.inner_text(".brand-caption"))

    # ---- an invalid test command never reaches Claude
    shown = save_tests(page, repo, "no-such-program-nexus -m unittest")
    check("invalid command: Validate explains it", "Executable not found" in shown, shown)
    page.click("[data-page=command]")
    page.fill("#missionObjective", "calc.py has a bug: add() subtracts. Fix it so the unit tests pass. "
                                   "Do not edit the tests.")
    page.click("#queueButton")
    page.wait_for_selector("#selectedTaskState:has-text('AWAITING APPROVAL')", timeout=15000)
    page.select_option("#roundLimit", "2")
    page.click("#approveTaskButton")
    page.wait_for_selector("#selectedTaskState:has-text('APPROVED')", timeout=15000)
    page.click("#runTaskButton")
    page.wait_for_selector("#alert:has-text('Claude Code was not started')", timeout=20000)
    time.sleep(3)
    check("invalid command: run refused before Claude Code", "APPROVED" in state_of(page)
          and not list((data / "worktrees").glob("*")) and not list((data / "reports").glob("*/*.json")),
          page.inner_text("#alert"))
    shot(page, "refused")

    # ---- the owner's paste, exactly as typed
    shown = save_tests(page, repo, PASTE)
    check("pasted JSON validates as one command", "Command 1" in shown and "Command 2" not in shown, shown)
    check("approval withdrawn after the change", "Approval withdrawn" in page.inner_text("#alert"))
    saved = json.loads((data / "projects.json").read_text(encoding="utf-8"))["projects"]["Calc-App"]
    check("registry holds one argv array", saved["tests"] == [["python", "-m", "unittest"]], saved["tests"])
    page.click("[data-page=command]")
    page.wait_for_selector("#selectedTaskState:has-text('AWAITING APPROVAL')", timeout=15000)
    page.click("#approveTaskButton")
    page.wait_for_selector("#selectedTaskState:has-text('APPROVED')", timeout=15000)
    page.click("#runTaskButton")
    started = time.time()
    state = wait_state(page, ("AWAITING REVIEW", "FAILED"))
    check("real Claude mission finished", "AWAITING REVIEW" in state, "%s after %.0fs" % (state, time.time() - started))
    ev = evidence(page)
    (OUTDOC / "claude-v081-evidence.txt").write_text(public(ev), encoding="utf-8")
    shot(page, "mission")
    reports = data / "reports" / "1"
    first = json.loads((reports / "round-1.json").read_text(encoding="utf-8"))
    run = first["evidence"].get("engineer_run") or {}
    check("real Claude executable, version and exit code recorded",
          run.get("exit_code") == 0 and "Claude Code" in str(run.get("executable", {}).get("version")), run.get("executable"))
    check("Claude output is readable, not blanked", '"result"' in run.get("stdout", "") or
          len(run.get("stdout", "")) > 200, run.get("stdout", "")[:120])
    check("correct test command executed and passed", first["evidence"]["tests_state"] == "passed"
          and first["evidence"]["tests"][0]["argv"] == ["python", "-m", "unittest"], first["evidence"]["tests"][0]["code"])
    check("one engineering round only", not (reports / "round-2.json").exists() and "1 used of 2" in ev)
    check("verdict REVIEW", first["review"]["verdict"] == "REVIEW", first["review"])
    check("original checkout untouched", "a - b" in (repo / "calc.py").read_text() and git(repo, "rev-parse", "HEAD") == base_commit)

    # ---- verification retry: no Claude, earlier evidence intact
    before = (reports / "round-1.json").read_bytes(), (reports / "baseline-inventory.json").read_bytes()
    page.click("[data-page=command]")
    page.click("#retryVerifyButton")
    for _ in range(40):
        if (reports / "verify-1-1.json").exists():
            break
        time.sleep(2)
    time.sleep(3)
    page.click("#refreshButton")
    page.click("[data-page=inspection]")
    page.wait_for_selector("#evidenceBody >> text=Claude Code was not called", timeout=30000)
    ev = evidence(page)
    again = json.loads((reports / "verify-1-1.json").read_text(encoding="utf-8"))
    check("retry wrote a new report without Claude", again["kind"] == "verification" and "Claude Code was not called" in ev)
    check("retry kept the original report and baseline",
          ((reports / "round-1.json").read_bytes(), (reports / "baseline-inventory.json").read_bytes()) == before)
    # A download opens a native Save dialog in the desktop shell, so capture the file the page builds instead.
    page.evaluate("""() => { window.__make = URL.createObjectURL; window.__click = HTMLAnchorElement.prototype.click;
        URL.createObjectURL = blob => { window.__exported = blob; return window.__make.call(URL, blob); };
        HTMLAnchorElement.prototype.click = function () {}; }""")
    page.click("#exportEvidenceMd")
    head = page.evaluate("async () => Array.from(new Uint8Array(await window.__exported.slice(0, 3).arrayBuffer()))")
    page.evaluate("() => { URL.createObjectURL = window.__make; HTMLAnchorElement.prototype.click = window.__click; }")
    check("Markdown export is built as UTF-8 with marker (Save dialog not exercised)", head == [0xEF, 0xBB, 0xBF], head)

    # ---- acceptance, then delivery
    page.click("[data-page=command]")
    page.click("#acceptTaskButton")
    page.wait_for_selector("#selectedTaskState:has-text('ACCEPTED')", timeout=15000)
    check("acceptance changes nothing in the repository", git(repo, "rev-parse", "HEAD") == base_commit)
    page.click("[data-page=inspection]")
    page.click("#openDelivery")
    page.wait_for_selector("#deliveryCommit", timeout=30000)
    check("delivery preview lists calc.py", "calc.py" in page.inner_text("#deliveryBody"))
    page.click("#deliveryCommit")
    try:
        page.wait_for_selector("#deliveryTarget", timeout=30000)
    except Exception:
        print("DIAG alert:", page.inner_text("#alert"))
        print("DIAG delivery:", page.inner_text("#deliveryBody")[-1500:])
        raise
    check("commit does not move main", git(repo, "rev-parse", "main") == base_commit)
    page.select_option("#deliveryTarget", "main")
    page.wait_for_selector("#deliveryMerge:enabled", timeout=30000)
    page.click("#deliveryMerge")
    page.wait_for_selector("#deliveryBody:has-text('post-merge verification passed')", timeout=120000)
    shot(page, "delivered")
    check("merged into main and verified", "a + b" in (repo / "calc.py").read_text().replace("  ", " "))
    check("repository clean, nothing pushed", git(repo, "status", "--porcelain") == "" and git(repo, "remote") == "")

    a.close()
    a = App()
    page = a.page
    page.wait_for_selector(".activity-list >> text=calc.py", timeout=20000)
    page.click(".activity-list >> text=calc.py")
    page.wait_for_selector("#selectedTaskState:has-text('ACCEPTED')", timeout=15000)
    ev = evidence(page)
    check("restart: history, evidence and retries persisted", "Retry verification 1" in ev and "revision 2" in ev, ev[:200])
    page.click("[data-page=projects]")
    page.click("#editProjectButton")
    page.wait_for_selector("#editorTitle:has-text('Edit')")
    check("restart: saved command shown as it will run", page.input_value("#regTestsText") == "python -m unittest",
          page.input_value("#regTestsText"))
    a.close()
finally:
    for proc in STARTED:                                    # only what this script started
        if proc.poll() is None:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    u = app / "unins000.exe"
    if PORTABLE is None and u.exists():
        subprocess.run([str(u), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], env=env, capture_output=True, timeout=300)
if PORTABLE is None:
    ok_clean, why = common.cleanup_verified(app)
    check("final cleanup verified: nothing left installed", ok_clean, why)
Path(sys.argv[1]).write_text(json.dumps({"claude": locals().get("claude"), "results": results}, indent=2), encoding="utf-8")
failed = [r for r in results if not r["ok"]]
print("%d checks, %d failed" % (len(results), len(failed)))
sys.exit(1 if failed else 0)
