# Known issues and limitations (1.0.0)

* **The supervisor can be wrong.** Codex reviews only the evidence it is given. In testing it once asked for a
  function to be "restored" that had never existed, which used up a correction round. Read the diff yourself.
* **A rolled-back silent upgrade exits with code 0.** Check `logs\installer.log` after an unattended install.
* **Unsigned binaries.** No code-signing certificate was available; Windows SmartScreen will warn.
* **Git worktree isolation is not an OS sandbox.** Claude Code runs as your Windows user. NEXUS restricts
  its tool list and working directory. In an ordinary mission (Command page), project test commands and managed
  launchers still run with your full permissions.
* **Supervised missions (Supervisor page) run their tests inside a Windows AppContainer.** That container was
  tested against file, credential and network access from outside the approved copy, and no break was found; it
  is not claimed to be complete isolation. Known limits: your saved environment variables are readable inside
  (a run is refused while one looks secret), disk space written is not limited, installed packages are not
  available, and a project that needs a browser, a launcher or URL, or a program the container cannot run is
  refused, not run unprotected. Tests that need packages or the network run inside and fail there. Claude Code,
  Codex and Git run outside the container, as you.
  The installed app needs a real Python installation on the machine to copy for the container.
  A project that commits a `.vscode` folder cannot run in the container (host tools read and run it later);
  the page reports that up front. The saved-variable guard is a name and value heuristic: it catches names such
  as `PASSWORD`, `DB_PASS`, `PWD`, `COOKIE`, `DATABASE_URL` and values such as `Password=...`, not every secret.
  A secret saved under an unremarkable name is readable inside the container.
* **CI cannot prove the container.** GitHub's Windows runners save a `PGPASSWORD` variable, so the container
  refuses to run there, as designed, and the tests that start a container are skipped (reported as skipped, never
  as passed). Container coverage comes from `tests/sandbox/` and `scripts/acceptance_containment.py` run on a
  Windows machine without such variables.
* **Autonomy levels 3 and 4 are refused by the engine** until an isolation design is accepted by the owner.
  Every phase of a supervised mission needs your approval, and merging is always yours.
* **Packaged build bundles Playwright but not a browser.** Browser/API inspection uses Playwright's cached
  Chromium if present, otherwise installed Microsoft Edge/Chrome; if none can launch the stage is SKIPPED.
* **Test-only diagnostic flag** `--test-cdp-port` opens a loopback WebView2 debugging port. Off by default.
* **pywebview message channel stays enabled** (carries `confirm()`); with no `js_api` it can only move the
  window, show a message box or print to console.
* **Installer tool.** The installer is built with Inno Setup, whose compiler reports "Non-commercial use only"
  without a purchased license. Its vendor asks commercial users to buy one and says this is not strictly required
  (https://jrsoftware.org/inno-setup/purchase). Its license text permits commercial use.
* Python 3.15.0 is a very new interpreter; all dependencies were verified only on it.
* If NEXUS is force-killed mid-task, a Windows Job Object terminates Claude and its children; the task is marked
  failed on next start and the partial worktree is kept for inspection.
* Builds are not bit-for-bit reproducible (embedded timestamps); dependencies are hash-pinned.
* **Evidence limits:** inventories cap at 50,000 files; files over 50 MB are fingerprinted by size plus first/last
  MiB (an edit confined to the middle with the same size is not detected); directories such as `node_modules`,
  `.git`, `.venv` are listed as excluded and changes inside them are **not** inspected. Reports state when the
  inventory is incomplete and acceptance is then blocked.
* **Acceptance rules:** the owner can accept only if tests did not fail/skip, inspection did not fail/skip, the
  evidence is complete and files changed. A project with **no test commands** can never be accepted (reject or
  configure tests) — a deliberate conservative choice.
* Closing the window during a running task hides it and waits (unbounded) for Claude to finish; a second launch
  then shows an "already running" message.
* Backups are never pruned automatically.
* Our acceptance projects use trivial tests (e.g. `assertTrue(True)`) to prove plumbing; they say nothing about
  the quality of verification a real project would get.
* The independent audits' remaining Minor items are listed in `docs/SECURITY.md` (open limitations).
