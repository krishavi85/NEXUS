"""What the installed (frozen) app needs to start the container: its own helper process, and a real Python to copy."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nexus_sandbox import runtime
from tests.sandbox.support import needs_container


def install(root, name, minor, venv_of=None):
    """A folder shaped like a Python installation: python.exe, its DLL, Lib and DLLs."""
    folder = Path(root) / name
    (folder / "Lib").mkdir(parents=True)
    (folder / "DLLs").mkdir()
    (folder / "python.exe").write_bytes(b"MZ" + bytes(20000))        # a real python.exe is never a few bytes
    (folder / ("python3%d.dll" % minor)).write_bytes(b"MZ" * minor)
    (folder / "Lib" / "os.py").write_text("# stand-in\n", encoding="utf-8")
    return folder


class FindingPythonTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory(prefix="nexus-find-", ignore_cleanup_errors=True)
        self.addCleanup(self.root.cleanup)

    def test_the_newest_registered_installation_wins(self):
        old, new = install(self.root.name, "py313", 13), install(self.root.name, "py315", 15)
        found = runtime.find_installed_python(registered=[(3, 13, old), (3, 15, new)], path_dirs=[])
        self.assertEqual(found[0], new)
        self.assertEqual(found[1], (3, 15))

    def test_an_incomplete_folder_and_the_store_stub_are_not_installations(self):
        broken = Path(self.root.name) / "broken"
        broken.mkdir()
        (broken / "python.exe").write_bytes(b"MZ")
        stub = install(self.root.name, "WindowsApps", 15)
        self.assertIsNone(runtime.find_installed_python(registered=[(3, 14, broken)], path_dirs=[stub]))

    def test_a_virtual_environment_on_the_path_leads_to_its_base_installation(self):
        base = install(self.root.name, "base", 14)
        scripts = Path(self.root.name) / "venv" / "Scripts"
        scripts.mkdir(parents=True)
        (scripts / "python.exe").write_bytes(b"MZ")
        (scripts.parent / "pyvenv.cfg").write_text("home = %s\nversion = 3.14.1\n" % base, encoding="utf-8")
        found = runtime.find_installed_python(registered=[], path_dirs=[scripts])
        self.assertEqual(found[0], base)

    def test_a_stand_in_for_python_exe_is_not_an_installation(self):
        folder = install(self.root.name, "stub", 15)
        (folder / "python.exe").write_bytes(b"MZ")
        self.assertIsNone(runtime.find_installed_python(registered=[(3, 15, folder)], path_dirs=[]))

    def test_relative_path_entries_are_ignored_and_quoted_ones_are_read(self):
        real = install(self.root.name, "real", 14)
        with patch.dict(os.environ, {"PATH": os.pathsep.join([".", "bin", '"%s"' % real])}):
            self.assertEqual(runtime._from_path(), [real])

    def test_nothing_found_says_so(self):
        self.assertIsNone(runtime.find_installed_python(registered=[], path_dirs=[]))

    def test_the_source_version_still_copies_the_python_it_runs_on(self):
        source, tag = runtime.python_source()
        self.assertEqual(source, Path(sys.base_prefix))
        self.assertEqual(tag, "%d.%d.%d" % sys.version_info[:3])

    def test_the_installed_app_copies_an_installation_found_on_the_machine(self):
        base = install(self.root.name, "py315", 15)
        with patch.object(sys, "frozen", True, create=True), \
                patch.object(runtime, "find_installed_python", lambda **_: (base, (3, 15))):
            source, tag = runtime.python_source()
        self.assertEqual(source, base)
        self.assertRegex(tag, r"^3\.15-[0-9a-f]{8}$")

    def test_the_installed_app_without_python_says_what_to_install(self):
        with patch.object(sys, "frozen", True, create=True), \
                patch.object(runtime, "find_installed_python", lambda **_: None):
            with self.assertRaisesRegex(OSError, "Install Python"):
                runtime.python_source()


@unittest.skipUnless(os.name == "nt", "Junctions and the container are Windows-only")
class CopyingTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory(prefix="nexus-copy-", ignore_cleanup_errors=True)
        self.addCleanup(self.root.cleanup)
        for patcher in (patch.dict(os.environ, {"NEXUS_HOME": str(Path(self.root.name) / "home")}),
                        patch.object(sys, "frozen", True, create=True)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.base = install(self.root.name, "py315", 15)
        found = patch.object(runtime, "find_installed_python", lambda **_: (self.base, (3, 15)))
        found.start()
        self.addCleanup(found.stop)

    def junction(self, link, target):
        import subprocess
        done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_an_installation_is_copied_once_and_reused(self):
        first = runtime.python_runtime()
        self.assertTrue((first.parent / "nexus-runtime-ready").is_file())
        self.assertTrue((first.parent / "Lib" / "os.py").is_file())
        self.assertEqual(runtime.python_runtime(), first)

    def test_a_link_inside_the_installation_is_refused_and_nothing_behind_it_is_copied(self):
        secret = Path(self.root.name) / "secrets"
        secret.mkdir()
        (secret / "token.txt").write_text("hunter2", encoding="utf-8")
        for name in ("Lib", "DLLs"):
            link = self.base / ("%s-linked" % name)
            self.junction(link, secret)
            (self.base / name).rename(self.base / (name + "-real"))
            link.rename(self.base / name)
            with self.assertRaisesRegex(OSError, "link"):
                runtime.python_runtime()
            self.assertFalse(list(Path(self.root.name, "home").rglob("token.txt")))
            self.assertFalse(list(Path(self.root.name, "home", "sandbox-runtime").glob("python-*")))
            os.rmdir(self.base / name)
            (self.base / (name + "-real")).rename(self.base / name)

    def test_several_first_runs_at_once_all_get_the_same_complete_copy(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda _: runtime.python_runtime(), range(4)))
        self.assertEqual(len(set(results)), 1)
        self.assertTrue((results[0].parent / "nexus-runtime-ready").is_file())
        leftovers = [p.name for p in results[0].parent.parent.iterdir() if ".building-" in p.name]
        self.assertEqual(leftovers, [])

    def test_asking_whether_python_can_run_copies_nothing(self):
        from nexus_sandbox import executor
        self.assertTrue(executor.supports("python"))
        self.assertFalse((Path(self.root.name) / "home" / "sandbox-runtime").exists())
        with patch.object(runtime, "find_installed_python", lambda **_: None):
            self.assertFalse(executor.supports("python"))

    def test_py_and_python3_are_python_too(self):
        from nexus_sandbox import executor
        for name in ("py.exe", "python3.exe", "C:\\Tools\\python.exe"):
            self.assertTrue(executor.supports(name), name)


@unittest.skipUnless(os.name == "nt", "AppContainer is Windows-only")
class InstalledAppTests(unittest.TestCase):
    def test_a_watchdog_pid_must_be_plain_digits(self):
        import nexus_desktop
        from nexus_sandbox import broker
        with patch.object(broker, "_watch") as watch:
            self.assertEqual(nexus_desktop.run(["--sandbox-watch", "\u00b2", str(broker.JOURNAL / "a.json")]), 2)
            watch.assert_not_called()

    @needs_container
    def test_the_container_check_runs_a_program_and_does_not_claim_isolation(self):
        import nexus_desktop
        with tempfile.TemporaryDirectory(prefix="nexus-ct-", ignore_cleanup_errors=True) as home:
            out = Path(home) / "out.json"
            self.assertEqual(nexus_desktop.run(["--data-dir", home, "--container-test", "--output", str(out)]), 0)
            import json
            result = json.loads(out.read_text(encoding="utf-8"))
        self.assertTrue(result["ran"] and result["cleaned_up"])
        self.assertIn("not a test of isolation", result["note"])

    def test_the_watchdog_is_started_through_the_app_itself_when_installed(self):
        from nexus_sandbox import broker
        with patch.object(sys, "frozen", True, create=True):
            command = broker.watchdog_command("J.json")
        self.assertEqual(command, [sys.executable, "--sandbox-watch", str(os.getpid()), "J.json"])
        command = broker.watchdog_command("J.json")
        self.assertEqual(command[:3], [sys.executable, str(Path(broker.__file__).resolve()), "watch"])

    def test_the_app_runs_the_watchdog_only_for_a_journal_in_its_own_folder(self):
        import nexus_desktop
        from nexus_sandbox import broker
        with patch.object(broker, "_watch") as watch:
            self.assertEqual(nexus_desktop.run(["--sandbox-watch", "123", str(broker.JOURNAL / "a.json")]), 0)
            watch.assert_called_once_with(123, str(broker.JOURNAL / "a.json"))
            watch.reset_mock()
            self.assertNotEqual(nexus_desktop.run(["--sandbox-watch", "123", str(Path.home() / "x.json")]), 0)
            watch.assert_not_called()

    def test_readiness_no_longer_refuses_the_installed_app_outright(self):
        from nexus_sandbox import mission
        from nexus_sandbox import executor
        project = {"path": str(Path(__file__).resolve().parents[2]), "tests": [["python", "-m", "unittest"]]}
        with patch.object(sys, "frozen", True, create=True), patch.object(executor, "supports", lambda n: True), \
                patch.object(runtime, "python_source", lambda: (Path("."), "x")):
            self.assertFalse([p for p in mission.readiness(project) if "installed NEXUS app" in p])

    def test_the_installed_app_says_when_there_is_no_python_to_copy(self):
        from nexus_sandbox import mission
        project = {"path": str(Path(__file__).resolve().parents[2]), "tests": [["python", "-m", "unittest"]]}
        with patch.object(sys, "frozen", True, create=True), \
                patch.object(runtime, "find_installed_python", lambda **_: None):
            self.assertTrue(any("Install Python" in p for p in mission.readiness(project)))


if __name__ == "__main__":
    unittest.main()
