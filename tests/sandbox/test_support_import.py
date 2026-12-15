"""The shared test helpers must import on a machine without Windows, so the suite can skip rather than fail."""
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROBE = r'''
import ctypes, sys
if hasattr(ctypes, "WinDLL"):
    del ctypes.WinDLL                      # what Linux has
sys.modules["winreg"] = None               # and no registry
sys.path.insert(0, sys.argv[1])
import tests.sandbox.support as support    # must not raise
print("imported", bool(support.NO_CONTAINER))
'''


class SupportImportTests(unittest.TestCase):
    def test_the_container_test_helper_imports_where_there_is_no_windows(self):
        done = subprocess.run([sys.executable, "-I", "-c", PROBE, str(ROOT)], capture_output=True, text=True,
                              encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr[-600:])
        self.assertIn("imported True", done.stdout)             # and it says why nothing can run
