"""Real desktop-window checks: launches NEXUS (source or packaged exe), drives its
actual WebView2 window over CDP, verifies guards, single instance, window-state
persistence and clean shutdown. Usage: acceptance_desktop.py <out.json> <cmd...>
(cmd is the argv that starts NEXUS, e.g. NEXUS.exe or python nexus_desktop.py)."""
import ctypes
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

out_file, cmd = Path(sys.argv[1]), sys.argv[2:]
home = Path(tempfile.mkdtemp(prefix="nexus-desktop-acc-"))
results = []


def check(name, ok, detail=""):
    results.append({"check": name, "ok": bool(ok), "detail": str(detail)})
    print(("PASS " if ok else "FAIL ") + name, detail)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def descendants(pid):
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
        "Get-CimInstance Win32_Process | Where-Object {$_.ParentProcessId -eq %d} | "
        "Select-Object -ExpandProperty ProcessId" % pid], capture_output=True, text=True).stdout
    return [int(x) for x in out.split() if x.isdigit()]


def alive(pid):
    out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
                         capture_output=True, text=True).stdout
    return str(pid) in out


port = free_port()
argv = cmd + ["--data-dir", str(home), "--test-cdp-port", str(port)]
proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
try:
    with sync_playwright() as pw:
        browser = None
        for _ in range(40):
            try:
                browser = pw.chromium.connect_over_cdp("http://127.0.0.1:%d" % port, timeout=5000)
                if browser.contexts and browser.contexts[0].pages:
                    break
            except Exception:
                time.sleep(0.5)
        check("desktop window reachable via WebView2 CDP", browser is not None)
        page = browser.contexts[0].pages[0]
        page.wait_for_selector("#connectionIndicator:has-text('LOCAL AUTHENTICATED')", timeout=30000)
        check("NEXUS UI authenticated inside embedded WebView2", True, page.url.split("#")[0])
        check("window title", page.title().startswith("NEXUS"), page.title())
        check("loopback origin", page.url.startswith("http://127.0.0.1:"), page.url.split("#")[0])
        check("version shown in window", "V1.0.0" in page.inner_text(".brand-caption"))
        ua = page.evaluate("() => navigator.userAgent")
        check("running in Edge WebView2 (Edg/)", "Edg/" in ua, ua[-40:])
        # Navigation guard: try leaving the loopback origin.
        origin = page.url.split("/#")[0].rstrip("/")
        for target in ("http://example.invalid/", "http://127.0.0.1:9/", "https://example.com/"):
            try:
                page.evaluate("t => { window.location.href = t; }", target)
            except Exception:
                pass
            time.sleep(1.5)
            check("navigation blocked: " + target, page.url.startswith(origin), page.url.split("#")[0])
        # New-window attempt must not spawn a window/page.
        before = len(browser.contexts[0].pages)
        try:
            page.evaluate("() => window.open('http://example.invalid/', '_blank')")
        except Exception:
            pass
        time.sleep(1.5)
        check("window.open blocked", len(browser.contexts[0].pages) == before)
        bridge = page.evaluate("""() => ({
            apiKeys: Object.keys((window.pywebview && window.pywebview.api) || {}),
            postMessage: !!(window.chrome && window.chrome.webview && window.chrome.webview.postMessage)})""")
        check("no Python functions exposed to page (js_api empty)", bridge["apiKeys"] == [], bridge)
        # Informational (documented limitation, not a pass/fail claim):
        results.append({"check": "INFO web-message channel present (pywebview confirm/alert transport)",
                        "ok": True, "detail": "postMessage=%s; only window-move/messagebox/console reachable with empty js_api" % bridge["postMessage"]})
        # Single instance
        second = subprocess.run(cmd + ["--data-dir", str(home), "--self-test"],
                                capture_output=True, text=True, timeout=60)
        check("second instance refused (exit 3)", second.returncode == 3, second.returncode)
        # Resize then close through the real window message, then verify state saved.
        pid = proc.pid
        kids_before = descendants(pid)
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, "NEXUS")
        check("top-level window titled NEXUS found", bool(hwnd))
        user32.MoveWindow(hwnd, 120, 90, 1100, 720, True)
        time.sleep(1)
        user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
        try:
            proc.wait(timeout=30)
            check("process exits after window close", True, "exit %s" % proc.returncode)
        except subprocess.TimeoutExpired:
            check("process exits after window close", False, "still running")
    time.sleep(1)
    state_file = home / "window-state.json"
    st = json.loads(state_file.read_text()) if state_file.exists() else {}
    check("window state persisted", st.get("width", 0) > 0, st)
    check("no orphan process left", not alive(proc.pid))
    leftovers = [p for p in kids_before if alive(p)]
    check("no orphaned child processes (msedgewebview2 etc.)", not leftovers, leftovers)
    log = (home / "logs" / "nexus-desktop.log").read_text(errors="replace")
    check("log contains no session token", "token=" not in log)
    check("navigation guard logged", "navigation guard installed" in log)
    check("clean-stop logged", "NEXUS stopped cleanly" in log)
finally:
    if proc.poll() is None:
        proc.kill()
out_file.write_text(json.dumps({"home": str(home), "argv": argv, "results": results}, indent=2))
failed = [r for r in results if not r["ok"]]
print("%d checks, %d failed" % (len(results), len(failed)))
sys.exit(1 if failed else 0)
