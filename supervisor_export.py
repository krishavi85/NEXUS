"""Owner-controlled offline evidence export for interactive ChatGPT inspection.

Nothing is uploaded to GitHub or the OpenAI API. The user must review the
resulting ZIP and explicitly attach it to a ChatGPT conversation.
"""
import hashlib
import io
import json
import zipfile
from pathlib import Path

from supervisor_core import Store, encode
from supervisor_engine import REPORTS, latest_report, safe_excerpt


def build_bundle(store, task_id, destination, *, include_diff=False,
                 include_screenshot=False, reports_root=REPORTS):
    task = store.task(task_id)
    if task["state"] not in ("awaiting_review", "accepted", "failed"):
        raise ValueError("Task must be finished or failed before exporting")
    round_number = task["round_number"]
    source = latest_report(task_id, round_number, reports_root)
    if source is None:
        raise ValueError("No report exists for this task")
    report = json.loads(source.read_text(encoding="utf-8"))
    evidence = report["evidence"]
    tests = evidence.get("tests", [])
    browser = evidence.get("browser", {})
    assertions = browser.get("assertions", [])
    browser_failures = [
        {"kind": safe_excerpt(str(item.get("kind", "")), 100),
         "selector": safe_excerpt(str(item.get("selector", "")), 250),
         "expect_text": safe_excerpt(str(item.get("expect_text", "")), 250)}
        for item in assertions if not item.get("passed")][:20]
    browser_errors = [safe_excerpt(str(item), 350)
                      for item in browser.get("page_errors", [])[:10]]
    discovered = evidence.get("discovery", {})
    discovery_failures = [
        {"kind": safe_excerpt(str(item.get("kind", "")), 80),
         "path": safe_excerpt(str(item.get("path", "")), 150),
         "viewport": safe_excerpt(str(item.get("viewport", "")), 50)}
        for item in discovered.get("findings", [])[:30]]
    quality = evidence.get("quality", {})
    quality_failures = [
        {"kind": safe_excerpt(str(item.get("kind", "")), 80),
         "severity": safe_excerpt(str(item.get("severity", "")), 20),
         "path": safe_excerpt(str(item.get("path", "")), 150),
         "viewport": safe_excerpt(str(item.get("viewport", "")), 50)}
        for item in quality.get("findings", [])[:30]]
    manifest = {
        "schema": 1,
        "task_id": task_id,
        "project": task["project"],
        "round": round_number,
        "branch": task["branch"],
        "task_state": task["state"],
        "verdict": report.get("review"),
        "test_state": evidence.get("tests_state", "unverified"),
        "tests": [{"command": t.get("argv", []), "returncode": t.get("code")}
                  for t in tests],
        "source_files_scanned": evidence.get("source", {}).get("file_count"),
        "browser_state": browser.get("state"),
        "browser_http_status": browser.get("http_status"),
        "browser_assertions_passed": sum(1 for item in assertions
                                         if item.get("passed")),
        "browser_assertions_total": len(assertions),
        "browser_failed_assertions": browser_failures,
        "browser_page_errors": browser_errors,
        "discovery_state": discovered.get("state", "not-configured"),
        "discovery_pages_inspected": len(discovered.get("pages", [])),
        "discovery_routes_visited": len(discovered.get("visited_paths", [])),
        "discovery_defect_count": len(discovered.get("findings", [])),
        "discovery_findings": discovery_failures,
        "quality_state": quality.get("state", "not-configured"),
        "quality_findings_count": len(quality.get("findings", [])),
        "quality_pages_inspected": len(quality.get("pages", [])),
        "quality_api_checked": len(quality.get("api", [])),
        "quality_findings": quality_failures,
        "diff_included": include_diff,
        "screenshot_included": False,
        "notice": (
            "Generated from local task evidence; NOT proof of a live ChatGPT "
            "review. Review the archive for sensitive information before sharing."
        ),
    }
    lines = [
        "# Claude–ChatGPT supervisor evidence",
        "",
        f"Task: {task_id}  Project: {task['project']}  Round: {round_number}",
        "Review verdict: " + str(report.get("review", {}).get("verdict")),
        "Tests: " + str(evidence.get("tests_state", "not configured")),
        "Browser: " + str(browser.get("state")),
        "Browser HTTP status: " + str(browser.get("http_status")),
        "Browser checks: " + str(sum(1 for a in assertions if a.get("passed"))) +
        "/" + str(len(assertions)) + " passed",
        "",
        "## Browser inspector findings",
        "",
        "Failed assertions (redacted):",
        safe_excerpt(encode(browser_failures), 3000),
        "",
        "JavaScript/console errors (redacted):",
        safe_excerpt(encode(browser_errors), 2000),
        "",
        "## Phase 2 route and responsive inspection",
        "",
        "State: " + str(discovered.get("state", "not-configured")),
        "Pages/viewports inspected: " + str(len(discovered.get("pages", []))),
        "Unique routes visited: " + str(len(discovered.get("visited_paths", []))),
        "Defects: " + str(len(discovered.get("findings", []))),
        "Findings (redacted, bounded):",
        safe_excerpt(encode(discovery_failures), 4000),
        "",
        "## Phase 3 quality and accessibility checks",
        "",
        "State: " + str(quality.get("state", "not-configured")),
        "Page/viewport inspections: " + str(len(quality.get("pages", []))),
        "Explicit API GET probes: " + str(len(quality.get("api", []))),
        "Findings: " + str(len(quality.get("findings", []))),
        "Bounded redacted findings (no API bodies or page text):",
        safe_excerpt(encode(quality_failures), 4500),
        "",
        "## Authorized development objective",
        "",
        safe_excerpt(report.get("objective", ""), 3000),
        "",
        "## Engineer report (unverified claim)",
        "",
        safe_excerpt(report.get("engineer", ""), 4000),
        "",
        "## Inspector findings",
        "",
        safe_excerpt(encode(report.get("review", {})), 2500),
        "",
        "## Source scan notes",
        "",
        safe_excerpt(encode(evidence.get("source", {}).get("notes", [])[:30]), 3000),
        "",
        "## Configured test results",
    ]
    for test in tests[:8]:
        lines.extend(["", "Command: " + safe_excerpt(encode(test.get("argv", [])), 700),
                      "Exit status: " + str(test.get("code")),
                      "Output (redacted, truncated):",
                      safe_excerpt(test.get("output", ""), 5000)])
    lines.extend([
        "", "## Evidence boundaries",
        "",
        "This archive does not contain the full project repository. "
        "A passing test only proves that specific command completed successfully. "
        "Browser screenshot analysis is not automatic in local deterministic mode. "
        "No file merge, push or deployment is authorized by this report.",
    ])
    dest = Path(destination).expanduser().resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.suffix.lower() != ".zip":
        raise ValueError("Evidence destination must use .zip extension")
    if dest.exists():
        raise ValueError("Destination exists; choose another filename to prevent overwriting")
    diff_text = None
    if include_diff:
        diff_text = safe_excerpt(evidence.get("diff", ""), 18000)
        if evidence.get("new_file_previews"):
            diff_text += "\n\n# Untracked new-file excerpts\n"
            for item in evidence["new_file_previews"][:6]:
                diff_text += "\n## " + item.get("path", "") + "\n"
                diff_text += safe_excerpt(item.get("content", ""), 1100)
        if not diff_text.strip():
            diff_text = "# No tracked diff or new-file previews were available.\n"
    screenshot_path = source.with_suffix(".png")
    if include_screenshot:
        if not screenshot_path.exists():
            raise ValueError("Requested screenshot is not available")
        if screenshot_path.stat().st_size > 8_000_000:
            raise ValueError("Screenshot exceeds eight megabytes")
        manifest["screenshot_included"] = True
        manifest["screenshot_sha256"] = hashlib.sha256(screenshot_path.read_bytes()).hexdigest()
    with zipfile.ZipFile(dest, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("review/summary.md", "\n".join(lines))
        archive.writestr("review/manifest.json", encode(manifest))
        if diff_text is not None:
            archive.writestr("review/source-changes.patch", diff_text)
        if include_screenshot:
            archive.write(screenshot_path, "review/application.png")
    store.log(task_id, "exported", "Private offline review bundle generated. "
              "Files/code included: " + str(include_diff) +
              "; screenshot included: " + str(include_screenshot))
    return dest
