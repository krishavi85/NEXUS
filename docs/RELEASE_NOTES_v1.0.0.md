# NEXUS v1.0.0: supervised missions in a contained executor

Includes everything in v0.8.1 (test-command parsing and verification hardening) plus the supervisor work.
Application data, registered projects and mission history are kept.

## New
- **Supervisor page.** Give a goal. Codex (signed in with your ChatGPT subscription) plans phases and reviews;
  Claude Code writes; NEXUS gathers the evidence. You approve each phase, accept the result, and commit and
  merge it yourself. Nothing is pushed or released automatically.
- **Tests run only inside a Windows AppContainer** for supervised missions: approved files only, a private
  Python copy (links refused), no network by default, time, memory, process and output limits, cleanup, and no
  fallback to your own account. A project the container cannot run is refused with the reason.
- **Works from the installed app.** It copies a real Python installation found on the machine for the container.
- After you merge a phase's work, the page offers closing the phase.

## Evidence
- 493 tests pass on Windows (3 skipped).
- A packaged `NEXUS.exe` ran a real Codex + Claude Code mission from its own window: 3 of 3 phases, every
  test inside the container (`docs/evidence/supervisor-app-acceptance.json`).
- Independent reviews of the page, the installed-app change and this round; findings fixed.

## Not claimed
- Complete isolation. Claude Code, Codex and Git run outside the container as you; saved environment variables
  are readable inside it; disk writes are not limited. See `docs/SECURITY.md` and `docs/KNOWN_ISSUES.md`.
- Unattended execution: autonomy levels 3 and 4 are refused.
- A Windows Sandbox backend: design only.
- Signed binaries: none (SmartScreen will warn).
