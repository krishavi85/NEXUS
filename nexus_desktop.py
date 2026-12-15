"""NEXUS Windows desktop application: Python backend + embedded WebView2 window.

* The approved NEXUS interface is served by the existing authenticated
  loopback server (127.0.0.1, dynamic port, per-launch bearer token).
* No JavaScript-to-Python bridge (js_api) is exposed. pywebview's built-in
  message channel stays enabled (it carries confirm()/alert()); with no js_api
  it can only move the window, show a native message box or print to the
  console. The one native action reachable by the page is the authenticated,
  owner-intent HTTP route that opens the Windows folder picker.
* Navigation away from the loopback origin and new windows are cancelled.
* An external browser is available ONLY with the explicit --browser flag.
"""
import argparse
import ctypes
import hashlib
import json
import logging
import os
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

APP_TITLE = "NEXUS"
ASSETS_DIR = Path(__file__).resolve().parent / "nexus"
ASSET_FILES = ("index.html", "nexus.css", "nexus-v08.css", "nexus.js")
MIN_SIZE = (960, 640)
DEFAULT_SIZE = (1366, 880)
LOG = logging.getLogger("nexus.desktop")


# ----------------------------------------------------------------- helpers
def data_home():
    return Path(os.environ.get("NEXUS_HOME") or
                Path.home() / ".claude-chatgpt-bridge")


def setup_logging(home):
    """Local diagnostic log. Never logs the session token or task content."""
    logs = Path(home) / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(logs / "nexus-desktop.log", maxBytes=512_000,
                                  backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)s %(message)s"))
    LOG.setLevel(logging.INFO)
    LOG.addHandler(handler)
    return logs / "nexus-desktop.log"


def message_box(title, text):
    """Native error dialog that works before any window exists."""
    if os.name == "nt":
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)  # MB_ICONERROR
    else:
        print(title + ": " + text, file=sys.stderr)


def acquire_single_instance(home):
    """Named mutex scoped to the data directory. Returns handle, or None if
    another NEXUS already owns this data directory."""
    if os.name != "nt":
        return object()
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    name = "Local\\NEXUS-" + hashlib.sha1(
        str(Path(home).resolve()).lower().encode()).hexdigest()[:16]
    handle = kernel.CreateMutexW(None, False, name)
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return None
    return handle


APP_MUTEX = "NEXUS_APP_RUNNING_v1"  # fixed name: lets the installer detect NEXUS
_RUNNING_HANDLE = None


def announce_running():
    global _RUNNING_HANDLE
    if os.name == "nt":
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateMutexW.restype = ctypes.c_void_p
        _RUNNING_HANDLE = kernel.CreateMutexW(None, False, APP_MUTEX)


def focus_existing_window():
    if os.name != "nt":
        return False
    user32 = ctypes.windll.user32
    hwnd = user32.FindWindowW(None, APP_TITLE)
    if not hwnd:
        return False
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    return True


def kill_children_with_parent():
    """Place this process in a Job Object that kills every descendant when
    NEXUS exits for ANY reason (including a crash or Task Manager kill), so
    no orphaned Claude Code / test / launcher processes survive."""
    if os.name != "nt":
        return False
    from ctypes import wintypes

    class BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                    ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class IOC(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class EXT(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IOC),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = ctypes.c_void_p
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        return False
    info = EXT()
    info.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
    ok = kernel.SetInformationJobObject(
        ctypes.c_void_p(job), 9, ctypes.byref(info), ctypes.sizeof(info))
    if not ok:
        return False
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    ok = kernel.AssignProcessToJobObject(
        ctypes.c_void_p(job), ctypes.c_void_p(kernel.GetCurrentProcess()))
    return bool(ok)  # handle intentionally kept open for the process lifetime


def enable_high_dpi():
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor
    except (OSError, AttributeError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (OSError, AttributeError):
            pass


# ------------------------------------------------------------ window state
def load_window_state(home, screens):
    default = {"width": DEFAULT_SIZE[0], "height": DEFAULT_SIZE[1],
               "x": None, "y": None, "maximized": False}
    try:
        saved = json.loads((Path(home) / "window-state.json").read_text("utf-8"))
        w, h = int(saved["width"]), int(saved["height"])
        if not (MIN_SIZE[0] <= w <= 10000 and MIN_SIZE[1] <= h <= 10000):
            return default
        state = dict(default, width=w, height=h,
                     maximized=bool(saved.get("maximized", False)))
        x, y = saved.get("x"), saved.get("y")
        if isinstance(x, int) and isinstance(y, int):
            # Restore position only if the title bar is still on a real monitor.
            for s in screens:
                if s[0] - 50 <= x < s[0] + s[2] - 100 and s[1] <= y < s[1] + s[3] - 60:
                    state.update(x=x, y=y)
                    break
        return state
    except (OSError, ValueError, KeyError, TypeError, OverflowError, AttributeError):
        return default


def save_window_state(home, state):
    target = Path(home) / "window-state.json"
    temp = target.with_suffix(".tmp")
    temp.write_text(json.dumps(state), encoding="utf-8")
    os.replace(temp, target)


# -------------------------------------------------------------- navigation
def install_navigation_guard(window, allowed_origin):
    """Cancel navigation outside *allowed_origin*, new windows, devtools and
    default menus. Raises if the guard cannot be installed (fail closed)."""
    from System import Action  # pythonnet; marshals onto the WinForms UI thread
    blocked = []
    failure = []

    def install():
        try:
            core = window.native.webview.CoreWebView2
            settings = core.Settings
            settings.AreDevToolsEnabled = False
            settings.AreHostObjectsAllowed = False
            settings.AreBrowserAcceleratorKeysEnabled = False
            settings.AreDefaultContextMenusEnabled = False

            def on_navigation(sender, args):
                uri = str(args.Uri)
                if not (uri == allowed_origin or uri.startswith(allowed_origin + "/")):
                    args.Cancel = True
                    blocked.append(uri.split("?")[0].split("#")[0][:120])
                    LOG.warning("blocked navigation to %s", uri.split("?")[0].split("#")[0][:120])

            def on_new_window(sender, args):
                args.Handled = True
                LOG.warning("blocked new window request")

            core.NavigationStarting += on_navigation
            core.NewWindowRequested += on_new_window
        except Exception as exc:  # reported to the caller below
            failure.append(exc)

    window.native.Invoke(Action(install))
    if failure:
        raise failure[0]
    return blocked


# --------------------------------------------------------------------- run
def verify_assets():
    """Fail with a clear error before opening a blank window if packaging lost the UI.
    (Ported from the v0.7 candidate.)"""
    missing = [name for name in ASSET_FILES
               if not (ASSETS_DIR / name).is_file() or (ASSETS_DIR / name).stat().st_size < 100]
    if missing:
        raise RuntimeError("Missing or truncated NEXUS frontend assets: " + ", ".join(missing))
    return True


def prerequisite_report():
    """Read-only check of WebView2, Git and Claude Code. Changes nothing, no network."""
    import supervisor_evidence as evidence
    from nexus_diagnostics import webview2_version
    from nexus_version import __version__
    wv = webview2_version()
    report = {"version": __version__, "windows": os.name == "nt",
              "webview2": {"found": wv is not None, "version": wv},
              "git": evidence.identify_executable("git"),
              "claude": evidence.identify_executable("claude"),
              "data_folder": str(data_home())}
    report["desktop_ready"] = bool(report["windows"] and report["webview2"]["found"])
    report["automation_ready"] = bool(report["desktop_ready"] and report["git"]["found"]
                                      and report["claude"]["found"])
    return report


def emit(result, output):
    """Print (when a console exists) and optionally write JSON evidence to a file."""
    text = json.dumps(result, indent=2)
    if output:
        Path(output).write_text(text, encoding="utf-8")
    if sys.stdout is not None:
        print(text)


def build_parser():
    p = argparse.ArgumentParser(prog="NEXUS", description="NEXUS desktop application")
    p.add_argument("--version", action="store_true")
    p.add_argument("--data-dir", help="use an isolated data directory")
    p.add_argument("--browser", action="store_true",
                   help="diagnostic fallback: open the default browser instead of the app window")
    p.add_argument("--backup", action="store_true", help="create a verified backup and exit")
    p.add_argument("--label", default="manual", help="label for --backup")
    p.add_argument("--list-backups", action="store_true")
    p.add_argument("--verify-backup", metavar="FOLDER")
    p.add_argument("--restore", metavar="FOLDER", help="restore a backup (needs --confirm)")
    p.add_argument("--confirm", metavar="PHRASE", help='exact phrase "RESTORE <backup-folder-name>"')
    p.add_argument("--integrity-check", action="store_true")
    p.add_argument("--verify-prerequisites", action="store_true",
                   help="report WebView2/Git/Claude Code availability; changes nothing")
    p.add_argument("--output", metavar="FILE", help="also write --self-test/--verify-prerequisites JSON here")
    p.add_argument("--test-cdp-port", type=int, help=argparse.SUPPRESS)
    p.add_argument("--sandbox-watch", nargs=2, metavar=("PID", "JOURNAL"), help=argparse.SUPPRESS)
    p.add_argument("--container-test", action="store_true",
                   help="run one small program inside the container and report whether it worked")
    p.add_argument("--self-test", action="store_true",
                   help="start backend, verify authenticated loopback, exit (no window)")
    return p


def run(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.output and not (args.self_test or args.verify_prerequisites or args.container_test):
        parser.error("--output requires --self-test, --verify-prerequisites or --container-test")
    if args.data_dir:
        os.environ["NEXUS_HOME"] = str(Path(args.data_dir).resolve())
    if args.sandbox_watch:                       # the container's cleanup watchdog: this app, started as a helper
        from nexus_sandbox import broker
        pid, journal = args.sandbox_watch
        if not (pid.isascii() and pid.isdigit()) or Path(journal).resolve().parent != broker.JOURNAL.resolve():
            return 2
        broker._watch(int(pid), journal)
        return 0
    if args.verify_prerequisites:
        report = prerequisite_report()
        emit(report, args.output)
        return 0 if report["desktop_ready"] else 1
    from nexus_version import __version__
    if args.version:
        from nexus_version import full_version
        print("NEXUS " + full_version())
        return 0
    home = data_home()
    home.mkdir(parents=True, exist_ok=True)
    log_path = setup_logging(home)
    if args.container_test:
        return container_test(args.output)
    if (args.backup or args.list_backups or args.verify_backup or args.restore
            or args.integrity_check):
        return maintenance(args, home)
    LOG.info("NEXUS %s starting (frozen=%s, pid=%d, home=%s)", __version__,
             bool(getattr(sys, "frozen", False)), os.getpid(), home)
    try:
        return _run(args, home, log_path, __version__)
    except Exception as exc:  # startup failure must be visible, not silent
        LOG.exception("fatal startup error")
        message_box("NEXUS could not start",
                    "%s: %s\n\nDiagnostic log:\n%s" % (type(exc).__name__, exc, log_path))
        return 2


def container_test(output):
    """Can this machine run a program inside the container, from this build? One small, real run."""
    import tempfile
    result = {"frozen": bool(getattr(sys, "frozen", False)), "ran": False,
              "note": "Shows that a Python program starts and is cleaned up inside the container. "
                      "It is not a test of isolation."}
    try:
        from nexus_sandbox import executor
        with tempfile.TemporaryDirectory(prefix="nexus-container-test-", ignore_cleanup_errors=True) as tree:
            (Path(tree) / "hello.py").write_text("print('inside the container')\n", encoding="utf-8")
            record = executor.execute(["python", "hello.py"], tree, ["hello.py"], timeout=120)
        result.update(status=record["status"], exit_code=record["exit_code"], output=record.get("stdout", "").strip(),
                      cleaned_up=record.get("cleaned_up"), limitation=record.get("limitation"),
                      ran=record["status"] == "completed" and record["exit_code"] == 0
                      and record.get("cleaned_up") is True and "inside the container" in record.get("stdout", ""))
    except Exception as exc:                        # the answer is the reason, never a guess
        result.update(error="%s: %s" % (type(exc).__name__, str(exc)[:400]))
    emit(result, output)
    return 0 if result["ran"] else 1


def maintenance(args, home):
    """Backup / verify / restore commands. Machine-readable JSON on stdout."""
    import nexus_backup as nb
    try:
        if args.backup:
            folder = nb.create_backup(home, label=args.label)
            report = nb.verify_backup(folder)
            print(json.dumps({"backup": str(folder), "verified": report["ok"],
                              "problems": report["problems"]}))
            return 0 if report["ok"] else 1
        if args.list_backups:
            print(json.dumps(nb.list_backups(home)))
            return 0
        if args.verify_backup:
            report = nb.verify_backup(args.verify_backup)
            print(json.dumps({"ok": report["ok"], "problems": report["problems"]}))
            return 0 if report["ok"] else 1
        if args.integrity_check:
            result = nb.database_report(home / nb.DB_NAME)                 if (home / nb.DB_NAME).exists() else {"integrity": "no database yet"}
            print(json.dumps(result))
            return 0 if result["integrity"] in ("ok", "no database yet") else 1
        if args.restore:
            result = nb.restore_backup(args.restore, home, args.confirm or "")
            print(json.dumps(result))
            return 0
    except nb.BackupError as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}))
        LOG.error("maintenance refused: %s", exc)
        return 4
    return 0


def _run(args, home, log_path, version):
    instance = acquire_single_instance(home)
    if instance is None:
        LOG.info("another NEXUS instance owns %s", home)
        if not args.self_test:
            focus_existing_window()
            message_box("NEXUS is already running",
                        "NEXUS is already open for this data folder. "
                        "The existing window was brought to the front.")
        return 3
    announce_running()
    enable_high_dpi()
    jobbed = kill_children_with_parent()
    LOG.info("child-process job object: %s", "active" if jobbed else "UNAVAILABLE")

    from http.server import ThreadingHTTPServer
    from nexus_server import NexusController, make_handler
    controller = NexusController()
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(controller))
    server.daemon_threads = True
    controller.server = server
    note = controller.recover_interrupted()
    LOG.info("recovery: %s", controller.recovery_note)
    port = server.server_port
    origin = "http://127.0.0.1:%d" % port
    threading.Thread(target=server.serve_forever, name="nexus-http", daemon=True,
                     kwargs={"poll_interval": 0.3}).start()
    launch_url = origin + "/#token=" + controller.token
    LOG.info("backend listening on %s", origin)

    try:
        if args.self_test:
            return self_test(origin, controller, jobbed, version, args.output)
        if args.browser:
            import webbrowser
            webbrowser.open(launch_url)
            LOG.info("diagnostic browser fallback in use")
            print("NEXUS (browser diagnostic mode) running on", origin,
                  "- press Ctrl+C to stop")
            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                pass
            return 0
        return run_window(controller, server, home, origin, launch_url,
                          args.test_cdp_port)
    finally:
        with controller.lock:
            controller.stopping = True
        server.shutdown()
        server.server_close()
        controller.stop()
        LOG.info("NEXUS stopped cleanly")


def self_test(origin, controller, jobbed, version, output=None):
    import urllib.request
    verify_assets()
    req = urllib.request.Request(origin + "/api/state",
                                 headers={"X-Nexus-Token": controller.token})
    with urllib.request.urlopen(req, timeout=5) as resp:
        state = json.loads(resp.read())
    anon = None
    try:
        urllib.request.urlopen(origin + "/api/state", timeout=5)
    except Exception as exc:  # 403 expected
        anon = getattr(exc, "code", type(exc).__name__)
    result = {"version": state.get("version"), "expected_version": version,
              "authenticated_ok": True, "unauthenticated_status": anon,
              "job_object": jobbed, "frozen": bool(getattr(sys, "frozen", False)),
              "home": str(data_home())}
    result["assets_verified"] = True
    emit(result, output)
    return 0 if (state.get("version") == version and anon == 403) else 1


def run_window(controller, server, home, origin, launch_url, cdp_port=None):
    from nexus_diagnostics import webview2_version
    if webview2_version() is None:
        raise RuntimeError(
            "The Microsoft Edge WebView2 Runtime is not installed. Install the "
            "Evergreen runtime from Microsoft, or start NEXUS with --browser "
            "for a diagnostic fallback.")
    verify_assets()
    import webview
    webview.settings["ALLOW_FILE_URLS"] = False
    webview.settings["REMOTE_DEBUGGING_PORT"] = None
    webview.settings["ALLOW_DOWNLOADS"] = True
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = False
    webview.settings["SHOW_DEFAULT_MENUS"] = False
    if cdp_port and not 1024 <= int(cdp_port) <= 65535:
        raise RuntimeError("--test-cdp-port must be 1024-65535")
    if cdp_port:  # diagnostic/test only; loopback, off unless explicitly requested
        webview.settings["REMOTE_DEBUGGING_PORT"] = int(cdp_port)
        LOG.warning("remote debugging port %d enabled by --test-cdp-port", cdp_port)
    screens = [(s.x, s.y, s.width, s.height) for s in webview.screens]
    saved = load_window_state(home, screens)
    # Open on a blank page, install the restrictions, THEN navigate to NEXUS, so
    # the web-message channel and navigation limits apply from the first byte.
    window = webview.create_window(
        APP_TITLE, html="<!doctype html><body style='background:#060b14'></body>",
        width=saved["width"], height=saved["height"],
        x=saved["x"], y=saved["y"], min_size=MIN_SIZE, maximized=saved["maximized"],
        background_color="#060b14", text_select=True)
    # Owner-intent route: native Windows folder picker for project registration.
    def pick_folder():
        chosen = window.create_file_dialog(webview.FOLDER_DIALOG)
        return chosen[0] if chosen else None
    controller.folder_picker = pick_folder
    state = {"guard": False}
    blocked = []

    def on_loaded():
        if not state["guard"]:
            try:
                blocked.extend(install_navigation_guard(window, origin) or [])
                state["guard"] = True
                LOG.info("navigation guard installed")
                window.load_url(launch_url)
            except Exception:
                # Fail closed: never run an unrestricted embedded browser.
                LOG.exception("navigation guard could not be installed; closing")
                message_box("NEXUS security check failed",
                            "The embedded browser could not be restricted. "
                            "NEXUS will close. See the diagnostic log.")
                window.destroy()

    def on_closing():
        worker = controller.worker
        if (worker is not None and worker.is_alive()) or controller.delivery_lock.locked():
            if not window.create_confirmation_dialog(
                    "Task still running",
                    "An approved Claude Code task is still running. NEXUS will "
                    "finish it safely before exiting and accept no new work. "
                    "Close NEXUS now?"):
                return False
            window.hide()
        try:
            maximized = bool(getattr(window.native, "WindowState", 0) == 2) \
                if hasattr(window, "native") else False
            if maximized:
                prior = load_window_state(home, screens)
                save_window_state(home, {**prior, "maximized": True})
            else:
                save_window_state(home, {"x": int(window.x), "y": int(window.y),
                                         "width": int(window.width),
                                         "height": int(window.height),
                                         "maximized": False})
        except Exception:
            LOG.exception("could not save window state")
        return True

    window.events.loaded += on_loaded
    window.events.closing += on_closing
    LOG.info("opening WebView2 window")
    # private_mode: no WebView2 profile (cookies/cache/storage) is written to disk.
    webview.start(gui="edgechromium", private_mode=True, debug=False)
    if not state["guard"]:
        LOG.error("window closed before navigation guard was installed")
    return 0


if __name__ == "__main__":
    sys.exit(run())
