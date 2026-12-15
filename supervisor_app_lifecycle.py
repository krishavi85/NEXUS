"""Phase 1: owner-configured isolated web application lifecycle.

Security contract: no guessed shell commands, package installation or automatic
repository script execution. The owner supplies a fixed argv launch command and
an HTTP readiness route; the supervisor starts it inside the *task worktree*
only after task approval. The process group belongs to this one inspection and
is torn down even when a test/Claude call raises. Only one local process is
managed; external databases/backends are not started automatically.
"""
import contextlib
import json
import os
import signal
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from supervisor_core import local_url

RESERVED = {
    "bash", "bash.exe", "sh", "sh.exe", "cmd", "cmd.exe",
    "powershell", "powershell.exe", "pwsh", "pwsh.exe",
    "wscript", "wscript.exe", "cscript", "cscript.exe",
    "mshta", "mshta.exe", "curl", "curl.exe", "wget", "wget.exe",
    "pip", "pip.exe", "npm", "npm.exe", "npx", "npx.exe",
    "pnpm", "pnpm.exe", "yarn", "yarn.exe",
}
LIMIT = 8
SHUTDOWN_TIMEOUT = 5

def validate_launch(value):
    """Return normalized, explicit launch config or None; reject shells."""
    if value is None:
        return None
    if (not isinstance(value, dict) or
            set(value) != {"argv", "port_arg", "ready_path", "timeout"}):
        raise ValueError("Launch must supply argv, port_arg, ready_path and timeout")
    args, port_arg = value["argv"], value["port_arg"]
    if (not isinstance(args, list) or not 1 <= len(args) <= LIMIT or
            any(not isinstance(arg, str) or not arg or len(arg) > 300 or
                "\x00" in arg for arg in args)):
        raise ValueError("Launch argv must contain 1–8 explicit strings")
    executable = args[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
    if executable in RESERVED or executable.endswith((".bat", ".cmd", ".ps1", ".sh")):
        raise ValueError("Shell, package-manager and script launchers prohibited")
    if (not isinstance(port_arg, str) or
            port_arg not in ("--port", "-p", "")):
        raise ValueError("port_arg must be --port, -p or blank")
    ready = value["ready_path"]
    if (not isinstance(ready, str) or not ready.startswith("/") or
            ready.startswith("//") or len(ready) > 120 or
            "#" in ready or "?" in ready or "\\" in ready or
            ".." in ready or "\x00" in ready):
        raise ValueError("Invalid readiness path")
    timeout = value["timeout"]
    if isinstance(timeout, bool) or not isinstance(timeout, int) or not 2 <= timeout <= 90:
        raise ValueError("Readiness timeout must be 2–90 seconds")
    return {"argv": list(args), "port_arg": port_arg,
            "ready_path": ready, "timeout": timeout}


def detect_framework(root):
    """Passive, bounded detector. Does not execute or install dependencies."""
    root = Path(root).resolve(strict=True)
    found = []
    for name, hint in (("package.json", "node-js"),
                       ("vite.config.ts", "vite"),
                       ("vite.config.js", "vite"),
                       ("next.config.js", "nextjs"),
                       ("next.config.mjs", "nextjs"),
                       ("next.config.ts", "nextjs"),
                       ("pyproject.toml", "python"),
                       ("requirements.txt", "python"),
                       ("manage.py", "django"),
                       ("Cargo.toml", "rust"),
                       ("index.html", "static-html")):
        f = root / name
        if f.is_file() and not f.is_symlink() and f.stat().st_size < 250000:
            found.append(hint)
    package = root / "package.json"
    if package.is_file() and not package.is_symlink() and package.stat().st_size < 200000:
        try:
            data = json.loads(package.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                deps = dict(data.get("dependencies") or {})
                deps.update(dict(data.get("devDependencies") or {}))
                for name, label in (("react", "react"), ("next", "nextjs"),
                                    ("vite", "vite"), ("electron", "electron"),
                                    ("@angular/core", "angular"), ("vue", "vue")):
                    if name in deps:
                        found.append(label)
        except (ValueError, OSError, TypeError):
            pass
    return list(dict.fromkeys(found))


def free_port(host="127.0.0.1"):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return sock.getsockname()[1]


def readiness_check(url):
    """No proxies, no automatic redirects and no cross-origin requests."""
    local_url(url)
    class StrictNoRedirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None
    opener = build_opener(ProxyHandler({}), StrictNoRedirect())
    try:
        with opener.open(Request(url, headers={"User-Agent": "BridgeInspector/0.3"}),
                         timeout=1.5) as response:
            return 200 <= response.status < 400
    except (HTTPError, URLError, OSError, ValueError):
        return False


class ManagedApplication:
    """Launch and clean up only a process started by this supervisor."""
    def __init__(self, root, config):
        self.root = Path(root).resolve(strict=True)
        self.config = validate_launch(config)
        if self.config is None:
            raise ValueError("No approved launch config")
        self.process = None
        self.port = None
        self.url = None
        self._output = None
        self.last_output = ""
        self.last_exit_code = None

    def start(self):
        if self.process:
            raise RuntimeError("Application is already started")
        self.port = free_port()
        # No command is inferred from package.json scripts. These argv values
        # are user-authorized executable and flags, not AI-generated strings.
        args = list(self.config["argv"])
        if self.config["port_arg"]:
            args.extend([self.config["port_arg"], str(self.port)])
        else:
            args.append(str(self.port))
        from supervisor_evidence import scrubbed_env
        env = scrubbed_env()
        env.update(PORT=str(self.port), HOST="127.0.0.1",
                   BROWSER="none", BRIDGE_INSPECTION="1")
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        # Untrusted application output is kept local and bounded when read.
        # TemporaryFile avoids pipe-buffer deadlock from verbose web servers.
        self._output = tempfile.TemporaryFile(mode="w+b")
        self.process = subprocess.Popen(
            args, cwd=str(self.root), env=env,
            stdout=self._output, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, shell=False,
            creationflags=flags, start_new_session=os.name != "nt")
        self.url = "http://127.0.0.1:" + str(self.port) + self.config["ready_path"]
        deadline = time.monotonic() + self.config["timeout"]
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError("Application exited before readiness")
            if readiness_check(self.url):
                return self.url
            time.sleep(0.15)
        raise RuntimeError("Application did not become ready")

    def stop(self):
        child = self.process
        self.process = None
        try:
            if child is not None:
                if child.poll() is None:
                    if os.name == "nt":
                        # Only kill the exact PID launched by this inspector
                        # and descendants. Never kill by executable/port/name.
                        with contextlib.suppress(Exception):
                            subprocess.run(
                                ["taskkill", "/PID", str(child.pid), "/T", "/F"],
                                capture_output=True, timeout=SHUTDOWN_TIMEOUT,
                                stdin=subprocess.DEVNULL, shell=False)
                    else:
                        with contextlib.suppress(ProcessLookupError, PermissionError):
                            os.killpg(child.pid, signal.SIGTERM)
                    try:
                        child.wait(timeout=SHUTDOWN_TIMEOUT)
                    except subprocess.TimeoutExpired:
                        if os.name != "nt":
                            with contextlib.suppress(ProcessLookupError, PermissionError):
                                os.killpg(child.pid, signal.SIGKILL)
                        else:
                            with contextlib.suppress(Exception):
                                child.kill()
                        with contextlib.suppress(Exception):
                            child.wait(timeout=2)
                else:
                    with contextlib.suppress(Exception):
                        child.wait(timeout=1)
                self.last_exit_code = child.poll()
        finally:
            log = self._output
            self._output = None
            if log:
                try:
                    log.flush()
                    end = log.tell()
                    log.seek(max(0, end - 4000))
                    self.last_output = log.read(4000).decode(
                        "utf-8", errors="replace")
                except (OSError, ValueError):
                    self.last_output = "[application log unreadable]"
                finally:
                    log.close()

    def __enter__(self):
        try:
            self.start()
            return self
        except BaseException:
            self.stop()
            raise

    def __exit__(self, exc_type, exc, tb):
        self.stop()
