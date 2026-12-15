# Publication safety audit (performed before any push)

Why: the private development history of this release contained (a) the local Windows account name in recorded
evidence (text and screenshots) across several commits, and (b) a personal e-mail address as git author on every
commit. Sanitizing only the final tree would have left both reachable in published history.

## Procedure used (no shared history rewritten, nothing destroyed)
1. The private development branch was kept untouched locally (`backup/dev-history-release-hardening-v0.8.0`, never pushed).
2. A new branch (`publish/v0.8.0-rc1`) was started from `origin/main` and received the release via `git merge --squash`.
3. Old evidence and screenshots were dropped; evidence was **regenerated** by re-running the suites on binaries built from the
   publication commit itself; account name and repository path in text evidence are replaced with `<user>` / `<repo>`;
   screenshots that can show local paths are written to a private, untracked folder and are **not** published
   (only two screenshots, visually verified to contain no paths, are included).
4. Commits on the publication branch use the GitHub noreply author identity already used by `main`.

## Verification (`scripts/check_publication_safety.py <account-name> origin/main..HEAD`)
Scans every file that differs from `main`, every commit's metadata (author/committer e-mails) and every added line of every
commit for: the account name, Users-paths with a real name, e-mail addresses, local repository paths, credential-shaped strings.
Result on the publication branch: no real account name, no personal e-mail, no credentials. Residual matches are reviewed and benign:
detection regexes and fake secrets in redaction tests (`tests/test_evidence.py`, `supervisor_evidence.py`, security docs) and a local
path in `README_NEXUS.md` that already exists on `main`.

## Artifacts
Installer, portable archive and every file of the distribution were scanned decompressed (including the PyInstaller bytecode archive):
no account name, no repository path. Project modules carry relative file names only. Hosted binaries are unsigned.

## What this does not prove
Pattern scanning cannot find information it has no pattern for. A final human look at the pull request diff before merge is recommended.

## Local pre-push safeguard
`scripts/git-hooks/pre-push` (install: copy to `.git/hooks/pre-push`) blocks: private/backup branches by name; **any commit belonging to the private development
history under any branch name**; commits whose author/committer e-mail is not a GitHub noreply address; force (non-fast-forward) pushes; remote deletions.
Tested with: private branch, backup branch, private commits under an innocent name, clean branch to a private-named remote ref, forced update over an unrelated remote sha,
remote deletion (all blocked), and a real `git push --dry-run` of the private branch (blocked). The authorized clean branch is allowed.
