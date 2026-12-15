"""Regression tests for the independent audit findings (C1-C4, H1, H3-H5, H7, M1-M6). Windows only; fake data only."""
import json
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
CANARY = "CANARY-TOKEN-0123456789-abcdefghijklmnopqrstuvwxyz"
HERE = Path(__file__).resolve().parent


def sh(script):
    return '"%s\\cmd.exe" /d /c "%s"' % (SYS, script)


def drives():
    return subprocess.run([SYS + "\\subst.exe"], capture_output=True, text=True).stdout.strip()


def labels(path):
    return [ln.strip() for ln in subprocess.run([SYS + "\\icacls.exe", str(path)], capture_output=True, text=True).stdout.splitlines()
            if "Mandatory Label" in ln]


def files_containing(root, text):
    hits = []
    for d, _dirs, names in os.walk(see_acl.long_path(root)):
        for n in names:
            try:
                if text in Path(d, n).read_text(errors="replace"):
                    hits.append(n)
            except OSError:
                pass
    return hits


@unittest.skipUnless(os.name == "nt", "AppContainer is Windows-only")
class AuditTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="see-test-audit-"))
        self.ws = self.root / "ws"
        self.ws.mkdir()
        self.outside = self.root / "outside"
        self.outside.mkdir()

    def tearDown(self):
        b.remove_tree(self.root)

    def private_dirs(self):
        return {p.name for p in Path(tempfile.gettempdir()).glob("nexus-see-*")}

    def test_c1_workspace_holding_git_or_claude_config_is_refused(self):
        for name in (".git", "sub/.claude"):
            (self.ws / name).mkdir(parents=True)
            with self.assertRaises(b.BrokerError):
                b.run(sh("echo x"), b.Policy(workspace=self.ws))
            os.rmdir(self.ws / name)

    def test_c2_credentials_are_never_written_inside_or_through_the_workspace(self):
        subprocess.run(["cmd", "/c", "mklink", "/J", str(self.ws / ".nexus-exec"), str(self.outside)], check=True, capture_output=True)
        r = b.run(sh("echo ok> o.txt"), b.Policy(workspace=self.ws, mount=True, home_text={".claude/c.json": CANARY}))
        os.rmdir(self.ws / ".nexus-exec")
        self.assertEqual(r.exit_code, 0, r)
        self.assertEqual(list(self.outside.iterdir()), [])

    def test_c3_read_only_credential_is_still_removed(self):
        before = self.private_dirs()
        for mount in (False, True):
            r = b.run(sh("attrib +r %USERPROFILE%\\c.json"), b.Policy(workspace=self.ws, mount=mount, home_text={"c.json": CANARY}))
            self.assertTrue(r.private_dir_removed, r)
        self.assertEqual(self.private_dirs(), before)

    def test_c4_killing_the_broker_leaves_no_credentials_drives_or_grants(self):
        before, mapped = self.private_dirs(), drives()
        script = ("import sys; sys.path.insert(0, %r); from nexus_sandbox import broker as b\n"
                  "b.run(%r, b.Policy(workspace=%r, mount=True, timeout=60, home_text={'c.json': %r}))\n"
                  % (str(HERE.parents[1]), sh("echo up> up.txt & for /l %i in (1,1,2000000000) do @rem"), str(self.ws), CANARY))
        proc = subprocess.Popen([sys.executable, "-c", script])
        for _ in range(100):
            if (self.ws / "up.txt").exists():
                break
            time.sleep(0.1)
        self.assertTrue((self.ws / "up.txt").exists(), "contained process never started")
        proc.kill()
        proc.wait()
        for _ in range(100):
            if self.private_dirs() == before and drives() == mapped:
                break
            time.sleep(0.1)
        self.assertEqual(self.private_dirs(), before, "private directory with credentials survived the kill")
        self.assertEqual(drives(), mapped)
        time.sleep(0.5)
        self.assertNotIn("S-1-15-2-", subprocess.run([SYS + "\\icacls.exe", str(self.ws)], capture_output=True, text=True).stdout
                         .replace("S-1-15-2-1", "").replace("S-1-15-2-2", ""))

    def test_h1_hardlink_in_the_workspace_is_refused(self):
        victim = self.outside / "victim.txt"
        victim.write_text("OUTSIDE")
        os.link(victim, self.ws / "innocent.txt")
        with self.assertRaises(b.BrokerError):
            b.run(sh("echo OVERWRITE>> innocent.txt"), b.Policy(workspace=self.ws))
        self.assertEqual(victim.read_text(), "OUTSIDE")

    def test_h3_another_programs_drive_mapping_is_never_removed(self):
        r = b.run(sh("echo x> o.txt"), b.Policy(workspace=self.ws, mount=True))
        self.assertEqual(r.exit_code, 0)
        real = b.free_letters
        letter = real()[0]
        subprocess.run([SYS + "\\subst.exe", letter + ":", str(self.outside)], check=True)
        try:
            with mock.patch.object(b, "free_letters", lambda: [letter] + real()):
                self.assertEqual(b.run(sh("echo y> o2.txt"), b.Policy(workspace=self.ws, mount=True)).exit_code, 0)
            self.assertIn(str(self.outside).lower(), drives().lower())
        finally:
            subprocess.run([SYS + "\\subst.exe", letter + ":", "/d"])

    def test_h4_one_failing_cleanup_step_does_not_skip_the_others(self):
        before = self.private_dirs()
        with mock.patch.object(see_acl, "revoke_tree", side_effect=OSError("injected")):
            r = b.run(sh("echo x"), b.Policy(workspace=self.ws, home_text={"c.json": CANARY}))
        self.assertTrue(r.private_dir_removed and r.profile_deleted, r)
        self.assertFalse(r.acl_revoked)
        self.assertTrue(r.cleanup_errors)
        self.assertEqual(self.private_dirs(), before)

    def test_h5_external_helpers_are_not_taken_from_the_current_directory(self):
        self.assertEqual(os.environ.get("NoDefaultCurrentDirectoryInExePath"), "1")


    def test_m1_original_integrity_labels_are_restored(self):
        low = self.ws / "already-low"
        low.mkdir()
        subprocess.run([SYS + "\\icacls.exe", str(low), "/setintegritylevel", "(OI)(CI)L"], check=True, capture_output=True)
        plain = self.ws / "plain.txt"
        plain.write_text("x")
        before = {p: labels(p) for p in (self.ws, low, plain)}
        b.run(sh("echo y> new.txt"), b.Policy(workspace=self.ws))
        self.assertEqual({p: labels(p) for p in (self.ws, low, plain)}, before)

    def test_m2_two_runs_cannot_share_a_workspace(self):
        with b.workspace_lock(self.ws):
            with self.assertRaises(b.BrokerError):
                b.run(sh("echo x"), b.Policy(workspace=self.ws))

    def test_m5_destinations_cannot_leave_the_private_home(self):
        victim = self.outside / "victim.txt"
        victim.write_text("OUTSIDE")
        for bad in (str(victim), "..\\..\\x", "a/../../x"):
            with self.assertRaises(b.BrokerError):
                b.run(sh("echo x"), b.Policy(workspace=self.ws, home_text={bad: "PWNED"}))
        with self.assertRaises(b.BrokerError):
            b.run(sh("echo x"), b.Policy(workspace=self.ws, tools={"..\\t.exe": SYS + "\\where.exe"}))
        self.assertEqual(victim.read_text(), "OUTSIDE")

    def test_m6_sensitive_and_reparse_grants_are_refused(self):
        junction = self.root / "jws"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(self.outside)], check=True, capture_output=True)
        try:
            for pol in (b.Policy(workspace=junction), b.Policy(workspace=self.ws, grants=[b.Grant(Path(os.environ["APPDATA"]), "read")])):
                with self.assertRaises(b.BrokerError):
                    b.run(sh("echo x"), pol)
        finally:
            os.rmdir(junction)

    def test_n3_grants_cannot_reach_the_journal(self):
        b.JOURNAL.mkdir(exist_ok=True)
        for bad in (b.JOURNAL, Path(tempfile.gettempdir())):
            with self.assertRaises(b.BrokerError):
                b.run(sh("echo x"), b.Policy(workspace=self.ws, grants=[b.Grant(bad, "read")]))

    def test_n3_n5_forged_or_damaged_journals_delete_nothing_and_block_nothing(self):
        victim = self.outside / "victim"
        victim.mkdir()
        b.JOURNAL.mkdir(exist_ok=True)
        forged = b.JOURNAL / "nexus.see.0123456789ab-999999999.json"
        forged.write_text(json.dumps({"profile": "nexus.see.0123456789ab", "sid": "S-1-15-2-1", "private": str(victim),
                                      "drives": [], "grants": []}))
        broken = [b.JOURNAL / ("nexus.see.0123456789a%s-999999999.json" % c) for c in "cde"]
        for path, text in zip(broken, ("[]", "{}", "")):
            path.write_text(text)
        self.assertEqual(b.run(sh("echo x"), b.Policy(workspace=self.ws)).exit_code, 0)
        self.assertTrue(victim.exists())
        self.assertEqual(list(b.JOURNAL.glob("nexus.see.0123456789a*.json")), [])
        for leftover in b.JOURNAL.glob("nexus.see.0123456789a*.bad"):
            leftover.unlink()

    def test_n4_orphaned_private_directory_without_a_journal_is_swept(self):
        orphan = Path(tempfile.gettempdir()) / "nexus-see-abcdefabcdef"
        (orphan / "home").mkdir(parents=True, exist_ok=True)
        (orphan / "home" / "c.json").write_text(CANARY)
        b.reap_stale()
        self.assertFalse(orphan.exists())

    def test_n6_the_drive_letter_is_journalled_before_it_is_mapped(self):
        order = []
        real = b.k32.DefineDosDeviceW

        def spy(flags, name, target):
            if flags == 0:
                journals = [j.read_text() for j in b.JOURNAL.glob("*.json")]
                order.append(any('["%s",' % name[0] in j for j in journals))
            return real(flags, name, target)
        with mock.patch.object(b.k32, "DefineDosDeviceW", spy):
            b.run(sh("echo x"), b.Policy(workspace=self.ws, mount=True))
        self.assertEqual(order, [True, True])

    def test_c3_locked_down_subdirectory_is_still_removed(self):
        d = self.root / "private"
        (d / "locked").mkdir(parents=True)
        (d / "locked" / "c.json").write_text(CANARY)
        subprocess.run([SYS + "\\icacls.exe", str(d / "locked"), "/inheritance:r", "/grant", "*S-1-15-2-1:(OI)(CI)F"],
                       check=True, capture_output=True)
        self.assertTrue(b.remove_tree(d))


    def test_l2_unlistable_directory_is_reported_not_skipped(self):
        with mock.patch.object(see_acl.os, "scandir", side_effect=PermissionError("denied")):
            with self.assertRaises(OSError):
                see_acl.snapshot_labels(self.ws)


if __name__ == "__main__":
    unittest.main()
