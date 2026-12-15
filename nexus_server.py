"""NEXUS local Command Center: real state, owner approvals, no cloud server.

Security boundary: localhost-only random per-process bearer token delivered via a
URL *fragment* (never HTTP request path). Exact host/origin, restricted CORS,
no-cache, CSP, bounded JSON and no arbitrary filesystem routes. The web UI
does not create a sandbox for trusted project launchers; it reuses the existing
supervisor worktree and explicit-approval boundaries.
"""
import json
import os
import re
import secrets
import shutil
import threading
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import nexus_commands
import nexus_delivery
import nexus_supervisor
from nexus_codex import CodexSupervisor
import nexus_diagnostics
from nexus_evidence_view import evidence_view
from nexus_projects import (FieldError, config_hash, parse_commands, record_revision, revisions,
                            safe_id, unique_id, validate_folder)
from nexus_version import __version__
from supervisor_core import (DB, REGISTRY, REPORTS, Store, projects_read,
                             projects_write, validate_project)
from supervisor_engine import (accept_task, approve_task, check_report, check_retry, ClaudeEngineer, Reviewer, check_configuration,
                               latest_report, retry_verification, run_task, safe_excerpt)
from supervisor_lock import WorkerLock

ASSETS = Path(__file__).resolve().parent / "nexus"
ASSET_TYPES = {"/": ("index.html", "text/html; charset=utf-8"),
               "/nexus.css": ("nexus.css", "text/css; charset=utf-8"),
               "/nexus-v08.css": ("nexus-v08.css", "text/css; charset=utf-8"),
               "/nexus.js": ("nexus.js", "text/javascript; charset=utf-8"),
               "/supervisor.css": ("supervisor.css", "text/css; charset=utf-8"),
               "/supervisor.js": ("supervisor.js", "text/javascript; charset=utf-8")}
MAX_JSON_BYTES = 70000
TASK_ID = re.compile(r"[1-9][0-9]{0,9}\Z")
PROJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,48}\Z")


def _enabled(policy):
    return isinstance(policy, dict) and bool(policy.get("enabled"))


def compact(value, limit=160):
    return safe_excerpt(str(value or ""), limit)


def concise_task(row):
    return {
        "id": row["id"], "project": row["project"],
        # from the start, unlike logs: it names the work. Redacted whole, then cut.
        "objective": compact(row.get("objective"), 16000)[:250],
        "state": row["state"],
        "round_number": row.get("round_number", 0),
        "max_rounds": row.get("max_rounds", 0),
        "verdict": row.get("verdict"),
        "created": row.get("created"),
        "updated": row.get("updated"),
    }


def summary_report(snapshot):
    """Conservatively serialize only bounded diagnostics; never source diffs."""
    evidence = snapshot.get("evidence", {})
    quality = evidence.get("quality", {})
    discovery = evidence.get("discovery", {})
    browser = evidence.get("browser", {})
    tests = evidence.get("tests", [])
    def trimmed_findings(items):
        result = []
        for item in items[:30]:
            result.append({
                "kind": compact(item.get("kind", ""), 80),
                "severity": compact(item.get("severity", ""), 20),
                "path": compact(item.get("path", ""), 120),
                "viewport": compact(item.get("viewport", ""), 40),
                "detail": compact(item.get("detail", ""), 160),
                "http_status": item.get("http_status"),
            })
        return result
    return {
        "round": snapshot.get("round"),
        "review": {
            "verdict": compact(snapshot.get("review", {}).get("verdict"), 30),
            "reason": compact(snapshot.get("review", {}).get("reason"), 500),
            "category": compact(snapshot.get("review", {}).get("category") or "", 40),
            "reviewer": compact(snapshot.get("review", {}).get("reviewer"), 60),
        },
        "source_files_scanned": evidence.get("source", {}).get("file_count", 0),
        "tests_state": compact(evidence.get("tests_state", "not-configured"), 30),
        "tests_total": len(tests),
        "tests_passed": sum(x.get("code") == 0 for x in tests),
        "browser": {
            "state": compact(browser.get("state", "not-configured"), 40),
            "http_status": browser.get("http_status"),
            "page_error_count": len(browser.get("page_errors", [])),
            "assertions": [
                {"kind": compact(x.get("kind"), 60),
                 "passed": bool(x.get("passed", False))}
                for x in browser.get("assertions", [])[:30]
            ],
        },
        "discovery": {
            "state": compact(discovery.get("state", "not-configured"), 40),
            "visited_paths": [compact(p, 120)
                              for p in discovery.get("visited_paths", [])[:12]],
            "pages_inspected": len(discovery.get("pages", [])),
            "findings": trimmed_findings(discovery.get("findings", [])),
        },
        "quality": {
            "state": compact(quality.get("state", "not-configured"), 40),
            "pages_inspected": len(quality.get("pages", [])),
            "api_probes": len(quality.get("api", [])),
            "api": [{
                "path": compact(x.get("path"), 120),
                "state": compact(x.get("state"), 30),
                "status": x.get("status")
            } for x in quality.get("api", [])[:5]],
            "findings": trimmed_findings(quality.get("findings", [])),
        },
        "has_screenshot": False,
    }


class NexusController:
    def __init__(self, registry=REGISTRY, database=DB, reports=REPORTS,
                 tree_base=None):
        self.registry = Path(registry)
        self.database = Path(database)
        self.reports = Path(reports)
        self.tree_base = Path(tree_base) if tree_base else None
        self.token = secrets.token_urlsafe(48)
        self.server = None
        self.worker = None
        self.delivery_lock = threading.Lock()
        self.worker_task = None
        self.worker_error = None
        self.lock = threading.Lock()
        self.stopping = False
        self.folder_picker = None  # set by the desktop shell only
        self.prefs_lock = threading.Lock()
        self.recovery_note = "Recovery has not been checked"
        self.worker_job = None                  # a supervised job on the worker, if that is what is running
        self.supervise_errors = {}
        self.readiness_cache = {}
        self.supervisor_factory, self.engineer_factory = CodexSupervisor, ClaudeEngineer

    def recover_interrupted(self):
        """Recover only when no other supervisor owns the cross-process lock.

        A killed process may leave its SQLite task in 'running'. Never mark
        an active *other* worker failed. If the lock is busy, skip recovery
        and let that worker finish or its owner perform later recovery.
        """
        try:
            with WorkerLock(self.database.parent / "worker.lock"):
                store = self.store()
                try:
                    interrupted = store.db.execute(
                        "SELECT COUNT(*) FROM tasks WHERE state='running'"
                    ).fetchone()[0]
                    store.recover()
                finally:
                    store.close()
            note = ("%d interrupted task(s) marked failed; worktrees retained "
                    "for inspection" % interrupted)
        except RuntimeError as exc:
            if "already active" not in str(exc):
                raise
            note = "Recovery deferred: another supervisor worker holds the lock"
            interrupted = None
        with self.lock:
            self.recovery_note = note
        return interrupted

    def stop(self):
        """Reject new task starts, then wait for the approved worker.

        No forced process kill or thread abandonment: active runs either
        reach a terminal state or are marked failed by the next locked start
        following an abnormal OS/process termination.
        """
        with self.lock:
            self.stopping = True
            worker = self.worker
        if worker is not None and worker.is_alive():
            print("NEXUS: approved worker is active; waiting for safe completion. "
                  "No new missions will start.", flush=True)
            worker.join()
        with self.delivery_lock:            # never exit between a merge and its record
            pass
        return True

    def store(self):
        return Store(self.database)

    def get_state(self):
        problems = []
        try:
            projects = projects_read(self.registry)
            if not all(isinstance(v, dict) for v in projects.values()):
                raise ValueError("entries must be objects")
        except (ValueError, OSError, TypeError, AttributeError) as exc:
            projects = {}
            problems.append("Project registry unreadable (%s). Restore a backup or "
                            "fix projects.json in the NEXUS data folder." % type(exc).__name__)
        store = self.store()
        try:
            tasks = [concise_task(x) for x in store.tasks()[:80]]
            task_total = store.db.execute(
                "SELECT COUNT(*) FROM tasks").fetchone()[0]
            awaiting_total = store.db.execute(
                "SELECT COUNT(*) FROM tasks WHERE state IN "
                "('awaiting_approval','awaiting_review')").fetchone()[0]
        finally:
            store.close()
        with self.lock:
            worker = {"running": bool(self.worker and self.worker.is_alive()),
                      "task_id": self.worker_task,
                      "supervised": self.worker_job["kind"] if self.worker_job and self.worker
                      and self.worker.is_alive() else None,
                      "error": compact(self.worker_error, 400)}
        return {
            "project_names": sorted(projects),
            "project_flags": {
                name: {
                    "launch": bool(item.get("launch")),
                    "discovery": bool((item.get("discovery") or {}).get("enabled")),
                    "quality": bool((item.get("quality") or {}).get("enabled")),
                    "tests": len(item.get("tests") or [])
                } for name, item in projects.items()
            },
            "tasks": tasks,
            "task_total": task_total,
            "awaiting_owner_total": awaiting_total,
            "worker": {**worker, "stopping": self.stopping},
            "recovery": self.recovery_note,
            "version": __version__,
            "errors": problems,
            "reviewer": "deterministic (local)",
            "cloud_supervisor": False,
            "api_costs_enabled": False,
        }

    def get_project(self, name):
        if not PROJECT.fullmatch(name):
            raise ValueError("Invalid project name")
        projects = projects_read(self.registry)
        if name not in projects:
            raise ValueError("Unknown project")
        return {"name": name, "config": projects[name],
                "tests_text": nexus_commands.format_commands(projects[name].get("tests")),
                "revisions": [{k: r[k] for k in ("revision", "time", "sha256", "tests")}
                              for r in revisions(self.registry, name)][-20:]}

    def get_task(self, ident):
        store = self.store()
        try:
            item = store.task(ident)
            events = store.events(ident)[-40:]
        finally:
            store.close()
        result = {
            "task": concise_task(item),
            "events": [
                {"kind": compact(e["kind"], 50),
                 "message": compact(e["message"], 550),
                 "time": compact(e["time"], 55)}
                for e in events
            ],
            "report": None,
        }
        if item["round_number"]:
            source = latest_report(ident, item["round_number"], self.reports)
            if source is not None and source.stat().st_size <= 4_000_000:
                try:
                    report = summary_report(json.loads(
                        source.read_text(encoding="utf-8")))
                    screenshot = self.screenshot_path(ident, item["round_number"])
                    report["has_screenshot"] = screenshot is not None
                    result["report"] = report
                except (OSError, ValueError, TypeError, KeyError):
                    result["report_error"] = "Report could not be read"
        return result

    def _delivery(self, job, ident, *args):
        store = self.store()
        try:
            with self.delivery_lock:                        # one repository change at a time
                if self.stopping:
                    raise RuntimeError("NEXUS is shutting down")
                return job(store, ident, projects_read(self.registry), self.reports,
                           self.tree_base or self.database.parent / "worktrees", *args)
        finally:
            store.close()

    def _registered(self, name):
        """The registered projects, refused if this one's file was edited by something other than NEXUS."""
        projects = projects_read(self.registry)
        history = revisions(self.registry, name)
        if name in projects and history and history[-1]["sha256"] != config_hash(projects[name]):
            raise ValueError("The project configuration was changed outside NEXUS. Open the project in "
                             "NEXUS, check it and save it, then try again.")
        return projects

    def delivery_preview(self, ident, target=None):
        return self._delivery(nexus_delivery.preview, ident, target)

    def get_evidence(self, ident):
        store = self.store()
        try:
            item = store.task(ident)
            source = (latest_report(ident, item["round_number"], self.reports)
                      if item["round_number"] else None)
            if source is not None:
                try:
                    check_report(store, ident, source)
                except ValueError as exc:
                    return {"available": False, "reason": str(exc)}
        finally:
            store.close()
        if not item["round_number"]:
            return {"available": False, "reason": "No inspection round has run yet."}
        if source is None or source.stat().st_size > 8_000_000:
            return {"available": False, "reason": "Round report is missing or too large."}
        try:
            snapshot = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"available": False, "reason": "Round report could not be read."}
        data = evidence_view(snapshot, item["state"])
        data["available"] = True
        data["task_state"] = item["state"]
        data["report_path"] = str(source)
        data["verification"] = {"kind": snapshot.get("kind", "engineering"), "time": snapshot.get("time"),
                                "attempts": len(list((self.reports / str(ident)).glob("verify-*.json")))}
        data["engineering"] = {"used": item["round_number"], "approved": item["max_rounds"]}
        return data

    PREF_CHOICES = {"accent": ("cyan", "violet", "gold"),
                    "refresh_ms": (0, 3000, 6000, 15000)}
    PREF_DEFAULTS = {"accent": "cyan", "motion": True, "refresh_ms": 6000}

    def preferences(self):
        path = self.database.parent / "preferences.json"
        prefs = dict(self.PREF_DEFAULTS)
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(stored, dict):
                prefs.update(self._clean_prefs(stored, strict=False))
        except (OSError, ValueError):
            pass
        return prefs

    def _clean_prefs(self, data, strict=True):
        clean = {}
        for key, value in data.items():
            ok = ((key == "motion" and isinstance(value, bool)) or
                  (key in self.PREF_CHOICES and value in self.PREF_CHOICES[key]
                   and not isinstance(value, bool)))
            if ok:
                clean[key] = value
            elif strict:
                raise ValueError("Invalid preference: " + compact(key, 40))
        return clean

    def set_preferences(self, data):
        clean = self._clean_prefs(data)
        with self.prefs_lock:
            merged = dict(self.preferences(), **clean)
            path = self.database.parent / "preferences.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_name("preferences.%d.tmp" % threading.get_ident())
            temp.write_text(json.dumps(merged), encoding="utf-8")
            os.replace(temp, path)
        return merged

    def diagnostics(self):
        return nexus_diagnostics.collect(
            self.registry, self.database, self.reports,
            self.tree_base or self.database.parent / "worktrees")

    def screenshot_path(self, ident, round_number=None):
        if round_number is None:
            store = self.store()
            try:
                round_number = store.task(ident)["round_number"]
            finally:
                store.close()
        if type(round_number) is not int or not 1 <= round_number <= 5:
            return None
        report = latest_report(ident, round_number, self.reports)
        path = (report.with_suffix(".png") if report is not None
                else self.reports / str(ident) / ("round-%d.png" % round_number))
        if path.is_file() and 8 <= path.stat().st_size <= 5_000_000:
            return path
        return None

    def register(self, data):
        config = data.get("config")
        auth = data.get("authorization") or {}
        if not isinstance(config, dict) or not isinstance(auth, dict):
            raise FieldError({"form": "Invalid registration request."})
        projects = projects_read(self.registry)
        fields = {}
        given = data.get("name")
        display = data.get("display_name")
        if display is not None and (not isinstance(display, str) or
                                    len(display.strip()) > 80):
            fields["display_name"] = "Use a project name of up to 80 characters."
        if given is not None:
            if not isinstance(given, str) or not PROJECT.fullmatch(given):
                fields["name"] = ("Internal ID may use letters, numbers, "
                                  "underscore and dash only.")
            name = given
        else:
            if not isinstance(display, str) or not display.strip():
                fields["display_name"] = "Enter a project name."
            name = unique_id(display or "", set(projects))
        if set(config) - {"path", "tests", "tests_text", "url", "browser_checks",
                           "launch", "discovery", "quality"}:
            fields["form"] = "Unexpected project configuration field."
        folder = validate_folder(config.get("path"))
        fields.update(folder["errors"])
        tests = config.get("tests")
        if "tests_text" in config:
            try:
                tests = parse_commands(config["tests_text"])
            except ValueError as exc:
                fields["tests"] = str(exc)
        browser = config.get("browser_checks")
        if browser is None:
            browser = {}
        if not isinstance(browser, dict):
            fields["browser_checks"] = "Browser assertions must be a JSON object."
            browser = {}
        for key in ("discovery", "quality"):
            if config.get(key) is not None and not isinstance(config[key], dict):
                fields[key] = key.capitalize() + " policy must be a JSON object or null."
        if (browser.get("allow_clicks") or browser.get("click_checks")) and (
                auth.get("clicks") is not True):
            fields["consent_clicks"] = "Explicit approval for configured browser clicks is required."
        if config.get("launch") is not None and auth.get("launch") is not True:
            fields["consent_launch"] = "Explicit authorization for app launch is required."
        if _enabled(config.get("discovery")) and (
                auth.get("discovery") is not True):
            fields["consent_discovery"] = "Explicit authorization for route inspection is required."
        if _enabled(config.get("quality")) and (
                auth.get("quality") is not True):
            fields["consent_quality"] = "Explicit authorization for API/quality GET checks is required."
        if name in projects:
            store = self.store()
            try:
                active = store.db.execute(
                    "SELECT 1 FROM tasks WHERE project=? AND state='running' LIMIT 1", (name,)).fetchone()
            finally:
                store.close()
            if active:
                fields["form"] = "A task for this project is running. Wait for it before changing the configuration."
        if fields:
            raise FieldError(fields)
        try:
            normalized = validate_project(
                name, config["path"], tests, config.get("url"), browser,
                config.get("launch"), config.get("discovery"), config.get("quality"))
        except ValueError as exc:
            message = str(exc)
            key = ("url" if "URL" in message or "loopback" in message.lower()
                   else "tests" if "Tests" in message
                   else "path" if "path" in message.lower() else "form")
            raise FieldError({key: message}) from exc
        normalized["display_name"] = (display or name).strip()
        previous = projects.get(name)
        if previous is not None and not revisions(self.registry, name):
            record_revision(self.registry, name, previous)      # keep what 0.8.0 had saved
        normalized["revision"] = record_revision(self.registry, name, normalized)
        projects[name] = normalized
        # An approval covers one specific configuration: a change takes it back, visibly.
        revoked = []
        if previous is not None and config_hash(previous) != config_hash(normalized):
            store = self.store()
            try:
                rows = store.db.execute(
                    "SELECT id FROM tasks WHERE project=? AND state='approved'", (name,)).fetchall()
                for row in rows:
                    store.change(row["id"], "approved", "awaiting_approval", max_rounds=0)
                    store.log(row["id"], "approval-revoked",
                              "Project configuration changed to revision %d; approve again." % normalized["revision"])
                    revoked.append(row["id"])
            finally:
                store.close()
        projects_write(projects, self.registry)
        warnings = nexus_commands.preflight(normalized["tests"], normalized["path"])
        return {"name": name, "display_name": normalized["display_name"], "saved": True,
                "revision": normalized["revision"], "approvals_revoked": revoked,
                "warnings": "" if warnings["ok"] else nexus_commands.problem_text(warnings)}

    def supervisor_overview(self, project):
        return nexus_supervisor.overview(self, project)

    def mutate(self, action, data):
        with self.lock:
            if self.stopping:
                raise RuntimeError("NEXUS is shutting down; start a new session")
        if action.startswith("supervise-"):
            return nexus_supervisor.act(self, action, data)
        if action == "register":
            return self.register(data)
        if action == "preferences":
            return self.set_preferences(data)
        if action == "validate-folder":
            return validate_folder(data.get("path"))
        if action == "pick-folder":
            if self.folder_picker is None:
                raise RuntimeError("Native folder selection is only available in "
                                   "the NEXUS desktop window; type the path instead.")
            chosen = self.folder_picker()
            if not chosen:
                return {"cancelled": True}
            return dict(validate_folder(chosen), cancelled=False)
        if action == "validate-tests":
            try:
                commands = parse_commands(data.get("tests_text", ""))
            except ValueError as exc:
                return {"ok": False, "error": str(exc), "commands": []}
            report = nexus_commands.preflight(commands, str(data.get("path") or "").strip() or "?")
            return dict(report, error="")
        if action in ("delivery-commit", "delivery-merge"):
            if type(data.get("id")) is not int or data["id"] < 1:
                raise ValueError("Invalid task ID")
            job = nexus_delivery.commit if action == "delivery-commit" else nexus_delivery.merge
            if action == "delivery-merge":                  # merging is followed by running the project's tests
                store = self.store()
                try:
                    name = store.task(data["id"])["project"]
                finally:
                    store.close()
                self._registered(name)
            return self._delivery(job, data["id"], data)
        ident = data.get("id")
        if action == "queue":
            project = data.get("project")
            objective = data.get("objective")
            if not isinstance(project, str) or project not in projects_read(self.registry):
                raise ValueError("Choose a registered project")
            if not isinstance(objective, str) or len(objective) > 16000:
                raise ValueError("Objective must be 1–16,000 characters")
            store = self.store()
            try:
                ident = store.queue(project, objective)
            finally:
                store.close()
            return {"task_id": ident, "state": "awaiting_approval"}
        if type(ident) is not int or not 1 <= ident <= 9999999999:
            raise ValueError("Choose a valid task")
        store = self.store()
        try:
            row = store.task(ident)
            if action == "approve":
                rounds = data.get("rounds", 2)
                if type(rounds) is not int or not 1 <= rounds <= 5:
                    raise ValueError("Round limit must be 1–5")
                project = self._registered(row["project"]).get(row["project"])
                if project is not None and not revisions(self.registry, row["project"]):
                    record_revision(self.registry, row["project"], project)    # later edits can be seen
                approve_task(store, ident, rounds, project)
                return {"task_id": ident, "state": "approved"}
            if action == "reject":
                if row["state"] not in ("awaiting_approval", "awaiting_review"):
                    raise ValueError("Only a task awaiting approval or review can be rejected")
                store.change(ident, row["state"], "rejected")
                return {"task_id": ident, "state": "rejected"}
            if action == "accept":
                accept_task(store, ident, self.reports)
                return {"task_id": ident, "state": "accepted"}
            if action == "run":
                if row["state"] != "approved":
                    raise ValueError("Only an explicitly approved task may run")
                projects = projects_read(self.registry)
                if row["project"] not in projects:
                    raise ValueError("Project is not registered")
                check_configuration(store, row, projects[row["project"]])
                self._registered(row["project"])
                if shutil.which("claude") is None:
                    raise RuntimeError("Claude Code CLI not found on PATH")
                return self._start(ident, self._execute)
            if action == "retry-verification":
                if row["state"] not in ("awaiting_review", "failed") or not row["round_number"]:
                    raise ValueError("Only a mission that has run and is awaiting review or failed "
                                     "can be verified again")
                if data.get("authorize") is not True:
                    raise ValueError("Retry verification needs the owner's explicit authorization")
                projects = self._registered(row["project"])
                if row["project"] not in projects:
                    raise ValueError("Project is not registered")
                check_retry(store, row, projects[row["project"]], self.tree_base or self.database.parent / "worktrees",
                            self.reports)
                checked = nexus_commands.preflight(projects[row["project"]].get("tests"), row["worktree"] or "?")
                if not checked["ok"]:
                    raise ValueError("Test configuration is not valid yet. " + nexus_commands.problem_text(checked))
                return self._start(ident, self._reverify)
        finally:
            store.close()
        raise ValueError("Unsupported action")

    def _start(self, ident, target):
        with self.lock:
            if self.stopping:
                raise RuntimeError("NEXUS is shutting down")
            if self.worker and self.worker.is_alive():
                raise RuntimeError("A NEXUS task is already running")
            self.worker_error = None
            self.worker_job = None
            self.worker_task = ident
            self.worker = threading.Thread(target=target, args=(ident,), daemon=False,
                                           name="nexus-one-approved-task")
            self.worker.start()
        return {"task_id": ident, "state": "starting"}

    def _reverify(self, ident):
        self._work(ident, lambda store, kwargs: retry_verification(
            store, ident, projects_read(self.registry), reviewer=Reviewer("local"),
            authorization={"actor": "owner"}, **kwargs))

    def _execute(self, ident):
        self._work(ident, lambda store, kwargs: run_task(
            store, ident, projects_read(self.registry),
            engineer=ClaudeEngineer(), reviewer=Reviewer("local"), **kwargs))

    def _work(self, ident, job):
        store = None
        try:
            with WorkerLock(self.database.parent / "worker.lock"):
                store = self.store()
                kwargs = {"report_base": self.reports,
                          "tree_base": self.tree_base or self.database.parent / "worktrees"}
                job(store, kwargs)
        except Exception as exc:
            with self.lock:
                self.worker_error = "%s: %s" % (type(exc).__name__,
                                                compact(exc, 280))
        finally:
            if store:
                store.close()
            with self.lock:
                self.worker_task = None


def make_handler(controller):
    class Handler(BaseHTTPRequestHandler):
        timeout = 15  # drop idle/slow local connections instead of holding a thread forever
        server_version = "NEXUS/" + __version__
        sys_version = ""

        def log_message(self, fmt, *args):
            # Never log bearer headers, payloads, objectives or fragments.
            pass

        def _security_headers(self, content_type, length):
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-store, max-age=0")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; script-src 'self'; "
                             "style-src 'self'; img-src 'self' blob: data:; "
                             "connect-src 'self'; font-src 'self'; "
                             "base-uri 'none'; form-action 'none'; "
                             "frame-ancestors 'none'")

        def _respond(self, status, payload, mime="application/json; charset=utf-8"):
            if isinstance(payload, (dict, list)):
                payload = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            if isinstance(payload, str):
                payload = payload.encode("utf-8")
            self.send_response(status)
            self._security_headers(mime, len(payload))
            self.end_headers()
            try:
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _valid_host(self):
            host = self.headers.get("Host", "")
            return host in ("127.0.0.1:%d" % self.server.server_port,
                            "localhost:%d" % self.server.server_port)

        def _valid_origin(self):
            origin = self.headers.get("Origin")
            expected = ("http://127.0.0.1:%d" % self.server.server_port,
                        "http://localhost:%d" % self.server.server_port)
            return origin is None or origin in expected

        def _authorized(self):
            return (self._valid_host() and self._valid_origin() and
                    secrets.compare_digest(
                        self.headers.get("X-Nexus-Token", "").encode("utf-8", "replace"),
                        controller.token.encode()))

        def _fail(self, status, error):
            body = {"error": compact(error, 220)}
            if isinstance(error, FieldError):
                body["fields"] = {k: compact(v, 220) for k, v in error.fields.items()}
            self._respond(status, body)

        def do_GET(self):
            path = urlsplit(self.path).path
            if not self._valid_host() or not self._valid_origin():
                return self._fail(403, "Invalid origin or host")
            if path in ASSET_TYPES:
                name, mime = ASSET_TYPES[path]
                source = ASSETS / name
                if not source.is_file():
                    return self._fail(404, "Asset unavailable")
                payload = source.read_bytes()
                if name == "index.html":
                    payload = payload.replace(b"{{VERSION}}", __version__.encode())
                return self._respond(200, payload, mime)
            if not self._authorized():
                return self._fail(403, "Unauthorized local command center")
            try:
                if path == "/api/state":
                    return self._respond(200, controller.get_state())
                if path.startswith("/api/project/"):
                    name = path[len("/api/project/"):]
                    return self._respond(200, controller.get_project(name))
                if path.startswith("/api/task/"):
                    ident = path[len("/api/task/"):]
                    if not TASK_ID.fullmatch(ident):
                        return self._fail(400, "Invalid task ID")
                    return self._respond(200, controller.get_task(int(ident)))
                if path.startswith("/api/supervisor/"):
                    name = path[len("/api/supervisor/"):]
                    return self._respond(200, controller.supervisor_overview(name))
                if path == "/api/preferences":
                    return self._respond(200, controller.preferences())
                if path == "/api/diagnostics":
                    return self._respond(200, controller.diagnostics())
                if path.startswith("/api/evidence/"):
                    ident = path[len("/api/evidence/"):]
                    if not TASK_ID.fullmatch(ident):
                        return self._fail(400, "Invalid task ID")
                    return self._respond(200, controller.get_evidence(int(ident)))
                if path.startswith("/api/delivery/"):
                    ident = path[len("/api/delivery/"):]
                    if not TASK_ID.fullmatch(ident):
                        return self._fail(400, "Invalid task ID")
                    target = parse_qs(urlsplit(self.path).query).get("target", [""])[0]
                    return self._respond(200, controller.delivery_preview(int(ident), target or None))
                if path.startswith("/api/screenshot/"):
                    ident = path[len("/api/screenshot/"):]
                    if not TASK_ID.fullmatch(ident):
                        return self._fail(400, "Invalid screenshot ID")
                    screenshot = controller.screenshot_path(int(ident))
                    if screenshot is None:
                        return self._fail(404, "No screenshot evidence")
                    return self._respond(200, screenshot.read_bytes(), "image/png")
            except (ValueError, TypeError, KeyError, OSError) as exc:
                return self._fail(400, exc)
            except Exception as exc:  # never drop the connection silently
                return self._fail(500, "Internal error: " + type(exc).__name__)
            return self._fail(404, "Unknown route")

        def do_POST(self):
            path = urlsplit(self.path).path
            if (not self._authorized() or
                    self.headers.get("Content-Type", "").split(";")[0] !=
                    "application/json" or
                    self.headers.get("X-Nexus-Action") != "owner-intent"):
                return self._fail(403, "Authorization or content type missing")
            if path not in ("/api/queue", "/api/approve", "/api/reject",
                            "/api/run", "/api/accept", "/api/register",
                            "/api/validate-folder", "/api/pick-folder",
                            "/api/validate-tests", "/api/retry-verification",
                            "/api/delivery-commit", "/api/delivery-merge",
                            "/api/preferences", "/api/supervise-plan", "/api/supervise-run",
                            "/api/supervise-finish"):
                return self._fail(404, "Unsupported command")
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 2 <= size <= MAX_JSON_BYTES:
                    return self._fail(413, "Request exceeds bound")
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError("Request must be a JSON object")
                return self._respond(200, controller.mutate(path[5:], data))
            except (TypeError, ValueError, KeyError, RuntimeError) as exc:
                return self._fail(400, exc)
            except Exception as exc:
                return self._fail(500, "Internal error: " + type(exc).__name__)

        def do_OPTIONS(self):
            # Never expose permissive CORS or cross-origin preflight grants.
            return self._fail(403, "CORS disabled")

    return Handler


def serve(registry=REGISTRY, database=DB, *, open_browser=True):
    controller = NexusController(registry=registry, database=database)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(controller))
    server.daemon_threads = True
    controller.server = server
    recovered = controller.recover_interrupted()
    if recovered:
        print("NEXUS: recovered %d interrupted task(s) as FAILED. "
              "Inspect the isolated worktrees before retrying." % recovered)
    elif recovered is None:
        print("NEXUS: recovery deferred while another supervisor worker runs.")
    target = ("http://127.0.0.1:%d/#token=%s" %
              (server.server_port, controller.token))
    print("NEXUS local Command Center running on http://127.0.0.1:%d/"
          % server.server_port)
    print("This terminal must remain open. Ctrl+C shuts the dashboard down.")
    launched = False
    if open_browser:
        try:
            launched = bool(webbrowser.open(target))
        except (OSError, RuntimeError):
            launched = False
    if not launched:
        print("Private local launch URL (do NOT share this token):")
        print(target)
    try:
        server.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        print("\nNEXUS stopped.")
    finally:
        # Close the web endpoint first, then allow the non-daemon worker
        # to finish without accepting any new owner actions.
        with controller.lock:
            controller.stopping = True
        server.server_close()
        controller.stop()
    return 0


if __name__ == "__main__":
    serve()
