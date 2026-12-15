# NEXUS v0.8.0-rc1 — merge and publication plan (FOR OWNER APPROVAL; nothing below has been executed remotely)

## Decisions already made by the owner
Option A (v0.8.0 supersedes v0.7; v0.7 branch preserved, not deleted/rewritten) · push the feature branch with a normal push (no force) ·
PR into `main` · merge only after CI + final verification · tag `v0.8.0-rc1` as a **prerelease** · signing deferred · no public binaries until the
publication manifest is approved · no paid OpenAI API.

## State (local, verified)
| Item | Value |
|---|---|
| `origin/main` | `3b05c01` (stable v0.6.0 source release) |
| Publication branch (local) | `publish/v0.8.0-rc1` = main + 2 commits: release squash `c3c5aaa` (build commit) and evidence `669e0d0`+ docs |
| Private dev history | `backup/dev-history-release-hardening-v0.8.0` (local only; **never pushed** — contains account name and a personal e-mail in metadata) |
| Commit identity | GitHub noreply (same as `main`) |
| Binaries | built from `c3c5aaa`, stamped (`nexus-cli.exe --version`), unsigned; staged outside the repo in `build/` |
| Merge with main | `git merge-tree`: no conflicts (main changed only a workflow, README, v0.6 notes) |

## Why the branch is a clean squash (privacy)
See `docs/PUBLICATION_SAFETY.md`. Pushing the private history would have published the local Windows account name (text evidence + screenshots)
and a personal e-mail address in every commit. The squash keeps all code, tests and docs; it loses commit-by-commit history (kept locally).

## Steps (each needs your approval where marked)
1. **[approve]** Normal push of the clean branch to the authorized remote name:
   `git push -u origin publish/v0.8.0-rc1:feature/release-hardening-v0.8.0` (new remote branch; no force; main untouched). Starts CI.
2. Wait for GitHub Actions (`tests.yml`, `nexus-windows-build.yml`). Fix confirmed failures only with **new commits** on the branch
   (docs/tests-only fixes keep the build valid; any production/packaging change ⇒ rebuild + rerun affected suites + re-sanitize evidence).
   Not verified until CI runs: Linux/Python 3.13 test pass, Python 3.15 availability in `setup-python`, Inno Setup/WebView2 on hosted runners.
3. **[approve]** Open the PR into `main` (body prepared: summary, v0.7 comparison, regression + acceptance results, security limitations, provenance, artifact checks, known issues, CI results, readiness).
4. Review CI + diff. **[approve]** Merge with a **merge commit** (no squash/force) only if required checks pass.
5. **[approve]** Annotated tag `v0.8.0-rc1` on the merge commit; GitHub **prerelease** created **without assets**. Binaries are uploaded only after you approve the publication manifest
   (file names + SHA-256 + scan results), and the uploaded files are re-verified against `SHA256SUMS.txt`.
6. Follow-up (v0.8.1): README update for v0.8.0; extend `tests.yml` compile list; consider removing the `--test-cdp-port` flag from release builds.

## Rollback
Before merge: delete the remote feature branch (owner-approved) — nothing else changes. After merge: `git revert -m 1 <merge>` via PR. A bad prerelease is superseded by `-rc2`.
`v0.6.0` stable release is never touched (its workflow refuses to republish).

## Publication manifest (to be approved before any upload)
`NEXUS-Setup-v0.8.0-x64.exe`, `NEXUS-v0.8.0-x64-portable.zip`, `SHA256SUMS.txt`, release notes. Unsigned. Scanned (installer + every zip entry, decompressed) for account name / paths / credentials: none.
