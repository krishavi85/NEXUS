# NEXUS v0.8.0 — Windows desktop application

v0.8.0 packages NEXUS as an installable Windows desktop app (`NEXUS.exe`, embedded Microsoft Edge WebView2
window, bundled Python runtime, Inno Setup installer). The development workflows below still work from source:
`python nexus_desktop.py` (desktop window), `python nexus_desktop.py --browser` (diagnostic browser fallback) or
`python supervisor_cli.py gui`.

See `docs/INSTALL.md`, `docs/USER_GUIDE.md`, `docs/BUILD.md`, `docs/SECURITY.md`, `docs/KNOWN_ISSUES.md`.
The sections below were written for v0.6 and describe the web UI workflow, which is unchanged apart from the
additions in the v0.8.0 release notes.

---

# NEXUS — AI Development Command Center (v0.6)

**Status:** Implementation on the development branch; GitHub CI and owner acceptance are separate gates. This replaces the default local supervisor dashboard appearance while preserving the existing Python supervisor workflows and `gui-classic` Tkinter fallback. No automatic merge or deployment.

## Visual design: same approved interactive concept

- Obsidian canvas, subtle neural grid, cyan/violet holographic panels, responsive sidebar/navigation, luminous status indicators and accessible text.
- The central **dual-intelligence diagram** labels ChatGPT as **supervisor vision**, Claude Code as **development engineer**, and the independent **deterministic inspection core** as the actual local reviewer. It does not pretend that ChatGPT Plus is an autonomous API.
- Command Center: project count, task count, outstanding owner decisions, real test evidence, execution pipeline and progress, mission objective editor, real approval-gated task controls and timeline.
- AI Agents: architecture cards and real local task events.
- Inspection: latest task browser screenshot (if captured), desktop/tablet/mobile frame switches (**frame only, not synthetic independent captures**), real Phase 2/3 findings, HTTP/API results and reviewer verdict.
- Projects: registered workspaces only; project create/update with validated test JSON, managed launcher, browser assertions, Phase 2 exact routes and Phase 3 quality policy; separate explicit checkboxes for execution and GET/click risks.
- Security: enforced boundaries and limitations, plus actual selected task audit records.
- Settings: accent themes, ambient animation preference, local status polling, clear provenance and API-cost disclosures.
- Does **not** render fictional workspaces, fabricated live AI conversations, invented test success, false inspected screenshots, or imaginary Cloud supervision.

## Windows startup

On your existing development checkout:

```powershell
cd "C:\path\to\NEXUS"
git status --short
git pull --ff-only origin feature/autonomous-supervisor-v0.2
python -m unittest discover -s tests -v
powershell -ExecutionPolicy RemoteSigned -File ".\launch-dashboard.ps1"
```

`launch-dashboard.ps1` starts the **NEXUS** local server, dynamically binds **127.0.0.1** and opens the default browser. Keep the PowerShell window running while using NEXUS; **Ctrl+C** shuts it down.

Equivalent direct command:

```powershell
python .\supervisor_cli.py gui
```

Start NEXUS without automatically opening a browser:

```powershell
python .\supervisor_cli.py gui --no-browser
```

Restore the existing native Tkinter classic GUI:

```powershell
python .\supervisor_cli.py gui-classic
```

Note: NEXUS uses an authenticated launch link containing an unpredictable token in the URL **fragment**. The fragment does not travel in HTTP request paths; the client presents the token in a nonstandard request header. The browser keeps the token in **tab-scoped sessionStorage** for refreshes. Avoid copying or sharing that launch link. Closing the terminal ends its validity. NEXUS does not install another service or require additional frontend packages.

## Verified owner workflows

1. **Register a project** under Projects → Register project. Enter an existing trusted absolute Git folder. If enabling a managed launcher, discovery, quality inspection, or browser clicks, tick each relevant authorization box. The server rejects missing consent and validates the settings. Saving registration alone runs no project command.
2. **Queue a mission** under Command → Issue a development objective. It enters `awaiting_approval` in the real SQLite store; Claude Code has not run.
3. Select the real task and **Approve** the allowed round count (1–5). This authorizes bounded worktree edits but **does not execute** them.
4. Separately click **Run approved** and accept the execution confirmation. The authenticated local Claude Code CLI runs under the original supervisor's `WorkerLock`, isolated worktrees and deterministic reviewer. The UI displays real task states from SQLite; it cannot interrupt a running Claude call.
5. Under Inspection, review reported browser/route/quality findings and any captured screenshot. If the reviewer returns `REVIEW`, **Accept review** may record the human approval. Acceptance is *only a state change*; there is no merge, push, deploy or external publication.
6. Use Settings → Holographic accent and refresh control for UI-only preferences.

The NEXUS server cannot grant a task more execution rights than `Store.approve`, `validate_project`, `run_task` and `WorkerLock` already enforce.

## Security design and limitations

- Server binds `127.0.0.1` on an OS-chosen ephemeral port. Only static allowlisted dashboard resources and fixed API endpoints are exposed; arbitrary filesystem reads are rejected.
- State-changing requests require a 48-byte-equivalent unpredictable bearer token in `X-Nexus-Token`, the `X-Nexus-Action: owner-intent` header, and `Content-Type: application/json`. Strict host and origin checks, no CORS preflight permissions, a defensive CSP, `no-store` cache policy and size limits are applied.
- No paid OpenAI API reviewer is exposed from the web interface; the default reviewer remains local deterministic. Classic CLI and GUI still allow independently authorized paid review.
- The real supervisor executes explicitly owner-approved trusted code as your Windows user. **This is not an OS-level sandbox.** GET routes and JavaScript in monitored apps may have side effects. Use synthetic data and approve only trusted test commands. Do not inspect production payment, financial or client systems without proper isolation.
- The command center's screenshot is real captured PNG evidence *if present*. The desktop/tablet/mobile selectors change the display frame only. Actual responsive inspection is represented by Phase 2/3 evidence and the underlying approved route matrix, not by faking three different screenshots.
- The original v0.1 GitHub Issues ↔ Claude Code bridge is not changed. Direct, persistent ChatGPT model orchestration remains outstanding. ChatGPT Plus does not automatically provide API-model usage for unattended review.
- Each browser session shares access to the local server while its bearer token is valid. Anyone with local access to the browser and token could operate the interface. Protect your Windows login and do not expose the link. The API is intentionally **not** available over LAN, port forwarding or cloud hosting.

## Tests

```powershell
python -m unittest discover -s tests -v
```

The `tests/test_nexus_server.py` module covers token enforcement, origin/CSRF handling, no data exposure without authentication, real registration/queue/approval/acceptance, required inspection consent, deterministic redaction and static assets.

With Playwright Chromium installed, a real end-to-end local web UI test:

```powershell
python .\scripts\smoke_nexus_dashboard.py
```

Expected marker: `NEXUS_REAL_CHROMIUM_OK`, all checks `true`. This exercises actual DOM in real Chromium, real temporary registry/SQLite writes, separate queue/approval/rejection and acceptance decisions, real stored inspection evidence, and mobile page layout. It intentionally uses synthetic data and **does not invoke Claude Code or modify existing projects**.

The Linux GitHub Actions workflow also runs this exact Chromium test after the existing browser/Phase 3 smoke suite. Windows Actions runs Python regression tests without requiring Chromium.

## Release gate: safe worker lifecycle and actual Windows acceptance

The NEXUS worker is **non-daemon**. Closing the Command Center with Ctrl+C
stops accepting new commands and **waits for any approved Claude Code worker
to complete** before the process exits. It does not forcibly cancel or abandon
a live task. On Windows, Claude Code starts in a separate console process
group so Ctrl+C sent to the dashboard does not automatically interrupt
the authenticated Claude child. A sudden OS termination may leave SQLite tasks in `running`;
on the next NEXUS startup the app acquires the exclusive supervisor
`WorkerLock` and marks any interrupted tasks **failed**, retaining worktrees
and an audit event for manual inspection. If a separate supervisor owns the
lock, recovery is deferred rather than incorrectly failing a still-live task.
Do not close the Windows console by force during development unless you accept
the risk that Claude subprocesses may be interrupted.

### Automated Windows browser acceptance

The Windows GitHub Actions runner installs Chromium and performs the real
NEXUS browser test on Windows, saving inspectable PNG screenshots of the
desktop Command Center, Inspection laboratory and mobile navigation as
short-lived `nexus-windows-visual-<run id>` artifacts. This is a **Windows CI
runner**, not proof that the owner's own laptop/browser looks identical.
On your computer, run:

```powershell
python -m pip install playwright
python -m playwright install chromium
python .\scripts\smoke_nexus_dashboard.py --screenshot-dir ".\nexus-local-visual"
```

View the PNGs before approving a release. They show **fixture** tasks, not a
live Claude session.

### One real authenticated Claude Code run through the NEXUS browser

The opt-in acceptance script uses a disposable Git repo, drives the real
NEXUS browser UI to **register → queue → approve → run Claude Code → inspect
tests → accept**, and verifies that the original checkout stays untouched.
Unlike CI, this test calls your *authenticated local Claude Code CLI*, using
your existing Claude entitlements. It never pushes or merges. It preserves
the temporary workspace, screenshot and JSON reports for inspection.

```powershell
claude auth status
python .\scripts\smoke_nexus_live_claude.py --confirm-live-claude
```

This script **cannot** be counted as complete merely because GitHub CI passes.
Run it locally on the intended Windows installation, and require the exact
`NEXUS_LIVE_CLAUDE_OK` marker and individually passing checks before
considering the live-Claude release gate satisfied. If the CLI is unavailable
or authentication fails, report the gate as unverified. Paid API usage is
not silently authorized.

**Release rule:** Keep pull request #3 in draft and do not merge `main`
until the Windows visuals, real CLI acceptance and owner sign-off are confirmed.

## Architecture

```text
NEXUS browser (no external JavaScript/CDN)
   │  localhost / HTTPS not needed for 127.0.0.1
   │  random bearer header + exact origin/host checks
   ▼
nexus_server.py (ThreadingHTTPServer / temporary 127.0.0.1 port)
   ├─ GET registered projects and task states → supervisor_core.py
   ├─ GET redacted, bounded real evidence → REPORTS / <task>/round-N.json
   ├─ GET authorized local screenshot bytes → REPORTS / <task>/round-N.png
   ├─ POST queue / approve / reject / accept → Store SQLite transitions
   ├─ POST validated project configuration → validate_project()
   └─ POST run (separate owner confirmation)
        └─ WorkerLock → ClaudeEngineer → run_task()
             ├─ Isolated Git worktree
             ├─ Explicit configured tests and managed app
             ├─ Phase 1/2/3 browser and API inspection
             └─ Deterministic FIX/REVIEW with final owner approval
```

**No auto-merge into `main`.** The existing development pull request remains a draft until you accept the live Windows result.
