# NEXUS: supervised AI development on Windows

NEXUS turns the copy-and-paste loop between two AI assistants into one supervised workflow on your own computer.

You describe what you want built. **Codex** (signed in with your ChatGPT subscription) plans the work in phases and
reviews each result. **Claude Code** (signed in with your Claude subscription) writes the code in an isolated Git
worktree. NEXUS runs the project's tests, collects the evidence and shows it to you. You approve each phase, accept
the result, and commit and merge it yourself.

**Version 1.0.0.** There are no paid API keys and no third-party gateway: NEXUS uses the command-line tools you
already have installed and signed in. Nothing is pushed, merged, released or deployed automatically.

![The NEXUS Supervisor page](docs/screenshots/supervisor.png)

## What it does

- **Supervisor page.** Give a goal. Codex proposes phases and, after each one, reviews the evidence. Only content
  you have shared is sent to a model, and it is redacted first.
- **Tests run in a Windows AppContainer.** For supervised missions, the project's tests run only inside a restricted
  container: approved files only, a private copy of Python, no network by default, and limits on time, memory,
  processes and output. If a project cannot run there, NEXUS stops and says why. It never falls back to running
  the tests as your normal account.
- **Evidence you can check.** Each mission records what ran, the exit codes, every changed file with its SHA-256,
  and what was not inspected. A test failure or missing evidence cannot be turned into a pass by a model.
- **You stay in control.** You approve each phase and accept the result. Autonomy levels that run unattended are
  refused.

## What it does not claim

- **Complete isolation.** Claude Code, Codex and Git run outside the container, as you. Saved environment variables
  are readable inside it, and disk writes are not limited. See [docs/SECURITY.md](docs/SECURITY.md) and
  [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md).
- **Unattended operation, or a Windows Sandbox backend.** Neither exists yet.
- **Signed binaries.** There are none, so Windows SmartScreen will warn.

## Requirements

- Windows 10 or 11 (the container and the desktop app are Windows-only)
- A real Python installation, which NEXUS copies for the container
- Git
- [Codex CLI](https://github.com/openai/codex), signed in with your ChatGPT account
- [Claude Code](https://claude.com/claude-code), signed in with your Claude account

## Run from source

```powershell
cd "C:\path\to\NEXUS"
python -m unittest discover -s tests
python nexus_desktop.py
```

`python nexus_desktop.py --browser` opens the interface in your browser instead of the desktop window.
Container tests are skipped on a machine that has saved secret-looking environment variables, and the tests report
the reason.

## Documentation

- [User guide](docs/USER_GUIDE.md) and [supervised missions](docs/SUPERVISED_MISSIONS.md)
- [Security model](docs/SECURITY.md) and [known issues](docs/KNOWN_ISSUES.md)
- [Install](docs/INSTALL.md) and [build](docs/BUILD.md)
- [Release notes for 1.0.0](docs/RELEASE_NOTES_v1.0.0.md)
- [NEXUS operating guide](README_NEXUS.md) for the inspection features

## Your data

NEXUS keeps its database, reports and mission history in `%USERPROFILE%\.claude-chatgpt-bridge`. That folder keeps
its original name so that upgrades preserve your data.

## License

NEXUS is **source-available, not open source**. The source is public so you can read it, but it is proprietary software
under the [NEXUS Source-Available License](LICENSE).

| You want to | Allowed? |
|---|---|
| Run NEXUS for your own projects, hobbies or learning | Yes, free |
| Use it in a school, college or university to teach, learn or research | Yes, free |
| Read the code, build it, and change it for your own use | Yes, free |
| Own and sell the apps you build with NEXUS for yourself | Yes, they are yours (see section 5 of the license) |
| Use NEXUS for an employer, a client or a business | Needs a commercial license |
| Share, mirror, repackage or resell NEXUS or a modified copy | Needs a written license |
| Offer NEXUS as a hosted service | Needs a commercial license |
| Rename it, remove the NEXUS name or notices, or call it your own | Not permitted |

Third-party components keep their own licenses. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md), the
[third_party_licenses](third_party_licenses) folder and the [dependency audit](docs/LICENSE_AUDIT.md).
Commercial licensing: open an issue titled "Commercial license" on this repository.

This license text has not been reviewed by a lawyer.
