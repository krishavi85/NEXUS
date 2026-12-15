# Autonomous Application Inspection Engine — Phase 3 (v0.5)

**Scope:** opt-in bounded quality inspection on an owner-approved, isolated Git worktree. Extends Phase 1 managed application lifecycle and Phase 2 exact-path discovery. It is NOT a full WCAG audit, automated ChatGPT reasoning, security sandbox or production end-to-end test.

## Implemented inspection

| Area | Checks | Limits |
| --- | --- | --- |
| Accessibility subset | Missing image alt, unlabeled inputs, missing main landmark, empty title, skipped heading levels | Limited deterministic rules; not WCAG certification |
| Keyboard | A non-activating TAB should focus a focusable element | Does not verify focus order, visible indicators or every keyboard control |
| API health | Explicit local HTTP GET with expected 2xx status and required top-level JSON keys | No POST, credentials, automatic endpoint discovery, redirects or full schema validation |
| First-party resources | Detect HTTP failures for local scripts/stylesheets/images/fonts | No external resource validation |
| Performance | DOMContentLoaded time in milliseconds against optional owner-set threshold | Not a Core Web Vitals or Lighthouse benchmark |
| Visual baseline | Strict SHA-256 comparison of viewport PNG bytes to owner-supplied reference | Not perceptual AI or pixel-similarity scoring; platform/font noise may change hashes |
| Defect reports | Severity level, route, viewport, error category, bounded redacted review ZIP | No API bodies/credentials/complete DOM auto-exported |
| Correction | FIX feedback drives subsequent approved Claude rounds; clean results remain REVIEW | Never auto-merge, deploy or bypass owner approval |

## Windows acceptance

Close the dashboard and run:

    cd "C:\path\to\NEXUS"
    git status --short
    git pull --ff-only origin feature/autonomous-supervisor-v0.2
    python -m unittest discover -s tests -v

Real Chromium + managed localhost app, but a SIMULATED engineer:

    python .\scripts\smoke_phase3_quality.py --worktree-stub

Expected output marker: PHASE3_QUALITY_STUB_OK, with every check true.

Real authenticated Claude Code editing/correction, two bounded rounds:

    python .\scripts\smoke_phase3_quality.py --confirm-live-claude

Expected output marker: LIVE_PHASE3_QUALITY_OK, with every check true.

The test creates a disposable Git repository in Windows TEMP. AFTER the first engineer's response, the harness injects a missing JSON health file, missing image alt, unlabeled input, missing main/title, and heading-order defect. The independent browser/API inspector must request FIX. Claude's resumed second round must repair the fixture, which is re-inspected against unchanged assertions. An independent strict PNG hash-mismatch probe runs after correction. The original checkout is untouched and final approval still belongs to the owner. None of these are claimed to be Claude's original defects.

The dashboard also includes Diagnostics → Phase 3 quality + API inspection (stub engineer / real Claude Code), with explicit authorization.

## Phase 3 quality policy

Example JSON:

    {
      "enabled": true,
      "api_checks": [
        {"path": "/api/health.json",
         "expected_status": 200,
         "json_keys": ["status", "ready"]}
      ],
      "accessibility": true,
      "keyboard": true,
      "max_load_ms": 10000,
      "visual_baselines": []
    }

Enabled Phase 3 requires both an explicitly authorized managed app startup command AND an enabled Phase 2 exact-route discovery policy. Existing projects stay disabled by default. The GUI's Edit Checks page offers the Phase 3 policy editor and requires a separate Yes/No consent to the extra requests. The CLI accepts --quality-json and --authorize-quality, alongside existing --launch-json --authorize-launch and --discovery-json --authorize-discovery.

Limits: five unique explicitly listed API GET paths, ten top-level JSON keys per response, no queries/encodings/fragments, no proxy/cookies/redirects, 64 KiB maximum API response read, 4 strict owner-supplied visual baseline hashes, 30 findings per round. Page checks execute only on paths already visited by Phase 2 and authorized in its exact allowlist, with up to three configured viewport sizes. A visual reference hash is the 64-digit lowercase SHA-256 of a deliberately approved Chromium screenshot at the exact viewport, NOT a self-generated or updated reference. No automatic baseline approval happens after an apparent failure.

Meaning of reports: HTTP error and missing JSON keys are definitive for only the configured endpoint. Accessibility findings are common basic defects, not WCAG certification. Performance is measured to DOMContentLoaded; local timing is noisy. Screenshot hashes are strict byte-level equality rather than image intelligence. Severity is an advisory classification, not a proof of business impact.

## Safety boundaries

HTTP GET requests and page JavaScript can have side effects even though the inspector does not deliberately submit forms or click consequential controls. Use only trusted disposable sites and synthetic data, never production invoices, employee/client records, payment processing, real user sessions or authenticated endpoints. The managed server runs with the permissions of the Windows account. Browser-origin filtering is not an OS sandbox, and Windows Job Object containment or strict resource quotas are still future work.

There is no automatic package installation, framework shell command generation, backend/database orchestration, native desktop inspection or default paid OpenAI API review. No secret-containing API bodies, raw page text, credentials or screenshots are sent to GitHub or OpenAI automatically. The owner may explicitly export bounded redacted evidence to review privately.

Phase 3 does NOT implement full WCAG 2.x, axe-core, Lighthouse, perceptual visual comparison, true production performance testing, or an always-on ChatGPT supervisory mind. Main remains unchanged; approved worktree tasks can stop at REVIEW only.

## Next possible milestone

Phase 4: stronger Windows process containment, owner-approved pixel/perceptual reference workflow, rigorous accessibility test integration and independently approved API schema contracts. These require separate security audits before real applications may be used.
