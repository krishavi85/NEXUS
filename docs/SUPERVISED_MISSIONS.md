# Supervised missions (experimental)

Codex plans and reviews, Claude Code writes, and the tests run inside a Windows AppContainer. You approve each
phase, and you accept, commit and merge in the NEXUS window.

## In the window

Start NEXUS from this folder and open **Supervisor**. Type a goal, tick the box that allows sharing with OpenAI,
and press **Plan with Codex**. The bar at the bottom then shows your one next step: approve and run a phase,
open the review, open delivery, or close the phase. The commands below do the same things.

```powershell
python supervisor_cli.py gui
```

## Before you start

- Works from the installed app and from this source folder. The container needs a real Python installation
  on the machine (python.org, any 3.x) to copy from; the installed app has none of its own. To check this
  machine and this build: `nexus-cli.exe --container-test` (or `python nexus_desktop.py --container-test`). It
  runs one small program inside the container and says whether that worked.
- Sign in to both tools with your subscriptions: `codex login`, and Claude Code. No API key is used.
- The project is a Git repository with a commit, registered in NEXUS, with test commands saved.
- Its tests need no installed packages, running application, browser or network. Committed files that look
  like they hold secrets, and Git settings that run programs, are refused with the reason.
- `--share-with-openai` sends the project's files to OpenAI through Codex. Use it only where that is fine.

## The loop

Plan the work. The output lists the phases and their numbers:

```powershell
python supervisor_cli.py supervise-plan my-project "What you want done" --share-with-openai
```

Approve and run one phase:

```powershell
python supervisor_cli.py supervise-run 1 --approve --share-with-openai
```

Open the NEXUS window, then review the change and its suggestions, accept, commit and merge:

```powershell
python supervisor_cli.py gui
```

Close the phase. The next one can then run:

```powershell
python supervisor_cli.py supervise-finish 1 --share-with-openai
```

See the roadmap and what the two models said:

```powershell
python supervisor_cli.py supervise-status my-project
```

## When a phase does not pass

- `correction_required`: the supervisor still found an unmet requirement after three rounds (`--rounds` changes
  this). Read the conversation before deciding.
- `blocked`: the reason says what stopped it. Nothing falls back to running outside the container.
- `supervise-finish` refuses while the tests on the merged result have not passed.
