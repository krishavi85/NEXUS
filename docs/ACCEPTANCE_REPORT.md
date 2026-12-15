# Packaged-application acceptance report — NEXUS v0.8.0

All results below were recorded by running the real installer / real `NEXUS.exe` / real Claude Code CLI (see `docs/evidence/*.json` for raw output). Isolated install folder and `NEXUS_HOME` data directory; disposable Git repositories; the user's real data directory was fingerprinted before and after the installer suite.
**Overall: 186 checks, 0 failed.**

> **Disclosure:** in one full-chain run the installer suite reported 2 failed *precondition* checks (stale install state from another process on the machine; the cause was not identified). The suite was rerun in isolation on a clean machine state and passed; the isolated run is the one recorded here.


## Desktop window (packaged NEXUS.exe)

21 checks, 0 failed.

| Result | Check | Detail |
|---|---|---|
| PASS | desktop window reachable via WebView2 CDP |  |
| PASS | NEXUS UI authenticated inside embedded WebView2 | http://127.0.0.1:52449/ |
| PASS | window title | NEXUS — AI Development Command Center |
| PASS | loopback origin | http://127.0.0.1:52449/ |
| PASS | version shown in window |  |
| PASS | running in Edge WebView2 (Edg/) | me/158.0.0.0 Safari/537.36 Edg/158.0.0.0 |
| PASS | navigation blocked: http://example.invalid/ | http://127.0.0.1:52449/ |
| PASS | navigation blocked: http://127.0.0.1:9/ | http://127.0.0.1:52449/ |
| PASS | navigation blocked: https://example.com/ | http://127.0.0.1:52449/ |
| PASS | window.open blocked |  |
| PASS | no Python functions exposed to page (js_api empty) | {'apiKeys': [], 'postMessage': True} |
| PASS | INFO web-message channel present (pywebview confirm/alert transport) | postMessage=True; only window-move/messagebox/console reachable with empty js_api |
| PASS | second instance refused (exit 3) | 3 |
| PASS | top-level window titled NEXUS found |  |
| PASS | process exits after window close | exit 0 |
| PASS | window state persisted | {'x': 120, 'y': 90, 'width': 1100, 'height': 720, 'maximized': False} |
| PASS | no orphan process left |  |
| PASS | no orphaned child processes (msedgewebview2 etc.) | [] |
| PASS | log contains no session token |  |
| PASS | navigation guard logged |  |
| PASS | clean-stop logged |  |

## Native folder dialog (packaged NEXUS.exe)

8 checks, 0 failed.

| Result | Check | Detail |
|---|---|---|
| PASS | native folder dialog opened by Browse… | (10682902, 'Select Folder', '#32770') |
| PASS | cancel leaves path empty |  |
| PASS | dialog closed after cancel |  |
| PASS | dialog opened again | (10748438, 'Select Folder', '#32770') |
| PASS | dialog exposes folder box (id 1152) and OK (id 1) | (4721238, 0, 6818208) |
| PASS | selected folder populated the form | C:\Users\<user>\AppData\Local\Temp\nexus-dlg-q9x0tkb5\Dialog Repo |
| PASS | selection validated as Git repository root |  |
| PASS | project name suggested from folder | Dialog Repo |

## Installer: install / upgrade / downgrade / rollback / uninstall / reinstall

53 checks, 0 failed.

| Result | Check | Detail |
|---|---|---|
| PASS | precondition: no pre-existing NEXUS install |  |
| PASS | WebView2 missing -> installer refuses (non-zero exit) | 1 |
| PASS | WebView2 missing -> nothing installed |  |
| PASS | explicit /SKIPWEBVIEW2CHECK=1 override installs | 0 |
| PASS | override install cleaned up |  |
| PASS | fresh install exit code 0 | 0 |
| PASS | NEXUS.exe installed |  |
| PASS | registered in Installed Apps: DisplayVersion 0.8.0 | 0.8.0 |
| PASS | registered: DisplayName | NEXUS 0.8.0 |
| PASS | registered: InstallLocation |  |
| PASS | Start Menu shortcut created |  |
| PASS | optional desktop shortcut created when selected |  |
| PASS | startup entry NOT created by default |  |
| PASS | uninstaller present |  |
| PASS | installer log written |  |
| PASS | setup log (/LOG) written |  |
| PASS | installed exe reports 0.8.0 | NEXUS 0.8.0 (commit c3c5aaad88) |
| PASS | BUILD IS STAMPED WITH CURRENT GIT HEAD (no stale artifact) | NEXUS 0.8.0 (commit c3c5aaad88) / HEAD c3c5aaad88 |
| PASS | build was made from a clean tree |  |
| PASS | console twin nexus-cli.exe prints version and exits | NEXUS 0.8.0 (commit c3c5aaad88) |
| PASS | nexus-cli shows destructive-restore refusal reason | {"error": "ConfirmationRequired", "message": "Restoring replaces the current data. Confirm |
| PASS | installed exe self-test passes (authenticated loopback) | {   "version": "0.8.0",   "expected_version": "0.8.0",   "authenticated_ok": true,   "unau |
| PASS | uninstall removes app files |  |
| PASS | uninstall removes Installed Apps entry |  |
| PASS | uninstall removes Start Menu + Desktop shortcuts |  |
| PASS | test installer 0.7.9 installs | (0, '0.7.9') |
| PASS | upgrade exit code 0 | 0 |
| PASS | upgrade: DisplayVersion now 0.8.0 | 0.8.0 |
| PASS | upgrade: previous-version staging folder cleaned up |  |
| PASS | pre-upgrade backup created by installer | ['20261213-010659-pre-upgrade-from-0.7.9'] |
| PASS | pre-upgrade backup verifies | {"ok": true, "problems": []} |
| PASS | backup holds the 3 seeded tasks | {'integrity': 'ok', 'user_version': 1, 'tasks': 3, 'events': 3} |
| PASS | upgrade left DB/registry/reports byte-identical | [] |
| PASS | worktrees untouched by upgrade |  |
| PASS | installer.log records upgrade |  |
| PASS | downgrade refused (non-zero exit) | 1 |
| PASS | downgrade left 0.8.0 installed |  |
| PASS | installer refuses while NEXUS is running | 1 |
| PASS | running NEXUS unaffected |  |
| PASS | failed upgrade detected and logged | 0 |
| PASS | rollback: previous 0.8.0 files restored byte-identical |  |
| PASS | rollback: Installed Apps still reports 0.8.0 | 0.8.0 |
| PASS | rollback: restored app still runs |  |
| PASS | rollback: staging folder gone |  |
| PASS | rollback: user data unchanged | [] |
| PASS | uninstall: app removed |  |
| PASS | uninstall: DB, registry, reports, worktrees all kept |  |
| PASS | reinstall exit code 0 |  |
| PASS | startup task writes HKCU Run entry when selected | "C:\Users\<user>\AppData\Local\Temp\nexus-inst-s6u5o9hq\app\NEXUS.exe" |
| PASS | reinstall sees earlier backups + new pre-install backup | 6 |
| PASS | preserved database passes integrity check with history | {'integrity': 'ok', 'user_version': 1, 'tasks': 3, 'events': 3} |
| PASS | final uninstall removes Run entry |  |
| PASS | REAL user data directory untouched (hash-identical) | 279 files compared |

## End-to-end with REAL Claude Code through the installed app

35 checks, 0 failed.

| Result | Check | Detail |
|---|---|---|
| PASS | installer: fresh install for acceptance | 0 |
| PASS | Claude Code available | 2.1.346 (Claude Code) |
| PASS | installed NEXUS window up with version 0.8.0 |  |
| PASS | registered project with spaces in name |  |
| PASS | A: real Claude run reached a terminal state | AWAITING REVIEW after 18s |
| PASS | A: UI showed RUNNING while Claude worked |  |
| PASS | A: worktree isolated (original checkout untouched) |  |
| PASS | A: untracked NOTES.md reported in evidence |  |
| PASS | A: modified calc.py reported |  |
| PASS | A: SHA-256 present |  |
| PASS | A: real Claude executable + version recorded |  |
| PASS | A: Claude exit code 0 recorded |  |
| PASS | A: independent tests ran and PASSED |  |
| PASS | A: real unittest output captured |  |
| PASS | A: browser/API inspection NOT REQUESTED (not claimed passed) |  |
| PASS | A: engineer_run persisted with real exit code/duration | {'exit_code': 0, 'duration_seconds': 10.731} |
| PASS | A: Claude's fix exists only in isolated worktree | C:\Users\<user>\AppData\Local\Temp\nexus-claude-acc-1jnu_7z6\data\worktrees\Calc-App-1 |
| PASS | A: no commit/push made by Claude |  |
| PASS | A: owner acceptance recorded via UI |  |
| PASS | A: acceptance did not merge/push |  |
| PASS | A: app exited and left no NEXUS process |  |
| PASS | restart: task history persisted | ACCEPTED |
| PASS | restart: project registry persisted |  |
| PASS | restart: evidence report still viewable |  |
| PASS | B: real Claude run reached a terminal state | AWAITING REVIEW after 21s |
| PASS | B: UI showed RUNNING while Claude worked |  |
| PASS | B: failed independent test detected (FAILED shown) |  |
| PASS | B: deliberate failure output captured |  |
| PASS | B: not offered for acceptance as a pass |  |
| PASS | B: correction round happened (2 real Claude rounds) | ['round-1.json', 'round-2.json'] |
| PASS | B: round 2 engineer run recorded |  |
| PASS | backup via installed exe verified | {'backup': 'C:\\Users\\<user>\\AppData\\Local\\Temp\\nexus-claude-acc-1jnu_7z6\\data\\back |
| PASS | restore refused without exact confirmation | {"error": "ConfirmationRequired", "message": "Restoring replaces the current data. Confirm |
| PASS | restore with exact confirmation succeeds | {"restored_from": "C:\\Users\\<user>\\AppData\\Local\\Temp\\nexus-claude-acc-1jnu_7z6\\dat |
| PASS | restore recovered all tasks after deliberate deletion | (2, 2) |

## Real Chromium + real API inspection with real Claude, plus navigation sweep

42 checks, 0 failed.

| Result | Check | Detail |
|---|---|---|
| PASS | installer: fresh install | 0 |
| PASS | empty state nav: command opens |  |
| PASS | empty state nav: agents opens |  |
| PASS | empty state nav: inspection opens |  |
| PASS | empty state nav: projects opens |  |
| PASS | empty state nav: security opens |  |
| PASS | empty state nav: settings opens |  |
| PASS | empty state: header refresh works |  |
| PASS | empty state: viewport buttons |  |
| PASS | empty state: settings controls + diagnostics |  |
| PASS | empty state: new-project form opens |  |
| PASS | empty state: editor closes |  |
| PASS | registration refused without explicit consent (backend-enforced) |  |
| PASS | registered with launcher + discovery + quality |  |
| PASS | T1: real Claude run finished | AWAITING REVIEW 28s |
| PASS | T1: application launched from isolated worktree | ready |
| PASS | T1: REAL browser capture happened | captured |
| PASS | T1: route discovery ran in real Chromium | ('captured', ['/', '/about']) |
| PASS | T1: API probe executed against live app | [{'path': '/api/health', 'status': 200, 'expected_status': 200, 'state': 'passed'}] |
| PASS | T1: screenshot file exists |  |
| PASS | T1: evidence shows inspection stages with real states |  |
| PASS | T1: tests passed in evidence |  |
| PASS | T1: modified server.py listed |  |
| PASS | T1: owner acceptance via UI |  |
| PASS | T2: real Claude run finished | AWAITING REVIEW 20s |
| PASS | T2: API contract break detected by independent probe | [{'path': '/api/health', 'status': 200, 'expected_status': 200, 'state': 'schema-mismatch' |
| PASS | T2: reviewer does NOT say REVIEW/pass | FIX |
| PASS | T2: UI shows FAILED for inspection |  |
| PASS | T2: acceptance disabled for failing inspection |  |
| PASS | with data nav: command opens |  |
| PASS | with data nav: agents opens |  |
| PASS | with data nav: inspection opens |  |
| PASS | with data nav: projects opens |  |
| PASS | with data nav: security opens |  |
| PASS | with data nav: settings opens |  |
| PASS | with data: header refresh works |  |
| PASS | with data: viewport buttons |  |
| PASS | with data: settings controls + diagnostics |  |
| PASS | with data: new-project form opens |  |
| PASS | with data: editor closes |  |
| PASS | no JavaScript page errors across the whole sweep |  |
| PASS | original repo untouched by both tasks |  |

## Real Claude task: create acceptance-test.txt (size, SHA-256, identity, owner acceptance)

27 checks, 0 failed.

| Result | Check | Detail |
|---|---|---|
| PASS | real Claude Code CLI present | 2.1.346 (Claude Code) |
| PASS | project registered through the UI with the independent acceptance test configured |  |
| PASS | mission queued but NOT started before owner approval |  |
| PASS | approved but still not executed |  |
| PASS | real Claude run reached AWAITING REVIEW (not auto-completed) | AWAITING REVIEW after 15s, running seen=True |
| PASS | file exists in the isolated worktree | C:\Users\<user>\AppData\Local\Temp\nexus-native-acc-bkg3vqwp\data\worktrees\Native-Accepta |
| PASS | file content is exactly NEXUS_NATIVE_ACCEPTANCE_OK (optional trailing newline only) | b'NEXUS_NATIVE_ACCEPTANCE_OK' |
| PASS | evidence lists acceptance-test.txt as ADDED |  |
| PASS | evidence SHA-256 equals independently computed SHA-256 | dc9a9149d293d09e2a6cf92917b53e01204d526c1c9f928c3a78e4251ec0b0fb |
| PASS | evidence file size equals independently measured size | 26 |
| PASS | ONLY the requested file was created (no other added/modified/deleted/renamed) | {"added": 1, "modified": 0, "deleted": 0, "renamed": 0} |
| PASS | existing files unchanged in worktree |  |
| PASS | Claude executable identity recorded | C:\Users\<user>\.local\bin\claude.EXE |
| PASS | Claude version recorded and matches the CLI | 2.1.346 (Claude Code) |
| PASS | Claude exit code recorded as 0 | 0 |
| PASS | Claude execution duration recorded | 6.725 |
| PASS | independent acceptance test executed and passed | OK: acceptance-test.txt content verified independently |
| PASS | original registered repository untouched (no file, same HEAD, clean) |  |
| PASS | no commit made in the worktree branch beyond base |  |
| PASS | UI evidence shows the new file, its SHA-256 and size |  |
| PASS | UI shows Claude identity/version/exit code |  |
| PASS | UI shows independent test PASSED |  |
| PASS | UI marks browser/API inspection NOT REQUESTED |  |
| PASS | mission NOT complete before owner acceptance |  |
| PASS | owner acceptance recorded |  |
| PASS | acceptance merged/pushed nothing |  |
| PASS | task history records approval, run and acceptance | ['isolated: Prepared local branch claude-bridge/task-1', 'round: {\n  "round": 1,\n  "revi |
