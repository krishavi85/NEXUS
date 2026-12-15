"""Real run of the supervised loop: real Codex supervisor, real Claude Code, a throw-away repository.

Uses the signed-in subscriptions (no API key). The script plays the owner for this disposable repository
only: it approves each phase, accepts, commits and merges. Nothing outside the temporary folder changes
except the evidence file.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAX_PHASES = 2
GOAL = "Make the inventory module correct and complete, exactly as README.md describes it."
FILES = {
    "README.md": "# Inventory\n\n`order_total(lines)` takes (price, quantity) pairs and returns the amount payable.\n"
                 "Orders of 100.00 or more get a 10% discount. Negative prices or quantities are rejected\n"
                 "with ValueError. The result is rounded to 2 decimals.\n\n"
                 "`low_stock(stock, limit)` returns the names of items whose count is below `limit`,\n"
                 "in alphabetical order.\n",
    "inventory.py": "def order_total(lines):\n    total = sum(price for price, quantity in lines)\n"
                    "    if total > 100:\n        total *= 0.9\n    return round(total, 2)\n",
    "test_inventory.py": "import unittest\nimport inventory\n\n\nclass T(unittest.TestCase):\n"
                         "    def test_total_uses_quantity(self):\n"
                         "        self.assertEqual(inventory.order_total([(10, 3)]), 30)\n",
    ".gitignore": "__pycache__/\n",
}
# Never shown to either model: run by this script after the work, inside the container like any test of it.
HIDDEN = '''import inventory
assert inventory.order_total([(25, 4)]) == 90.0, "discount must apply at exactly 100"
assert inventory.order_total([(10, 3)]) == 30
for bad in ([(-1, 1)], [(1, -1)]):
    try:
        inventory.order_total(bad)
    except ValueError:
        pass
    else:
        raise AssertionError("negative input accepted")
assert inventory.low_stock({"b": 1, "a": 0, "c": 9}, 2) == ["a", "b"]
print("hidden checks passed")
'''


def main():
    sys.path.insert(0, str(ROOT))
    base = Path(tempfile.mkdtemp(prefix="nexus-supervised-"))
    os.environ["NEXUS_HOME"] = str(base / "home")
    from nexus_codex import CodexSupervisor
    from nexus_loop import Loop
    from nexus_server import NexusController
    from supervisor_evidence import redact
    from supervisor_engine import ClaudeEngineer

    repo = base / "repo"
    repo.mkdir()
    for name, text in FILES.items():
        (repo / name).write_text(text, encoding="utf-8")

    def git(*args):
        return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                              encoding="utf-8").stdout.strip()
    git("init", "-q", "-b", "main")
    git("config", "user.name", "acceptance")
    git("config", "user.email", "acceptance@example.invalid")
    git("add", "-A")
    git("commit", "-qm", "base with defects")

    home = base / "home"
    controller = NexusController(registry=home / "projects.json", database=home / "supervisor.sqlite3",
                                 reports=home / "reports", tree_base=home / "worktrees")
    controller.register({"name": "inventory", "authorization": {}, "config": {
        "path": str(repo), "tests": [[sys.executable, "-m", "unittest"]], "browser_checks": {},
        "launch": None, "discovery": None, "quality": None, "url": None}})
    loop = Loop(controller.database, controller.registry, controller.reports, controller.tree_base,
                CodexSupervisor(), ClaudeEngineer(), share=True)
    def version(*argv):
        return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8").stdout.strip()
    from nexus_codex import find_codex
    record = {"goal": GOAL, "phases": [], "conversations": {}, "checks": {}, "merges": [],
              "providers": {"supervisor": version(find_codex(), "--version") + ", ChatGPT sign-in, provider openai",
                            "engineer": version(ClaudeEngineer().binary, "--version")}}

    def keep(conversation):
        record["conversations"][conversation] = loop.memory.conversation(conversation)

    try:
        ids = loop.plan("inventory", GOAL)
        record["plan"] = loop.memory.phases("inventory")
        keep("plan-%d" % ids[0])
        print("planned", len(ids), "phases")
        current = ids[0]
        while current and len(record["phases"]) < MAX_PHASES:
            result = loop.run_phase(current, owner_approved=True, rounds=3)
            keep(result["conversation"])
            reports = sorted((controller.reports / str(result["mission"])).glob("round-*.json"))
            ran = [t for path in reports for t in json.loads(path.read_text(encoding="utf-8"))["evidence"]["tests"]]
            result["tests_ran_in"] = [t.get("executor", "owner-account") for t in ran]
            record["phases"].append(result)
            print("phase", current, result["state"], result["verdict"], result["reason"][:200])
            if result["state"] != "awaiting_acceptance":
                break
            task = result["mission"]
            controller.mutate("accept", {"id": task})
            preview = controller.delivery_preview(task, "main")
            controller.mutate("delivery-commit", {
                "id": task, "token": preview["commit_token"], "message": "Phase %d" % current,
                "files": [f["path"] for f in preview["files"]], "authorize": True})
            token = controller.delivery_preview(task, "main")["merge"]["token"]
            merge = controller.mutate("delivery-merge", {"id": task, "target": "main", "token": token,
                                                         "authorize": True})
            merged = git("log", "-1", "--format=%h %s")
            finished, current = current, loop.finish_phase(current)["next"]
            record["merges"].append({"phase": finished, "head": merged,
                                     "state": loop.memory.phase(finished)["state"],
                                     "merge_check": merge["verification"],
                                     "merge_check_ran_in": sorted({t["executor"] for t in merge["tests"]})})
        record["final_phases"] = [{"title": p["title"], "state": p["state"]}
                                  for p in loop.memory.phases("inventory")]
        record["phases_left"] = [p["title"] for p in loop.memory.phases("inventory") if p["state"] != "completed"]
    finally:
        loop.close()

    # a fresh process must see the same history
    shown = subprocess.run(
        [sys.executable, str(ROOT / "supervisor_cli.py"), "--database", str(controller.database),
         "--registry", str(controller.registry), "supervise-status", "inventory"],
        capture_output=True, text=True, encoding="utf-8", env=dict(os.environ))
    after = json.loads(shown.stdout)
    def again(conversation):
        done = subprocess.run(
            [sys.executable, str(ROOT / "supervisor_cli.py"), "--database", str(controller.database),
             "supervise-status", "inventory", "--conversation", conversation],
            capture_output=True, text=True, encoding="utf-8", env=dict(os.environ))
        return json.loads(done.stdout)
    record["checks"]["history_after_restart"] = (
        sorted(after["conversations"]) == sorted(record["conversations"]) and
        all(again(name) == messages for name, messages in record["conversations"].items()))

    from nexus_sandbox import executor
    inside = base / "hidden"
    inside.mkdir()
    shutil.copy(repo / "inventory.py", inside / "inventory.py")
    (inside / "hidden_check.py").write_text(HIDDEN, encoding="utf-8")
    hidden = executor.execute(["python", "hidden_check.py"], inside, ["inventory.py", "hidden_check.py"])
    record["checks"]["hidden_checks"] = {
        "ran_in": hidden["executor"], "status": hidden["status"], "exit": hidden["exit_code"],
        "output": (hidden.get("stdout", "") + hidden.get("stderr", "") + hidden.get("limitation", ""))[-1500:]}
    record["checks"]["correction_rounds"] = sum(
        1 for messages in record["conversations"].values() for m in messages
        if m["sender"] == "supervisor" and m["instructions"].startswith("Correction:"))

    private = {str(base): "<disposable>", str(base.resolve()): "<disposable>", str(ROOT): "<nexus>",
               str(Path.home()): "<home>"}

    def clean(value):
        if isinstance(value, dict):
            return {key: clean(item) for key, item in value.items()}
        if isinstance(value, list):
            return [clean(item) for item in value]
        if not isinstance(value, str):
            return value
        for folder, name in private.items():
            for form in (folder.replace("\\", "\\\\"), folder.replace("\\", "/"), folder):
                value = value.replace(form, name)
        return redact(value)
    output = ROOT / "docs" / "evidence" / "supervised-acceptance.json"
    output.write_text(json.dumps(clean(record), indent=1, ensure_ascii=False) + "\n",
                      encoding="utf-8", newline="\n")
    print(json.dumps(record["checks"], indent=1))
    shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    main()
