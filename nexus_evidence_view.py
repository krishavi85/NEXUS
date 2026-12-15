"""Turn a saved round snapshot into a structured, honest evidence view.

Every check is mapped onto the fixed six-state vocabulary. A check that did
not run (not requested, not configured, tooling missing, app failed to start)
can never be shown as PASSED.
"""
from supervisor_evidence import STATES, redact, test_state

NOT_RUN = ("NOT REQUESTED", "NOT CONFIGURED")
_EXPLICIT = {
    "not-requested": "NOT REQUESTED",
    "not-configured": "NOT CONFIGURED",
    "failed": "FAILED",
    "unreachable": "FAILED",
    "too-large": "FAILED",
    "http-error": "FAILED",
    "invalid-json": "FAILED",
    "schema-mismatch": "FAILED",
    "response-too-large": "FAILED",
}


NONBLOCKING_SEVERITIES = ("medium", "low", "info")


def blocking_findings(findings):
    """Findings that make a stage FAILED. Medium/low/info findings are reported in the findings
    list (and the reviewer weighs them) but do not by themselves fail the stage; a finding with
    a missing or unknown severity is treated as blocking (fail closed)."""
    return [f for f in (findings or [])
            if not (isinstance(f, dict) and str(f.get("severity", "")).lower() in NONBLOCKING_SEVERITIES)]


def label_stage(stage):
    """Map one browser/discovery/quality block to a vocabulary state."""
    if stage is None:
        return "NOT CONFIGURED"
    raw = stage.get("state")
    if raw in _EXPLICIT:
        return _EXPLICIT[raw]
    if raw == "captured":
        status = stage.get("http_status")
        bad_http = (isinstance(status, int) and status >= 400) or any(
            isinstance(p, dict) and isinstance(p.get("status"), int) and p["status"] >= 400
            for p in stage.get("pages", []))
        bad = (blocking_findings(stage.get("findings")) or stage.get("page_errors") or bad_http or
               any(not a.get("passed", False) for a in stage.get("assertions", [])))
        return "FAILED" if bad else "PASSED"
    # missing-playwright, not-run-app-failed, unsupported-origin,
    # invalid-configuration, no-discovery-pages, unknown/empty: did not complete.
    return "SKIPPED"


def _inspection_state(parts):
    configured = [s for s in parts.values() if s not in NOT_RUN]
    if not configured:
        return ("NOT REQUESTED" if parts["browser"] == "NOT REQUESTED"
                else "NOT CONFIGURED")
    if "FAILED" in configured:
        return "FAILED"
    if "SKIPPED" in configured:
        return "SKIPPED"
    return "PASSED"


def _tests(evidence):
    ran = evidence.get("tests") or []
    skipped = evidence.get("tests_skipped") or []
    configured = bool(ran or skipped) or evidence.get("tests_state") not in (
        None, "not-configured")
    commands = []
    for item in ran:
        commands.append({
            "argv": [str(a)[:200] for a in item.get("argv", [])],
            "executable": item.get("executable"),
            "category": item.get("category"),
            "exit_code": item.get("code"),
            "state": "PASSED" if item.get("code") == 0 else "FAILED",
            "duration_seconds": item.get("duration_seconds"),
            "output": redact(item.get("output", ""))[-3000:]})
    for item in skipped:
        commands.append({
            "argv": [str(a)[:200] for a in item.get("argv", [])],
            "exit_code": None, "state": "SKIPPED", "duration_seconds": None,
            "output": item.get("reason", "")})
    state = test_state(ran, configured)
    if skipped and state == "PASSED":
        state = "SKIPPED"
    counts = {key.lower(): sum(c["state"] == key for c in commands) for key in ("PASSED", "FAILED", "SKIPPED")}
    return {"state": state, "commands": commands, "counts": counts}


def accept_blockers(snapshot):
    """Reasons owner acceptance must be refused even if the reviewer said REVIEW."""
    ev = snapshot.get("evidence", {})
    out = []
    tests = _tests(ev)
    if tests["state"] in ("FAILED", "SKIPPED"):
        out.append("Independent tests did not all pass (%s)." % tests["state"])
    elif tests["state"] == "NOT CONFIGURED":
        out.append("No automated verification exists: no test commands are configured. "
                   "Inspect the changes yourself and reject or configure tests.")
    parts = [label_stage(ev.get(k)) for k in ("browser", "discovery", "quality")]
    if any(p in ("FAILED", "SKIPPED") for p in parts):
        out.append("Browser/API inspection failed or was skipped.")
    files = _files(ev)
    if files["available"]:
        if any(not (f.get("sha256") or f.get("after_sha256"))
               for kind in ("added", "modified") for f in files[kind]):
            out.append("A changed file is over 50 MB or is a link, so its content cannot be verified.")
        if not any(files[k] for k in ("added", "modified", "deleted", "renamed")):
            out.append("No file changes were detected; there is nothing to accept.")
        if not (ev.get("evidence") or {}).get("complete", True):
            out.append("The file evidence is incomplete (inventory limit or git failure).")
    return out


def _engineer(run):
    if not run:
        return {"available": False, "state": "SKIPPED"}
    exe = run.get("executable") or {}
    ok = run.get("exit_code") == 0 and not run.get("timed_out")
    return {"available": True, "state": "PASSED" if ok else "FAILED",
            "path": exe.get("path"), "version": exe.get("version"),
            "exit_code": run.get("exit_code"), "timed_out": bool(run.get("timed_out")),
            "duration_seconds": run.get("duration_seconds"),
            "stdout": redact(run.get("stdout", ""))[-3000:],
            "stderr": redact(run.get("stderr", ""))[-1500:]}


def _files(evidence):
    block = evidence.get("evidence")
    if not block:
        return {"available": False, "added": [], "modified": [], "deleted": [],
                "renamed": [], "previews": [], "exclusions": [],
                "inspection_failures": [], "git_status": "", "summary": {}}
    changes = block.get("changes", {})
    return {"available": True,
            "added": changes.get("added", []), "modified": changes.get("modified", []),
            "deleted": changes.get("deleted", []), "renamed": changes.get("renamed", []),
            "previews": block.get("previews", []),
            "exclusions": block.get("skipped", [])[:200],
            "inspection_failures": block.get("inspection_failures", []),
            "git_status": (block.get("git") or {}).get("status", "")[:3000],
            "summary": block.get("summary", {})}


def evidence_view(snapshot, task_state):
    evidence = snapshot.get("evidence", {})
    parts = {"browser": label_stage(evidence.get("browser")),
             "discovery": label_stage(evidence.get("discovery")),
             "quality": label_stage(evidence.get("quality"))}
    tests = _tests(evidence)
    engineer = _engineer(evidence.get("engineer_run"))
    review_state = {"accepted": "PASSED", "awaiting_review": "AWAITING REVIEW",
                    "failed": "FAILED"}.get(task_state, "SKIPPED")
    auth_state = "AWAITING REVIEW" if task_state == "awaiting_approval" else (
        "FAILED" if task_state == "rejected" else "PASSED")
    review = snapshot.get("review", {})
    return {
        "round": snapshot.get("round"),
        "pipeline": [
            {"key": "authorization", "label": "Owner authorization", "state": auth_state},
            {"key": "engineering", "label": "Claude Code engineering", "state": engineer["state"]},
            {"key": "tests", "label": "Independent tests", "state": tests["state"]},
            {"key": "inspection", "label": "Browser & API inspection",
             "state": _inspection_state(parts), "parts": parts},
            {"key": "review", "label": "Review and owner acceptance", "state": review_state},
        ],
        "accept_blockers": accept_blockers(snapshot),
        "engineer": engineer, "tests": tests, "files": _files(evidence),
        "exclusions_total": len((evidence.get("evidence") or {}).get("skipped", [])),
        "review": {"verdict": review.get("verdict"), "reason": review.get("reason"),
                   "reviewer": review.get("reviewer"), "instruction": review.get("instruction")},
        "failure": snapshot.get("failure"),
        "configuration": snapshot.get("configuration"),
    }
