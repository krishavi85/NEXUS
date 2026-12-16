"""Check what a built NEXUS package really contains against the license audit.

Usage: verify_release_contents.py <portable.zip | installed-or-dist folder> [--out report.json]

Fails (exit 1) when a license or notice file is missing or differs from the repository copy, when private state
(databases, .env, tests, .git) is inside, or when NEXUS.exe bundles a Python module the audit does not cover
(docs/LICENSE_AUDIT.md). The module check reads the real PyInstaller archive, so run it with the build venv."""
import argparse
import hashlib
import json
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
# Third-party top-level modules listed in docs/LICENSE_AUDIT.md as shipping inside the package.
AUDITED = {"bottle", "cffi", "clr", "clr_loader", "greenlet", "packaging", "playwright", "proxy_tools", "pycparser",
           "pythonnet", "setuptools", "typing_extensions", "webview", "_distutils_hack"}
PRIVATE_SUFFIXES = (".sqlite3", ".sqlite3.lock", ".env")
PRIVATE_NAMES = {".env", "projects.json"}
PRIVATE_TOP = {"tests", ".git", ".github", ".claude", "build"}


def required_license_files(root=ROOT):
    names = {"LICENSE", "THIRD_PARTY_NOTICES.md"}
    names.update(p.relative_to(root).as_posix() for p in (root / "third_party_licenses").rglob("*") if p.is_file())
    return names


def check_files(files, root=ROOT):
    """files: package-relative posix paths."""
    files = set(files)
    problems = ["missing license file: %s" % n for n in sorted(required_license_files(root) - files)]
    for name in sorted(files):
        p = PurePosixPath(name)
        if p.name in PRIVATE_NAMES or name.endswith(PRIVATE_SUFFIXES) or p.parts[0] in PRIVATE_TOP:
            problems.append("private or development file in package: %s" % name)
    for name in ("NEXUS.exe", "nexus-cli.exe"):
        if name not in files:
            problems.append("missing program: %s" % name)
    return problems


def first_party(root=ROOT):
    names = {p.stem for p in root.glob("*.py")}
    names.update(p.name for p in root.iterdir() if (p / "__init__.py").is_file())
    names.add("nexus_build_info")
    return names


def check_modules(modules, root=ROOT):
    known = set(sys.stdlib_module_names) | AUDITED | first_party(root)
    # Interpreter-internal modules that are not listed in stdlib_module_names on every platform.
    unknown = sorted(m for m in set(modules) - known if not m.startswith(("_", "pyi", "pyimod")))
    return ["bundled module not covered by the license audit: %s" % m for m in unknown]


def bundled_modules(exe):
    """Top-level names of every module inside the frozen program."""
    from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader
    archive = CArchiveReader(str(exe))
    names = set()
    for entry in [n for n in archive.toc if n.endswith(".pyz")]:
        with tempfile.TemporaryDirectory() as tmp:
            pyz = Path(tmp) / "bundle.pyz"
            pyz.write_bytes(archive.extract(entry))
            names.update(k.split(".")[0] for k in ZlibArchiveReader(str(pyz), check_pymagic=False).toc)
    return names


def verify(package, root=ROOT):
    package = Path(package)
    with tempfile.TemporaryDirectory() as tmp:
        if package.is_file():
            with zipfile.ZipFile(package) as z:
                z.extractall(tmp)
            base = Path(tmp)
        else:
            base = package
        files = {p.relative_to(base).as_posix(): p for p in base.rglob("*") if p.is_file()}
        problems = check_files(files, root)
        for name in sorted(required_license_files(root) & set(files)):
            if files[name].read_bytes().replace(b"\r\n", b"\n") != (root / name).read_bytes().replace(b"\r\n", b"\n"):
                problems.append("license file differs from the repository copy: %s" % name)
        modules = bundled_modules(files["NEXUS.exe"]) if "NEXUS.exe" in files else set()
        if not modules:
            problems.append("could not read the module list from NEXUS.exe")
        problems += check_modules(modules, root)
        report = {"package": package.name, "files": len(files), "license_files": len(required_license_files(root)),
                  "third_party_modules": sorted(modules & AUDITED),
                  "distributions": sorted({p.split("/")[1] for p in files if p.startswith("_internal/") and
                                           p.split("/")[1].endswith(".dist-info")}),
                  "nexus_exe_sha256": hashlib.sha256(files["NEXUS.exe"].read_bytes()).hexdigest()
                  if "NEXUS.exe" in files else None,
                  "problems": problems}
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package")
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    report = verify(args.package)
    text = json.dumps(report, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 1 if report["problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
