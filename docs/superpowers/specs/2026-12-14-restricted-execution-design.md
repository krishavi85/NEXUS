# Restricted execution

Status: connected to the autonomous supervisor (owner approved, 2026-12-14). Manual desktop missions are
unchanged.

## Decision (owner)
Windows AppContainer is the primary executor. Windows Sandbox is an optional stronger backend.

## Rules
- Only verification runs inside. Claude Code and Codex stay outside, and no sign-in token goes in.
- Only approved files are copied into a throw-away folder. Nothing is copied back.
- Default: no network, no other files, no inherited environment.
- No fallback. What cannot run inside is reported as unsupported, and another executor needs the owner's
  authorization for that run.

## AppContainer executor (`nexus_sandbox/`)
| Part | Does |
|---|---|
| `broker.py`, `acl.py` | Container profile, temporary grants, Job Object, cleanup, watchdog (from the prototype) |
| `runtime.py` | A private Python copy that containers may read; installed packages are not included |
| `executor.py` | Approved files, network choice, limits, environment guard, evidence record |

Limits: wall clock, memory, process count, output size. No limit on disk space written.
`orphans_terminated` is at least 1 on every run, so it does not show that project code left a process behind.

### What the container can and cannot reach (measured on this machine)
| | |
|---|---|
| Other folders, user profile, drive root | closed |
| Internet, local network, services on the host's localhost | closed by default |
| A server and client both inside the container | work |
| Programs installed for all users, Windows folder | readable |
| **Saved environment variables (registry)** | **readable**: a run is refused while any looks secret; a secret under a harmless name would be readable |

### Permissions a project can ask for
- `internet-unrestricted`: Windows offers no narrower switch without administrator firewall rules; it also
  reaches the local network. Off unless asked for by that name.
- Host localhost servers: not available (would need a system-wide loopback exemption set by an administrator).
- Browsers: not supported yet; Chromium's own sandbox conflicts with the container. Use Windows Sandbox.

## Windows Sandbox backend (design only)
A disposable virtual machine, for projects that need a browser, packages or local servers.
- Needs the Windows feature "Windows Sandbox" enabled once by an administrator, and Windows Pro or better.
- Per run: a generated `.wsb` file with networking, clipboard, audio, video and printer redirection disabled;
  the staged copy mapped read-only; one empty results folder mapped writable; a logon command that runs the
  tests, writes the results and shuts the machine down.
- Results are untrusted data: size-limited, parsed as text, never executed.
- Limits: one instance at a time, about half a minute to start, Python and tools must be mapped in read-only.
- Until built and accepted it reports unavailable; NEXUS never substitutes it or the normal account silently.

## Acceptance before integration
1. `tests/sandbox/` passes on real Windows.
2. An independent attempt to break containment finds nothing open beyond the table above.
3. The owner approves integration.

**Independent attack (2026-12-14):** no break reproduced for files, the private runtime, program selection,
approved files or the network.

**Boundary probes** (`scripts/acceptance_containment.py`, owner-approved; each first succeeded outside the
container):

| Attempted from inside | Result |
|---|---|
| Receive what is on the clipboard | blocked |
| Open a named pipe belonging to a host program (default permissions) | blocked |
| **List the names of named pipes** | **allowed**: names can reveal which programs are running |
| Activate the Windows shell over COM (the usual way out of a sandbox) | blocked |
| Connect to WMI | blocked |
| Query or create scheduled tasks | blocked |
| Write a saved variable, a run-at-sign-in entry or any key under HKCU\Software | blocked |

**Not tested:** replacing the clipboard's contents (the probe will not overwrite a clipboard holding more than
text), pipes that deliberately admit containers, and other COM and RPC services than the two shell objects.

## Supervised missions (`nexus_sandbox/mission.py`)
- A supervisor mission is marked when it is approved and stays contained, whoever approves it again. Its
  first verification, every retry and the check after merging all run inside.
- Copied in: the files Git would commit. Credential files and secret-looking data files are never copied,
  and a file holding what looks like a real key is not either. If anything has to be left out, the tests are
  not run: a committed file stops the mission before Claude Code, one the mission adds blocks it.
- Contained missions have their own worktree folder, which an older NEXUS refuses to touch.
- NEXUS's own Git commands run no hooks. Refused: Git settings that run a filter, a configured hook or a
  merge driver (Git LFS excepted), a repository's own diff converters, and settings read from a project file.
  A repository that appears inside a mission's worktree stops it before Git looks at the files.
- A phase is not completed while the tests on the merged result did not pass.
- Refused before Claude Code is called: a project needing an application or browser, a test program that
  cannot run inside, secret-looking saved variables, or (installed app) no Python installation to copy.
- A test that needs an installed package or the network is reported to the owner; it does not cost another
  engineering round, and it is never run on the owner's account.
- Still outside the container: Claude Code itself (file tools only, no shell), Codex, Git, and anything you
  run yourself on merged code.

Installed app (2026-12-15): it starts the container too. It copies a real Python installation found on the
machine (links inside it are refused) and the watchdog is started as `NEXUS.exe --sandbox-watch`. A packaged
`NEXUS.exe` ran a real three-phase mission from its own window: `docs/evidence/supervisor-app-acceptance.json`.

Real runs (2026-12-14, Codex supervising Claude Code): every mission test ran in the container. The first two
runs stopped at the three-round limit, the supervisor asking for a further edge case each round. After its
rule was narrowed to unmet requirements, the third run completed two phases: each was merged, the check on the
merged result passed in the container, and the hidden checks passed. It asked for no correction in that run.
