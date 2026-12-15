# NEXUS v0.8.0 user guide

1. **Register a project** — Projects → *Register workspace*. Type a name (spaces are fine; a
   safe internal ID is generated), click **Browse…** to pick the Git repository root (or paste
   the path), optionally enter test commands (one per line, plain commands — no `&&`, pipes or
   redirects). Errors appear next to the field that caused them. *Advanced configuration* holds
   the expert JSON (browser assertions, managed launcher, routes, quality) and the matching
   consent checkboxes.
2. **Queue a mission** — Command → describe the change → *Queue mission*. Nothing runs yet.
3. **Approve** (choose 1–5 correction rounds) → **Run approved**. Claude Code edits only a
   dedicated Git worktree. NEXUS never commits, pushes, merges or deploys.
4. **Read the evidence** — Inspection → *Evidence report*: pipeline states, Claude Code
   executable/version/exit code/duration, test commands with exit codes and output, every
   added/modified/deleted/renamed file with size and SHA-256, redacted previews, and what was
   excluded or not inspected. Export as JSON or Markdown.
5. **Accept** — only enabled when the reviewer verdict is REVIEW. Acceptance records your
   decision; it does not merge anything.

## Supervised missions (Supervisor page)
Give a goal; Codex (signed in with your ChatGPT subscription) plans phases and reviews, Claude Code writes, and
NEXUS runs the tests inside a Windows AppContainer, never on your own account. (Claude Code, Codex and Git
themselves still run as you, outside it, as before; only the tests are contained.) You approve each phase, accept
the result, and commit and merge it yourself. Nothing is pushed or released. The page needs a Git project with
a commit, saved test commands, and (for the installed app) a Python installation on the machine to copy for
the container. A project that needs a browser, a launcher or URL, or a program the container cannot run is refused with the
reason. A test that merely needs packages or the network is still run inside the container, where it fails and is
reported as such; it is never run on your own account. Full steps: `docs/SUPERVISED_MISSIONS.md`.

## What the states mean
| State | Meaning |
|---|---|
| PASSED | The check ran and succeeded |
| FAILED | The check ran and failed (or the tool crashed/timed out) |
| SKIPPED | It was supposed to run but did not (tool missing, earlier failure, app failed to start) |
| NOT CONFIGURED | The project has no such check set up |
| NOT REQUESTED | A check that needs a URL/launcher was not asked for |
| AWAITING REVIEW | Waiting for you |

A skipped or unconfigured check is never shown as passed. "Review" is performed by the local
deterministic engine; **there is no live ChatGPT connection**.
