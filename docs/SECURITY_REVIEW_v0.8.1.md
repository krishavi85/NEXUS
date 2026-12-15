# NEXUS v0.8.1 security review

## How it was done

Independent review subagents (separate from the implementing session, same AI model family) reviewed
commit `1aa6945`: one for correctness, one for security. Both reproduced findings in throwaway
repositories. The security reviewer then re-attacked the first round of fixes (`8b5c07c`). This is not a
human or third-party audit.

The second round of fixes (`6309598`) has regression tests but was **not** re-reviewed independently.

## Found and fixed

| Severity | Finding in the v0.8.1 work before release |
|---|---|
| High | Commits made on the mission branch beneath the NEXUS commit were merged unverified |
| High | A file replaced by a directory could commit content that was never inspected |
| High | An application writing files while it ran made its mission impossible to accept |
| Medium | Field-wise redaction showed some values the earlier line rules hid |
| Medium | A merge could overwrite ignored files of the owner |
| Medium | A refused merge aborted the owner's own unfinished merge |
| Medium | Merging could bring in unshown history from the branch the mission started on |
| Medium | A batch-file path with command-processor characters could run a different program |
| Medium | Changes to files over 50 MB went undetected after verification |
| Medium | Replace refs could hide content from the commit check |
| Medium | Three kinds of test failure were put in the wrong category |
| Medium | A revoked approval could become impossible to give again; closing NEXUS could lose a merge record; export and command line showed outdated reports |
| Low | Repository hooks ran during the read-only preview |
| Low | Commit compared file names, not content; ignored files were silently left out; a branch switch during a merge was reported confusingly |
| Regression from a fix | A renamed file blocked acceptance |

A further independent check against issue #15 found, and this release fixes: a planted report file
could get unverified content accepted and committed; a retry could run a configuration never approved;
retry accepted a half-edited worktree or another repository's; an interrupted retry's files could be
replaced; the command line and classic window skipped the acceptance checks.

The report hashes are kept in the same user-writable data folder. They catch a planted or edited file,
not code that also rewrites the database.

A second pass found and this release also fixes: a stop between writing and recording a report jammed the\nmission; deleting the baseline skipped the changed-files check; post-merge verification, approval and run\naccepted a configuration edited outside NEXUS; a planted report was still displayed; `--registry` and the\nclassic window approved against the wrong registry. Hiding secrets took quadratic time on very long lines.\n\nLimit: a mission run by an earlier version has no recorded hashes until NEXUS first writes a report for it.\n\nRegression tests: `tests/test_review_fixes.py`.\n
## Accepted and not fixed

- **Git filters and merge drivers** configured in the owner's repository run during delivery, including a
  repository script that a mission edited. Review the mission diff before delivery, or remove such filters.
- **No test sandbox.** Test commands run engineer-written code with the owner's rights. Code that hostile
  could change the repository directly, outside anything NEXUS delivery checks.
- **Redaction by key name** keeps a sibling such as `"value"` next to a secret-named key.
- A branch switch forced in the instant between the last check and the merge puts the merge on the other
  branch. NEXUS reports it and records it; it does not undo it.

## Unchanged protections

Loopback-only server with a per-launch token and intent header; no `shell=True`; no automatic commit,
merge or push; a delivery action needs literal authorization bound to a preview token.
