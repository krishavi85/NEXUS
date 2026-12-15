# NEXUS v0.8.0 — release candidate notes

**Status: release candidate for owner approval. Not merged, not pushed, not published.**
Binaries are **unsigned**.

## New
* **Windows desktop app**: `NEXUS.exe` (PyInstaller, bundled Python 3.15) in a dedicated embedded
  Edge WebView2 window; auto-started authenticated loopback backend on a dynamic port; single instance;
  persistent window size/position; high-DPI; local diagnostic log; Job Object so no orphan processes.
* **Installer** `NEXUS-Setup-v0.8.0-x64.exe` (Inno Setup): per-user by default, Start menu, optional
  desktop shortcut and start-at-sign-in, Installed Apps entry, upgrade, downgrade block, running-app
  detection, WebView2/Git/Claude Code detection (never installs them), verified pre-upgrade backup,
  post-install self-test with automatic rollback, clean uninstall that keeps all user data.
* **Evidence engine v2**: independent before/after inventories (untracked, modified, deleted, renamed,
  binary), SHA-256 and sizes, redacted previews, exclusions with reasons, Claude Code executable/version/
  exit code/duration/stdout/stderr, per-command test exit codes and durations; skipped commands recorded.
* **Honest states**: PASSED / FAILED / SKIPPED / NOT CONFIGURED / NOT REQUESTED / AWAITING REVIEW. The
  pipeline no longer shows browser/API inspection as complete when it was not requested or configured.
* **UI**: structured evidence panels with JSON/Markdown export, native folder picker, Git-root validation,
  field-level errors, spaces in project names (safe IDs generated), plain test-command entry (expert JSON
  optional), diagnostics (dependencies, Claude sign-in, storage paths), server-side persistent preferences,
  one version source (`nexus_version.py`).
* **Backup/recovery**: SQLite backup API, manifests, verification, guarded restore, schema migrations with
  pre-migration snapshots and downgrade protection.
* Maintenance CLI: `nexus-cli.exe` (console twin of `NEXUS.exe`).
* Owner acceptance is blocked by the backend unless verification exists and passed (see KNOWN_ISSUES).
* Playwright is bundled; inspection falls back to installed Edge/Chrome if Playwright's Chromium is absent.

## Changed
* Project registration now requires a Git repository root with at least one commit.
* `NEXUS_HOME` environment variable relocates the data directory (used for isolated testing).
* Database gets `PRAGMA user_version` (schema 1).

## Verification summary — see `docs/REGRESSION_REPORT.md` and `docs/ACCEPTANCE_REPORT.md`
## Security — see `docs/SECURITY.md` (open limitations listed), `docs/KNOWN_ISSUES.md`
## Build — see `docs/BUILD.md`; checksums in `build/release/SHA256SUMS.txt` (reproduced below at build time)

Checksums and the exact git commit each artifact was built from are written to
`build/release/SHA256SUMS.txt` by `packaging/build.ps1` and copied to
`docs/evidence/SHA256SUMS.txt`; `nexus-cli.exe --version` prints the commit. Hashes change on every
rebuild (embedded timestamps). Authenticode status: NotSigned.
