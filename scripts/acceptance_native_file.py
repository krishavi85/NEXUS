"""Real Claude Code task: create acceptance-test.txt containing exactly NEXUS_NATIVE_ACCEPTANCE_OK.
Drives the packaged NEXUS.exe window; verifies everything independently from disk.
Usage: acceptance_native_file.py <out.json>"""
import hashlib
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
EXE = ROOT / "build" / "dist" / "NEXUS" / "NEXUS.exe"
OUT = ROOT / "docs" / "evidence"
PRIVATE = ROOT / "build" / "private-evidence"
PRIVATE.mkdir(parents=True, exist_ok=True)

EXPECTED = "NEXUS_NATIVE_ACCEPTANCE_OK"
work = Path(tempfile.mkdtemp(prefix="nexus-native-acc-"))
data = work / "data"
env = dict(os.environ, NEXUS_HOME=str(data))
results = []


def check(name, ok, detail=""):
    results.append({"check": name, "ok": bool(ok), "detail": str(detail)[:400]})
    print(("PASS " if ok else "FAIL ") + name, str(detail)[:220], flush=True)


def git(cwd, *a):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.email=t@e.invalid", "-c", "user.name=t", *a],
                          capture_output=True, text=True, check=True).stdout


repo = work / "Native Acceptance"
repo.mkdir()
(repo / "README.md").write_text("# Disposable acceptance repository\n")
(repo / "check_acceptance.py").write_text(
    "import sys\nfrom pathlib import Path\n"
    "p = Path('acceptance-test.txt')\n"
    "if not p.is_file():\n    print('FAIL: acceptance-test.txt missing'); sys.exit(1)\n"
    "t = p.read_text(encoding='utf-8')\n"
    "if t.rstrip('\\r\\n') != 'NEXUS_NATIVE_ACCEPTANCE_OK':\n    print('FAIL: wrong content %r' % t); sys.exit(1)\n"
    "print('OK: acceptance-test.txt content verified independently'); sys.exit(0)\n")
git(repo, "init", "-q"); git(repo, "add", "-A"); git(repo, "commit", "-qm", "base")
head_before = git(repo, "rev-parse", "HEAD").strip()
orig_hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in repo.iterdir() if p.is_file()}
claude_version = subprocess.run(["claude", "--version"], capture_output=True, text=True).stdout.strip()
check("real Claude Code CLI present", "Claude Code" in claude_version, claude_version)

with socket.socket() as s:
    s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
proc = subprocess.Popen([str(EXE), "--test-cdp-port", str(port)], env=env)
pw = sync_playwright().start()
try:
    browser = None
    for _ in range(60):
        try:
            browser = pw.chromium.connect_over_cdp("http://127.0.0.1:%d" % port, timeout=5000)
            if browser.contexts and browser.contexts[0].pages:
                break
        except Exception:
            time.sleep(0.5)
    page = browser.contexts[0].pages[0]
    page.on("dialog", lambda d: d.accept())
    page.wait_for_selector("#connectionIndicator:has-text('LOCAL AUTHENTICATED')", timeout=40000)

    page.click("[data-page=projects]"); page.click("#newProjectButton")
    page.fill("#regName", "Native Acceptance"); page.fill("#regPath", str(repo)); page.dispatch_event("#regPath", "change")
    page.wait_for_selector("#pathOk:has-text('verified')")
    page.fill("#regTestsText", "python check_acceptance.py")
    page.click("#saveProject"); page.wait_for_selector("#projectEditor", state="hidden", timeout=15000)
    check("project registered through the UI with the independent acceptance test configured",
          json.loads((data / "projects.json").read_text())["projects"]["Native-Acceptance"]["tests"] == [["python", "check_acceptance.py"]])

    objective = ("Create a new file named acceptance-test.txt in the repository root containing exactly this text and nothing else: "
                 "NEXUS_NATIVE_ACCEPTANCE_OK . Create only that file. Do not modify, rename or delete any existing file. "
                 "Do not install dependencies. Do not run git commit, push, merge or deploy.")
    page.click("[data-page=command]"); page.fill("#missionObjective", objective); page.click("#queueButton")
    page.wait_for_selector("#selectedTaskState:has-text('AWAITING APPROVAL')", timeout=15000)
    check("mission queued but NOT started before owner approval", not (data / "worktrees").exists() or not any((data / "worktrees").iterdir()))
    page.select_option("#roundLimit", "1"); page.click("#approveTaskButton")
    page.wait_for_selector("#selectedTaskState:has-text('APPROVED')", timeout=15000)
    check("approved but still not executed", not (data / "reports").exists() or not any((data / "reports").rglob("round-*.json")))
    page.click("#runTaskButton")
    t0 = time.time(); seen_running = False
    while time.time() - t0 < 600:
        st = page.inner_text("#selectedTaskState")
        seen_running |= "RUNNING" in st
        if "AWAITING REVIEW" in st or "FAILED" in st:
            break
        time.sleep(3); page.click("#refreshButton")
    check("real Claude run reached AWAITING REVIEW (not auto-completed)", "AWAITING REVIEW" in st, "%s after %.0fs, running seen=%s" % (st, time.time() - t0, seen_running))

    # ---- independent verification from disk
    report_path = next((data / "reports").rglob("round-1.json"))
    snap = json.loads(report_path.read_text()); ev = snap["evidence"]
    worktree = next((data / "worktrees").glob("Native-Acceptance-*"))
    target = worktree / "acceptance-test.txt"
    check("file exists in the isolated worktree", target.is_file(), target)
    raw = target.read_bytes()
    check("file content is exactly NEXUS_NATIVE_ACCEPTANCE_OK (optional trailing newline only)",
          raw.decode("utf-8").rstrip("\r\n") == EXPECTED, repr(raw))
    sha, size = hashlib.sha256(raw).hexdigest(), len(raw)
    added = ev["evidence"]["changes"]
    row = next((a for a in added["added"] if a["path"] == "acceptance-test.txt"), None)
    check("evidence lists acceptance-test.txt as ADDED", row is not None)
    check("evidence SHA-256 equals independently computed SHA-256", row and row["sha256"] == sha, "%s" % sha)
    check("evidence file size equals independently measured size", row and row["bytes"] == size, size)
    check("ONLY the requested file was created (no other added/modified/deleted/renamed)",
          [a["path"] for a in added["added"]] == ["acceptance-test.txt"] and not added["modified"] and not added["deleted"] and not added["renamed"], json.dumps({k: len(v) for k, v in added.items()}))
    check("existing files unchanged in worktree", all(hashlib.sha256((worktree / n).read_bytes()).hexdigest() == h for n, h in orig_hashes.items()))
    run = ev["engineer_run"]
    check("Claude executable identity recorded", run["executable"]["found"] and run["executable"]["path"].lower().endswith("claude.exe"), run["executable"]["path"])
    check("Claude version recorded and matches the CLI", run["executable"]["version"] == claude_version, run["executable"]["version"])
    check("Claude exit code recorded as 0", run["exit_code"] == 0 and not run["timed_out"], run["exit_code"])
    check("Claude execution duration recorded", run["duration_seconds"] and run["duration_seconds"] > 0.5, run["duration_seconds"])
    t = ev["tests"][0]
    check("independent acceptance test executed and passed", t["argv"] == ["python", "check_acceptance.py"] and t["code"] == 0 and "verified independently" in t["output"], t["output"].strip())
    check("original registered repository untouched (no file, same HEAD, clean)",
          not (repo / "acceptance-test.txt").exists() and git(repo, "rev-parse", "HEAD").strip() == head_before and git(repo, "status", "--porcelain").strip() == "")
    check("no commit made in the worktree branch beyond base", git(worktree, "rev-list", "--count", "HEAD").strip() == "1")

    # ---- evidence report in the UI
    page.click("[data-page=inspection]"); page.wait_for_selector("#evidenceBody .evidence-section", timeout=20000)
    vis, full = page.inner_text("#evidenceBody"), page.text_content("#evidenceBody")
    check("UI evidence shows the new file, its SHA-256 and size", "acceptance-test.txt" in vis and sha in full and ("%d B" % size) in vis, "")
    check("UI shows Claude identity/version/exit code", "claude.exe" in full.lower() and claude_version in full)
    check("UI shows independent test PASSED", "python check_acceptance.py" in vis and "PASSED" in vis)
    check("UI marks browser/API inspection NOT REQUESTED", "NOT REQUESTED" in vis)
    page.screenshot(path=str(PRIVATE / "native-acceptance-evidence.png"), full_page=True)
    shutil.copy(report_path, OUT / "native-acceptance-round-1.json")
    (OUT / "native-acceptance-evidence.txt").write_text(full, encoding="utf-8")

    # ---- owner acceptance required to complete
    page.click("[data-page=command]"); page.click("#refreshButton")
    check("mission NOT complete before owner acceptance", "AWAITING REVIEW" in page.inner_text("#selectedTaskState") and page.is_enabled("#acceptTaskButton"))
    page.click("#acceptTaskButton"); page.wait_for_selector("#selectedTaskState:has-text('ACCEPTED')", timeout=15000)
    check("owner acceptance recorded", True)
    check("acceptance merged/pushed nothing", not (repo / "acceptance-test.txt").exists() and git(repo, "rev-parse", "HEAD").strip() == head_before)
    import sqlite3
    db = sqlite3.connect(data / "supervisor.sqlite3")
    events = [r[0] + ": " + r[1] for r in db.execute("select kind,message from events order by id")]
    db.close()
    check("task history records approval, run and acceptance", any("approved" in e for e in events) and any("accepted" in e for e in events), events[-4:])
    (OUT / "native-acceptance-events.txt").write_text("\n".join(events), encoding="utf-8")
finally:
    pw.stop()
    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T"], capture_output=True)
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
Path(sys.argv[1]).write_text(json.dumps({"work": str(work), "results": results}, indent=2))
failed = [r for r in results if not r["ok"]]
print("%d checks, %d failed" % (len(results), len(failed)))
sys.exit(1 if failed else 0)
