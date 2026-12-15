# NEXUS v0.8.1: configuration and verification hardening

A maintenance release over v0.8.0. The interface, application data, registered projects and mission
history are kept. It contains no Secure Execution Engine or OpenAI Supervisor code.

## The defect that prompted it

Test commands entered as JSON over several lines, such as

```
[
  ["python", "-m", "unittest"]
]
```

were read by v0.8.0 as three separate commands. The first program was `[`, every run failed with
exit 127, and the mission spent a second engineering round on a fault no code change could fix.

## What changed

**Test commands**
- One command per line, or a JSON array of argument arrays. Quoted Windows paths and arguments are kept.
- Malformed or ambiguous input is rejected. No shell is involved.
- **Validate Test Configuration** shows the exact program and arguments without running them.
- The same check runs before Claude Code is called. If it fails, no AI call is made.

**Failure categories**
- Source defects, failed assertions, invalid configuration, missing executable or dependency,
  permission, working directory, timeout, provider, infrastructure and cancellation are told apart.
- Only source defects and failed assertions lead to another engineering round.

**Retry Verification**
- Retests an existing mission's files without calling Claude Code.
- Each attempt writes a new report. Earlier reports are never overwritten, each one's SHA-256 is
  recorded, and a report added or edited outside NEXUS is not relied on.
- A retry needs your confirmation, and is refused if the configuration was edited outside NEXUS, if
  Claude Code stopped partway through a round, or if no test command is configured.
- The command line and the classic window apply the same approval and acceptance checks as the app.

**Configuration history**
- Saving a project records a revision. Changing tests or inspection settings withdraws pending approvals.

**Owner-controlled Git delivery**
- Review changed files, commit and merge as separate, explicitly authorized steps. Nothing is pushed.
- Refused when: the mission is not accepted; files changed after verification; the mission branch has
  commits NEXUS did not make; the target lacks the commit the mission started from; there are conflicts,
  uncommitted changes, an unfinished Git operation, or files of yours the merge would replace.
- Repository hooks do not run. The merge result is retested.

**Evidence and display**
- Claude Code's JSON output is redacted field by field, so it stays readable.
- Exported Markdown opens with the correct characters in Windows editors.

- Missions that change hundreds of files can be merged, and a tracked file inside an ignored folder can be
  committed. Backups now include the project configuration history.

## Behaviour changes to know about

- A project saved by v0.8.0 with broken test commands is now refused before Claude Code is called.
  Correct the commands in the project's settings and validate them.
- A missing browser tool now blocks a mission instead of asking the engineer to fix it.
- A mission that changes a file over 50 MB, or a link, cannot be accepted, because its content
  cannot be verified.

- A v0.8.0 mission cut off during a second or later round cannot be retried; queue a new one.

## Limits

- Delivery needs Git 2.38 or newer for conflict detection.
- Failure categories are read from test output; an unfamiliar tool's message can be read as a source defect.
- Tests run engineer-written code as your user. NEXUS does not sandbox them.
- Git filters and merge drivers configured in your repository still run during delivery, including
  scripts inside the repository that a mission has edited.
- The Windows executables are not code-signed.
