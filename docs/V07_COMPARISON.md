# v0.7 desktop candidate vs v0.8.0 — feature comparison (decision: v0.8.0 supersedes; v0.7 kept as history)

`origin/feature/nexus-windows-desktop-v0.7` (19 commits, branched from main, never merged) is preserved untouched. It was compared file by file
with this release; nothing was merged blindly.

| Capability | v0.7 | v0.8.0 | Action |
|---|---|---|---|
| WebView2 desktop shell | `nexus_desktop.py` (262 lines): token in fragment, loopback server, `private_mode=True`, `ALLOW_FILE_URLS=False`, `REMOTE_DEBUGGING_PORT=None`, downloads off | Larger shell: single instance, kill-on-close job, navigation guard (fail-closed), persisted window state, DPI, logging, folder picker | **Ported:** `private_mode=True` (no WebView profile written), `ALLOW_FILE_URLS=False`, explicit `REMOTE_DEBUGGING_PORT=None` (set only by the test flag). Downloads stay **on** (evidence export) — deliberate |
| Frontend asset integrity check before opening a window | `verify_assets()` | absent | **Ported** (+ unit tests) |
| `--self-test --output <file>` for the windowed exe | yes | stdout only | **Ported** (`--output`) |
| `--verify-prerequisites` (WebView2/Git/Claude, read-only) | yes | diagnostics endpoint only | **Ported** as CLI + `nexus-cli.exe` |
| Installer: blocks install without WebView2 | yes (hard stop) | only warned | **Ported** with explicit `/SKIPWEBVIEW2CHECK=1`; lifecycle-tested with a test build |
| Installer: per-user, upgrade, uninstall keeps data | yes | yes + downgrade block, running-app detection, verified pre-upgrade backup, self-test + automatic rollback | v0.8.0 superset |
| Installer lifecycle test | PowerShell (10 checks) | Python suite (53 checks, incl. rollback, downgrade, running-app) | v0.8.0 superset |
| Native acceptance with real Claude | in-process JS predicates, opt-in module | CDP-driven suites (`--test-cdp-port`, off by default) | **Not ported.** v0.7's in-process approach avoids a debug port — a design advantage; noted as a future hardening option |
| Worker lifecycle (`sys.stdout is None` guard when printing) | guard added | none | Verified `print()` does not raise with `stdout=None` on this interpreter; no change needed |
| CI workflow (windows-latest build, installer, artifacts) | `nexus-windows-desktop.yml` | none | **Adapted:** `.github/workflows/nexus-windows-build.yml` (Python 3.15 build, hash-pinned lock, commit stamp, checksums, lifecycle) + unit/security matrix 3.13/3.15 on Ubuntu/Windows |
| Docs (README_NEXUS_DESKTOP / INSTALLER) | yes | `docs/INSTALL.md`, `BUILD.md`, `USER_GUIDE.md`, `SECURITY.md`, `CI.md` | covered |
| Evidence engine, backup/recovery, migrations, redaction, worktree guard, acceptance gating | — | yes | v0.8.0 only |
| Security protections unique to v0.7 | none found beyond the settings ported above | | |

Merge note: merging v0.7 into this branch would conflict in exactly two files (`nexus_desktop.py` add/add, `nexus/index.html` brand line).
Not needed under the "supersede" decision. v0.7's `installer/NEXUS.iss`, scripts and docs remain available on its branch.
