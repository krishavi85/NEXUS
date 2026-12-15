# Installing NEXUS v0.8.0

## Requirements
* Windows 10/11 x64.
* **Microsoft Edge WebView2 Runtime** (preinstalled on Windows 11). Setup only *detects* it
  and warns if missing; it does not install it.
* **Git** and **Claude Code** (signed in) to run engineering tasks. Setup only detects them
  and shows the result; NEXUS → Settings → Diagnostics shows versions and sign-in state.
* Python is **not** required (a private runtime is bundled).

## Install
Run `NEXUS-Setup-v0.8.0-x64.exe`. Default: per-user, `%LOCALAPPDATA%\Programs\NEXUS`, no admin.
Optional tasks: desktop shortcut, start NEXUS at sign-in. The wizard shows a System check page
first (existing install, WebView2, Git, Claude Code).

Silent: `NEXUS-Setup-v0.8.0-x64.exe /VERYSILENT /CURRENTUSER /LOG=setup.log`

## Upgrade
Run a newer installer over the old one. Setup (1) refuses if NEXUS is open, (2) stages the old
install, (3) installs, (4) makes and verifies a backup of your data with the new build,
(5) runs a start-up self-test, and (6) **restores the previous version automatically** if (4) or
(5) fail. Downgrades are blocked.

## Uninstall
Settings → Apps → Installed apps → NEXUS. **Your data is kept**:
`%USERPROFILE%\.claude-chatgpt-bridge` (projects, task database, reports, worktrees, backups, logs).

## Logs
`%USERPROFILE%\.claude-chatgpt-bridge\logs\installer.log` (setup actions),
`...\logs\nexus-desktop.log` (application; never contains the session token), plus the Inno
log if you pass `/LOG=`.

## Backup and recovery
Use the console twin **`nexus-cli.exe`** (installed next to `NEXUS.exe`); the windowed
`NEXUS.exe` cannot print to or be waited on by a shell.
```
nexus-cli.exe --backup --label before-change        # verified SQLite-API backup
nexus-cli.exe --list-backups
nexus-cli.exe --verify-backup <folder>
nexus-cli.exe --integrity-check
nexus-cli.exe --restore <folder> --confirm "RESTORE <folder-name>"   # NEXUS must be closed
nexus-cli.exe --version                              # includes the git commit it was built from
```
Restore verifies the backup, refuses while a worker/NEXUS is active, saves a `pre-restore`
backup of the current state, and moves replaced files to `restore-trash\` (nothing is deleted).
Worktrees are not part of backups; they are normal Git branches on disk.
