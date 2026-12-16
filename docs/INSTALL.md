# Installing NEXUS 1.0.0

## System requirements

| | Needed |
|---|---|
| Operating system | Windows 10 or 11, 64-bit (tested on Windows 11 Pro) |
| Microsoft Edge WebView2 Runtime | Required for the window. Preinstalled on Windows 11. Setup checks for it and refuses to install without it. |
| Git | Required to run engineering tasks |
| Claude Code, signed in with your Claude subscription | Required: it writes the code |
| Codex CLI, signed in with your ChatGPT account | Required for supervised missions: it plans and reviews |
| Python | A real Python 3 installation is required for supervised missions: NEXUS copies it into the container. The app itself does not need Python. |
| Disk | About 250 MB for the program, plus your projects' worktrees and reports |

NEXUS needs no API key. It does not include Claude Code, Codex or Git.

## Downloads

| File | What it is |
|---|---|
| `NEXUS-Setup-v1.0.0-x64.exe` | Installer (per-user by default, no administrator rights) |
| `NEXUS-v1.0.0-x64-portable.zip` | Portable build: unzip anywhere and run `NEXUS.exe` |
| `SHA256SUMS.txt` | Checksums for the files above |

Check a download before running it, and compare the result with the line in `SHA256SUMS.txt`:

```powershell
Get-FileHash .\NEXUS-Setup-v1.0.0-x64.exe -Algorithm SHA256
```

**The binaries are not code-signed.** Windows SmartScreen will warn you. A checksum shows the file is the one that
was published; it does not prove who published it.

## Install

Run the installer. It shows a System check page (existing install, WebView2, Git, Claude Code), then installs to
`%LOCALAPPDATA%\Programs\NEXUS`. Desktop shortcut and start-at-sign-in are optional and off by default.

Silent install: `NEXUS-Setup-v1.0.0-x64.exe /VERYSILENT /CURRENTUSER /LOG=setup.log`

## Upgrade

Run the newer installer over the old one (tested from 0.8.0). Setup refuses while NEXUS is open, sets the old
version aside, installs, backs up your data with the new build, runs a self-test, and puts the previous version
back if the backup or self-test fails. Downgrades are refused. After a silent upgrade, check
`%USERPROFILE%\.claude-chatgpt-bridge\logs\installer.log`: a rolled-back upgrade still exits with code 0.

The portable build has no upgrade step: back up first (`nexus-cli.exe --backup`), then replace the folder.

## Uninstall

Settings, Apps, Installed apps, NEXUS. **Your data is kept** in `%USERPROFILE%\.claude-chatgpt-bridge`
(projects, task database, reports, worktrees, backups, logs). Delete that folder yourself if you want it gone.

## Backup and recovery

Use `nexus-cli.exe`, installed next to `NEXUS.exe`:

```
nexus-cli.exe --backup --label before-change
nexus-cli.exe --list-backups
nexus-cli.exe --verify-backup <folder>
nexus-cli.exe --integrity-check
nexus-cli.exe --restore <folder> --confirm "RESTORE <folder-name>"
nexus-cli.exe --version
```

Restore requires NEXUS to be closed, verifies the backup, saves a backup of the current state first and moves
replaced files aside instead of deleting them.

## License files

The installer and the portable build include `LICENSE`, `THIRD_PARTY_NOTICES.md` and `third_party_licenses\`.
