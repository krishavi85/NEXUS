# PyInstaller specification for NEXUS (onedir). Build with packaging/build.ps1.
# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).parent
pw_datas, pw_bins, pw_hidden = collect_all("playwright")   # driver for Chromium/Edge inspection

a = Analysis(
    [str(ROOT / "nexus_desktop.py")],
    pathex=[str(ROOT)],
    binaries=pw_bins,
    datas=[(str(ROOT / "nexus"), "nexus")] + pw_datas,
    hiddenimports=[
        "nexus_server", "nexus_diagnostics", "nexus_commands", "nexus_failures", "nexus_delivery", "nexus_projects", "nexus_evidence_view",
        "nexus_version", "nexus_backup", "nexus_build_info",
        "supervisor_core", "supervisor_engine", "supervisor_evidence",
        "supervisor_app_lifecycle", "supervisor_discovery", "supervisor_quality",
        "supervisor_lock", "webview.platforms.edgechromium", "clr_loader",
    ] + pw_hidden,
    excludes=["tkinter", "supervisor_gui"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="NEXUS",
    console=False,
    icon=str(ROOT / "packaging" / "nexus.ico"),
    version=str(ROOT / "packaging" / "version_info.txt"),
    upx=False,
)
# Console-subsystem twin for maintenance commands (--backup, --restore, --list-backups,
# --verify-backup, --integrity-check, --version, --self-test): a windowed exe cannot
# print to or be waited on by a shell, so scripted use goes through nexus-cli.exe.
cli = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="nexus-cli",
    console=True,
    icon=str(ROOT / "packaging" / "nexus.ico"),
    version=str(ROOT / "packaging" / "version_info.txt"),
    upx=False,
)
coll = COLLECT(exe, cli, a.binaries, a.datas, strip=False, upx=False, name="NEXUS")
