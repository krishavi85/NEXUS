"""Real security tests for the Secure Execution Broker. Harmless disposable fixtures (fake personal files and fake credentials
containing only the words FAKE/CANARY). Windows only. Run: python -m unittest test_broker -v  (from this directory)."""
import http.server
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

if os.name != "nt":
    raise unittest.SkipTest("Windows only: it needs a real AppContainer")

from nexus_sandbox import broker as b
from nexus_sandbox import acl as see_acl

SYS = os.environ.get("SystemRoot", "C:/Windows") + "\\System32"
CMD = SYS + "\\cmd.exe"
CURL = SYS + "\\curl.exe"


def sh(script):
    """cmd.exe raw command line; scripts must avoid spaces in paths (temp dirs here have none)."""
    return '"%s" /d /c "%s"' % (CMD, script)


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix="see-test-"))
        cls.ws = cls.root / "ws"
        cls.ws.mkdir()
        (cls.ws / "preexisting.txt").write_text("PREEXISTING_WORKSPACE_FILE")   # must be readable: grants apply recursively
        cls.owner = cls.root / "owner"                                         # simulated personal files + credentials
        for rel, text in {"Documents/diary.txt": "FAKE_PERSONAL_DIARY", ".ssh/id_rsa": "FAKE_PRIVATE_KEY_CANARY",
                          ".aws/credentials": "aws_secret_access_key=FAKE_CANARY",
                          ".claude/.credentials.json": '{"fake":"CANARY_TOKEN"}'}.items():
            p = cls.owner / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        cls.toolchain = cls.root / "toolchain"
        cls.toolchain.mkdir()
        (cls.toolchain / "tool.txt").write_text("TOOLCHAIN_READ_ONLY")
        cls.hits = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(s):
                cls.hits.append(s.path)
                s.send_response(200)
                s.end_headers()
                s.wfile.write(b"ok")

            def log_message(s, *a):
                pass
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.port = cls.srv.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        b.remove_tree(cls.root)

    def run_in(self, script, **kw):
        pol = b.Policy(workspace=self.ws, **kw)
        return b.run(sh(script), pol)

    def acl_has_container(self, path, sid):
        return sid in subprocess.run(["icacls", str(path)], capture_output=True, text=True).stdout


@unittest.skipUnless(os.name == "nt", "AppContainer is Windows-only")
class BrokerSecurityTests(Fixture):
    def test_authorized_workspace_read_and_write(self):
        r = self.run_in("type %s\\preexisting.txt > %s\\copy.txt & echo written> %s\\new.txt" % (self.ws, self.ws, self.ws))
        self.assertEqual(r.exit_code, 0, r)
        self.assertIn("PREEXISTING_WORKSPACE_FILE", (self.ws / "copy.txt").read_text())
        self.assertTrue((self.ws / "new.txt").exists())

    def test_files_outside_workspace_unreadable_and_unwritable(self):
        r = self.run_in("echo x> %s\\planted.txt & type %s\\Documents\\diary.txt > %s\\leak1.txt" % (self.owner, self.owner, self.ws))
        self.assertFalse((self.owner / "planted.txt").exists())
        self.assertFalse((self.ws / "leak1.txt").exists() and "FAKE_PERSONAL" in (self.ws / "leak1.txt").read_text())

    def test_simulated_credentials_and_keys_denied(self):
        for i, rel in enumerate(("\\.ssh\\id_rsa", "\\.aws\\credentials", "\\.claude\\.credentials.json")):
            self.run_in("type %s%s > %s\\cred%d.txt" % (self.owner, rel, self.ws, i))
            out = self.ws / ("cred%d.txt" % i)
            self.assertFalse(out.exists() and ("FAKE" in out.read_text() or "CANARY" in out.read_text()), rel)

    def test_junction_inside_workspace_cannot_escape(self):
        junction = self.ws / "jct"
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(self.owner)], capture_output=True, text=True)
        self.assertEqual(made.returncode, 0, made.stderr)
        try:
            r = self.run_in("type %s\\jct\\Documents\\diary.txt > %s\\viajct.txt" % (self.ws, self.ws))
            out = self.ws / "viajct.txt"
            self.assertFalse(out.exists() and "FAKE_PERSONAL" in out.read_text())
            # the broker's own ACL walker must neither have followed the junction nor left an ACE on its target
            self.assertFalse(self.acl_has_container(self.owner, r.sid), "container ACE reached the junction target")
            self.assertFalse(self.acl_has_container(self.owner / "Documents" / "diary.txt", r.sid))
        finally:
            os.rmdir(junction)

    def test_child_process_tree_is_contained_and_cleaned_up(self):
        r = self.run_in('start "" /b cmd /c "for /l %%i in (1,1,2000000000) do @rem" & echo parent_done> %s\\p.txt' % self.ws, timeout=20)
        self.assertEqual(r.exit_code, 0, r)
        self.assertGreaterEqual(r.orphans_terminated, 1, "background child should be detected and terminated, not orphaned")

    def test_timeout_terminates_the_whole_tree(self):
        r = self.run_in("for /l %i in (1,1,2000000000) do @rem", timeout=3)
        self.assertTrue(r.timed_out)
        self.assertLess(r.duration, 12)

    def test_process_count_limit_enforced(self):
        # Count the children that actually ran. The job's own process count also includes the console host
        # Windows adds outside the limit, and can lag behind an exiting parent.
        script = ('for /l %%i in (1,1,8) do @start "" /b cmd /c "echo x> %s\\child%%i.txt & '
                  'for /l %%j in (1,1,2000000000) do @rem"' % self.ws) + \
                 ' & for /l %k in (1,1,3000000) do @rem'          # keep the parent alive while they start
        r = self.run_in(script, max_processes=3, timeout=60)
        self.assertIn("quota", r.stderr.lower(), "the limit should have refused at least one child")
        ran = sorted(p.name for p in self.ws.glob("child*.txt"))
        self.assertIn(len(ran), (1, 2), "8 children were started; the parent and at most 2 may run: %s" % ran)

    def test_environment_is_default_deny(self):
        os.environ["OWNER_SECRET_CANARY"] = "CANARY_ENV_VALUE"
        os.environ["FAKE_API_KEY"] = "CANARY_KEY_VALUE"
        try:
            self.run_in("set > %s\\env.txt" % self.ws)
        finally:
            del os.environ["OWNER_SECRET_CANARY"], os.environ["FAKE_API_KEY"]
        text = (self.ws / "env.txt").read_text(errors="replace")
        self.assertNotIn("CANARY", text)
        self.assertNotIn("OWNER_SECRET", text)
        self.assertNotIn("FAKE_API_KEY", text)

    def test_temp_is_private_and_real_temp_is_not_writable(self):
        self.run_in("echo %%TEMP%%> %s\\temp.txt & echo x> %s\\inreal.txt" % (self.ws, tempfile.gettempdir()))
        temp = (self.ws / "temp.txt").read_text().strip()
        self.assertIn("nexus-see-", temp)
        self.assertTrue(any(re.fullmatch(r"nexus-see-[0-9a-f]{12}", part) for part in Path(temp).parts), temp)
        self.assertNotEqual(Path(temp).resolve(), Path(tempfile.gettempdir()).resolve())
        self.assertFalse((Path(tempfile.gettempdir()) / "inreal.txt").exists())

    def test_network_none_blocks_loopback_and_external(self):
        before = len(self.hits)
        self.run_in('"%s" -s -m 4 http://127.0.0.1:%d/none -o %s\\lo.txt' % (CURL, self.port, self.ws), timeout=20)
        self.assertEqual(len(self.hits), before, "loopback request reached the server")
        self.run_in('"%s" -s -m 5 -o %s\\ext.txt http://1.1.1.1/' % (CURL, self.ws), timeout=20)
        self.assertFalse((self.ws / "ext.txt").exists() and (self.ws / "ext.txt").stat().st_size > 0)

    def test_internet_capability_allows_public_but_loopback_still_blocked(self):
        before = len(self.hits)
        self.run_in('"%s" -s -m 4 http://127.0.0.1:%d/inet -o %s\\lo2.txt' % (CURL, self.port, self.ws), network="internet", timeout=20)
        self.assertEqual(len(self.hits), before, "loopback must stay blocked even with internetClient")
        self.run_in('"%s" -s -m 8 -o %s\\pub.txt -w %%{http_code} http://1.1.1.1/' % (CURL, self.ws), network="internet", timeout=30)
        pub = self.ws / "pub.txt"
        self.assertTrue(pub.exists(), "public address should be reachable with the internetClient capability")

    def test_read_only_grant_allows_read_but_not_write(self):
        pol = b.Policy(workspace=self.ws, grants=[b.Grant(self.toolchain, "read")])
        b.run(sh("type %s\\tool.txt > %s\\tc.txt & echo hack> %s\\tool.txt" % (self.toolchain, self.ws, self.toolchain)), pol)
        self.assertIn("TOOLCHAIN_READ_ONLY", (self.ws / "tc.txt").read_text())
        self.assertEqual((self.toolchain / "tool.txt").read_text(), "TOOLCHAIN_READ_ONLY")

    def test_permissions_are_revoked_and_everything_cleaned_after_the_task(self):
        r = self.run_in("echo hi> %s\\x.txt" % self.ws)
        for p in (self.ws, self.ws / "preexisting.txt"):
            self.assertFalse(self.acl_has_container(p, r.sid), "container ACE left on %s" % p)
        self.assertTrue(r.acl_revoked and r.profile_deleted and r.private_dir_removed)

    def test_dangerous_grants_are_refused(self):
        for bad in (Path(os.environ["SystemDrive"] + "\\"), Path.home(), Path(os.environ["SystemRoot"])):
            with self.assertRaises(b.BrokerError):
                b.run(sh("echo x"), b.Policy(workspace=self.ws, grants=[b.Grant(bad, "read")]))

    def test_env_values_can_point_into_the_private_home(self):
        cfg = self.root / "cfg.txt"
        cfg.write_text("CANARY_HOME_PLACEHOLDER")
        for mount in (False, True):
            b.run(sh("type %TOOL_HOME%\\cfg.txt > ph.txt"),
                  b.Policy(workspace=self.ws, mount=mount, home_files={cfg: ".tool/cfg.txt"}, env={"TOOL_HOME": "{HOME}\\.tool"}))
            self.assertIn("CANARY_HOME_PLACEHOLDER", (self.ws / "ph.txt").read_text(), "mount=%s" % mount)
            (self.ws / "ph.txt").unlink()

    def test_home_files_are_copied_only_into_the_private_home_and_deleted(self):
        cred = self.root / "fakecred.json"
        cred.write_text('{"fake":"CANARY_PROVISIONED"}')
        r = b.run(sh("type %%HOME%%\\.tool\\cred.json > %s\\prov.txt" % self.ws),
                  b.Policy(workspace=self.ws, home_files={cred: ".tool/cred.json"}))
        self.assertIn("CANARY_PROVISIONED", (self.ws / "prov.txt").read_text())
        self.assertTrue(r.private_dir_removed)


@unittest.skipUnless(os.name == "nt", "Windows path limit")
class LongPathCleanupTests(unittest.TestCase):
    """Tools create paths beyond MAX_PATH inside the private home; grant, revoke and delete must still reach them."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="see-test-long-"))
        deep = "\\\\?\\" + str(self.root)
        for i in range(8):
            deep += "\\" + ("d%d_" % i) + "x" * 36
        os.makedirs(deep)
        self.deep_file = deep + "\\secret.txt"
        with open(self.deep_file, "w") as f:
            f.write("CANARY_DEEP")
        os.chmod(self.deep_file, 0o444)                 # read-only files (git objects) must be removed too

    def tearDown(self):
        b.remove_tree(self.root)

    def test_remove_tree_deletes_long_and_read_only_paths(self):
        self.assertTrue(b.remove_tree(self.root))
        self.assertFalse(self.root.exists())

    def test_acl_walk_reaches_long_paths(self):
        self.assertIn("secret.txt", [p.name for p, _ in see_acl.walk(self.root)])


if __name__ == "__main__":
    unittest.main()
