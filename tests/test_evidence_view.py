import unittest

import nexus_evidence_view as view


class StateLabelTests(unittest.TestCase):
    def test_every_stage_label_is_in_fixed_vocabulary(self):
        for raw in ("captured", "failed", "not-requested", "not-configured",
                    "missing-playwright", "not-run-app-failed", "unreachable",
                    "unsupported-origin", "invalid-configuration",
                    "no-discovery-pages", "too-large", "weird-unknown"):
            self.assertIn(view.label_stage({"state": raw}), view.STATES)

    def test_not_run_states_never_render_as_passed(self):
        for raw in ("not-requested", "not-configured", "missing-playwright",
                    "not-run-app-failed", "unsupported-origin",
                    "invalid-configuration", "no-discovery-pages", "weird-unknown"):
            self.assertNotEqual(view.label_stage({"state": raw}), "PASSED", raw)
        self.assertEqual(view.label_stage({"state": "not-requested"}), "NOT REQUESTED")
        self.assertEqual(view.label_stage({"state": "not-configured"}), "NOT CONFIGURED")
        self.assertEqual(view.label_stage({"state": "missing-playwright"}), "SKIPPED")

    def test_captured_passes_only_without_findings_or_failed_assertions(self):
        self.assertEqual(view.label_stage({"state": "captured", "findings": []}), "PASSED")
        self.assertEqual(view.label_stage(
            {"state": "captured", "findings": [{"kind": "x"}]}), "FAILED")
        self.assertEqual(view.label_stage(
            {"state": "captured", "assertions": [{"passed": False}]}), "FAILED")
        self.assertEqual(view.label_stage(
            {"state": "captured", "page_errors": ["boom"]}), "FAILED")
        self.assertEqual(view.label_stage({"state": "failed"}), "FAILED")

    def test_missing_stage_is_not_configured_never_passed(self):
        self.assertEqual(view.label_stage(None), "NOT CONFIGURED")
        self.assertEqual(view.label_stage({}), "SKIPPED")


def snapshot(**evidence):
    base = {"tests_state": "not-configured", "tests": [], "source": {"file_count": 3},
            "browser": {"state": "not-requested"}}
    base.update(evidence)
    return {"round": 1, "evidence": base,
            "review": {"verdict": "REVIEW", "reason": "r", "reviewer": "local"}}


class EvidenceViewTests(unittest.TestCase):
    def test_pipeline_does_not_show_inspection_done_when_not_requested(self):
        data = view.evidence_view(snapshot(), task_state="awaiting_review")
        stages = {s["key"]: s for s in data["pipeline"]}
        self.assertEqual(stages["inspection"]["state"], "NOT REQUESTED")
        self.assertEqual(stages["review"]["state"], "AWAITING REVIEW")
        self.assertEqual(stages["tests"]["state"], "NOT CONFIGURED")

    def test_tests_listed_with_exit_code_duration_and_redacted_output(self):
        snap = snapshot(tests_state="failed", tests=[
            {"argv": ["python", "-m", "pytest"], "code": 1, "duration_seconds": 1.5,
             "output": "FAIL\npassword = hunter2\nsk-abcdefghijklmnopqrstuv"}],
            tests_skipped=[{"argv": ["next"], "state": "SKIPPED",
                            "reason": "earlier command failed"}])
        data = view.evidence_view(snap, task_state="awaiting_review")
        t = data["tests"]
        self.assertEqual(t["state"], "FAILED")
        self.assertEqual(t["commands"][0]["exit_code"], 1)
        self.assertEqual(t["commands"][0]["state"], "FAILED")
        self.assertEqual(t["commands"][0]["duration_seconds"], 1.5)
        self.assertNotIn("hunter2", t["commands"][0]["output"])
        self.assertNotIn("sk-abcdefghijklmnopqrstuv", t["commands"][0]["output"])
        self.assertEqual(t["commands"][1]["state"], "SKIPPED")

    def test_file_changes_previews_and_exclusions_passed_through(self):
        ev = {"changes": {"added": [{"path": "a.xyz", "bytes": 5, "sha256": "ab" * 32,
                                     "binary": False, "secret": False}],
                          "modified": [], "deleted": [], "renamed": []},
              "previews": [{"path": "a.xyz", "text": "hi", "truncated": False, "reason": None}],
              "skipped": [{"path": "big.dat", "reason": "exceeds hash size limit"}],
              "inspection_failures": ["x"], "summary": {"added": 1},
              "git": {"available": True, "status": "?? a.xyz"}}
        data = view.evidence_view(snapshot(evidence=ev), task_state="awaiting_review")
        self.assertEqual(data["files"]["added"][0]["sha256"], "ab" * 32)
        self.assertEqual(data["files"]["previews"][0]["text"], "hi")
        self.assertEqual(data["files"]["exclusions"][0]["reason"], "exceeds hash size limit")
        self.assertEqual(data["files"]["inspection_failures"], ["x"])

    def test_legacy_snapshot_without_evidence_block_says_unavailable(self):
        data = view.evidence_view(snapshot(), task_state="awaiting_review")
        self.assertFalse(data["files"]["available"])

    def test_engineer_run_shown_with_exit_code(self):
        snap = snapshot()
        snap["evidence"]["engineer_run"] = {
            "executable": {"path": "C:/x/claude.exe", "version": "2.1 (Claude Code)"},
            "exit_code": 0, "duration_seconds": 12.5, "timed_out": False,
            "stdout": "ok", "stderr": ""}
        data = view.evidence_view(snap, task_state="awaiting_review")
        self.assertEqual(data["engineer"]["exit_code"], 0)
        self.assertEqual(data["engineer"]["version"], "2.1 (Claude Code)")


if __name__ == "__main__":
    unittest.main()


class AuditViewTests(unittest.TestCase):
    def test_captured_http_500_is_not_passed(self):
        self.assertEqual(view.label_stage({"state": "captured", "http_status": 500}), "FAILED")
        self.assertEqual(view.label_stage({"state": "captured", "http_status": 200}), "PASSED")
        self.assertEqual(view.label_stage({"state": "captured", "pages": [{"status": 404}]}), "FAILED")

    def _snap(self, **ev):
        base = {"tests_state": "passed", "tests": [{"argv": ["t"], "code": 0, "output": ""}],
                "source": {"file_count": 1}, "browser": {"state": "not-requested"},
                "evidence": {"changes": {"added": [{"path": "a", "bytes": 1, "sha256": "x", "binary": False, "secret": False}],
                                         "modified": [], "deleted": [], "renamed": []},
                             "previews": [], "skipped": [], "inspection_failures": [], "complete": True,
                             "git": {"status": ""}, "summary": {}}}
        base.update(ev)
        return {"round": 1, "evidence": base, "review": {"verdict": "REVIEW", "reason": "", "reviewer": "l"}}

    def test_accept_blockers_empty_when_verified(self):
        self.assertEqual(view.accept_blockers(self._snap()), [])

    def test_blockers_for_unverified_or_incomplete_work(self):
        s = self._snap(); s["evidence"]["tests"] = []; s["evidence"]["tests_state"] = "not-configured"
        self.assertTrue(any("no automated" in b.lower() for b in view.accept_blockers(s)))
        s = self._snap(); s["evidence"]["evidence"]["complete"] = False
        self.assertTrue(any("incomplete" in b.lower() for b in view.accept_blockers(s)))
        s = self._snap(); s["evidence"]["evidence"]["changes"]["added"] = []
        self.assertTrue(any("no file changes" in b.lower() for b in view.accept_blockers(s)))
        s = self._snap(); s["evidence"]["browser"] = {"state": "failed"}
        self.assertTrue(any("inspection" in b.lower() for b in view.accept_blockers(s)))
        s = self._snap(); s["evidence"]["tests"][0]["code"] = 1
        self.assertTrue(any("test" in b.lower() for b in view.accept_blockers(s)))


class SeverityAwareTests(unittest.TestCase):
    def test_medium_and_low_findings_do_not_fail_the_stage(self):
        for sev in ("medium", "low", "info", "MEDIUM"):
            self.assertEqual(view.label_stage({"state": "captured", "findings": [{"severity": sev}]}), "PASSED", sev)

    def test_high_missing_or_unknown_severity_fail_closed(self):
        for f in ({"severity": "high"}, {"kind": "x"}, {"severity": "weird"}, {"severity": None}):
            self.assertEqual(view.label_stage({"state": "captured", "findings": [f]}), "FAILED", f)

    def test_medium_finding_does_not_block_owner_acceptance(self):
        snap = AuditViewTests()._snap()
        snap["evidence"]["quality"] = {"state": "captured", "findings": [{"severity": "medium", "kind": "a11y"}], "api": []}
        self.assertEqual(view.accept_blockers(snap), [])
        snap["evidence"]["quality"]["findings"].append({"severity": "high", "kind": "x"})
        self.assertTrue(any("inspection" in b.lower() for b in view.accept_blockers(snap)))
