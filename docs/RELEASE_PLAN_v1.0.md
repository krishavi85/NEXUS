# NEXUS v1.0 release plan (FOR OWNER APPROVAL; nothing below has been executed)

Nothing here is pushed, merged, tagged or published. Each step marked **[approve]** waits for an explicit yes.

## State (local, verified 2026-12-15)
| Item | Value |
|---|---|
| Branch | `feature/supervised-sandbox`, local only, 27 commits ahead of `origin/main` (`6a06fbb`, PR #16 merged) |
| Merge with main | `origin/main` is an ancestor: fast-forwardable, no conflicts |
| Commit identity | every commit uses the GitHub noreply identity; a scan of the diff for the account name, e-mail and Windows profile paths found nothing |
| Tests | 493 pass, 3 skipped (local Windows, Python 3.15) |
| Real evidence | `docs/evidence/supervised-acceptance.json` (source run), `docs/evidence/supervisor-app-acceptance.json` (packaged `NEXUS.exe`, 3 of 3 phases, 19 of 19 checks) |
| Version string | still `0.8.1` in `nexus_version.py` |

## Decisions for the owner
1. **Version number.** `1.0.0` or keep `0.9.0`. The honest gap list is `docs/V1_READINESS.md`: unsigned binaries, no installer built from this branch, levels 3 and 4 refused, Windows Sandbox backend design only. Calling it 1.0 is a labelling choice that is yours.
2. **Push the supervised branch.** Earlier instruction: experimental supervisor branches are not pushed. This plan assumes you lift that for this branch only. The other local branches (`feature/autonomous-supervisor`, `feature/appcontainer-executor`, `feature/secure-execution-engine-v0.9`, `feature/openai-supervisor-poc-v0.9.1`, `backup/...`, `private/dev-history-DO-NOT-PUSH`) stay local.
3. **The v0.8.1 prerelease** you declined stays declined unless you say otherwise; this plan would ship v0.8.1's content inside the new release.

## Steps
1. **[approve]** Bump the version (`nexus_version.py` and the strings that assert it, e.g. `scripts/acceptance_desktop.py`), update `docs/RELEASE_NOTES_*`, rerun the full suite. Local commit only.
2. **[approve]** Normal push (no force) of `feature/supervised-sandbox`. This starts CI (`tests.yml` on Ubuntu and Windows with Python 3.13; `nexus-windows-build.yml`).
3. Read CI. Fix only confirmed failures, with new commits. Known unknowns: CI uses Python 3.13 (local is 3.15); the Windows runner may not support AppContainer, in which case those tests skip or fail and need a decision; Playwright browser tests self-skip on Ubuntu; `compileall` in `tests.yml` does not list the `nexus_*` modules.
4. **[approve]** Open the PR into `main` (draft body below). Auto-fix can be turned on for CI and review comments.
5. **[approve]** Merge with a merge commit (no squash, no force) once checks pass.
6. **[approve]** Build the installer and portable zip from the merge commit with `packaging/build.ps1`; run the installer acceptance (`scripts/acceptance_installer.py`) and `scripts/acceptance_supervisor_app.py` against the *installed* app; record checksums.
7. **[approve]** Annotated tag and GitHub release (prerelease first), assets only after you approve the publication manifest (`docs/PUBLICATION_SAFETY.md`). Binaries are unsigned; SmartScreen will warn.

## Draft pull request
**Title:** NEXUS: supervised Codex + Claude Code missions, tested only inside a Windows AppContainer

**Summary**
- Adds the autonomous supervisor (Codex plans and reviews, Claude Code writes, NEXUS gathers the evidence) with owner approval for every phase, acceptance, commit and merge. Levels 3 and 4 stay refused.
- Runs the missions' tests only inside a Windows AppContainer: approved files only, private Python copy (links refused), no network by default, limits and cleanup, no fallback to the owner's account.
- Adds the Supervisor page to the desktop window, and lets the installed app start the container.

**Evidence:** both real acceptance records above; 493 tests; three independent reviews (page, installed app, this round), findings fixed.

**Not claimed:** complete isolation. Claude Code, Codex and Git run outside the container as the user; saved environment variables are readable inside it; disk writes are not limited; unsigned binaries. See `docs/KNOWN_ISSUES.md` and `docs/SECURITY.md`.

**Not in this PR:** version bump (step 1), installer build, release, signing.
