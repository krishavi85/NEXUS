"""Serve the real NEXUS web interface on a fixed port for development and the Browser pane.

Usage: dev_server.py [port]   (default 8780)

It uses an isolated, temporary data folder, so your real projects, missions and settings are neither read nor
changed. Nothing is stubbed: the controller, the Supervisor page and the container are the real ones, and the
real Codex and Claude Code run if you start a mission. The launch URL (with this run's token) is printed and
written to dev-url.txt in the temporary folder; do not share it.
"""
import os
import sys
import tempfile
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
base = Path(tempfile.mkdtemp(prefix="nexus-dev-"))
os.environ["NEXUS_HOME"] = str(base / "home")
sys.path.insert(0, str(ROOT))
from nexus_server import NexusController, make_handler                       # noqa: E402

home = base / "home"
controller = NexusController(registry=home / "projects.json", database=home / "supervisor.sqlite3",
                             reports=home / "reports", tree_base=home / "worktrees")
port = int(sys.argv[1]) if len(sys.argv) > 1 else 8780
server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(controller))
server.daemon_threads = True
controller.server = server
url = "http://127.0.0.1:%d/#token=%s" % (server.server_port, controller.token)
(base / "dev-url.txt").write_text(url, encoding="utf-8")
print("NEXUS dev server on http://127.0.0.1:%d/ (isolated data in %s)" % (server.server_port, base), flush=True)
print("Launch URL file:", base / "dev-url.txt", flush=True)
try:
    server.serve_forever(poll_interval=0.3)
except KeyboardInterrupt:
    pass
finally:
    server.server_close()
    controller.stop()
