# Reproducible build — NEXUS v0.8.0

Requirements: Windows 10/11 x64, Python 3.15 (`py -3.15`), Inno Setup 6 (`ISCC.exe`), Git.
The system Python is never modified: everything is installed into `build\venv-release`.

```powershell
git checkout feature/release-hardening-v0.8.0
powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -Clean
```

What it does (all steps are scripted in `packaging\build.ps1`):

1. Creates `build\venv-release` and installs **only** `packaging\requirements-lock.txt`
   with `pip install --require-hashes` (every wheel is SHA-256 pinned; regenerate with
   `packaging\make_lock.py`).
2. `packaging\make_assets.py` — deterministic icon (`nexus.ico`), installer art and the PE
   version resource, version taken from `nexus_version.py` (the single version source).
3. PyInstaller (`packaging\nexus.spec`, onedir) → `build\dist\NEXUS\NEXUS.exe`.
4. Inno Setup (`packaging\nexus.iss`) → `build\release\NEXUS-Setup-v<version>-x64.exe`.
5. Portable zip + `SHA256SUMS.txt`, and an Authenticode status report.

Signing: set `NEXUS_SIGN_PFX` (and `NEXUS_SIGN_PASSWORD`) to a real code-signing certificate;
the script then signs and the status line reports `Valid` only if verification succeeds.
Without a certificate the artifacts are **unsigned** and reported as `NotSigned`.

Test-only installers (upgrade / downgrade / rollback scenarios) are built by
`packaging\build_test_installers.ps1`; they are never release artifacts.

Not bit-for-bit reproducible: PyInstaller and Inno embed timestamps, so file hashes differ
between builds of the same source. Dependency versions are fully pinned.
