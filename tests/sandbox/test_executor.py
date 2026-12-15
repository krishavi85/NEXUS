"""The restricted executor, on real Windows: real AppContainer, real processes. Canaries are fake values."""
import http.server
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

if os.name != "nt":
    raise unittest.SkipTest("Windows only: it needs a real AppContainer")

from nexus_sandbox import executor as ex
from tests.sandbox.support import needs_container

CANARY = "FAKE-CANARY-7391"


@unittest.skipUnless(os.name == "nt", "AppContainer is Windows-only")
class ExecutorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # the runtime copy goes into a temporary data folder, never the owner's
        home = tempfile.TemporaryDirectory(prefix="nexus-exec-home-", ignore_cleanup_errors=True)
        cls.addClassCleanup(home.cleanup)
        patcher = patch.dict(os.environ, {"NEXUS_HOME": home.name})
        patcher.start()
        cls.addClassCleanup(patcher.stop)

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="nexus-exec-test-", ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.tree = self.base / "tree"
        self.tree.mkdir()
        (self.tree / "calc.py").write_text("def add(a, b):\n    return a + b\n")
        (self.tree / "test_calc.py").write_text(
            "import unittest, calc\nclass T(unittest.TestCase):\n    def test_add(self): self.assertEqual(calc.add(2, 3), 5)\n")
        self.outside = self.base / "outside"
        self.outside.mkdir()
        (self.outside / "credentials.json").write_text(CANARY)

    def run_python(self, code, **options):
        (self.tree / "probe.py").write_text(code)
        return ex.execute(["python", "probe.py"], self.tree, ["probe.py"], **options)

    @needs_container
    def test_a_real_test_suite_runs_contained_and_the_project_is_untouched(self):
        before = {p.name: p.read_bytes() for p in self.tree.iterdir()}
        result = ex.execute(["python", "-m", "unittest", "-v"], self.tree, ["calc.py", "test_calc.py"])
        self.assertEqual((result["status"], result["exit_code"]), ("completed", 0), result)
        self.assertIn("test_add", result["stderr"])
        self.assertEqual(result["executor"], "appcontainer")
        self.assertTrue(result["project_unchanged"])
        self.assertEqual({p.name: p.read_bytes() for p in self.tree.iterdir()}, before)

    @needs_container
    def test_only_approved_files_are_copied_in(self):
        (self.tree / "private_notes.txt").write_text(CANARY)
        result = self.run_python("import os\nprint(sorted(os.listdir('.')))\n")
        self.assertIn("['probe.py']", result["stdout"])
        for bad in (".env", "api/token.txt", "../outside/credentials.json", "nothing.py", ".git/config"):
            with self.assertRaises(ex.Refused, msg=bad):
                ex.execute(["python", "-V"], self.tree, [bad])

    def test_a_hidden_stream_cannot_be_approved(self):
        (self.tree / "calc.py:hidden").write_text(CANARY)
        for name in ("calc.py:hidden", "calc.py::$DATA"):
            with self.assertRaises(ex.Refused, msg=name):
                ex.execute(["python", "-V"], self.tree, [name])

    @needs_container
    def test_files_outside_the_copy_cannot_be_read_or_written(self):
        targets = [self.outside / "credentials.json", self.tree / "calc.py", Path.home() / ".claude.json"]
        result = self.run_python(
            "for path in %r:\n"
            "    for mode in ('r', 'a'):\n"
            "        try:\n"
            "            open(path, mode).close(); print('OPENED', mode, path)\n"
            "        except OSError as e:\n"
            "            print('denied', mode, type(e).__name__)\n" % [str(t) for t in targets])
        self.assertEqual(result["exit_code"], 0, result)
        self.assertNotIn("OPENED", result["stdout"])
        self.assertEqual((self.outside / "credentials.json").read_text(), CANARY)

    @needs_container
    def test_the_network_and_the_host_are_unreachable(self):
        hits = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(handler):
                hits.append(1)
                handler.send_response(200)
                handler.end_headers()

            def log_message(handler, *a):
                pass
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        result = self.run_python(
            "import socket, urllib.request\n"
            "for where in (('127.0.0.1', %d), ('1.1.1.1', 443)):\n"
            "    try:\n"
            "        socket.create_connection(where, timeout=4).close(); print('CONNECTED', where)\n"
            "    except OSError as e:\n"
            "        print('blocked', where)\n"
            "try:\n"
            "    socket.getaddrinfo('example.com', 443); print('RESOLVED')\n"
            "except OSError:\n"
            "    print('no dns')\n" % server.server_address[1], timeout=60)
        self.assertNotIn("CONNECTED", result["stdout"], result)
        self.assertEqual(result["stdout"].count("blocked"), 2, result)
        self.assertEqual(hits, [])

    def test_saved_variables_that_look_secret_stop_the_run(self):
        # A contained process can read saved variables from the registry, so secrets there block the run.
        with patch.object(ex, "_saved_environment", return_value={"SERVICE_API_KEY": "x", "Path": "p"}):
            result = ex.execute(["python", "-V"], self.tree, ["calc.py"])
            self.assertEqual(result["status"], "unsupported")
            self.assertIn("SERVICE_API_KEY", result["limitation"])
            self.assertNotIn("Path", result["limitation"])
            allowed = ex.execute(["python", "-V"], self.tree, ["calc.py"], allow_readable_environment=True)
        self.assertEqual(allowed["status"], "completed", allowed)

    @needs_container
    def test_what_the_container_can_read_is_as_documented(self):
        result = self.run_python(
            "import os, winreg\n"
            "for name, path in (('home', %r), ('root', 'C:/')):\n"
            "    try:\n"
            "        os.listdir(path); print('LISTED', name)\n"
            "    except OSError:\n"
            "        print('closed', name)\n"
            "with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment') as k:\n"
            "    print('saved variables readable')\n" % str(Path.home()))
        self.assertNotIn("LISTED", result["stdout"], result)
        self.assertIn("saved variables readable", result["stdout"], result)        # a known gap, not a promise

    @needs_container
    def test_environment_variables_do_not_leak_in(self):
        os.environ["NEXUS_TEST_API_KEY"] = CANARY
        self.addCleanup(os.environ.pop, "NEXUS_TEST_API_KEY")
        result = self.run_python("import os\nprint(os.environ)\n")
        self.assertNotIn(CANARY, result["stdout"])
        for name in ("'USERNAME'", "'USERDOMAIN'", "'ONEDRIVE'"):
            self.assertNotIn(name, result["stdout"].upper())

    @needs_container
    def test_a_server_and_client_inside_the_container_can_talk(self):
        result = self.run_python(
            "import socket, threading\n"
            "server = socket.socket(); server.bind(('127.0.0.1', 0)); server.listen()\n"
            "def serve():\n"
            "    c, _ = server.accept(); c.sendall(b'hello'); c.close()\n"
            "threading.Thread(target=serve, daemon=True).start()\n"
            "c = socket.create_connection(server.getsockname(), timeout=5); print(c.recv(5))\n", timeout=60)
        self.assertEqual((result["exit_code"], "hello" in result["stdout"]), (0, True), result)

    @needs_container
    def test_time_and_memory_limits_stop_the_work_and_its_children(self):
        slow = self.run_python(
            "import subprocess, sys, time\n"
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "time.sleep(60)\n", timeout=8)
        self.assertEqual((slow["timed_out"], slow["status"]), (True, "completed"), slow)
        self.assertLess(slow["duration_seconds"], 30)
        greedy = self.run_python("x = bytearray(800 * 1024 * 1024)\nprint('ALLOCATED')\n", memory_mb=200)
        self.assertNotIn("ALLOCATED", greedy["stdout"])
        self.assertNotEqual(greedy["exit_code"], 0)

    def test_what_cannot_run_inside_is_reported_and_never_run_outside(self):
        marker = self.base / "ran.txt"
        script = self.base / "tool.cmd"
        script.write_text("@echo x> \"%s\"\n" % marker)
        for argv in ([str(script)], ["no-such-program-here"], [str(self.tree / "tool.exe")]):
            result = ex.execute(argv, self.tree, ["calc.py"])
            self.assertEqual(result["status"], "unsupported", argv)
            self.assertIn("authorize", result["limitation"])
        self.assertFalse(marker.exists())

    def test_network_access_must_be_asked_for_by_its_full_name(self):
        for value in ("internet", "yes", True):
            with self.assertRaises(ex.Refused):
                ex.execute(["python", "-V"], self.tree, ["calc.py"], network=value)

    @needs_container
    def test_the_evidence_says_what_ran_and_what_changed_inside(self):
        result = self.run_python("open('made.txt', 'w').write('x')\nopen('probe.py', 'a').write('#')\n")
        self.assertEqual(result["changed_in_container"], ["made.txt", "probe.py"])
        self.assertEqual(list(result["files"]), ["probe.py"])
        self.assertEqual(result["policy"]["network"], "none")
        self.assertFalse((self.tree / "made.txt").exists())


if __name__ == "__main__":
    unittest.main()
