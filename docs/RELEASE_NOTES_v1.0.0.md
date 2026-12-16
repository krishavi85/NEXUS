# NEXUS 1.0.0: supervised AI development on Windows

NEXUS runs the loop between two AI assistants on your own computer: Codex plans and reviews, Claude Code writes,
NEXUS gathers the evidence, and you approve. No copying prompts between them.

![The Supervisor page](screenshots/supervisor.png)

## What is in it
- **Supervisor page.** Give a goal. Codex proposes phases. You approve each phase, accept the result, and commit and
  merge it yourself. Nothing is pushed or released automatically.
- **Correction loop.** When a test fails, NEXUS sends the failure back to Claude Code. When tests pass, Codex
  reviews the change against the phase's requirements and can send a correction. At most three rounds per run.
- **Tests run in a Windows AppContainer** for supervised missions: approved files only, a private copy of Python, no
  network by default, limits on time, memory, processes and output. No fallback to your own account.
- **History** of conversations, decisions and evidence is kept and survives a restart.
- Installer, portable ZIP and checksums. Existing data from 0.8.0 is kept.

## Verified on the release build
Records are in [evidence](evidence):
- Installer: install, upgrade from 0.8.0, downgrade refusal, failed-upgrade rollback, uninstall, data preserved
  (`installer-acceptance.json`).
- Desktop window, native folder dialog, and a real Claude Code task (`desktop-acceptance-packaged-exe.json`,
  `folder-dialog-acceptance.json`, `native-acceptance.json`).
- Real Codex and Claude Code through the packaged app, two phases (`supervisor-app-acceptance.json`).
- The correction loop, with one **deliberately injected defect** that the tests could not catch: Codex named it,
  Claude Code fixed it, and the history was there after restarting the app (`correction-acceptance.json`).
  The harness ran the loop from source and used the packaged app for the restart check.
  Two earlier runs are kept: a milder injection that the tests caught (`correction-acceptance-first-attempt.json`),
  and one where the test's own keyword check was too narrow (`correction-acceptance-narrow-check-failure.json`).

## Read before you rely on it
- **Containment is not complete isolation.** Claude Code, Codex and Git run outside the container, as you. Saved
  environment variables are readable inside it. Disk writes are not limited. See [SECURITY.md](SECURITY.md).
- **Not unattended.** Every phase needs your approval. Autonomy levels 3 and 4 are refused.
- **The supervisor can be wrong.** In one test run Codex asked Claude Code to restore a function that had never
  existed. Claude Code declined, at the cost of a round. Read the diff before you accept.
- **Unsigned binaries.** SmartScreen will warn.

## License
Source-available and proprietary: free for personal and educational use. Commercial use, redistribution, resale and
rebranding need a written license. See [LICENSE](../LICENSE) and [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).

Requirements and installation: [INSTALL.md](INSTALL.md). Limitations: [KNOWN_ISSUES.md](KNOWN_ISSUES.md).
