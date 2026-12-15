"""The Supervisor page in a real browser: what only its script can get wrong."""
import json
import threading
import unittest
from http.server import ThreadingHTTPServer

from nexus_server import make_handler
from tests.test_loop import LoopBase, PLAN, Supervisor

try:
    from playwright.sync_api import sync_playwright
except ImportError:                                       # the plain unit runners have no browser
    sync_playwright = None


@unittest.skipIf(sync_playwright is None, "Playwright is not installed")
class PageTests(LoopBase):
    def setUp(self):
        super().setUp()
        self.controller.supervisor_factory = lambda: Supervisor(PLAN)
        self.controller.engineer_factory = lambda: self.engineer
        self.controller.register({"name": "other", "authorization": {}, "config": {
            "path": str(self.repo), "tests": [], "browser_checks": {}, "launch": None, "discovery": None,
            "quality": None, "url": None}})
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.controller))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        manager = sync_playwright().start()
        self.addCleanup(manager.stop)
        try:
            browser = manager.chromium.launch()
        except Exception as exc:
            self.skipTest("No browser to drive: %s" % str(exc)[:80])
        self.addCleanup(browser.close)
        self.page = browser.new_page()
        self.page.goto("http://127.0.0.1:%d/#token=%s" % (server.server_port, self.controller.token))
        self.page.wait_for_selector("#projectSelector option[value=calc]", state="attached")
        self.page.select_option("#projectSelector", "calc")
        self.page.click('[data-page="supervisor"]')

    def test_switching_project_during_a_slow_refresh_drops_consent_and_the_old_answer(self):
        held = []
        self.page.route("**/api/supervisor/calc", lambda route: held.append(route))
        self.page.wait_for_timeout(7000)
        self.assertTrue(held, "no refresh was held back")
        self.page.check("#svShare")
        self.page.select_option("#projectSelector", "other")
        self.assertFalse(self.page.is_checked("#svShare"))
        sent = []
        self.page.on("request", lambda r: r.method == "POST" and sent.append(json.loads(r.post_data)))
        self.page.fill("#svGoal", "rewrite it")
        self.page.click("#svPlan")
        for route in held:
            route.continue_()
        self.page.wait_for_timeout(2000)
        self.assertEqual(sent, [])
        self.assertIn("command", self.page.inner_text("#svProblems"))      # the other project's, not calc's

    def test_a_refresh_leaves_the_keyboard_where_it_was(self):
        self.page.check("#svShare")
        self.page.fill("#svGoal", "A correct little calculator")
        self.page.click("#svPlan")
        self.page.wait_for_selector("#svActions button", timeout=30000)
        self.page.focus("#svActions button")
        self.page.wait_for_timeout(8000)
        self.assertEqual(self.page.evaluate("document.activeElement.textContent"), "Approve and run phase")


if __name__ == "__main__":
    unittest.main()
