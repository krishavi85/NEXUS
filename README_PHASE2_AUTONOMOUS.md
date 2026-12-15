# Autonomous Application Inspection Engine — Phase 2 (v0.4)

**Status:** Implemented on a development branch. GitHub CI validates Python unit tests and genuine Linux Chromium runs with a test-only stub engineer. The real authenticated Claude Code path must be tested on the owner's Windows computer before release.

## Phase 2 goal

Inspect the actual managed web application started from Claude Code's isolated Git worktree, discover HTML navigation links, and independently verify specifically owner-allowed pages across desktop, tablet and mobile screens. Unlike Phase 1, it checks multiple authorized routes and viewports, with bounded data collection.

This is **not** an unrestricted crawler, authenticated test robot, pixel-perfect AI designer, security sandbox, or unattended ChatGPT reasoning engine.

## Implemented workflow

1. An owner registers a trusted app launch command and separately authorizes route discovery. An individual engineering task still requires approval.
2. Claude Code edits only its managed Git worktree. The supervisor starts that version of the app on a localhost port after each edit.
3. The existing Chromium test checks owner-configured selectors and screenshots. Phase 2 starts at the root path and inventories at most 40 HTML anchors per visited page.
4. It navigates **only exact paths already approved by the owner**. Off-origin links, unknown paths, URLs with query parameters, encoded paths and unapproved redirects are excluded. Internal excluded links are recorded as unapproved, not visited.
5. For each approved route, Chromium checks selected viewports (desktop 1440x900, tablet 768x1024, mobile 390x844), HTTP status, JavaScript errors, blank page, horizontal overflow, basic element counts and limited network-failure diagnostics. Optional screenshots are limited to six per round.
6. Independent deterministic review returns FIX when configured discovery fails or finds concrete defects; Claude receives bounded evidence in the next approved round. A pass yields REVIEW, and the human acceptance gate remains mandatory.
7. The managed application process stops after every round; source checkout, production applications and default Git branch remain unchanged.

## Owner-approved policy

Example JSON:

    {
      "enabled": true,
      "allowed_paths": ["/", "/about.html", "/missing.html"],
      "max_pages": 3,
      "viewports": ["desktop", "tablet", "mobile"],
      "screenshots": true
    }

Limits: up to eight visited routes, twenty approved literal paths, three supported viewport sizes, 40 observed anchors per page, six optional PNG screenshots per round. The root path / must be listed. Explicit allowed paths are **not** a wildcard or prefix: listing / does not automatically authorize /logout, /delete or /pay.

No forms are filled or submitted. No buttons are clicked by the Phase 2 discovery inspector. However, visiting a GET page or running its JavaScript can still have side effects in poorly designed apps. Only approve routes that are demonstrably safe to visit with disposable test data. **Do not approve production payment, mutation, approval, deletion, session/logout, or credential endpoints.** This is not OS-level isolation.

## Windows installation and tests

Close the running dashboard, then use PowerShell:

    cd "C:\path\to\NEXUS"
    git status --short
    git pull --ff-only origin feature/autonomous-supervisor-v0.2
    python -m unittest discover -s tests -v

Git, Python, authenticated Claude Code and Chromium Playwright were set up in previous milestones. Otherwise install only Playwright:

    python -m pip install playwright
    python -m playwright install chromium

Run the first disposable fixture using real Chromium and a clearly labeled STUB engineer:

    python .\scripts\smoke_phase2_discovery.py --worktree-stub

Expected: PHASE2_DISCOVERY_STUB_OK with all checks true.

Run the second with your authenticated Claude Code CLI and two real engineer calls:

    python .\scripts\smoke_phase2_discovery.py --confirm-live-claude

Expected: LIVE_PHASE2_DISCOVERY_OK with all checks true.

The test fixture deliberately injects a JS exception, tablet/mobile width overflow and a missing 404 help route **after** the first engineer reply, so the first-round failure is the harness's fault, not Claude's. A resumed second engineer call must fix both files while preserving the approved root page; Chromium rechecks the original owner-authorized route list across all three viewports. A discovered but unapproved /logout link is recorded, NEVER visited. Screenshots and JSON evidence stay under a new TEMP/bridge-phase2-discovery-* folder. No OpenAI API charge, GitHub push, merge, production project or deployment.

Both tests are also available under GUI Diagnostics: Phase 2 discovery + responsive inspection (stub) and (real Claude).

## Example CLI registration

The owner must already have a trusted local Git web project with an index.html and about.html, and must approve both its server launch and safe exact routes.

    python supervisor_cli.py register demo "C:\Path\To\TrustedGitSite" --launch-json '{"argv":["python","-m","http.server","--bind","127.0.0.1"],"port_arg":"","ready_path":"/index.html","timeout":30}' --authorize-launch --browser-checks-json '{"required_selectors":["body"]}' --discovery-json '{"enabled":true,"allowed_paths":["/","/about.html"],"max_pages":2,"viewports":["desktop","tablet","mobile"],"screenshots":false}' --authorize-discovery

Discovery is **disabled for previously registered projects** by default. Explicit --authorize-launch and --authorize-discovery flags are separate. The GUI Edit Checks screen has an additional JSON policy editor and a separate yes/no authorization prompt. Managed startup and external-running URL are mutually exclusive.

Queue and separately approve a task through the existing supervisor workflow. Then use local deterministic review. Do not auto-enable paid API review or screenshot sharing.

## Independent findings

- http-error: approved route returns an HTTP error or no response.
- navigation-error: browser cannot load an approved route.
- blank-page: rendered body is empty.
- javascript-error: page/console JavaScript exception or error.
- horizontal-overflow: document is wider than the current viewport.
- network-request-failure: a request failed, including potentially intentional browser blocking; inspect before assigning severity.
- redirect: final URL differs from approved route, or a redirected request was blocked.
- missing browser evidence: no valid Chromium inspection; never silently review as a pass.

Evidence includes route, viewport, HTTP code, limited page element counts, failed findings, bounded navigation graph, optional screenshot paths and final human-review decision. The offline review ZIP only includes bounded redacted summary metadata by default; no full pages or source code are automatically uploaded.

## Security boundaries and remaining work

**Trust boundary:** Launching the app executes it with the permissions of your Windows user. Browser request blocking is NOT an operating-system firewall or process sandbox. Explicit HTTP GET route visits can have side effects if the app is poorly designed. Do not run against real customer data or authenticated production accounts.

Phase 2 does **not** offer generic unlimited crawling, automatic form/button interactions, login, semantic visual AI criticism, accessibility certification, backend/database service orchestration, Electron window inspection, resource quotas or security guarantees against deliberately detached child processes.

The deterministic reviewer is **not ChatGPT's own autonomous reasoning**. Optional OpenAI API review requires separate billing/data-sharing consent. No default-branch merge, push or deployment is authorized.

Phase 3 should address read-only accessibility checks, explicitly approved API endpoint probes, screenshot review with owner consent, and stronger Windows process containment before widening scope.
## Phase 3 — Advanced quality inspection

Opt-in Phase 3 checks extend the Phase 2 approved routes with bounded DOM accessibility, keyboard TAB focus, first-party resource health, DOM-ready performance thresholds, strict manually approved screenshot SHA-256 hashes, and separately authorized same-origin API health GET requests. See [README_PHASE3_QUALITY.md](README_PHASE3_QUALITY.md). These are not a WCAG certification, production API integration, visual AI judgement or OS sandbox.
