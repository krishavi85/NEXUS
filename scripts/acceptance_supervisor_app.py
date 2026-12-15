"""Real run of the installed app's Supervisor page: the packaged NEXUS.exe, its real window, the real Codex and
Claude Code, a throw-away repository.

Usage: acceptance_supervisor_app.py <path to NEXUS.exe> [output.json]

The script plays the owner for this disposable repository only, through the page itself: it ticks the consent
box, plans, approves each phase, opens the review, accepts, commits, merges and closes. The project, the app's
data and the evidence are written to a temporary folder, plus the evidence file. The real Codex and Claude Code
programs run as you and keep their own session history in their usual folders, as they do for any use.
Subscriptions only: no API key. Close any NEXUS window of your own first: this opens a second app.
"""
import ctypes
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
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from acceptance_supervised import FILES, GOAL, HIDDEN                      # the same disposable project

exe = Path(sys.argv[1])
out_file = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "docs" / "evidence" / "supervisor-app-acceptance.json"
MAX_PHASES, MAX_RERUNS, RUN_SECONDS = 3, 1, 900
base = Path(tempfile.mkdtemp(prefix="nexus-app-acc-"))
home, repo = base / "home", base / "repo"
checks, phases, reruns = [], [], {}


def check(name, ok, detail=""):
    checks.append({"check": name, "ok": bool(ok), "detail": str(detail)[:600]})
    print(("PASS " if ok else "FAIL ") + name, str(detail)[:200], flush=True)


def git(*args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          encoding="utf-8").stdout.strip()


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


repo.mkdir(parents=True)
for name, text in FILES.items():
    (repo / name).write_text(text, encoding="utf-8")
for args in (("init", "-q", "-b", "main"), ("config", "user.name", "acceptance"),
             ("config", "user.email", "acceptance@example.invalid"), ("add", "-A"), ("commit", "-qm", "base with defects")):
    git(*args)

cdp = port()
proc = subprocess.Popen([str(exe), "--data-dir", str(home), "--test-cdp-port", str(cdp)],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def own_window(pid):
    """The window of the app this script started, never another NEXUS window the owner has open."""
    found = []
    user32 = ctypes.windll.user32
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def visit(hwnd, _):
        owner = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            found.append(hwnd)
        return True
    user32.EnumWindows(callback_type(visit), 0)
    return found[0] if found else None
record = {"goal": GOAL, "app": "packaged NEXUS.exe", "checks": checks, "phases": phases}
try:
    with sync_playwright() as pw:
        browser = None
        for _ in range(60):
            try:
                browser = pw.chromium.connect_over_cdp("http://127.0.0.1:%d" % cdp, timeout=5000)
                if browser.contexts and browser.contexts[0].pages:
                    break
            except Exception:
                time.sleep(0.5)
        page = browser.contexts[0].pages[0]
        page.wait_for_selector("#connectionIndicator:has-text('LOCAL AUTHENTICATED')", timeout=60000)
        check("the packaged app's window is up and authenticated", True)

        def call(path, data=None):
            return page.evaluate("""async ([path, data]) => {
                const headers = {"X-Nexus-Token": sessionStorage.getItem("nexus_launch_token")};
                const options = {headers, cache: "no-store"};
                if (data !== null) {
                    headers["Content-Type"] = "application/json"; headers["X-Nexus-Action"] = "owner-intent";
                    options.method = "POST"; options.body = JSON.stringify(data);
                }
                const r = await fetch(path, options);
                return {status: r.status, body: await r.json().catch(() => ({}))};
            }""", [path, data])

        registered = call("/api/register", {"name": "inventory", "authorization": {}, "config": {
            "path": str(repo), "tests": [["python", "-m", "unittest"]], "browser_checks": {}, "launch": None,
            "discovery": None, "quality": None, "url": None}})
        check("a throw-away project registers", registered["status"] == 200, registered)
        page.reload()
        page.wait_for_selector("#projectSelector option[value=inventory]", state="attached", timeout=30000)
        page.select_option("#projectSelector", "inventory")
        page.evaluate("window.confirm = () => true")
        page.click('[data-page="supervisor"]')
        page.wait_for_function("document.getElementById('svSeal').textContent.length > 0", timeout=30000)
        page.wait_for_timeout(8000)
        seal = page.inner_text("#svSeal")
        check("the page says the container is ready, from the installed app", seal == "Container ready",
              seal + " | " + page.inner_text("#svProblems"))

        def overview():
            return call("/api/supervisor/inventory")["body"]

        def wait_idle():
            deadline = time.time() + RUN_SECONDS
            while time.time() < deadline:
                seen = overview()
                if not seen["busy"]:
                    return seen
                time.sleep(3)
            raise SystemExit("a job was still running after %d seconds" % RUN_SECONDS)

        def click_action(label):
            page.click('#svActions button:has-text("%s")' % label, timeout=10000)

        def readouts():
            return {key: page.inner_text("#" + ident) for key, ident in
                    (("phases_complete", "svDone"), ("round", "svRound"), ("last_tests", "svTests"),
                     ("tests_ran_in", "svWhere"))}

        page.check("#svShare")
        page.fill("#svGoal", GOAL)
        page.click("#svPlan")
        time.sleep(4)
        seen = wait_idle()
        check("Codex planned a roadmap from the page", len(seen["phases"]) >= 1 and not seen["error"],
              [p["title"] for p in seen["phases"]])
        record["plan"] = [{"title": p["title"], "acceptance": p["acceptance"]} for p in seen["phases"]]

        for _ in range(60):
            seen = wait_idle()
            todo = next((p for p in seen["phases"] if p["next"] not in ("completed", "waiting")), None)
            if todo is None or sum(p["state"] == "completed" for p in seen["phases"]) >= MAX_PHASES:
                break
            page.click('[data-page="supervisor"]')
            page.wait_for_timeout(7000)
            if not page.is_checked("#svShare"):
                page.check("#svShare")
            step = todo["next"]
            if step == "run":
                reruns[todo["id"]] = reruns.get(todo["id"], -1) + 1
                if reruns[todo["id"]] > MAX_RERUNS:
                    check("phase '%s' was accepted within its attempts" % todo["title"], False, todo["state"])
                    break
                click_action("Approve and run phase")
                page.wait_for_timeout(5000)
                after = wait_idle()
                done = next(p for p in after["phases"] if p["id"] == todo["id"])
                phases.append({"title": todo["title"], "attempt": reruns[todo["id"]] + 1, "state": done["state"],
                               "next": done["next"], "readouts": (page.click('[data-page="supervisor"]'),
                                                                   page.wait_for_timeout(7000), readouts())[2],
                               "objection": done["objection"]})
                print("phase", todo["title"], done["state"], flush=True)
            elif step == "review":
                click_action("Open the review")
                page.wait_for_selector("#acceptTaskButton:not([disabled])", timeout=30000)
                page.click("#acceptTaskButton")
                page.wait_for_selector("#alert:has-text('Owner acceptance recorded')", timeout=30000)
            elif step in ("deliver", "close"):
                if step == "deliver":
                    click_action("Open delivery")
                    page.click("#openDelivery")
                    page.wait_for_selector("#deliveryCommit", timeout=30000)
                    page.click("#deliveryCommit")
                    page.wait_for_selector("#deliveryTarget", timeout=30000)
                    page.select_option("#deliveryTarget", "main")
                    page.wait_for_selector("#deliveryMerge:not([disabled])", timeout=60000)
                    page.click("#deliveryMerge")
                    page.wait_for_selector("#alert:has-text('Merged into main')", timeout=180000)
                    verdict = page.inner_text("#alert")
                    phases[-1]["merge"] = verdict
                    check("the merged result passed its checks (%s)" % todo["title"], "verification: passed" in verdict, verdict)
                    page.click('[data-page="supervisor"]')
                    page.wait_for_timeout(7000)
                    after_merge = next(p for p in overview()["phases"] if p["id"] == todo["id"])
                    check("after the merge the page offers closing the phase", after_merge["next"] == "close",
                          after_merge["next"])
                for attempt in range(3):
                    click_action("Close phase")
                    for _ in range(10):
                        page.wait_for_timeout(2000)
                        now = next(p for p in overview()["phases"] if p["id"] == todo["id"])
                        if now["state"] == "completed":
                            break
                    if now["state"] == "completed":
                        break
                check("the phase closed from the page (%s)" % todo["title"], now["state"] == "completed",
                      "%s, next %s, attempts %d" % (now["state"], now["next"], attempt + 1))
                if now["state"] != "completed":
                    break
            else:                                           # stuck: stop and say so
                check("phase '%s' can move on" % todo["title"], False, step)
                break

        final = overview()
        record["final_phases"] = [{"title": p["title"], "state": p["state"]} for p in final["phases"]]
        done_count = sum(p["state"] == "completed" for p in final["phases"])
        check("phases completed from the page", done_count >= 1, "%d of %d" % (done_count, len(final["phases"])))
        check("tests ran in the container for every attempt",
              all(p["readouts"]["tests_ran_in"] == "Container" for p in phases) and bool(phases),
              [p["readouts"]["tests_ran_in"] for p in phases])
        record["exchange_sample"] = [{"sender": m["sender"], "recipient": m["recipient"], "text": m["text"][:600]}
                                     for m in final["messages"]]
        page.screenshot(path=str(base / "supervisor.png"))
        hwnd = own_window(proc.pid)
        check("the window of the app started here was found", bool(hwnd))
        if hwnd:
            ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)   # close the window as the owner would
        try:
            proc.wait(timeout=60)
            check("the app exits cleanly when the window is closed", True, proc.returncode)
        except subprocess.TimeoutExpired:
            check("the app exits cleanly when the window is closed", False, "still running")

    log = next((home / "logs").glob("*.log"), None)
    text = log.read_text(errors="replace") if log else ""
    check("the log exists and holds no session token", bool(text) and "token=" not in text)
    from nexus_sandbox import executor
    inside = base / "hidden"
    inside.mkdir()
    shutil.copy(repo / "inventory.py", inside / "inventory.py")
    (inside / "hidden_check.py").write_text(HIDDEN, encoding="utf-8")
    hidden = executor.execute(["python", "hidden_check.py"], inside, ["inventory.py", "hidden_check.py"])
    record["hidden_checks"] = {"ran_in": hidden["executor"], "status": hidden["status"], "exit": hidden["exit_code"],
                               "output": (hidden.get("stdout", "") + hidden.get("stderr", "") + hidden.get("limitation", ""))[-800:]}
    check("hidden requirement checks pass in the container once every phase is done",
          done_count < MAX_PHASES or hidden["exit_code"] == 0, record["hidden_checks"]["output"][-200:])
except BaseException as error:                              # a failed run still leaves its evidence
    check("the run finished without an error", False, "%s: %s" % (type(error).__name__, error))
finally:
    if proc.poll() is None:                                 # the app, and the programs it started
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)

from supervisor_evidence import redact                                              # noqa: E402
private = {str(base): "<disposable>", str(base.resolve()): "<disposable>", str(ROOT): "<nexus>",
           str(Path.home()): "<home>"}


def clean(value):
    if isinstance(value, dict):
        return {key: clean(item) for key, item in value.items()}
    if isinstance(value, list):
        return [clean(item) for item in value]
    if not isinstance(value, str):
        return value
    for folder, name in private.items():
        for form in (folder.replace("\\", "\\\\"), folder.replace("\\", "/"), folder):
            value = value.replace(form, name)
    return redact(value)


out_file.write_text(json.dumps(clean(record), indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
failed = [c for c in checks if not c["ok"]]
print("%d checks, %d failed" % (len(checks), len(failed)))
shutil.rmtree(base, ignore_errors=True)
sys.exit(1 if failed else 0)
