import os
import subprocess
import sys
import unittest
from pathlib import Path


@unittest.skipUnless(os.name == "nt", "installer acceptance hygiene is Windows-only")
class InstallerLockTests(unittest.TestCase):
    def test_second_holder_fails_loudly_instead_of_overlapping(self):
        scripts = str(Path(__file__).resolve().parents[1] / "scripts")
        holder = subprocess.Popen([sys.executable, "-c",
                                   "import sys,time; sys.path.insert(0, %r); import acceptance_common as c; "
                                   "c.installer_lock('holder'); print('locked', flush=True); time.sleep(25)" % scripts],
                                  stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline().strip(), "locked")
            second = subprocess.run([sys.executable, "-c",
                                     "import sys; sys.path.insert(0, %r); import acceptance_common as c; "
                                     "c.installer_lock('second', timeout=2)" % scripts], capture_output=True, text=True)
            self.assertNotEqual(second.returncode, 0)
            self.assertIn("holds the lock", second.stderr + second.stdout)
        finally:
            holder.kill()
            holder.wait()

    def test_cleanup_verified_reports_leftovers(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        import acceptance_common as c
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "NEXUS.exe").write_text("x")
            ok, why = c.cleanup_verified(tmp)
            self.assertFalse(ok)
            self.assertIn("NEXUS.exe still present", why)


if __name__ == "__main__":
    unittest.main()
