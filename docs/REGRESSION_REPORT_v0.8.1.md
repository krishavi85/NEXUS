# Regression report: NEXUS v0.8.1

Results recorded on the owner's Windows 11 machine with Python 3.15.

## Unit and integration suite

`python -m unittest discover -s tests`: **298 tests run**, `OK (skipped=3)`. Full output: `docs/evidence/unittest-v081-output.txt`. Skipped tests are not counted as passes.

## Real-browser checks

Engine, evidence and interface are real; the engineer is a scripted stand-in, so these are not evidence of a Claude run.

* `scripts/smoke_ui_v081.py`: 26 checks, 0 failed.
* `scripts/smoke_ui_v08.py`: 28 checks, 0 failed.
* `scripts/smoke_nexus_dashboard.py`: passed.

| Result | Check |
|---|---|
| PASS | version shown |
| PASS | pasted JSON is one command |
| PASS | exact executable and arguments shown |
| PASS | malformed JSON explained |
| PASS | shell operator refused |
| PASS | missing program shown |
| PASS | invalid configuration blocks the run |
| PASS | changed configuration withdraws approval |
| PASS | infrastructure failure is not another round |
| PASS | accept refused before verification |
| PASS | category and recovery shown |
| PASS | counters shown |
| PASS | retry did not call the engineer |
| PASS | retry counted and passing |
| PASS | earlier report kept |
| PASS | Markdown export is marked UTF-8 |
| PASS | delivery closed before acceptance |
| PASS | preview lists the changed file |
| PASS | preview changes nothing |
| PASS | commit leaves main alone |
| PASS | merged and verified |
| PASS | repository left clean |
| PASS | mobile: no horizontal overflow on command |
| PASS | mobile: no horizontal overflow on inspection |
| PASS | mobile: no horizontal overflow on projects |
| PASS | no JavaScript page errors |

## The defect that started this release

Reproduced from the v0.8.0 registry before any fix: the pasted JSON had been saved as the three commands `[`, `["python", "-m", "unittest"]` (split into words) and `]`. Tests: `tests/test_commands.py`.
