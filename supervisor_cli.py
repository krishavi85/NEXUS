"""Claude–ChatGPT Bridge v0.2 command line, state changes and worker."""
import argparse
import json
import os
import sys
import time
from pathlib import Path

from nexus_projects import record_revision
from supervisor_core import (DB, REGISTRY, REPORTS, TREES, Store, encode,
                             git, inspect, projects_read, projects_write,
                             validate_project)
from supervisor_engine import (tree_base_for, accept_task, approve_task, latest_report, ClaudeEngineer, Reviewer, file_for,
                               publish_redacted, run_task)
from supervisor_lock import WorkerLock
from nexus_codex import CodexSupervisor
from nexus_loop import Loop
from nexus_memory import Memory
from supervisor_export import build_bundle
from supervisor_app_lifecycle import detect_framework


def parser():
    p = argparse.ArgumentParser(description="Claude Code supervisor v0.2 (no Codex)")
    p.add_argument("--registry", type=Path, default=REGISTRY)
    p.add_argument("--database", type=Path, default=DB)
    sub = p.add_subparsers(dest="action", required=True)
    r = sub.add_parser("register", help="Register a trusted local project")
    r.add_argument("name")
    r.add_argument("path")
    r.add_argument("--tests-json", default="[]", help="JSON list of argv lists")
    r.add_argument("--url", help="Optional running loopback site")
    r.add_argument("--browser-checks-json", default="{}",
                   help="Trusted browser checks JSON; clicks require allow_clicks=true and may cause side effects")
    r.add_argument("--launch-json", default="null",
                   help="Optional explicit app argv, port_arg, ready_path and timeout JSON")
    r.add_argument("--authorize-launch", action="store_true",
                   help="Consent to execute registered app command on approved task worktrees")
    r.add_argument("--discovery-json", default="null",
                   help="Owner-approved exact HTTP routes, viewport matrix and page limit")
    r.add_argument("--authorize-discovery", action="store_true",
                   help="Consent to additional GET browser visits in approved isolated app")
    r.add_argument("--quality-json", default="null",
                   help="Owner-approved quality checks: accessibility, keyboard, API GET, timing, strict PNG hashes")
    r.add_argument("--authorize-quality", action="store_true",
                   help="Consent to additional local GET/API and browser quality probes")
    sub.add_parser("projects", help="Show configured projects")
    profile = sub.add_parser("profile", help="Passive framework detection; no execution")
    profile.add_argument("project")
    ins = sub.add_parser("inspect", help="Source inventory plus optional trusted tests and browser interactions")
    ins.add_argument("project")
    ins.add_argument("--run-tests", action="store_true")
    ins.add_argument("--screenshot", action="store_true")
    queue = sub.add_parser("queue", help="Queue work requiring explicit approval")
    queue.add_argument("project")
    queue.add_argument("objective")
    approve = sub.add_parser("approve", help="Authorize up to N isolated edit rounds")
    approve.add_argument("id", type=int)
    approve.add_argument("--rounds", type=int, default=2)
    reject = sub.add_parser("reject")
    reject.add_argument("id", type=int)
    sub.add_parser("status")
    history = sub.add_parser("history")
    history.add_argument("id", type=int)
    report = sub.add_parser("report")
    report.add_argument("id", type=int)
    accepted = sub.add_parser("accept", help="Record human acceptance; does not merge")
    accepted.add_argument("id", type=int)
    rejected = sub.add_parser("discard", help="Destroy isolated worktree after confirmation")
    rejected.add_argument("id", type=int)
    rejected.add_argument("--confirm", action="store_true")
    publish = sub.add_parser("publish", help="Owner-opt-in redacted GitHub evidence")
    publish.add_argument("id", type=int)
    publish.add_argument("--repo", required=True)
    publish.add_argument("--issue", type=int, required=True)
    worker = sub.add_parser("work", help="Process one approved task, or loop")
    worker.add_argument("--loop", action="store_true")
    worker.add_argument("--interval", type=int, default=20)
    worker.add_argument("--reviewer", choices=("local", "api"), default="local")
    worker.add_argument("--confirm-api-costs", action="store_true")
    worker.add_argument("--confirm-api-evidence-sharing", action="store_true",
                        help="Allow sending source excerpts and test output to API reviewer")
    worker.add_argument("--share-screenshots", action="store_true")
    export = sub.add_parser("export", help="Export private review ZIP for an active ChatGPT conversation")
    export.add_argument("id", type=int)
    export.add_argument("--output", type=Path, required=True)
    export.add_argument("--include-diff", action="store_true", help="Explicitly include source diff excerpts")
    export.add_argument("--include-screenshot", action="store_true", help="Explicitly include UI screenshot")
    gui = sub.add_parser("gui", help="Launch NEXUS local web Command Center")
    gui.add_argument("--no-browser", action="store_true",
                     help="Start loopback NEXUS without opening a browser window")
    sub.add_parser("gui-classic", help="Launch the legacy Tkinter dashboard")
    plan = sub.add_parser("supervise-plan", help="The supervisor (Codex, ChatGPT sign-in) plans a roadmap")
    plan.add_argument("project")
    plan.add_argument("goal")
    step = sub.add_parser("supervise-run", help="Run one planned phase with Claude Code and the supervisor")
    step.add_argument("phase", type=int)
    step.add_argument("--approve", action="store_true", help="Your approval for Claude Code to edit this phase")
    step.add_argument("--rounds", type=int, default=3)
    done = sub.add_parser("supervise-finish", help="Close a phase after you accepted and merged its work")
    done.add_argument("phase", type=int)
    done.add_argument("--owner-reviewed", action="store_true",
                      help="Close it on your own review although the supervisor did not accept it")
    for command in (plan, step, done):
        command.add_argument("--share-with-openai", action="store_true",
                             help="Consent to send this project's files to OpenAI through Codex")
    state = sub.add_parser("supervise-status", help="Roadmap and agent conversations")
    state.add_argument("project")
    state.add_argument("--conversation", help="Print every message of one conversation")
    return p


def supervise(args):
    if args.action == "supervise-status":
        memory = Memory(args.database)
        try:
            if args.conversation:
                print(encode(memory.conversation(args.conversation)))
            else:
                print(encode({"phases": memory.phases(args.project),
                              "conversations": memory.conversations(args.project)}))
        finally:
            memory.close()
        return 0
    home = Path(args.database).parent
    loop = Loop(args.database, args.registry, home / "reports", home / "worktrees", CodexSupervisor(),
                ClaudeEngineer(), share=args.share_with_openai)
    try:
        if args.action == "supervise-plan":
            loop.plan(args.project, args.goal)
            print(encode(loop.memory.phases(args.project)))
        elif args.action == "supervise-run":
            print(encode(loop.run_phase(args.phase, owner_approved=args.approve, rounds=args.rounds)))
        else:
            print(encode(loop.finish_phase(args.phase, args.owner_reviewed)))
    finally:
        loop.close()
    return 0


def main(argv=None):
    args = parser().parse_args(argv)
    if args.action.startswith("supervise-"):
        return supervise(args)
    projects = projects_read(args.registry)
    if args.action == "register":
        configured_launch = json.loads(args.launch_json)
        if configured_launch is not None and not args.authorize_launch:
            raise ValueError("Provide --authorize-launch to allow your explicit "
                             "application startup command to execute during "
                             "approved inspection tasks")
        configured_discovery = json.loads(args.discovery_json)
        if not isinstance(configured_discovery, (dict, type(None))):
            raise ValueError("Discovery configuration must be a JSON object or null")
        if (configured_discovery and configured_discovery.get("enabled") and
                not args.authorize_discovery):
            raise ValueError("Provide --authorize-discovery to permit configured "
                             "browser route visits, which may have side effects")
        configured_quality = json.loads(args.quality_json)
        if not isinstance(configured_quality, (dict, type(None))):
            raise ValueError("Phase 3 quality JSON must be an object or null")
        if (configured_quality and configured_quality.get("enabled")
                and not args.authorize_quality):
            raise ValueError("Provide --authorize-quality to run additional "
                             "GET/API and browser inspections")
        project = validate_project(
            args.name, args.path, json.loads(args.tests_json), args.url,
            json.loads(args.browser_checks_json), configured_launch,
            configured_discovery, configured_quality)
        projects[args.name] = project
        projects_write(projects, args.registry)
        record_revision(args.registry, args.name, project)
        print("Registered " + args.name + " -> " + project["path"])
        return 0
    if args.action == "projects":
        print(encode(projects))
        return 0
    if args.action == "profile":
        profile_config = projects[args.project]
        print(encode({"project": args.project,
                      "frameworks": detect_framework(profile_config["path"]),
                      "launch_configured": profile_config.get("launch") is not None,
                      "discovery_enabled": profile_config.get("discovery", {}).get("enabled", False),
                      "quality_enabled": bool((profile_config.get("quality") or {}).get("enabled")),
                      "no_commands_executed": True}))
        return 0
    if args.action == "inspect":
        config = projects[args.project]
        report = inspect(
            config["path"], config.get("tests", []) if args.run_tests else [],
            config.get("url"),
            REPORTS / "manual" / (args.project + ".png") if args.screenshot else None,
            browser_checks=config.get("browser_checks"))
        print(encode(report))
        return 0
    if args.action == "gui":
        from nexus_server import serve
        return serve(args.registry, args.database,
                     open_browser=not args.no_browser)
    if args.action == "gui-classic":
        from supervisor_gui import run_gui
        return run_gui(args.registry, args.database)
    store = Store(args.database)
    try:
        if args.action == "queue":
            if args.project not in projects:
                raise ValueError("Register project first")
            num = store.queue(args.project, args.objective)
            print("Queued task #" + str(num) + "; owner approval required.")
        elif args.action == "approve":
            approve_task(store, args.id, args.rounds, projects.get(store.task(args.id)["project"]))
            print("Authorized isolated local edits, maximum rounds: " + str(args.rounds))
        elif args.action == "reject":
            store.change(args.id, "awaiting_approval", "rejected")
        elif args.action == "status":
            for row in store.tasks():
                print("#{id} {project} {state} round={round_number}/{max_rounds} {objective}".format(
                    **{**row, "objective": row["objective"][:60]}))
        elif args.action == "history":
            print(encode(store.events(args.id)))
        elif args.action == "report":
            row = store.task(args.id)
            file = latest_report(args.id, row["round_number"])
            if file is None:
                raise ValueError("No evidence report has been generated")
            print(file.read_text(encoding="utf-8"))
        elif args.action == "accept":
            accept_task(store, args.id)
            print("Accepted. No changes were merged, pushed or deployed.")
        elif args.action == "publish":
            publish_redacted(store, args.id, args.repo, args.issue)
            print("Published a sanitized summary to the chosen private issue")
        elif args.action == "export":
            path = build_bundle(store, args.id, args.output,
                                include_diff=args.include_diff,
                                include_screenshot=args.include_screenshot)
            print("Created PRIVATE local ZIP: " + str(path))
            print("Review contents for sensitive data before attaching to ChatGPT.")
        elif args.action == "discard":
            row = store.task(args.id)
            if not args.confirm:
                raise ValueError("Use --confirm to remove worktree and uncommitted edits")
            if row["state"] not in ("awaiting_review", "failed", "accepted", "rejected"):
                raise ValueError("Cannot discard active or pending task")
            if not row["worktree"]:
                raise ValueError("No worktree exists for this task")
            base = tree_base_for(store, args.id, TREES).resolve()
            tree = Path(row["worktree"]).resolve(strict=True)
            if base not in tree.parents:
                raise RuntimeError("Worktree path is outside managed storage")
            root = Path(projects[row["project"]]["path"]).resolve(strict=True)
            result = git(root, "worktree", "remove", "--force", str(tree))
            if result["code"]:
                raise RuntimeError("Could not discard task worktree")
            store.change(args.id, row["state"], "discarded")
            print("Isolated worktree removed. Branch retained for manual cleanup.")
        elif args.action == "work":
            if args.interval < 5:
                raise ValueError("Polling interval must be at least five seconds")
            with WorkerLock(Path(args.database).parent / 'worker.lock'):
                store.recover()
                reviewer = Reviewer(args.reviewer, args.confirm_api_costs,
                                    args.share_screenshots, args.confirm_api_evidence_sharing)
                engineer = ClaudeEngineer()
                while True:
                    ready = next((t for t in reversed(store.tasks())
                                  if t["state"] == "approved"), None)
                    if ready:
                        run_task(store, ready["id"], projects, engineer, reviewer)
                        print("Task #" + str(ready["id"]) + " requires owner acceptance")
                    if not args.loop:
                        break
                    time.sleep(args.interval)
        return 0
    finally:
        store.close()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (KeyError, OSError, ValueError, RuntimeError) as err:
        print("Error: " + str(err), file=sys.stderr)
        raise SystemExit(1)
