# Native acceptance report: NEXUS v0.8.1

`scripts/acceptance_claude_v081.py` against the **portable package** built from commit `ba954fb` (2026-12-14), with the real authenticated Claude Code CLI, a disposable repository holding a planted arithmetic defect, and its own data folder. **25 checks, 0 failed.**

Executable tested: `NEXUS.exe`, SHA-256 `41d2b236dd13f5a3343a894e75048ccfa19a2f6e938cded942071a8347616434`.

| Result | Check |
|---|---|
| PASS | packaged portable build under test |
| PASS | Claude Code available |
| PASS | installed window reports 0.8.1 |
| PASS | invalid command: Validate explains it |
| PASS | invalid command: run refused before Claude Code |
| PASS | pasted JSON validates as one command |
| PASS | approval withdrawn after the change |
| PASS | registry holds one argv array |
| PASS | real Claude mission finished |
| PASS | real Claude executable, version and exit code recorded |
| PASS | Claude output is readable, not blanked |
| PASS | correct test command executed and passed |
| PASS | one engineering round only |
| PASS | verdict REVIEW |
| PASS | original checkout untouched |
| PASS | retry wrote a new report without Claude |
| PASS | retry kept the original report and baseline |
| PASS | Markdown export is built as UTF-8 with marker (Save dialog not exercised) |
| PASS | acceptance changes nothing in the repository |
| PASS | delivery preview lists calc.py |
| PASS | commit does not move main |
| PASS | merged into main and verified |
| PASS | repository clean, nothing pushed |
| PASS | restart: history, evidence and retries persisted |
| PASS | restart: saved command shown as it will run |

Raw results: `docs/evidence/claude-v081-acceptance.json`; evidence panel text: `docs/evidence/claude-v081-evidence.txt`.

## Earlier runs, for the record

* One run failed because the script waited on the native Save dialog (script fault, fixed).
* One run had Claude Code exit with an error after 9 seconds. The app did not keep the CLI's message, so the cause is unknown; a one-word prompt succeeded afterwards and later runs passed. NEXUS now records the CLI's message.
* One run failed one check that read the evidence panel before it had refreshed (script fault, fixed).
* One run failed the check that read the approval-withdrawn notice before it was written (script fault, fixed).
* One run timed out waiting for the delivery panel while the full test suite was running on the same machine.
  The cause was not established. The script now prints the panel if this happens; the next run, alone, passed.

## Installer, upgrade and desktop window (CI, clean Windows runner)

Last completed run recorded here: GitHub Actions 49376529104, commit `b447280`. All six jobs passed: installer
lifecycle **59 checks, 0 failed** (including an upgrade from the published 0.8.0 installer that left the
database, registry and reports byte-identical), installed desktop window **21 checks, 0 failed**, and the unit
and security suite on Windows and Ubuntu.

Product code has changed since `b447280`. The CI result for the current head is the one shown on pull request
16, and it has to be green there before release.

## Not covered

* The native Save and folder dialogs were not exercised.
* The installer was not run on the owner's machine, where NEXUS was installed and in use.
* The Windows executables are not code-signed.
