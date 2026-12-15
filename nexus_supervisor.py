"""The Supervisor page: what it is shown, and the three things the owner can do from it.

Every rule is the loop's own. This module only runs the loop off the window's thread and reports on it.
"""
import json
import threading
import time

import nexus_failures as failures
import nexus_sandbox.mission as sandbox
from nexus_loop import MAX_ATTEMPTS, Loop, merge_failure, stale
from nexus_memory import Memory
from supervisor_core import git, projects_read
from supervisor_engine import latest_report, safe_excerpt

READINESS_SECONDS = 15
MESSAGE_LIMIT, TEXT_LIMIT = 60, 8000


def _safe(text):
    """An error for the page: secrets removed from the whole text, then shortened."""
    return safe_excerpt(str(text), 16000)[:600]


def problems(controller, name, project):
    """Why a supervised phase cannot run here. Cached briefly: the page asks every few seconds."""
    cached = controller.readiness_cache.get(name)
    if cached and time.monotonic() - cached[0] < READINESS_SECONDS:
        return cached[1]
    found = [] if project.get("tests") else ["Add at least one test command to this project."]
    try:
        found += sandbox.readiness(project)
    except Exception as exc:                            # not a repository, Git missing, ...
        found.append("The project could not be checked: %s" % _safe(exc))
    controller.readiness_cache[name] = (time.monotonic(), found)
    return found


def _busy(controller):
    with controller.lock:
        if controller.worker is None or not controller.worker.is_alive():
            return None
        job = controller.worker_job
    if job is None:
        return {"kind": "mission", "project": None, "phase": None, "seconds": 0}
    return {"kind": job["kind"], "project": job["project"], "phase": job["phase"],
            "seconds": int(time.monotonic() - job["started"])}


def _report(controller, task):
    path = latest_report(task["id"], task["round_number"], controller.reports)
    if path is None:
        return None, {}
    try:
        snapshot = json.loads(path.read_text(encoding="utf-8"))
        return path, snapshot if isinstance(snapshot.get("evidence"), dict) else {}
    except (OSError, ValueError, AttributeError):
        return None, {}


def _changed(snapshot):
    changes = ((snapshot.get("evidence") or {}).get("evidence") or {}).get("changes") or {}
    return any(changes.get(k) for k in ("added", "modified", "deleted", "renamed"))


def _merged(store, mission, project):
    """True once the owner merged this mission through NEXUS and the work is in the project's current branch:
    only closing the phase is left. Finishing a phase applies the second test alone (so a merge made by hand
    can still be closed on the command line); the page asks for both, so it never offers a close that is
    refused."""
    if not mission or not any(e["kind"] == "delivery-merge" for e in store.events(mission["id"])):
        return False
    try:
        head = git(project["path"], "rev-parse", mission["branch"])["output"].strip()
        return git(project["path"], "merge-base", "--is-ancestor", head, "HEAD")["code"] == 0
    except (OSError, ValueError, KeyError):
        return False


def _next(phase, mission, done, busy, changed, attempts, merged=False):
    """The one thing the owner does next with this phase."""
    if phase["state"] == "completed":
        return "completed"
    if busy and busy["phase"] == phase["id"]:
        return "working"
    if not done.issuperset(phase["depends_on"]):
        return "waiting"
    state = mission["state"] if mission else None
    if state == "accepted":
        return "deliver" if changed and not merged else "close"
    if phase["state"] == "awaiting_acceptance" and state == "awaiting_review":
        return "review" if changed else "close"
    return "stuck" if attempts >= MAX_ATTEMPTS else "run"


def _plain_close_refused(controller, store, phase, mission, path, snapshot):
    """Why this finished work can only be closed on the owner's own review, or None."""
    if phase["state"] != "awaiting_acceptance":
        return "Codex did not accept this work."
    try:
        baseline = json.loads((controller.reports / str(mission["id"]) / "baseline-inventory.json")
                              .read_text(encoding="utf-8"))
        if path is None or stale(phase, mission, path, snapshot, baseline):
            return "The latest checks or files are not what the supervisor reviewed."
    except (OSError, ValueError, KeyError):
        return "The files this work was compared with cannot be read."
    failed = merge_failure(store, mission["id"])
    return "The tests on the merged result did not pass (%s)." % failed if failed else None


def overview(controller, name):
    projects = projects_read(controller.registry)
    if name not in projects:
        raise ValueError("Register the project first")
    busy = _busy(controller)
    mine = busy if busy and busy["project"] == name else None
    memory, store = Memory(controller.database), controller.store()
    try:
        everything = memory.phases(name)
        # the latest plan, even when it repeats an earlier goal
        start = max((i for i, p in enumerate(everything) if p["position"] == 0), default=0)
        goal = everything[-1]["goal"] if everything else ""
        done = {p["id"] for p in everything if p["state"] == "completed"}
        conversations = memory.conversations(name)
        failures_told = [k["text"] for k in memory.recall(name, 200) if k["kind"] == "failure"]
        phases = []
        for phase in everything[start:]:
            mission = store.task(phase["mission"]) if phase["mission"] else None
            path, snapshot = _report(controller, mission) if mission else (None, {})
            attempts = sum(c.startswith("phase-%d-" % phase["id"]) for c in conversations)
            step = _next(phase, mission, done, mine, _changed(snapshot), attempts,
                         _merged(store, mission, projects[name]))
            objection, own = "", False
            if step in ("run", "stuck") and phase["state"] in ("correction_required", "blocked"):
                told = [t for t in failures_told if t.startswith(phase["title"] + ":")]
                objection = told[-1][len(phase["title"]) + 1:].strip() if told else ""
            elif step in ("deliver", "close"):
                why = _plain_close_refused(controller, store, phase, mission, path, snapshot)
                objection, own = why or "", bool(why) and mission["state"] == "accepted"
            phases.append({
                "id": phase["id"], "title": phase["title"], "state": phase["state"],
                "acceptance": phase["acceptance"], "mission": phase["mission"],
                "mission_state": mission["state"] if mission else None, "next": step,
                "reviewable": step in ("run", "stuck") and bool(mission) and mission["state"] == "awaiting_review",
                "own_review": own, "objection": objection[:1000]})

        ids = {p["id"] for p in phases}
        shown = mine["phase"] if mine and mine["phase"] in ids else next(
            (int(c.split("-")[1]) for c in reversed(conversations)
             if c.startswith("phase-") and int(c.split("-")[1]) in ids), None)
        prefix = "phase-%d-" % shown if shown else "plan-"
        conversation = next((c for c in reversed(conversations) if c.startswith(prefix)), None)
        said = memory.conversation(conversation) if conversation else []
        messages = [{"sender": m["sender"], "recipient": m["recipient"], "status": m["status"], "time": m["time"],
                     "text": m["instructions"][:TEXT_LIMIT]} for m in said][-MESSAGE_LIMIT:]
        # the evidence of the attempt on screen, which is newer than the phase's while it runs
        number = next((m["mission"] for m in reversed(said) if m.get("mission")), None)
        tests = []
        if shown and number:
            tests = (_report(controller, store.task(number))[1].get("evidence") or {}).get("tests") or []
    finally:
        store.close()
        memory.close()
    with controller.lock:
        error = controller.supervise_errors.get(name, "")
    return {"project": name, "goal": goal, "phases": phases, "messages": messages, "shown_phase": shown,
            "tests_ran_in": sorted({"not-run" if t.get("category") == failures.SANDBOX
                                    else t.get("executor", "owner-account") for t in tests}),
            "last_tests": {"passed": sum(t.get("code") == 0 for t in tests), "total": len(tests)} if tests else None,
            "problems": problems(controller, name, projects[name]), "busy": busy, "error": error}


def _loop(controller, share):
    return Loop(controller.database, controller.registry, controller.reports,
                controller.tree_base or controller.database.parent / "worktrees",
                controller.supervisor_factory(), controller.engineer_factory(), share=share)


def _background(controller, kind, project, phase, job):
    """Run one supervised job on the single worker ordinary missions use, so only one thing ever runs."""
    def work():
        loop = None
        try:
            loop = _loop(controller, True)
            job(loop)
        except Exception as exc:
            with controller.lock:
                controller.supervise_errors[project] = _safe(exc) or type(exc).__name__
        finally:
            if loop:
                loop.close()

    with controller.lock:
        if controller.stopping:
            raise RuntimeError("NEXUS is shutting down")
        if controller.worker and controller.worker.is_alive():
            raise RuntimeError("Something is already running. Wait for it to finish.")
        controller.supervise_errors.pop(project, None)
        controller.worker_job = {"kind": kind, "project": project, "phase": phase, "started": time.monotonic()}
        controller.worker = threading.Thread(target=work, daemon=False, name="nexus-supervised-" + kind)
        controller.worker.start()
    return {"state": "starting"}


def _consent(data):
    if data.get("share") is not True:
        raise ValueError("Sharing this project's files with OpenAI needs your consent: tick the box first")


def _phase(controller, data):
    ident = data.get("phase")
    if type(ident) is not int or ident < 1:
        raise ValueError("Choose a phase")
    memory = Memory(controller.database)
    try:
        return ident, memory.phase(ident)["project"]
    finally:
        memory.close()


def act(controller, action, data):
    projects = projects_read(controller.registry)
    if action == "supervise-plan":
        name, goal = data.get("project"), str(data.get("goal") or "").strip()
        if name not in projects:
            raise ValueError("Choose a registered project")
        if not 1 <= len(goal) <= 4000:
            raise ValueError("Describe the goal in 1 to 4,000 characters")
        _consent(data)
        return _background(controller, "plan", name, None, lambda loop: loop.plan(name, goal))
    ident, name = _phase(controller, data)
    if name not in projects:
        raise ValueError("Register the project first")
    if action == "supervise-run":
        rounds = data.get("rounds", 3)
        if data.get("approve") is not True:
            raise ValueError("This phase needs your approval")
        _consent(data)
        if type(rounds) is not int or not 1 <= rounds <= 5:
            raise ValueError("Rounds must be 1 to 5")
        controller.readiness_cache.pop(name, None)
        found = problems(controller, name, projects[name])
        if found:                                       # said now, not after a thread has started
            raise ValueError("This project cannot run in the container: " + " ".join(found))
        return _background(controller, "run", name, ident,
                           lambda loop: loop.run_phase(ident, owner_approved=True, rounds=rounds))
    if action == "supervise-finish":
        # the delivery lock: never close a phase halfway through a merge and its record
        if _busy(controller) or not controller.delivery_lock.acquire(blocking=False):
            raise RuntimeError("Something is already running. Wait for it to finish.")
        try:
            loop = Loop(controller.database, controller.registry, controller.reports,     # closing asks no model
                        controller.tree_base or controller.database.parent / "worktrees", None, None)
            try:
                result = loop.finish_phase(ident, data.get("owner_reviewed") is True)
            finally:
                loop.close()
        finally:
            controller.delivery_lock.release()
        with controller.lock:
            controller.supervise_errors.pop(name, None)
        return result
    raise ValueError("Unsupported action")
