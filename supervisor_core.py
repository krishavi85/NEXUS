"""Safe project registry, evidence collection, SQLite state and git worktrees."""
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit

import nexus_commands
import nexus_failures

from supervisor_evidence import collect as collect_evidence
from supervisor_evidence import redact as redact_text
from supervisor_evidence import scrubbed_env
from supervisor_evidence import _is_reparse as _reparse

# NEXUS_HOME lets tests and installers use an isolated data directory.
HOME = Path(os.environ.get("NEXUS_HOME") or Path.home() / ".claude-chatgpt-bridge")
REGISTRY = HOME / "projects.json"
DB = HOME / "supervisor.sqlite3"
TREES = HOME / "worktrees"
REPORTS = HOME / "reports"
SKIP = {".git", ".venv", "venv", "node_modules", "dist", "build", ".next",
        "__pycache__", ".cache", ".idea", ".vscode", "coverage", ".tox"}
EXTS = {".py", ".js", ".jsx", ".ts", ".tsx", ".html", ".css", ".json",
        ".toml", ".yml", ".yaml", ".md", ".rs", ".go", ".java", ".cs",
        ".cpp", ".h", ".sql"}
SECRET = re.compile(r"(^\.env($|\.)|secret|credential|password|private|token|api[_-]?key|\.(pem|p12|pfx|key)$)", re.I)
NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,48}\Z")


def timestamp():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def encode(value):
    return json.dumps(value, indent=2, ensure_ascii=False)


def local_url(value):
    if not value:
        return None
    try:
        parsed = urlsplit(value)
        if (parsed.scheme not in ("http", "https") or
                parsed.hostname not in ("localhost", "127.0.0.1", "::1") or
                not parsed.port or parsed.username or parsed.password):
            raise ValueError()
    except ValueError as err:
        raise ValueError("Only loopback HTTP(S) URLs with explicit port are allowed") from err
    if parsed.path.startswith("//") or parsed.fragment:
        raise ValueError("Loopback URL must not use URL fragments or network paths")
    return value


def validate_browser_checks(value):
    """Validate explicit read-only browser checks before persistence."""
    if value is None:
        return {"required_selectors": [], "click_checks": [],
                "no_overlap": [], "in_viewport": [], "allow_clicks": False}
    if not isinstance(value, dict) or set(value) - {
            "required_selectors", "click_checks", "no_overlap", "in_viewport",
            "allow_clicks"}:
        raise ValueError("Browser checks must be an object with known keys")
    selectors = value.get("required_selectors", [])
    clicks = value.get("click_checks", [])
    no_overlap = value.get("no_overlap", [])
    in_viewport = value.get("in_viewport", [])
    allow_clicks = value.get("allow_clicks", False)
    if not isinstance(allow_clicks, bool):
        raise ValueError("Browser allow_clicks must be a boolean")
    if (not isinstance(selectors, list) or len(selectors) > 20 or
            any(not isinstance(v, str) or not v or len(v) > 250
                for v in selectors)):
        raise ValueError("Browser required_selectors must be 0-20 CSS selectors")
    if (not isinstance(clicks, list) or len(clicks) > 10 or
            any(not isinstance(v, dict) or
                set(v) != {"selector", "expect_text"} or
                not isinstance(v["selector"], str) or
                not isinstance(v["expect_text"], str) or
                not v["selector"] or not v["expect_text"] or
                len(v["selector"]) > 250 or len(v["expect_text"]) > 250
                for v in clicks)):
        raise ValueError("Browser click_checks must be explicit selector/expect_text pairs")
    if (not isinstance(no_overlap, list) or len(no_overlap) > 10 or
            any(not isinstance(pair, list) or len(pair) != 2 or
                any(not isinstance(sel, str) or not sel or len(sel) > 250
                    for sel in pair)
                for pair in no_overlap)):
        raise ValueError("Browser no_overlap must be up to 10 pairs of selectors")
    if (not isinstance(in_viewport, list) or len(in_viewport) > 20 or
            any(not isinstance(sel, str) or not sel or len(sel) > 250
                for sel in in_viewport)):
        raise ValueError("Browser in_viewport must be up to 20 CSS selectors")
    if clicks and not allow_clicks:
        raise ValueError("Browser clicks need explicit allow_clicks=true; "
                         "they can interact with the running application")
    return {"required_selectors": selectors, "click_checks": clicks,
            "no_overlap": no_overlap, "in_viewport": in_viewport,
            "allow_clicks": allow_clicks}


def validate_project(name, path, tests=None, url=None, browser_checks=None,
                     launch=None, discovery=None, quality=None):
    if not NAME.fullmatch(name):
        raise ValueError("Project name must be letters, numbers, underscore or dash")
    path = Path(path).expanduser()
    if not path.is_absolute() or not path.is_dir():
        raise ValueError("Project path must be an existing absolute folder")
    root = path.resolve(strict=True)
    if root == root.parent:
        raise ValueError("Cannot register a filesystem or drive root")
    if tests is None:
        tests = []
    nexus_commands.validate_argv_list(tests)
    # Import lazily: the lifecycle module calls local_url() from this module.
    from supervisor_app_lifecycle import validate_launch
    from supervisor_discovery import validate_discovery
    from supervisor_quality import validate_quality
    normalized_launch = validate_launch(launch)
    normalized_discovery = validate_discovery(discovery)
    normalized_quality = validate_quality(quality)
    if normalized_quality["enabled"] and not normalized_discovery["enabled"]:
        raise ValueError("Phase 3 quality requires owner-authorized Phase 2 "
                         "discovery and managed launch; no external apps")
    for baseline in normalized_quality["visual_baselines"]:
        if (baseline["path"] not in normalized_discovery["allowed_paths"] or
                baseline["viewport"] not in normalized_discovery["viewports"]):
            raise ValueError("Each Phase 3 visual baseline must be an "
                             "explicitly approved Phase 2 path and viewport")
    if normalized_discovery["enabled"] and normalized_launch is None:
        raise ValueError("Autonomous discovery requires an explicitly managed "
                         "isolated-worktree application, not an external URL")
    if normalized_launch and url:
        raise ValueError("Choose one browser target: managed worktree launch OR "
                         "an externally running local URL, never both")
    return {"path": str(root), "tests": tests, "url": local_url(url),
            "browser_checks": validate_browser_checks(browser_checks),
            "launch": normalized_launch, "discovery": normalized_discovery,
            "quality": normalized_quality}


def projects_read(path=REGISTRY):
    path = Path(path)
    if not path.exists():
        return {}
    result = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(result, dict) or not isinstance(result.get("projects"), dict):
        raise ValueError("Invalid registry")
    return result["projects"]


def projects_write(projects, path=REGISTRY):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(encode({"schema": 1, "projects": projects}), encoding="utf-8")
    os.replace(temporary, path)


NO_HOOKS = ("-c", "core.hooksPath=/dev/null")


def _decode(raw):
    """UTF-8 first; a line a tool wrote in the Windows console code page is still read correctly."""
    if not isinstance(raw, bytes):
        return raw or ""
    lines = []
    for line in raw.split(b"\n"):
        try:
            lines.append(line.decode("utf-8"))
        except UnicodeDecodeError:
            lines.append(line.decode("oem" if os.name == "nt" else "latin-1", errors="replace"))
    return "\n".join(lines).replace("\r\n", "\n")


def execute(args, cwd, timeout=180, env=None):
    if not isinstance(args, list) or not args:
        raise ValueError("Expected argv array")

    def not_run(code, output, category):
        return {"argv": args, "code": code, "output": output, "category": category}

    if not Path(cwd).is_dir():
        return not_run(127, "Working directory unavailable", nexus_failures.NO_WORKDIR)
    if env is None:
        env = scrubbed_env()
        env.setdefault("PYTHONIOENCODING", "utf-8")
    try:
        result = subprocess.run(args, cwd=str(cwd), stdin=subprocess.DEVNULL, shell=False, env=env,
                                capture_output=True, timeout=timeout)
        return {"argv": args, "code": result.returncode,
                "output": (_decode(result.stdout) + "\n" + _decode(result.stderr))[:14000]}
    except subprocess.TimeoutExpired:
        return not_run(124, "Timed out", nexus_failures.TIMEOUT)
    except FileNotFoundError:
        return not_run(127, "Executable not available", nexus_failures.NO_EXECUTABLE)
    except PermissionError:
        return not_run(126, "Permission denied", nexus_failures.PERMISSION)
    except OSError as exc:
        return not_run(126, "Could not start: " + type(exc).__name__, nexus_failures.INFRASTRUCTURE)


def run_test(args, root):
    """One configured test command: resolved, run without a shell, and classified."""
    checked = nexus_commands.preflight([args], root)["commands"][0]
    if not checked["ok"]:
        return {"argv": args, "executable": checked["executable"], "code": 127,
                "output": checked["message"], "category": checked["category"]}
    entry = execute([checked["executable"], *args[1:]], root, timeout=300)
    entry.update(argv=args, executable=checked["executable"])
    if entry["code"] != 0:
        entry["category"] = nexus_failures.classify(entry, root)
    return entry


def launch_chromium(playwright):
    """Launch headless Chromium: Playwright's own build first, then the
    system Microsoft Edge / Chrome. Raises the first error if none works."""
    first = None
    for channel in (None, "msedge", "chrome"):
        try:
            if channel is None:
                return playwright.chromium.launch(headless=True)
            return playwright.chromium.launch(headless=True, channel=channel)
        except Exception as exc:  # noqa: BLE001 - try the next browser
            first = first or exc
    raise first


def git(root, *args):
    return execute(["git", "-C", str(root), "-c", "core.fsmonitor=false", *NO_HOOKS, *args], root, timeout=120)


def scan(root, max_files=300):
    root = Path(root).resolve(strict=True)
    files, notes = [], []
    for directory, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in SKIP
                         and not SECRET.search(d) and
                         not _reparse(Path(directory) / d))
        for name in sorted(names):
            file = Path(directory) / name
            if (len(files) >= max_files or _reparse(file) or
                    file.suffix.lower() not in EXTS or SECRET.search(name)):
                continue
            try:
                if file.stat().st_size > 250000:
                    continue
                raw = file.read_bytes()
                if b"\0" in raw:
                    continue
                if not file.resolve().is_relative_to(root):
                    continue
                rel = file.relative_to(root).as_posix()
                content = raw.decode("utf-8", errors="replace")
                files.append({"path": rel, "bytes": len(raw),
                              "sha256": hashlib.sha256(raw).hexdigest()})
                for number, line in enumerate(content.splitlines(), 1):
                    if (("TODO" in line.upper() or "FIXME" in line.upper())
                            and len(notes) < 40 and redact_text(line) == line):
                        notes.append({"path": rel, "line": number,
                                      "text": line.strip()[:160]})
            except OSError:
                continue
        if len(files) >= max_files:
            break
    return {"file_count": len(files), "files": files,
            "notes": notes, "truncated": len(files) >= max_files}


def screenshot(url, destination, required_selectors=None, click_checks=None,
               no_overlap=None, in_viewport=None):
    """Capture a loopback-only web app with independent browser assertions.

    Selector checks and click checks are explicit trusted configuration, not
    commands inferred from web content. Only the exact configured local origin
    can receive Playwright requests. Click checks must be read-only/idempotent.
    """
    if not url:
        return {"state": "not-configured"}
    local_url(url)
    selectors = list(required_selectors or [])
    clicks = list(click_checks or [])
    pairs = list(no_overlap or [])
    viewport_selectors = list(in_viewport or [])
    if (len(selectors) > 20 or len(clicks) > 10 or
            any(not isinstance(value, str) or not value or len(value) > 250
                for value in selectors) or
            any(not isinstance(item, dict) or
                set(item) != {"selector", "expect_text"} or
                not isinstance(item["selector"], str) or
                not isinstance(item["expect_text"], str) or
                not item["selector"] or not item["expect_text"] or
                len(item["selector"]) > 250 or len(item["expect_text"]) > 250
                for item in clicks) or
            len(pairs) > 10 or
            any(not isinstance(pair, (list, tuple)) or len(pair) != 2 or
                any(not isinstance(sel, str) or not sel or len(sel) > 250
                    for sel in pair) for pair in pairs) or
            len(viewport_selectors) > 20 or
            any(not isinstance(sel, str) or not sel or len(sel) > 250
                for sel in viewport_selectors)):
        raise ValueError("Invalid trusted browser assertions")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {"state": "missing-playwright"}
    errors = []
    assertions = []
    network_blocked = 0
    dest = Path(destination)
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with sync_playwright() as playwright:
            browser = launch_chromium(playwright)
            context = browser.new_context(viewport={"width": 1440, "height": 900},
                                          service_workers="block",
                                          accept_downloads=False)
            origin = urlsplit(url)
            def restrict(route):
                nonlocal network_blocked
                try:
                    target = urlsplit(local_url(route.request.url))
                    permitted = (target.scheme == origin.scheme and
                                 target.hostname == origin.hostname and
                                 target.port == origin.port)
                except ValueError:
                    permitted = False
                if permitted:
                    route.continue_()
                else:
                    network_blocked += 1
                    route.abort()
            context.route("**/*", restrict)
            page = context.new_page()
            page.on("pageerror", lambda err: errors.append(str(err)[:300]))
            page.on("console", lambda msg: errors.append(msg.text[:300])
                    if msg.type == "error" else None)
            response = page.goto(url, wait_until="domcontentloaded", timeout=20000)
            title = page.title()[:180]
            text_length = len(page.locator("body").inner_text(timeout=7000).strip())
            link_count = page.locator("a").count()
            http_status = response.status if response else None
            for selector in selectors:
                try:
                    count = page.locator(selector).count()
                    visible = count > 0 and page.locator(selector).first.is_visible()
                    assertions.append({"kind": "visible", "selector": selector,
                                       "passed": visible})
                except Exception as exc:
                    assertions.append({"kind": "visible", "selector": selector,
                                       "passed": False,
                                       "error_type": type(exc).__name__})
            # Geometry assertions are structural, not an AI screenshot-quality
            # judgement. They apply to the 1440x900 browser viewport.
            for selector in viewport_selectors:
                try:
                    box = page.locator(selector).first.bounding_box(timeout=3000)
                    passed = (box is not None and box["width"] > 0 and
                              box["height"] > 0 and box["x"] >= 0 and
                              box["y"] >= 0 and box["x"] + box["width"] <= 1442 and
                              box["y"] + box["height"] <= 902)
                    assertions.append({"kind": "in_viewport", "selector": selector,
                                       "passed": passed})
                except Exception as exc:
                    assertions.append({"kind": "in_viewport", "selector": selector,
                                       "passed": False,
                                       "error_type": type(exc).__name__})
            for first, second in pairs:
                try:
                    a = page.locator(first).first.bounding_box(timeout=3000)
                    b = page.locator(second).first.bounding_box(timeout=3000)
                    passed = (a is not None and b is not None and
                              (a["x"] + a["width"] <= b["x"] + 1 or
                               b["x"] + b["width"] <= a["x"] + 1 or
                               a["y"] + a["height"] <= b["y"] + 1 or
                               b["y"] + b["height"] <= a["y"] + 1))
                    assertions.append({"kind": "no_overlap",
                                       "selector": first + " <-> " + second,
                                       "passed": passed})
                except Exception as exc:
                    assertions.append({"kind": "no_overlap",
                                       "selector": first + " <-> " + second,
                                       "passed": False,
                                       "error_type": type(exc).__name__})
            # The configured UI interactions are exercised against the running
            # page ONLY. Never claim this verifies a separate Git worktree's UI.
            for check in clicks:
                try:
                    before_text = page.locator("body").inner_text(timeout=4000)
                    before = check["expect_text"] in before_text
                    page.locator(check["selector"]).first.click(timeout=4000)
                    try:
                        page.wait_for_function(
                            "(needle) => document.body && "
                            "document.body.innerText.includes(needle)",
                            arg=check["expect_text"], timeout=3500)
                    except Exception:
                        pass
                    after_text = page.locator("body").inner_text(timeout=4000)
                    after = check["expect_text"] in after_text
                    passed = not before and after
                    assertions.append({"kind": "click", "selector": check["selector"],
                                       "expect_text": check["expect_text"],
                                       "before_present": before,
                                       "after_present": after,
                                       "passed": passed})
                except Exception as exc:
                    assertions.append({"kind": "click", "selector": check["selector"],
                                       "expect_text": check["expect_text"],
                                       "passed": False,
                                       "error_type": type(exc).__name__})
            page.screenshot(path=str(dest), full_page=True, timeout=20000)
            browser.close()
        if dest.stat().st_size > 8000000:
            dest.unlink(missing_ok=True)
            return {"state": "too-large", "page_errors": errors[:10],
                    "assertions": assertions}
        return {"state": "captured", "path": str(dest), "page_errors": errors[:10],
                "page_title": title, "body_text_length": text_length,
                "links": link_count, "http_status": http_status,
                "assertions": assertions, "blocked_requests": network_blocked}
    except Exception as err:
        return {"state": "failed", "error_type": type(err).__name__,
                "page_errors": errors[:10], "assertions": assertions}


def inspect(root, commands=None, url=None, image_path=None, browser_checks=None,
            before=None, runner=None):
    runner = runner or run_test                     # a contained mission passes the container's runner
    if not Path(root).is_dir():
        return {"timestamp": timestamp(), "source": {"file_count": 0, "files": [], "notes": [], "truncated": False},
                "tests": [runner(args, root) for args in (commands or [])[:1]], "tests_skipped": [],
                "tests_state": "failed" if commands else "not-configured", "browser": {"state": "not-requested"}}
    result = {"timestamp": timestamp(), "source": scan(root),
              "tests": [], "browser": {"state": "not-requested"}}
    skipped_commands = []
    for index, args in enumerate(commands or []):
        started = time.monotonic()
        entry = runner(args, root)
        entry["duration_seconds"] = round(time.monotonic() - started, 3)
        result["tests"].append(entry)
        if entry["code"] != 0:
            # Later commands never ran. Record them; never imply they passed.
            skipped_commands = [{"argv": a, "state": "SKIPPED",
                                 "reason": "earlier command failed"}
                                for a in (commands or [])[index + 1:]]
            break
    result["tests_skipped"] = skipped_commands
    if before is not None:
        result["evidence"] = collect_evidence(root, before)
    result["tests_state"] = ("not-configured" if not commands else
                             "passed" if all(x["code"] == 0 for x in result["tests"])
                             else "failed")
    if image_path and url:
        checks = validate_browser_checks(browser_checks)
        result["browser"] = screenshot(
            url, image_path,
            required_selectors=checks["required_selectors"],
            click_checks=checks["click_checks"],
            no_overlap=checks["no_overlap"],
            in_viewport=checks["in_viewport"])
    elif url and not image_path:
        result["browser"] = {"state": "not-requested"}
    if git(root, *NO_HOOKS, "rev-parse", "--is-inside-work-tree")["code"] == 0:
        result["git_status"] = git(root, *NO_HOOKS, "status", "--short")["output"][:5000]
        result["diff_stat"] = git(root, *NO_HOOKS, "diff", "--stat")["output"][:3000]
        result["diff"] = redact_text(git(root, *NO_HOOKS, "diff", "--no-ext-diff", "--no-textconv", "--")["output"][:12000])
        # Git diff ignores new files. Preview a few untracked source files too.
        untracked = git(root, *NO_HOOKS, "ls-files", "--others", "--exclude-standard")
        previews = []
        root_path = Path(root).resolve()
        if untracked["code"] == 0:
            for relative in untracked["output"].splitlines():
                if len(previews) >= 6:
                    break
                candidate = root_path / relative
                if (candidate.is_symlink() or candidate.suffix.lower() not in EXTS or
                        SECRET.search(relative) or not candidate.is_file()):
                    continue
                try:
                    if not candidate.resolve().is_relative_to(root_path):
                        continue
                    if candidate.stat().st_size > 250000:
                        continue
                    raw = candidate.read_text(encoding="utf-8", errors="replace")
                    safe = "\n".join(
                        redact_text(line)
                        for line in raw.splitlines())
                    previews.append({"path": relative, "content": safe[:1100]})
                except OSError:
                    pass
        result["new_file_previews"] = previews
    return result


def worktree_create(project, task_id, location=TREES):
    root = Path(project["path"]).resolve(strict=True)
    actual = git(root, "rev-parse", "--show-toplevel")
    if actual["code"] or Path(actual["output"].strip()).resolve() != root:
        raise RuntimeError("Editing requires a registered Git repository root")
    status = git(root, "status", "--porcelain")
    if status["code"]:
        raise RuntimeError("Unable to inspect Git project status")
    # Keep the user's primary checkout untouched. A clean base is safer but
    # unrelated uncommitted changes never need to be discarded or stashed.
    # A new worktree starts at HEAD and cannot see uncommitted local edits.
    location = Path(location)
    location.mkdir(parents=True, exist_ok=True)
    dest = location / f"{project['name']}-{task_id}"
    if dest.exists():
        raise RuntimeError("Worktree destination exists")
    branch = f"claude-bridge/task-{task_id}"
    created = git(root, *NO_HOOKS, "worktree", "add", "-b", branch, str(dest), "HEAD")
    if created["code"]:
        raise RuntimeError("Unable to create isolated Git worktree")
    return branch, str(dest.resolve())


class Store:
    def __init__(self, filename=DB):
        filename = Path(filename)
        filename.parent.mkdir(parents=True, exist_ok=True)
        existed = filename.is_file() and filename.stat().st_size > 0
        self.db = sqlite3.connect(filename, timeout=30)
        self.db.row_factory = sqlite3.Row
        self._guard_version(existed)
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS tasks(
             id INTEGER PRIMARY KEY AUTOINCREMENT,
             project TEXT NOT NULL, objective TEXT NOT NULL,
             state TEXT NOT NULL, max_rounds INTEGER NOT NULL DEFAULT 0,
             round_number INTEGER NOT NULL DEFAULT 0,
             worktree TEXT, branch TEXT, session TEXT,
             verdict TEXT, created TEXT, updated TEXT);
          CREATE TABLE IF NOT EXISTS events(
             id INTEGER PRIMARY KEY AUTOINCREMENT,
             task_id INTEGER NOT NULL, kind TEXT, message TEXT, time TEXT);
        """)
        self._migrate(filename, existed)

    def _guard_version(self, existed):
        from nexus_backup import SCHEMA_VERSION
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            self.db.close()
            raise RuntimeError(
                "This task database was created by a newer NEXUS (schema %d, this "
                "build supports %d). Update NEXUS; the database was not modified."
                % (version, SCHEMA_VERSION))

    def _migrate(self, filename, existed):
        """Ordered, backed-up schema migrations driven by PRAGMA user_version."""
        from nexus_backup import SCHEMA_VERSION, snapshot_database
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version >= SCHEMA_VERSION:
            return
        if existed:  # never migrate existing user data without a verified snapshot
            snapshot_database(filename, "pre-migration-v%d" % version)
        # v0 (unversioned legacy) -> v1: tables are already created above
        # (CREATE IF NOT EXISTS); no structural change, only stamp the version.
        self.db.execute("PRAGMA user_version=%d" % SCHEMA_VERSION)
        self.db.commit()

    def close(self):
        self.db.close()

    def task(self, number):
        row = self.db.execute("SELECT * FROM tasks WHERE id=?", (int(number),)).fetchone()
        if not row:
            raise ValueError("Unknown task")
        return dict(row)

    def tasks(self):
        return [dict(row) for row in self.db.execute("SELECT * FROM tasks ORDER BY id DESC LIMIT 200")]

    def events(self, number):
        return [dict(row) for row in self.db.execute(
            "SELECT * FROM events WHERE task_id=? ORDER BY id", (number,))]

    def log(self, number, kind, message):
        with self.db:
            self.db.execute("INSERT INTO events VALUES(NULL,?,?,?,?)",
                            # a delivery record is read back as JSON, so it is never cut
                            (number, kind, str(message) if kind == "delivery-commit" else str(message)[:12000],
                             timestamp()))

    def queue(self, project, objective):
        objective = str(objective).strip()
        if not objective or len(objective) > 16000:
            raise ValueError("Objective length must be 1-16000 characters")
        with self.db:
            cursor = self.db.execute(
                "INSERT INTO tasks(project,objective,state,created,updated) "
                "VALUES(?,?,'awaiting_approval',?,?)",
                (project, objective, timestamp(), timestamp()))
            number = cursor.lastrowid
        self.log(number, "created", "Owner approval required before editing")
        return number

    def change(self, number, from_state, to_state, **fields):
        if to_state == "accepted":
            current = self.task(number)
            if current["verdict"] != "REVIEW":
                raise ValueError(
                    "Cannot accept a blocked or unresolved inspection. "
                    "Review failures and correct the work before acceptance.")
        allowed = {"max_rounds", "round_number", "worktree", "branch",
                   "session", "verdict"}
        if set(fields) - allowed:
            raise ValueError("Invalid state field")
        cols = ["state=?", "updated=?"] + [key + "=?" for key in fields]
        values = [to_state, timestamp(), *fields.values(), number, from_state]
        with self.db:
            rows = self.db.execute(
                "UPDATE tasks SET " + ", ".join(cols) + " WHERE id=? AND state=?",
                values).rowcount
        if rows != 1:
            raise ValueError("Task state changed; refresh and retry")
        self.log(number, "state", from_state + " -> " + to_state)

    def approve(self, number, rounds=2):
        if not 1 <= rounds <= 5:
            raise ValueError("Approved rounds must be 1 to 5")
        self.change(number, "awaiting_approval", "approved", max_rounds=rounds)

    def recover(self):
        with self.db:
            rows = self.db.execute("SELECT id FROM tasks WHERE state='running'").fetchall()
            for row in rows:
                self.db.execute(
                    "UPDATE tasks SET state='failed',updated=? WHERE id=?",
                    (timestamp(), row["id"]))
                self.db.execute(
                    "INSERT INTO events VALUES(NULL,?,?,?,?)",
                    (row["id"], "interrupted",
                     "Worker interrupted. Review worktree before any retry.", timestamp()))
