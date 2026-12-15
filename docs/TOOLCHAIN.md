# NEXUS v0.8.0 build toolchain and compatibility evidence

Measured on 2026-12-12, Windows 11 (10.0.26300), x64. System Python is **not modified**;
all build dependencies live in the git-ignored virtual environment `build/venv315`.

| Component | Version | Evidence |
|---|---|---|
| Python | 3.15.0 (final, MSC v.1951 64-bit) | `venv` created from system install |
| PyInstaller | 6.22.3 (hooks-contrib 2026.11) | built a `--onedir --noconsole` exe on 3.15.0 |
| pywebview | 6.2.1 (+ pythonnet 3.2.1, clr_loader 0.3.1) | imported and ran under 3.15.0 |
| WebView2 Runtime | 158.0.4370.61 (registry `EdgeUpdate\Clients\{F3017226-...}`) | UA `Edg/158` observed |
| Inno Setup | 6.x (`ISCC.exe` in `%LOCALAPPDATA%\Programs\Inno Setup 6`) | used in installer phase |

Proof of concept (`packaging/webview2_poc.py`, result `docs/evidence-webview2-poc-result.json`):
frozen exe (`frozen: true`) opened a pywebview `edgechromium` window, loaded a page from a
loopback `127.0.0.1:<dynamic>` HTTP server, the page fetched `/ping` over HTTP, called a Python
method through the `js_api` bridge, and POSTed both results back to the Python backend.
No fallback to Python downgrade was required.
