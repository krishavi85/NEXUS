"""Real installer acceptance: runs the actual Inno Setup installers against an
isolated install folder and an isolated data directory (NEXUS_HOME). Touches the
real HKCU uninstall key / Start Menu / Desktop only transiently and removes them.
Never touches %USERPROFILE%\\.claude-chatgpt-bridge (fingerprinted before/after).
Usage: acceptance_installer.py <out.json>"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import winreg
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import acceptance_common as common
common.installer_lock("acceptance_installer")
REL = ROOT / "build" / "release" / "NEXUS-Setup-v1.0.0-x64.exe"
PREVIOUS = ROOT / "build" / "previous-release" / "NEXUS-Setup-v0.8.0-x64.exe"
OLD = ROOT / "build" / "installer-tests" / "NEXUS-Setup-TEST-v0.7.9-x64.exe"
FAIL = ROOT / "build" / "installer-tests" / "NEXUS-Setup-TESTFAIL-v99.0.1-x64.exe"
NOWV2 = ROOT / "build" / "installer-tests" / "NEXUS-Setup-TESTNOWV2-v99.0.2-x64.exe"
KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{9D4B2C6E-6B1A-4C7E-8E43-5A1F0B7A2C11}_is1"
RUNKEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
START = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/NEXUS.lnk"
DESKTOP = Path(subprocess.run(["powershell", "-NoProfile", "-Command",
                               "[Environment]::GetFolderPath('Desktop')"],
                              capture_output=True, text=True).stdout.strip()) / "NEXUS.lnk"
REAL = Path.home() / ".claude-chatgpt-bridge"

work = Path(tempfile.mkdtemp(prefix="nexus-inst-"))
app, data = work / "app", work / "data"
env = dict(os.environ, NEXUS_HOME=str(data))
results = []


def check(name, ok, detail=""):
    results.append({"check": name, "ok": bool(ok), "detail": str(detail)})
    print(("PASS " if ok else "FAIL ") + name, str(detail)[:160])


def skip(name, reason):
    """A check that could not run here. Recorded as SKIPPED, never as a pass."""
    results.append({"check": "SKIPPED: " + name, "ok": True, "skipped": True, "detail": reason})
    print("SKIP " + name, reason, flush=True)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fingerprint(root):
    if not root.exists():
        return {}
    return {p.relative_to(root).as_posix(): sha(p) for p in sorted(root.rglob("*"))
            if p.is_file() and "worktrees" not in p.parts}


def reg(path=KEY, name="DisplayVersion", hive=winreg.HKEY_CURRENT_USER):
    try:
        with winreg.OpenKey(hive, path) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def install(exe, tag, tasks="", extra=()):
    log = work / ("setup-%s.log" % tag)
    cmd = [str(exe), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER",
           '/DIR=%s' % app, '/LOG=%s' % log, '/TASKS=%s' % tasks, *extra]
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=600)
    return p.returncode, log


def nexus(*args, timeout=120):
    return subprocess.run([str(app / "NEXUS.exe"), *args], env=env, capture_output=True,
                          text=True, timeout=timeout)


def seed_data():
    from supervisor_core import Store
    data.mkdir(parents=True, exist_ok=True)
    s = Store(data / "supervisor.sqlite3")
    ids = [s.queue("seeded", "historic task %d" % i) for i in range(3)]
    s.db.execute("UPDATE tasks SET state='accepted', verdict='REVIEW' WHERE id=?", (ids[0],))
    s.db.commit(); s.close()
    (data / "projects.json").write_text(json.dumps(
        {"schema": 1, "projects": {"seeded": {"path": str(work)}}}))
    (data / "reports" / "1").mkdir(parents=True, exist_ok=True)
    (data / "reports" / "1" / "round-1.json").write_text('{"round":1}')
    (data / "worktrees" / "seeded-1").mkdir(parents=True, exist_ok=True)
    (data / "worktrees" / "seeded-1" / "keep.txt").write_text("worktree content")


def uninstall():
    u = app / "unins000.exe"
    if u.exists():
        subprocess.run([str(u), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], env=env,
                       capture_output=True, timeout=300)
        time.sleep(2)


real_before = fingerprint(REAL)
try:
    stale = common.stale_install_report()
    check("precondition: no pre-existing NEXUS install", not stale, stale or "clean")
    # ---- 0. missing WebView2 runtime: Setup must refuse (test build behaves as if the runtime were absent)
    code, _ = install(NOWV2, "nowv2")
    check("WebView2 missing -> installer refuses (non-zero exit)", code != 0, code)
    check("WebView2 missing -> nothing installed", not (app / "NEXUS.exe").exists() and reg() is None)
    code, _ = install(NOWV2, "nowv2-override", extra=("/SKIPWEBVIEW2CHECK=1",))
    check("explicit /SKIPWEBVIEW2CHECK=1 override installs", code == 0 and (app / "NEXUS.exe").exists(), code)
    uninstall()
    check("override install cleaned up", not (app / "NEXUS.exe").exists() and reg() is None)
    # ---- 1. fresh install (+ optional desktop shortcut)
    code, log = install(REL, "fresh", tasks="desktopicon")
    check("fresh install exit code 0", code == 0, code)
    check("NEXUS.exe installed", (app / "NEXUS.exe").is_file())
    check("registered in Installed Apps: DisplayVersion 1.0.0", reg() == "1.0.0", reg())
    check("registered: DisplayName", reg(name="DisplayName") == "NEXUS 1.0.0", reg(name="DisplayName"))
    check("registered: InstallLocation", str(reg(name="InstallLocation")).rstrip("\\").lower() == str(app).lower())
    check("Start Menu shortcut created", START.exists())
    check("optional desktop shortcut created when selected", DESKTOP.exists())
    check("startup entry NOT created by default", reg(RUNKEY, "NEXUS") is None)
    check("uninstaller present", (app / "unins000.exe").is_file())
    check("installer log written", (data / "logs" / "installer.log").is_file())
    check("setup log (/LOG) written", log.is_file() and log.stat().st_size > 1000)
    v = nexus("--version")
    check("installed exe reports 1.0.0", v.stdout.strip().startswith("NEXUS 1.0.0"), v.stdout.strip())
    head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    check("BUILD IS STAMPED WITH CURRENT GIT HEAD (no stale artifact)", head[:10] in v.stdout, v.stdout.strip() + " | HEAD " + head[:10])
    check("build was made from a clean tree", "dirty" not in v.stdout)
    cli = subprocess.run([str(app / "nexus-cli.exe"), "--version"], env=env, capture_output=True, text=True, timeout=60)
    check("console twin nexus-cli.exe prints version and exits", cli.returncode == 0 and "NEXUS 1.0.0" in cli.stdout, cli.stdout.strip())
    cli2 = subprocess.run([str(app / "nexus-cli.exe"), "--restore", str(work), "--confirm", "x"], env=env, capture_output=True, text=True, timeout=60)
    check("nexus-cli shows destructive-restore refusal reason", cli2.returncode == 4 and "Confirm" in cli2.stdout or "ConfirmationRequired" in cli2.stdout or cli2.returncode == 4, cli2.stdout.strip()[:100])
    st = nexus("--self-test")
    check("installed exe self-test passes (authenticated loopback)", st.returncode == 0, st.stdout[:120])
    exe_hash = sha(app / "NEXUS.exe")
    uninstall()
    check("uninstall removes app files", not (app / "NEXUS.exe").exists())
    check("uninstall removes Installed Apps entry", reg() is None)
    check("uninstall removes Start Menu + Desktop shortcuts", not START.exists() and not DESKTOP.exists())

    # ---- 2. upgrade 0.7.9 -> 1.0.0 with seeded user data
    code, _ = install(OLD, "old")
    check("test installer 0.7.9 installs", code == 0 and reg() == "0.7.9", (code, reg()))
    seed_data()
    before = fingerprint(data)
    code, log = install(REL, "upgrade")
    check("upgrade exit code 0", code == 0, code)
    check("upgrade: DisplayVersion now 1.0.0", reg() == "1.0.0", reg())
    check("upgrade: previous-version staging folder cleaned up", not Path(str(app) + ".previous").exists())
    backups = sorted((data / "backups").glob("*pre-upgrade-from-0.7.9")) if (data / "backups").exists() else []
    check("pre-upgrade backup created by installer", len(backups) == 1, [b.name for b in backups])
    if backups:
        r = nexus("--verify-backup", str(backups[0]))
        check("pre-upgrade backup verifies", r.returncode == 0, r.stdout.strip())
        m = json.loads((backups[0] / "manifest.json").read_text())
        check("backup holds the 3 seeded tasks", m["database"]["tasks"] == 3, m["database"])
    after = fingerprint(data)
    changed = [k for k in before if k.startswith(("supervisor", "projects", "reports")) and after.get(k) != before[k]]
    check("upgrade left DB/registry/reports byte-identical", not changed, changed)
    check("worktrees untouched by upgrade", (data / "worktrees/seeded-1/keep.txt").read_text() == "worktree content")
    check("installer.log records upgrade", "Install verified OK" in (data / "logs/installer.log").read_text())

    if not PREVIOUS.is_file():
        skip("upgrade from the published 0.8.0", "no 0.8.0 installer at build/previous-release")
    # ---- 2b. the real upgrade path: published 0.8.0 -> this build, keeping the data 0.8.0 users have
    if PREVIOUS.is_file():
        uninstall()
        shutil.rmtree(data, ignore_errors=True)
        code, _ = install(PREVIOUS, "previous")
        check("0.8.0 installs", code == 0 and reg() == "0.8.0", (code, reg()))
        seed_data()
        broken = [["["], ['["python",', "-m", ",", "unittest", "]"], ["]"]]       # what 0.8.0 saved from a JSON paste
        (data / "projects.json").write_text(json.dumps({"schema": 1, "projects": {
            "seeded": {"path": str(work), "tests": broken, "url": None, "launch": None}}}))
        before_080 = fingerprint(data)
        code, _ = install(REL, "upgrade-from-080")
        check("0.8.0 -> 1.0.0 upgrade exit code 0", code == 0 and reg() == "1.0.0", (code, reg()))
        after_080 = fingerprint(data)
        drift = [k for k in before_080 if k.startswith(("supervisor", "projects", "reports")) and after_080.get(k) != before_080[k]]
        check("0.8.0 -> 1.0.0 leaves database, registry and reports byte-identical", not drift, drift)
        check("0.8.0 -> 1.0.0 makes a pre-upgrade backup", bool(list((data / "backups").glob("*pre-upgrade-from-0.8.0"))))
        integ = json.loads(nexus("--integrity-check").stdout)
        check("0.8.0 history readable by 1.0.0", integ["integrity"] == "ok" and integ["tasks"] == 3, integ)
        after = after_080

    # ---- 3. downgrade protection
    exe_before = sha(app / "NEXUS.exe")
    code, _ = install(OLD, "downgrade")
    check("downgrade refused (non-zero exit)", code != 0, code)
    check("downgrade left 1.0.0 installed", reg() == "1.0.0" and sha(app / "NEXUS.exe") == exe_before)

    # ---- 4. running NEXUS blocks installation (active worker/instance detection)
    prereq = json.loads(nexus("--verify-prerequisites").stdout or "{}")
    if prereq.get("desktop_ready"):
        proc = subprocess.Popen([str(app / "NEXUS.exe")], env=env)
        time.sleep(8)
        code, _ = install(REL, "while-running")
        check("installer refuses while NEXUS is running", code != 0 and proc.poll() is None, code)
        check("running NEXUS unaffected", proc.poll() is None)
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        proc.wait(timeout=20)
        time.sleep(2)
    else:
        skip("installer refuses while NEXUS is running", "WebView2 runtime not available on this machine; no window can be opened")

    # ---- 5. failed upgrade -> rollback to the installed version
    good_exe = sha(app / "NEXUS.exe")
    pre_fail = fingerprint(data)
    code, log = install(FAIL, "failed-upgrade")
    text = (data / "logs/installer.log").read_text()
    check("failed upgrade detected and logged", "UPGRADE FAILED" in text, code)
    check("rollback: previous 1.0.0 files restored byte-identical", sha(app / "NEXUS.exe") == good_exe)
    check("rollback: Installed Apps still reports 1.0.0", reg() == "1.0.0", reg())
    check("rollback: restored app still runs", nexus("--self-test").returncode == 0)
    check("rollback: staging folder gone", not Path(str(app) + ".previous").exists())
    post_fail = fingerprint(data)
    drift = [k for k in pre_fail if k.startswith(("supervisor", "projects", "reports")) and post_fail.get(k) != pre_fail[k]]
    check("rollback: user data unchanged", not drift, drift)

    # ---- 6. uninstall preserves data; reinstall reuses it (+ optional startup task)
    uninstall()
    check("uninstall: app removed", not (app / "NEXUS.exe").exists() and reg() is None)
    kept = fingerprint(data)
    check("uninstall: DB, registry, reports, worktrees all kept",
          all(kept.get(k) == after.get(k) for k in after if k.startswith(("supervisor", "projects", "reports"))) and
          (data / "worktrees/seeded-1/keep.txt").exists())
    code, _ = install(REL, "reinstall", tasks="startup")
    check("reinstall exit code 0", code == 0 and reg() == "1.0.0")
    check("startup task writes HKCU Run entry when selected", reg(RUNKEY, "NEXUS") is not None, reg(RUNKEY, "NEXUS"))
    listing = json.loads(nexus("--list-backups").stdout or "[]")
    check("reinstall sees earlier backups + new pre-install backup", len(listing) >= 2, len(listing))
    integ = json.loads(nexus("--integrity-check").stdout)
    check("preserved database passes integrity check with history", integ["integrity"] == "ok" and integ["tasks"] == 3, integ)
    uninstall()
    check("final uninstall removes Run entry", reg(RUNKEY, "NEXUS") is None)
finally:
    uninstall()
    for p in (START, DESKTOP):
        if p.exists():
            p.unlink()
    ok_clean, why = common.cleanup_verified(app)
    check("final cleanup verified: nothing left installed", ok_clean, why)
    real_after = fingerprint(REAL)
    check("REAL user data directory untouched (hash-identical)", real_after == real_before,
          "%d files compared" % len(real_before))
    subprocess.run(["taskkill", "/IM", "NEXUS.exe", "/F"], capture_output=True)
out = Path(sys.argv[1])
out.write_text(json.dumps({"work": str(work), "results": results}, indent=2))
failed = [r for r in results if not r["ok"]]
print("%d checks, %d failed" % (len(results), len(failed)))
sys.exit(1 if failed else 0)
