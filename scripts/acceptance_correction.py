"""Real Codex + real Claude Code, with one deliberately injected defect, to exercise the correction loop.

FAULT INJECTION, stated plainly: after Claude Code's first reply in the phase, this script changes the
discount boundary in the worktree from "100 or more" to "more than 100" AND puts test_inventory.py back to its
original content, so the configured tests still pass with the defect in place. No model reply is edited or
invented. Only Codex's review can catch this one (when a test fails NEXUS writes the correction itself, without
Codex): Codex has to name the unmet requirement and write the correction, and Claude Code has to make it. The script then starts the release NEXUS.exe on the same data and checks the
recorded history is there.

Usage: acceptance_correction.py <path to NEXUS.exe> [output.json]   (subscriptions only, no API key)
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from acceptance_supervised import FILES                                     # the same disposable project

GOAL = ("In one single phase, make order_total in inventory.py match README.md, including the discount at exactly "
        "100.00, and add unittest cases for that boundary. Leave low_stock for later.")
BOUNDARY = re.compile(r">=(\s*(?:Decimal\(\s*[\"'])?100)")
exe = Path(sys.argv[1])
out_file = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "docs" / "evidence" / "correction-acceptance.json"
base = Path(tempfile.mkdtemp(prefix="nexus-correction-"))
home, repo = base / "home", base / "repo"
os.environ["NEXUS_HOME"] = str(home)
checks = []


def check(name, ok, detail=""):
    checks.append({"check": name, "ok": bool(ok), "detail": str(detail)[:600]})
    print(("PASS " if ok else "FAIL ") + name, str(detail)[:200], flush=True)


def git(*args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          encoding="utf-8").stdout.strip()


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def restarted_overview():
    """What a freshly started release build shows for the same data folder."""
    cdp = port()
    app = subprocess.Popen([str(exe), "--data-dir", str(home), "--test-cdp-port", str(cdp)])
    try:
        with sync_playwright() as pw:
            browser = None
            for _ in range(120):
                try:
                    browser = pw.chromium.connect_over_cdp("http://127.0.0.1:%d" % cdp, timeout=5000)
                    if browser.contexts and browser.contexts[0].pages:
                        break
                except Exception:
                    time.sleep(0.5)
            page = browser.contexts[0].pages[0]
            page.wait_for_selector("#connectionIndicator:has-text('LOCAL AUTHENTICATED')", timeout=60000)
            return page.evaluate("""async () => (await fetch("/api/supervisor/inventory", {cache: "no-store",
                headers: {"X-Nexus-Token": sessionStorage.getItem("nexus_launch_token")}})).json()""")
    finally:
        subprocess.run(["taskkill", "/PID", str(app.pid), "/T", "/F"], capture_output=True)
        app.wait(timeout=30)


def main():
    from nexus_codex import CodexSupervisor
    from nexus_loop import Loop
    from nexus_server import NexusController
    from supervisor_evidence import redact
    from supervisor_engine import ClaudeEngineer

    injected = []

    class InjectingEngineer(ClaudeEngineer):
        def ask(self, prompt, path, session=None):
            answer = super().ask(prompt, path, session)
            if not injected:
                target = Path(path) / "inventory.py"
                before = target.read_text(encoding="utf-8")
                after, count = BOUNDARY.subn(r">\1", before)
                if count:
                    target.write_text(after, encoding="utf-8")
                (Path(path) / "test_inventory.py").write_text(FILES["test_inventory.py"], encoding="utf-8")
                injected.append({"replacements": count, "change": "after Claude's first reply: inventory.py boundary "
                                 "'>= 100' changed to '> 100'; test_inventory.py restored to the original"})
            return answer

    repo.mkdir()
    for name, text in FILES.items():
        (repo / name).write_text(text, encoding="utf-8")
    git("init", "-q", "-b", "main")
    git("config", "user.name", "acceptance")
    git("config", "user.email", "acceptance@example.invalid")
    git("add", "-A")
    git("commit", "-qm", "base with defects")

    controller = NexusController(registry=home / "projects.json", database=home / "supervisor.sqlite3",
                                 reports=home / "reports", tree_base=home / "worktrees")
    controller.register({"name": "inventory", "authorization": {}, "config": {
        "path": str(repo), "tests": [["python", "-m", "unittest"]], "browser_checks": {}, "launch": None,
        "discovery": None, "quality": None, "url": None}})
    loop = Loop(controller.database, controller.registry, controller.reports, controller.tree_base,
                CodexSupervisor(), InjectingEngineer(), share=True)
    record = {"goal": GOAL, "fault_injection": injected}
    try:
        ids = loop.plan("inventory", GOAL)
        record["plan"] = loop.memory.phases("inventory")
        result = loop.run_phase(ids[0], owner_approved=True, rounds=3)
        record["phase"] = result
        messages = loop.memory.conversation(result["conversation"])
        record["conversation"] = messages
        check("the defect was injected", injected and injected[0]["replacements"] >= 1, injected)
        exchange = [(m["sender"], m["recipient"], m["instructions"]) for m in messages]
        first_check = next((i for i, m in enumerate(exchange) if m[0] == "verifier"), None)
        check("the configured tests passed despite the defect, so only a review could catch it",
              first_check is not None and '"checks": "REVIEW"' in exchange[first_check][2])
        after = exchange[first_check + 1] if first_check is not None else ("", "", "")
        check("Codex's first review wrote a correction naming the injected defect",
              after[:2] == ("supervisor", "engineer") and after[2].startswith("Correction:") and
              re.search(r">=|100|boundary|threshold|at least|or more", after[2], re.I), after[2])
        sent = [m[2] for m in exchange if m[:2] == ("supervisor", "engineer") and "ROUND 2/" in m[2]]
        check("NEXUS sent that correction to Claude Code in round 2",
              bool(sent) and after[2].partition("Correction:")[2].strip()[:120] in sent[0])
        check("the phase ended verified, awaiting the owner", result["state"] == "awaiting_acceptance",
              result["state"] + " " + result["reason"])
        if result["state"] == "awaiting_acceptance":
            task = result["mission"]
            controller.mutate("accept", {"id": task})
            preview = controller.delivery_preview(task, "main")
            controller.mutate("delivery-commit", {"id": task, "token": preview["commit_token"], "message": "Phase",
                                                  "files": [f["path"] for f in preview["files"]], "authorize": True})
            token = controller.delivery_preview(task, "main")["merge"]["token"]
            controller.mutate("delivery-merge", {"id": task, "target": "main", "token": token, "authorize": True})
            loop.finish_phase(ids[0])
            check("the merged code has the corrected boundary",
                  bool(BOUNDARY.search((repo / "inventory.py").read_text(encoding="utf-8"))))
        stored = loop.memory.conversation(result["conversation"])
    finally:
        loop.close()

    seen = restarted_overview()
    record["after_restart"] = seen
    check("release NEXUS.exe shows the phase after a restart",
          [p["state"] for p in seen.get("phases", [])][:1] == ["completed"], seen.get("phases"))
    check("release NEXUS.exe shows the same conversation after a restart",
          [(m["sender"], m["recipient"]) for m in seen.get("messages", [])] ==
          [(m["sender"], m["recipient"]) for m in stored][-len(seen.get("messages", [])):] and
          len(seen.get("messages", [])) > 0, len(seen.get("messages", [])))

    private = {str(base): "<disposable>", str(base.resolve()): "<disposable>", str(ROOT): "<nexus>",
               str(Path.home()): "<home>"}

    def clean(value):
        if isinstance(value, dict):
            return {key: clean(item) for key, item in value.items()}
        if isinstance(value, list):
            return [clean(item) for item in value]
        if not isinstance(value, str):
            return value
        for folder, label in private.items():
            for form in (folder.replace("\\", "\\\\"), folder.replace("\\", "/"), folder):
                value = value.replace(form, label)
        return redact(value)

    record["checks"] = checks
    out_file.write_text(json.dumps(clean(record), indent=1, ensure_ascii=False) + "\n", encoding="utf-8",
                        newline="\n")
    failures = [c for c in checks if not c["ok"]]
    print("%d checks, %d failed" % (len(checks), len(failures)))
    shutil.rmtree(base, ignore_errors=True)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
