"""Regression tests for the findings still open after the audit (C1, C4/M4, M2, M6, M7, L1, L4, H7). Windows only; fake data."""
import ctypes
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

if os.name != "nt":
    raise unittest.SkipTest("Windows only: it needs a real AppContainer")

from nexus_sandbox import broker as b
from nexus_sandbox import acl as see_acl

SYS = os.environ.get("SystemRoot", "C:/Windows") + "\\System32"
HERE = Path(__file__).resolve().parent
CSC = os.environ.get("SystemRoot", "C:/Windows") + "\\Microsoft.NET\\Framework64\\v4.0.30319\\csc.exe"
MAKER_CS = """
using System.IO;
using System.Security.AccessControl;
using System.Security.Principal;
class Maker
{
    static void Main()
    {
        var packages = new SecurityIdentifier("S-1-15-2-1");
        var everyone = new SecurityIdentifier("S-1-1-0");
        var file = new FileSecurity();
        file.SetAccessRuleProtection(true, false);
        file.AddAccessRule(new FileSystemAccessRule(everyone, FileSystemRights.FullControl, AccessControlType.Allow));
        file.AddAccessRule(new FileSystemAccessRule(packages, FileSystemRights.FullControl, AccessControlType.Allow));
        using (new FileStream("open.txt", FileMode.CreateNew, FileSystemRights.FullControl, FileShare.None, 4096,
                              FileOptions.None, file)) { }
        var dir = new DirectorySecurity();
        dir.SetAccessRuleProtection(true, false);
        dir.AddAccessRule(new FileSystemAccessRule(packages, FileSystemRights.FullControl,
            InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit, PropagationFlags.None, AccessControlType.Allow));
        Directory.CreateDirectory("hidden", dir);
    }
}
"""

CANARY = "CANARY-TOKEN-0123456789-abcdefghijklmnopqrstuvwxyz"


def sh(script):
    return '"%s\\cmd.exe" /d /c "%s"' % (SYS, script)


def acl_text(path):
    return subprocess.run([SYS + "\\icacls.exe", str(path)], capture_output=True, text=True).stdout


def alive(pid):
    out = subprocess.run([SYS + "\\tasklist.exe", "/FI", "PID eq %d" % pid, "/NH"], capture_output=True, text=True).stdout
    return str(pid) in out


@unittest.skipUnless(os.name == "nt", "AppContainer is Windows-only")
class HardeningTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="see-test-hard-"))
        self.ws = self.root / "ws"
        self.ws.mkdir()
        held = mock.patch.object(b, "QUARANTINE", self.root / "quarantine")     # test fixtures never pile up in the real one
        held.start()
        self.addCleanup(held.stop)

    def tearDown(self):
        b.remove_tree(self.root)

    def run_ws(self, script, **kw):
        return b.run(sh(script), b.Policy(workspace=self.ws, **kw))

    # ---- C1: host-executed configuration created by the contained process
    def test_c1_configuration_created_during_the_run_is_quarantined(self):
        r = self.run_ws("mkdir .git .vscode sub\\.claude & echo x> .git\\config & echo y> .vscode\\tasks.json & echo keep> ok.txt")
        self.assertEqual(r.exit_code, 0, r)
        for name in (".git", ".vscode", "sub\\.claude"):
            self.assertFalse((self.ws / name).exists(), name)
        self.assertTrue((self.ws / "ok.txt").exists())
        self.assertEqual(len(r.quarantined), 3, r.quarantined)
        for moved in r.quarantined:                     # moved aside, not destroyed
            self.assertTrue(Path(moved).exists(), moved)
            b.remove_tree(moved)

    def test_c1_bare_repository_layout_is_neutralised(self):
        r = self.run_ws("mkdir objects refs & echo ref: refs/heads/x> HEAD")
        self.assertFalse((self.ws / "HEAD").exists(), r)
        self.assertEqual(len(r.quarantined), 1, r.quarantined)
        os.remove(r.quarantined[0])

    def test_c1_preexisting_vscode_folder_refuses_a_writable_grant(self):
        (self.ws / ".vscode").mkdir()
        with self.assertRaises(b.BrokerError):
            self.run_ws("echo x")

    # ---- C4/M4: a broker killed right after creating the process
    def test_c4_no_process_survives_a_kill_right_after_creation(self):
        pid_file = self.root / "pid.txt"
        script = (
            "import ctypes, os, sys\nsys.path.insert(0, %r)\nfrom nexus_sandbox import broker as b\n"
            "real = b.k32.CreateProcessW\n"
            "def created(*a):\n"
            "    ok = real(*a)\n"
            "    open(%r, 'w').write(str(a[-1]._obj.dwProcessId))\n"
            "    os._exit(9)\n"
            "b.k32.CreateProcessW = created\n"
            "b.run(%r, b.Policy(workspace=%r))\n" % (str(HERE.parents[1]), str(pid_file), sh("echo x"), str(self.ws)))
        subprocess.run([sys.executable, "-c", script], capture_output=True, timeout=60)
        pid = int(pid_file.read_text())
        time.sleep(1)
        survived = alive(pid)
        if survived:
            subprocess.run([SYS + "\\taskkill.exe", "/F", "/PID", str(pid)], capture_output=True)
        time.sleep(1.5)
        b.reap_stale()
        self.assertFalse(survived, "a suspended process outlived the broker")

    # ---- M2: nested workspaces
    def test_m2_a_workspace_inside_one_in_use_is_refused(self):
        inner = self.ws / "inner"
        inner.mkdir()
        script = ("import sys; sys.path.insert(0, %r); from nexus_sandbox import broker as b\n"
                  "b.run(%r, b.Policy(workspace=%r, timeout=40))\n"
                  % (str(HERE.parents[1]), sh("echo up> up.txt & for /l %i in (1,1,2000000000) do @rem"), str(self.ws)))
        proc = subprocess.Popen([sys.executable, "-c", script])
        try:
            for _ in range(100):
                if (self.ws / "up.txt").exists():
                    break
                time.sleep(0.1)
            self.assertTrue((self.ws / "up.txt").exists())
            for other in (inner, self.root):
                with self.assertRaises(b.BrokerError):
                    b.run(sh("echo x"), b.Policy(workspace=other))
        finally:
            proc.kill()
            proc.wait()
            time.sleep(2)
            b.reap_stale()

    # ---- M6: allow-list for writable grants, no junction anywhere in the path
    def test_m6_writable_grants_must_be_under_an_allowed_root(self):
        build = HERE.parents[1] / "build"
        build.mkdir(exist_ok=True)                      # absent on a fresh checkout, such as CI
        outside_temp = Path(tempfile.mkdtemp(prefix="see-test-allow-", dir=str(build)))
        try:
            with self.assertRaises(b.BrokerError):
                b.run(sh("echo x"), b.Policy(workspace=outside_temp))
            r = b.run(sh("echo x> o.txt"), b.Policy(workspace=outside_temp, writable_roots=[outside_temp]))
            self.assertEqual(r.exit_code, 0, r)
        finally:
            b.remove_tree(outside_temp)

    def test_m6_workspace_reached_through_a_parent_junction_is_refused(self):
        real = self.root / "real"
        (real / "ws").mkdir(parents=True)
        link = self.root / "link"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(real)], check=True, capture_output=True)
        try:
            with self.assertRaises(b.BrokerError):
                b.run(sh("echo x"), b.Policy(workspace=link / "ws"))
        finally:
            os.rmdir(link)

    def test_m6_local_appdata_outside_temp_is_refused(self):
        with self.assertRaises(b.BrokerError):          # checked directly: a regression must not rewrite real permissions
            b._checked_grant(b.Grant(Path(os.environ["LOCALAPPDATA"]) / "Microsoft", "read"))

    # ---- M7: permissive or locked objects made by the contained process
    def test_m7_permissions_the_container_chose_for_its_own_files_are_reset(self):
        # a creator may pick a new object's permissions, even without the right to change them afterwards
        source = self.root / "maker.cs"
        source.write_text(MAKER_CS)
        maker = self.root / "maker.exe"
        built = subprocess.run([CSC, "/nologo", "/out:" + str(maker), str(source)], capture_output=True, text=True)
        self.assertEqual(built.returncode, 0, built.stdout)
        # an ordinary folder: mkdtemp makes owner-private ones, where Windows refuses these creations anyway
        ws = self.root.parent / (self.root.name + "-plain")
        ws.mkdir()
        self.addCleanup(b.remove_tree, ws)
        r = b.run('"{TOOLS}\\maker.exe"', b.Policy(workspace=ws, mount=True, tools={"maker.exe": maker}))
        self.assertEqual(r.exit_code, 0, r)
        self.assertTrue(r.acl_revoked, r)
        for name in ("open.txt", "hidden"):
            text = acl_text(ws / name)
            self.assertNotIn("Everyone", text, name)
            self.assertNotIn("APPLICATION PACKAGES", text, name)
        self.assertEqual(os.listdir(ws / "hidden"), [])

    # ---- L1: a NULL DACL must be refused BEFORE anything is changed
    def test_l1_null_dacl_file_is_refused_and_left_untouched(self):
        victim = self.ws / "null.txt"
        victim.write_text("DATA")
        self.assertEqual(see_acl.adv.SetNamedSecurityInfoW(str(victim), 1, 4, None, None, None, None), 0)
        before = acl_text(victim)
        with self.assertRaises(b.BrokerError):
            self.run_ws("echo x")
        self.assertEqual(acl_text(victim), before)
        self.assertEqual(victim.read_text(), "DATA")

    # ---- L4: output written to disk is bounded while the process runs
    def test_l4_flooding_stdout_is_stopped(self):
        with mock.patch.object(b, "OUTPUT_LIMIT", 100_000):
            r = self.run_ws("for /l %i in (1,1,2000000000) do @echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", timeout=40)
        self.assertTrue(r.output_exceeded, r.duration)
        self.assertLess(r.duration, 30)

    # ---- re-review F1: git treats a folder with HEAD + commondir, or HEAD + objects/ + refs/, as a repository
    def test_f1_commondir_layout_is_neutralised(self):
        self.run_ws("mkdir sub\\cd\\objects sub\\cd\\refs & echo x> sub\\HEAD & echo cd> sub\\commondir")
        self.assertFalse((self.ws / "sub" / "HEAD").exists())

    def test_f1_overwritten_head_that_now_forms_a_repository_is_moved(self):
        (self.ws / "HEAD").write_text("just a file of the owner")
        r = self.run_ws("echo ref: refs/heads/x> HEAD & mkdir objects refs")
        self.assertFalse((self.ws / "HEAD").exists())
        self.assertEqual(len(r.quarantined), 1, r.quarantined)
        os.remove(r.quarantined[0])

    def test_f1_existing_bare_repository_refuses_a_writable_grant(self):
        for part in ("m.git/objects", "m.git/refs"):
            (self.ws / part).mkdir(parents=True)
        (self.ws / "m.git" / "HEAD").write_text("ref: refs/heads/main")
        with self.assertRaises(b.BrokerError):
            self.run_ws("echo x")

    # ---- F2: taking permissions back for removal must never reach through a junction
    def test_f2_removing_a_private_folder_never_changes_a_junction_target(self):
        target = self.root / "target"
        target.mkdir()
        user = "%s\\%s" % (os.environ["USERDOMAIN"], os.environ["USERNAME"])
        ic = lambda *a: subprocess.run([SYS + "\\icacls.exe", *map(str, a)], check=True, capture_output=True)
        ic(target, "/inheritance:r", "/grant", user + ":(OI)(CI)F")
        before = acl_text(target)
        locked = self.root / "private" / "L"
        locked.mkdir(parents=True)
        subprocess.run(["cmd", "/c", "mklink", "/J", str(locked / "j"), str(target)], check=True, capture_output=True)
        ic(locked, "/deny", user + ":(RD)")
        with open(self.root / "private" / "held.txt", "w"):              # keeps removal failing, so it retries
            b.remove_tree(self.root / "private")
        self.assertEqual(acl_text(target), before)
        self.assertTrue(b.remove_tree(self.root / "private"))

    # ---- F3: in its private folder the container cannot make objects with permissions the owner cannot undo
    def test_f3_custom_permissions_are_refused_in_the_private_home(self):
        source = self.root / "maker.cs"
        source.write_text(MAKER_CS)
        maker = self.root / "maker.exe"
        subprocess.run([CSC, "/nologo", "/out:" + str(maker), str(source)], check=True, capture_output=True)
        r = b.run(sh('cd /d %USERPROFILE% && {TOOLS}\\maker.exe'), b.Policy(workspace=self.ws, mount=True, tools={"maker.exe": maker}))
        self.assertNotEqual(r.exit_code, 0, r)
        self.assertIn("UnauthorizedAccessException", r.stderr + r.stdout)

    # ---- F4: a later retry only takes back access; it never moves what the owner has created since
    def test_f4_retrying_cleanup_leaves_the_owners_new_folders_alone(self):
        before = set(b.JOURNAL.glob("*.json"))
        real = see_acl._apply_access
        fail_revoke = lambda p, sid, mode, *a: False if mode == see_acl.REVOKE_ACCESS else real(p, sid, mode, *a)
        with mock.patch.object(see_acl, "_apply_access", fail_revoke):
            r = self.run_ws_in(self.root / "second")
        journal = (set(b.JOURNAL.glob("*.json")) - before).pop()
        self.assertFalse(r.acl_revoked)
        ws = self.root / "second"
        (ws / ".vscode").mkdir()
        b.reap(journal)
        self.assertTrue((ws / ".vscode").exists())

    def run_ws_in(self, folder):
        folder.mkdir()
        return b.run(sh("echo x"), b.Policy(workspace=folder))

    # ---- F5
    def test_f5_the_owners_existing_junction_survives(self):
        target = self.root / "shared"
        target.mkdir()
        link = self.ws / ".vscode"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
        try:
            r = self.run_ws("echo x")
            self.assertTrue(see_acl.is_reparse(link), r)
        finally:
            if see_acl.is_reparse(link):
                os.rmdir(link)

    # ---- F6
    def test_f6_device_prefixes_do_not_bypass_the_refusals(self):
        for path in ("\\\\?\\C:\\Windows", "\\\\?\\" + os.environ["APPDATA"]):
            with self.assertRaises(b.BrokerError):
                b._checked_grant(b.Grant(Path(path), "read"))

    # ---- F7

    # ---- F10
    def test_f10_a_journal_naming_a_sensitive_folder_is_not_obeyed(self):
        name = "nexus.see.0123456789ab"
        state = {"profile": name, "sid": b._container_sid(name), "private": None, "drives": [],
                 "grants": [[os.environ["APPDATA"], "modify", {"x": ""}, []]]}
        with self.assertRaises(ValueError):
            b._validated(state)

    # ---- F11

    # ---- H7


if __name__ == "__main__":
    unittest.main()
