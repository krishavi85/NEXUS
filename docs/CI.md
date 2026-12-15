# Continuous integration

Public CI is **credential-free**: it never needs, and must never be given, Claude or OpenAI credentials.

| Workflow | Runs | Required to merge |
|---|---|---|
| `tests.yml` (existing) | Python 3.13 unit tests on Ubuntu + Windows, Linux-only Chromium smoke tests | yes |
| `nexus-windows-build.yml` → `platform-tests` | full unit suite + explicit security-regression subset on Ubuntu/Windows × Python 3.13/3.15 | yes |
| `nexus-windows-build.yml` → `windows-package` | hash-pinned build on Python 3.15, PyInstaller, Inno Setup, checksums, commit stamp == `HEAD`, zip integrity, frozen self-test, prerequisite report, installer lifecycle (install/upgrade/downgrade refusal/forced-failure rollback/uninstall/reinstall) | yes (except the window step below) |
| embedded-WebView2 window acceptance step | only when the runner has the WebView2 runtime and a desktop session; otherwise reported as **SKIPPED** (a warning annotation) — never as passed | informational (`continue-on-error`) |

Windows-only tests (junctions, registry, WebView2, `attrib`) skip explicitly on other platforms; symlink tests run on Linux where they can.

## Owner-run live acceptance (needs your credentials; not part of public CI)
Run on your machine against the built artifacts, with isolated data directories:
`scripts/acceptance_claude_v08.py`, `scripts/acceptance_inspection_v08.py`, `scripts/acceptance_native_file.py`
(real Claude Code), plus `scripts/acceptance_desktop.py` and `scripts/acceptance_folder_dialog.py` (real desktop session).
Their recorded results live in `docs/evidence/`.

## Provenance
Every build embeds the git commit (`nexus-cli.exe --version`). The workflow fails if it differs from the checked-out commit or the tree is dirty.
Artifacts are uploaded for inspection only; nothing is published to Releases automatically.

## Known CI uncertainty
These workflows could not be executed locally. Python 3.15 availability in `actions/setup-python`, the Inno Setup install on the runner,
and WebView2/desktop availability on hosted runners are verified only by running the workflow on GitHub.
