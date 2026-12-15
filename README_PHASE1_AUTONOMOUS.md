# Autonomous Application Inspection Engine — Phase 1 (v0.3)

**Status:** Implemented on a development branch. GitHub CI covers Python unit tests on Windows and Linux, and real Chromium with a stub engineer on Linux. Real authenticated Claude Code and Windows process teardown require an owner-run live acceptance test before release.

## Why this milestone matters

The previous supervisor inspected a configured URL that might point to a server started from the original project checkout. It could not establish that Claude Code's edits in a separate Git worktree were actually reflected in the browser.

Phase 1 optionally starts an explicitly configured app **from the task's isolated Git worktree after each approved development round**. It chooses a loopback port, waits for readiness, runs existing independent tests and Playwright browser assertions, records evidence, and terminates the managed process. No app startup occurs without a trusted project launch configuration and a separately approved task.

## Implemented

- Passive framework hints from local config files (never execute discovered scripts).
- Exact owner-supplied launch argument array, dynamic port policy, readiness route and timeout.
- Git worktree isolation; uncommitted original-checkout edits are not copied.
- Local loopback readiness without HTTP redirects/proxies.
- One managed application process tree per round; cleanup on success and errors.
- Framework, startup, error, exit-code and bounded/redacted local log evidence.
- Actual Chromium browser inspection and screenshots of the managed worktree.
- FIX feedback to Claude Code; bounded multi-round correction; human review gate.
- Windows GUI configuration/consent and a separate CLI opt-in.
- Disposable real-server, real-Chromium acceptance fixture with stub or real Claude.
- No extra OpenAI API calls in deterministic reviewer mode.

## Update on Windows 11

Close the dashboard, then run:

    cd "C:\path\to\NEXUS"
    git status --short
    git pull --ff-only origin feature/autonomous-supervisor-v0.2
    python -m unittest discover -s tests -v

Your earlier browser milestone already installed Playwright. Otherwise run:

    python -m pip install playwright
    python -m playwright install chromium

Run the fully integrated test with **real Chromium but a stub engineer**:

    python .\scripts\smoke_autonomous_inspection.py --worktree-stub

Expected result: AUTONOMOUS_WORKTREE_STUB_OK and every individual check true.

Run the same test with **two authenticated, real Claude Code calls**:

    python .\scripts\smoke_autonomous_inspection.py --confirm-live-claude

Expected result: LIVE_AUTONOMOUS_INSPECTION_OK and every individual check true.

Both modes create disposable Git repositories under Windows TEMP. They run a Python HTTP server bound to 127.0.0.1 from the isolated worktree; test the app with Chromium and record screenshots and JSON evidence. The test harness deliberately introduces broken HTML/JavaScript **after** the first engineer reply, then verifies a second-round correction. Do not attribute that controlled defect to Claude. Source remains unchanged and acceptance is never automatic. Inspect the evidence directory before deleting it.

The GUI also offers Diagnostics → Managed worktree app inspection (stub engineer) and Diagnostics → Managed worktree app inspection (real Claude Code).

## Configure an owner-approved app launch

Example using a trusted static website repository:

    python supervisor_cli.py register demo "C:\Path\To\ExistingGitRepo" --launch-json '{"argv":["python","-m","http.server","--bind","127.0.0.1"],"port_arg":"","ready_path":"/index.html","timeout":30}' --authorize-launch --browser-checks-json '{"required_selectors":["body"]}'

The --authorize-launch flag is mandatory. The dashboard's Edit Checks flow also asks for an explicit per-project startup configuration and a separate consent dialog. The launch configuration and a manual external URL are mutually exclusive to prevent inspecting the wrong checkout.

Preview passive framework hints without executing any project code:

    python supervisor_cli.py profile demo

Queue and approve a task separately:

    python supervisor_cli.py queue demo "Fix the dashboard and its trusted tests."
    python supervisor_cli.py status
    python supervisor_cli.py approve 1 --rounds 2
    python supervisor_cli.py work --reviewer local

Replace example task ID 1 with the ID from status. The approved application launch executes only in the task worktree, after Claude's edits, before the independent browser inspection.

## Launch profile contract

Required fields:
- argv: fixed array of executable plus flags (1–8 strings).
- port_arg: empty string for a positional port, or --port or -p.
- ready_path: local absolute HTTP path beginning with / (no fragments/query).
- timeout: integer 2–90 seconds.
- The engine sets PORT and HOST environment values. The application MUST honor the dynamic port, and should explicitly bind to 127.0.0.1.
- Shell wrappers and common package-manager executables are rejected. No package installation, migrations, build scripts or implicit startup commands are generated.

## Security and correctness boundaries

- **No sandbox:** The approved app runs with the privileges of the current Windows user, and may access filesystem/network resources allowed to that account. Browser request blocking is not an OS process firewall. Only use trusted repositories.
- **No real production UI writes:** Browser click assertions may have side effects; use only harmless and idempotent controls. They need allow_clicks=true and owner GUI confirmation. No real payments, submissions, deletes, or account changes.
- **No guaranteed detached-child termination:** Normal process trees are terminated on completion and errors. Deliberately detached child processes may evade this first version. Windows Job Objects are an outstanding hardening item.
- **Port identity:** Selecting a temporarily available port has a small race. The HTTP readiness probe does not cryptographically prove which process owns the response.
- **Secrets:** Application output can contain private information. The local report applies limited redaction; it cannot guarantee removal of all secrets. Inspect locally before any API use, publication or export.
- **Only committed HEAD included:** Dirty original checkout files remain untouched and are not included in the task worktree.
- **One web service only:** No automatic backend/database startup, dependency installation, authenticated workflow discovery, mobile responsive matrix, full UI crawler, desktop UI testing, resource caps or screenshot-quality AI scoring.
- **Not ChatGPT auto-reasoning:** Deterministic checks can reject concrete failures but cannot independently judge visual polish. Optional OpenAI API review is paid separately and requires explicit cost and evidence-sharing authorization.
- **No merges, pushes or deployments** in Phase 1 smoke tests or the default supervisor review workflow.

## Phase 2

Expand to a bounded, passive internal-page inventory; desktop/tablet/mobile viewport assertions; API and server health metrics; owner-approved workflow manifests; and validated multi-service dependency startup. Strengthen OS process isolation and Windows Job Object cleanup before supporting untrusted projects.
## Phase 2 route and responsive inspection

Optional Phase 2 discovery adds a separately consented exact-path allowlist, bounded HTML link inventory, and desktop/tablet/mobile Chromium inspection for web apps launched from approved task worktrees. All existing Phase 1 guarantees and restrictions remain. See [README_PHASE2_AUTONOMOUS.md](README_PHASE2_AUTONOMOUS.md) for details and Windows proof commands.
