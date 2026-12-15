# NEXUS v0.8.0 — Windows desktop release candidate (prerelease)

> **Prerelease for controlled private use. The binaries are UNSIGNED** (no code-signing certificate was available);
> Windows SmartScreen will warn. Verify the SHA-256 checksums below before running.
>
> **Git worktree isolation is NOT an operating-system sandbox.** Claude Code, your test commands and application launchers
> run as your Windows user. **There is no live ChatGPT supervision**: the in-app reviewer is NEXUS' local deterministic engine.

## Downloads
| File | Purpose |
|---|---|
| `NEXUS-Setup-v0.8.0-x64.exe` | Installer (per-user, no admin needed by default) |
| `NEXUS-v0.8.0-x64-portable.zip` | Portable build (`NEXUS.exe` + `nexus-cli.exe`) |
| `SHA256SUMS.txt` | Checksums and the exact git commit the binaries were built from |

Built from commit `c3c5aaad88d49dc1fe585900b6ba05944311a3ca` (clean tree). `nexus-cli.exe --version` prints the commit.

## What it is
A dedicated Windows application (Python backend + embedded Microsoft Edge WebView2 window) that supervises the **Claude Code CLI** editing
an isolated Git worktree, then independently inspects the result (tests, real Chromium, real API probes, file-by-file evidence) and
requires **your** explicit approval and acceptance. NEXUS never commits, pushes, merges or deploys.

## Requirements
Windows 10/11 x64 · Microsoft Edge WebView2 Runtime (preinstalled on Windows 11; **Setup refuses to install without it** and never installs it for you) · Git · Claude Code signed in.
Python is not required (a private runtime is bundled).

## Install / upgrade / uninstall
Run the installer (optional desktop shortcut and start-at-sign-in). It shows a System check page (existing install, WebView2, Git, Claude Code).
Upgrades are staged, make and verify a backup of your data, self-test the new build, and **roll back automatically** on failure; downgrades are blocked.
Uninstall removes the program only. **Your data is kept** in `%USERPROFILE%\.claude-chatgpt-bridge`.
Silent: `NEXUS-Setup-v0.8.0-x64.exe /VERYSILENT /CURRENTUSER /LOG=setup.log`. Full guide: `docs/INSTALL.md`.

## Backup and recovery
Use `nexus-cli.exe` (installed next to `NEXUS.exe`): `--backup`, `--list-backups`, `--verify-backup <folder>`, `--integrity-check`,
`--restore <folder> --confirm "RESTORE <folder-name>"` (NEXUS must be closed). SQLite backup API, SHA-256 manifests, safety backup before restore,
replaced data moved to `restore-trash` (never deleted). Git worktrees are not copied; they remain normal Git branches on disk.

## New in 0.8.0
Desktop app with single-instance, persistent window, kill-on-close process job · Installer with upgrade/rollback · Evidence engine v2
(untracked/modified/deleted/renamed/binary files, SHA-256, sizes, redacted previews, exclusions, Claude exit code/duration/version) ·
Honest states (PASSED / FAILED / SKIPPED / NOT CONFIGURED / NOT REQUESTED / AWAITING REVIEW) · Native folder picker, Git-root validation, field-level errors,
names with spaces · Diagnostics and persistent preferences · Backup/restore and schema migrations · Backend-enforced acceptance rules.

## Verified (all on one Windows 11 machine, Python 3.15.0, build commit `c3c5aaa`)
* **210 unit/integration tests** — 0 failures, 3 skipped (symlink tests: this account lacks symlink privilege; Windows junctions were tested for real).
* **186 packaged-application acceptance checks, 0 failed** (incl. the 27-check real-Claude file task below) — packaged window (WebView2 navigation guard, single instance, clean shutdown), native Select-Folder
  dialog, installer (fresh, upgrade, downgrade refusal, refusal while running, forced-failure rollback, uninstall, reinstall with data preserved),
  real Claude Code end-to-end (fix + untracked file + owner acceptance, failed-test detection, correction round, restart persistence, backup/restore),
  real Chromium + real API inspection (including detection of a deliberately broken API contract), full navigation sweep. The installer suite also verifies the installer refuses to install when WebView2 is absent (test build; explicit `/SKIPWEBVIEW2CHECK=1` override).
* A real Claude task creating `acceptance-test.txt`, with size, SHA-256, Claude version/exit code/duration and owner acceptance verified independently from disk.
* Two independent read-only security/release audits; confirmed findings fixed and retested (`docs/SECURITY_REVIEW_INDEPENDENT.md`, `docs/SECURITY.md`).
Details and raw evidence: `docs/REGRESSION_REPORT.md`, `docs/ACCEPTANCE_REPORT.md`, `docs/evidence/` (local account name redacted).

## Security limitations (read these)
1. **No OS sandbox.** Claude Code, tests, launchers and Playwright run as you. Secret-looking environment variables are removed for tests/launchers, and a guard fails
   a task if `.git`/`.claude` settings change, but this is not containment. Code Claude writes runs (tests/launcher) **before** you see the diff.
2. Backups and reports are **unencrypted**; redaction is pattern-based, not exhaustive.
3. Test commands and launchers have no allow-list; approval is not bound to a configuration hash.
4. Diagnostic `--test-cdp-port` exposes the page (and session token) to local processes while enabled; off by default.
5. Installer edge cases (custom install paths containing `%`; fixed running-app mutex name). Unsigned binaries.
Full list: `docs/SECURITY.md`.

## Known issues
Evidence inventories cap at 50,000 files; files over 50 MB are fingerprinted by size and first/last MiB; directories like `node_modules` are excluded and listed.
A project with no test commands cannot be accepted. Closing the window during a task waits for Claude to finish. Backups are not pruned automatically.
No clean-VM or Windows 10 verification. Inno Setup 6.7.3 is licensed for non-commercial use unless a commercial licence is purchased. Full list: `docs/KNOWN_ISSUES.md`.

## Not included / not implemented
Live ChatGPT supervision (proposal: `docs/proposals/LIVE_CHATGPT_SUPERVISOR.md`) · Secure execution sandbox (proposal: `docs/proposals/SECURE_EXECUTION_ENGINE.md`).

## Build from source
`docs/BUILD.md` — hash-pinned dependencies, `packaging/build.ps1 -Clean`. Builds are not bit-for-bit reproducible (embedded timestamps).
