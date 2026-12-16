"""The release checker must reject a package that omits a license file, carries private state,
or bundles a dependency the license audit does not cover."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import verify_release_contents as verify  # noqa: E402


def complete():
    files = {"NEXUS.exe", "nexus-cli.exe", "_internal/nexus/index.html"}
    files.update(verify.required_license_files(ROOT))
    return files


class ReleaseContents(unittest.TestCase):
    def test_complete_package_passes(self):
        self.assertEqual(verify.check_files(complete(), ROOT), [])

    def test_license_files_are_required(self):
        required = verify.required_license_files(ROOT)
        self.assertIn("LICENSE", required)
        self.assertIn("THIRD_PARTY_NOTICES.md", required)
        self.assertIn("third_party_licenses/webview2/LICENSE.txt", required)
        for name in sorted(required):
            with self.subTest(name=name):
                problems = verify.check_files(complete() - {name}, ROOT)
                self.assertTrue(any(name in p for p in problems), problems)

    def test_private_state_is_rejected(self):
        for bad in ("supervisor.sqlite3", ".env", "data/projects.json", "tests/test_x.py", ".git/config"):
            with self.subTest(bad=bad):
                self.assertTrue(verify.check_files(complete() | {bad}, ROOT))

    def test_unaudited_dependency_is_reported(self):
        clean = {"os", "json", "webview", "bottle", "nexus_server", "supervisor_core", "nexus_sandbox"}
        self.assertEqual(verify.check_modules(clean, ROOT), [])
        problems = verify.check_modules(clean | {"requests"}, ROOT)
        self.assertEqual(len(problems), 1)
        self.assertIn("requests", problems[0])


if __name__ == "__main__":
    unittest.main()
