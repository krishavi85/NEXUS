"""Drives the REAL Windows folder-selection dialog opened by NEXUS' Browse button.
Launches the packaged exe, clicks Browse… in the real window, finds the native dialog,
types a disposable repo path with SendKeys and confirms; then asserts the UI shows the
validated Git root. Also checks Cancel leaves the form unchanged. Usage: <out.json>"""
import ctypes
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
EXE = ROOT / "build" / "dist" / "NEXUS" / "NEXUS.exe"
work = Path(tempfile.mkdtemp(prefix="nexus-dlg-"))
results = []
user32 = ctypes.windll.user32


def check(name, ok, detail=""):
    results.append({"check": name, "ok": bool(ok), "detail": str(detail)[:300]})
    print(("PASS " if ok else "FAIL ") + name, str(detail)[:200], flush=True)


def windows_of(pid):
    found = []
    cb = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(hwnd, _):
        p = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid and user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, buf, 256)
            cls = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(hwnd, cls, 128)
            found.append((hwnd, buf.value, cls.value))
        return True
    user32.EnumWindows(cb(each), 0)
    return found


def dialogs(pid):
    return [w for w in windows_of(pid) if w[2] == "#32770"]


def wait_dialog(pid, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        d = dialogs(pid)
        if d:
            return d[0]
        time.sleep(0.4)
    return None


repo = work / "Dialog Repo"
repo.mkdir()
(repo / "a.txt").write_text("x")
for a in (["init", "-q"], ["add", "-A"], ["-c", "user.email=t@e.invalid", "-c", "user.name=t", "commit", "-qm", "c"]):
    subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)

with socket.socket() as s:
    s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
proc = subprocess.Popen([str(EXE), "--data-dir", str(work / "data"), "--test-cdp-port", str(port)])
try:
    pw = sync_playwright().start()
    browser = None
    for _ in range(60):
        try:
            browser = pw.chromium.connect_over_cdp("http://127.0.0.1:%d" % port, timeout=5000)
            if browser.contexts and browser.contexts[0].pages:
                break
        except Exception:
            time.sleep(0.5)
    page = browser.contexts[0].pages[0]
    page.wait_for_selector("#connectionIndicator:has-text('LOCAL AUTHENTICATED')", timeout=40000)
    page.click("[data-page=projects]"); page.click("#newProjectButton")
    # --- Cancel path
    page.click("#browseFolder")
    d = wait_dialog(proc.pid)
    check("native folder dialog opened by Browse…", d is not None, d)
    if d:
        user32.PostMessageW(d[0], 0x0010, 0, 0)  # WM_CLOSE = Cancel
        time.sleep(1.5)
        check("cancel leaves path empty", page.input_value("#regPath") == "")
        check("dialog closed after cancel", not dialogs(proc.pid))
    # --- Select path
    page.click("#browseFolder")
    if os.environ.get("NEXUS_DUMP_UIA"):
        d0 = wait_dialog(proc.pid)
        dump = r"""
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$dlg=[System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]%d)
$all=$dlg.FindAll([System.Windows.Automation.TreeScope]::Descendants,[System.Windows.Automation.Condition]::TrueCondition)
foreach($e in $all){ $t=$e.Current.ControlType.ProgrammaticName; if($t -match 'Edit|ComboBox|Button|Text' -and $e.Current.AutomationId -notmatch 'System\.|DropDown') { '{0}|{1}|{2}|{3}' -f $e.Current.ControlType.ProgrammaticName,$e.Current.Name,$e.Current.AutomationId,$e.Current.ClassName } }
""" % d0[0]
        print(subprocess.run(["powershell","-NoProfile","-Command",dump],capture_output=True,text=True).stdout[:3000])
    d = wait_dialog(proc.pid)
    check("dialog opened again", d is not None, d)
    if d:
        hwnd = d[0]
        edit = user32.GetDlgItem(hwnd, 1152)
        inner = user32.FindWindowExW(edit, None, "Edit", None) if edit else 0
        target = inner or edit
        ok_btn = user32.GetDlgItem(hwnd, 1)
        check("dialog exposes folder box (id 1152) and OK (id 1)", bool(target) and bool(ok_btn), (edit, inner, ok_btn))
        if target and ok_btn:
            user32.SendMessageW(target, 0x000C, 0, str(repo))  # WM_SETTEXT
            time.sleep(0.5)
            user32.SendMessageW(ok_btn, 0x00F5, 0, 0)  # BM_CLICK
        time.sleep(3)
        value = page.input_value("#regPath")
        check("selected folder populated the form", Path(value).resolve() == repo.resolve() if value else False, value)
        try:
            page.wait_for_selector("#pathOk:has-text('verified')", timeout=10000)
            check("selection validated as Git repository root", True)
        except Exception:
            check("selection validated as Git repository root", False, page.inner_text("#err-path"))
        check("project name suggested from folder", page.input_value("#regName") == "Dialog Repo", page.input_value("#regName"))
    pw.stop()
finally:
    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
Path(sys.argv[1]).write_text(json.dumps({"results": results}, indent=2))
failed = [r for r in results if not r["ok"]]
print("%d checks, %d failed" % (len(results), len(failed)))
sys.exit(1 if failed else 0)
