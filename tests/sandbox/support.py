"""Shared by the tests that need a real AppContainer run."""
import functools
import os
import unittest
from unittest.mock import patch


def _reason():
    if os.name != "nt":
        return "the container exists only on Windows"
    try:
        from nexus_sandbox import executor      # only here: it loads Windows-only code
        names = executor.exposed_secrets()
    except (AttributeError, ImportError, OSError) as exc:
        return "the container code cannot load here (%s)" % type(exc).__name__
    if names:
        return ("this machine has saved environment variables that look secret (%s), so the container "
                "refuses to run here, as designed; run these tests on a machine without them" % ", ".join(names))
    return ""


NO_CONTAINER = _reason()
needs_container = unittest.skipIf(bool(NO_CONTAINER), NO_CONTAINER)


def never_launches(test):
    """For a test that must stop before any container starts, but only gets that far when the machine has no
    saved secret-looking variables (the guard would refuse first). It clears that one precondition and fails the
    test if anything tries to start a container, so it can run everywhere without weakening what it checks."""
    @functools.wraps(test)
    def run(self, *args, **kwargs):
        from nexus_sandbox import broker, executor

        def forbidden(*a, **k):
            raise AssertionError("this test must not start a container")
        with patch.object(executor, "_saved_environment", lambda: {}), patch.object(broker, "run", forbidden):
            return test(self, *args, **kwargs)
    return run
