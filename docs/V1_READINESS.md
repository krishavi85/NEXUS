# NEXUS v1.0 readiness

What v1.0 means, taken from the owner's specs: the supervised Codex + Claude Code workflow runs from the
installed app, its tests run only inside a Windows AppContainer, and nothing is merged, pushed or released
without the owner.

## Done and evidenced
| Requirement | Evidence |
|---|---|
| Autonomous supervisor (plan, phase, verify, review, correct) | `docs/evidence/supervised-acceptance.json` (real Codex + Claude run) |
| Tests run only in the AppContainer; no fallback to the owner's account | `tests/sandbox/`, `scripts/acceptance_containment.py` (rerun it for fresh evidence), the independent attack recorded in `docs/superpowers/specs/2026-12-14-restricted-execution-design.md`. Claude Code, Codex and Git run outside the container. |
| Supervisor page in the window | `tests/test_supervisor_panel.py`, `tests/test_supervisor_page.py` |
| Works from the installed (packaged) app | `docs/evidence/supervisor-app-acceptance.json`: packaged `NEXUS.exe`, real window, 3 of 3 phases planned, run, accepted, merged and closed from the page; tests ran in the container every time |
| Independent reviews found and fixed | page review, installed-app review, both fixed and committed |
| Owner approval kept for every phase, merge and release | enforced in code; levels 3 and 4 refused |

## Not done, and why it needs the owner
1. **Release**: nothing is pushed, merged to a remote or published. The supervised branches are local only; the
   owner said "Not now" to the v0.8.1 prerelease. Steps: push the branch, open a PR, CI, merge, tag.
2. **Signing**: binaries are unsigned (no certificate). SmartScreen will warn.
3. **Installer**: the packaged folder was proven, not the Inno Setup installer built from this branch.
4. **Unattended execution (levels 3 and 4)**: stays refused until the owner accepts an isolation design.
5. **Windows Sandbox backend**: design only. A project needing a browser, a launcher or URL is refused, not run
   unprotected; tests needing packages or the network run inside the container and fail there.
6. **Python needed**: the installed app copies a real Python installation for the container.
7. **Stale PRs/issues** (#2, #12, #14, #15): closing them is the owner's call.
8. **Open limitations** listed in `docs/SECURITY.md` and `docs/KNOWN_ISSUES.md` remain.
