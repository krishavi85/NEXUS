# NEXUS 1.0.0: security model, status and limitations

**NEXUS does not provide complete isolation and does not run unattended.** Report a security problem by opening an
issue on the repository without exploit details; the owner will reply with a private way to continue.

## Credentials
NEXUS holds no API key. Claude Code and Codex use their own sign-ins and run outside the container, as you.
Those sign-in files are not copied into the container. Your *saved* environment variables are readable inside it,
so NEXUS refuses a run while one looks secret; that check is a heuristic.

Evidence: `docs/SECURITY_REVIEW_INDEPENDENT.md` (independent read-only review by a separate
reviewer agent, with in-process probes), `docs/evidence/*` (real acceptance runs), unit tests.

## What is isolation and what is not
* **Supervised missions are different:** their tests run only inside a Windows AppContainer (see
  `docs/superpowers/specs/2026-12-14-restricted-execution-design.md` for what it can and cannot reach). If a
  project cannot run there, NEXUS says why and runs nothing; it never falls back to your account. Ordinary
  missions (Command page) are unchanged and still run tests as your user, as described next.
* **Git worktree isolation is NOT an operating-system sandbox.** Claude Code, project test
  commands, managed app launchers and Playwright all run **as your Windows user** with your
  environment variables and file access. NEXUS restricts the Claude CLI tool list
  (`Read,Glob,Grep,Edit,Write`), starts it in the worktree, and uses no shell — but that is a
  policy, not a technical barrier. **No full sandboxing is claimed.**
* After you approve a task, code produced by Claude (tests, app code) executes **before** you
  see the diff. Review the evidence before accepting, and only register projects you trust.
* A Windows Job Object ensures NEXUS' child processes die with NEXUS (no orphans) — this is
  lifecycle cleanup, not containment.

## Enforced and tested
Loopback-only server with per-launch 48-byte token (constant-time compare, non-ASCII safe);
exact Host/Origin checks (DNS-rebinding/CSRF/CORS tests returned 403); JSON + owner-intent
header on every mutation; strict CSP and no HTML/eval sinks in the UI; approval state machine
(queue → approve → run → review → accept; run/accept enforced server-side and in the engine);
no code path commits, pushes, merges or deploys; embedded window has navigation guard
(fails closed), no devtools/host objects, no `js_api`; single instance per data directory;
evidence/backup code never follows symlinks or junctions (tested with real junctions);
secrets redacted in previews, outputs, diffs and Claude text; backups via SQLite backup API
with SHA-256 manifest; restore needs an exact phrase, refuses while workers run, re-validates
the registry, resets approvals, keeps a safety backup and never deletes (trash); installer
verifies backup + self-test and rolls back; data never removed on upgrade/uninstall.

## Fixed after the two independent reviews
Redaction gaps (JSON keys, `*_SECRET_KEY`-style names, whole PEM blocks, JWT, URL credentials,
vendor tokens such as `sk_live_`, `github_pat_`, `npm_`, `AIza`, `glpat-`, Slack webhooks); `git` run
with `core.fsmonitor=false`; diff/engineer text redacted before storage; restore re-validates the
registry shape **and** launch/discovery/quality policy, resets pre-approved tasks and refuses
backups with no database; non-ASCII token crash; UNC registration paths; `--test-cdp-port`
range; `scan()` junctions; handler socket timeout; fragment in log; **secret-looking environment
variables are removed for test commands, managed launchers and NEXUS' own git calls**; **a worktree
integrity guard fails the task if `.git`, `.claude/settings*.json`, `.gitattributes` or
`.gitmodules` change during a Claude call**; Claude is started with `--setting-sources user` and
`--disable-slash-commands` so project-level hooks are not loaded; the backend (not just the UI)
refuses owner acceptance when verification is missing, failed/skipped, incomplete or empty.

## Open limitations
The first item applies to ordinary missions (Command page), not to the tests of supervised missions.
1. **No OS sandbox.** Claude Code, test commands, launchers and Playwright run as your Windows
   user. Environment scrubbing does **not** apply to the Claude CLI itself (it needs its own
   credentials/environment) and only removes variables whose *names* look secret.
2. Integrity guard covers only the files listed above; other ways to influence git or tools are not checked.
3. Backups/reports are **unencrypted**; manifests detect accidents, not a determined local attacker;
   redaction is pattern-based and cannot be exhaustive.
4. Test commands/launchers have no allow-list; consent checkboxes are client-supplied booleans from the
   token holder; approval is not bound to a configuration hash.
5. `--test-cdp-port` exposes the page (and token) to local processes while enabled; `--browser` puts
   the token on the browser command line.
6. Installer: `cmd move` mishandles `%` in custom install paths; DataDir under over-the-shoulder
   elevation; fixed AppMutex name can be squatted; a failed verification on a *fresh* install leaves
   the files in place; **binaries are unsigned**.
7. Playwright's browser download is not hash-locked; lock hashes were not cross-checked with PyPI.
8. Symlink handling is covered by code and by tests that were **skipped** on this machine (no symlink
   privilege); only Windows junctions were exercised for real.
