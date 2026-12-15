"""Phase 2: bounded, passive, owner-allowlisted browser route/viewport inspection.

Only navigate paths explicitly authorized by the owner, and only when
advertised by an HTML link on an already inspected page. No clicks, form
submission, authentication, cross-origin requests, query parameters or
redirect-following. This is NOT a network or OS sandbox: GET requests and
application JavaScript can have side effects in incorrectly designed apps.
"""
from collections import deque
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

from supervisor_core import launch_chromium, local_url

VIEWPORTS = {
    "desktop": (1440, 900),
    "tablet": (768, 1024),
    "mobile": (390, 844),
}
MAX_PAGES = 8
MAX_PATHS = 20
MAX_SCREENSHOTS = 6


def validate_discovery(value):
    if value is None:
        return {"enabled": False, "allowed_paths": [],
                "max_pages": 4, "viewports": ["desktop"],
                "screenshots": False}
    if not isinstance(value, dict) or set(value) - {
            "enabled", "allowed_paths", "max_pages", "viewports", "screenshots"}:
        raise ValueError("Discovery config contains unknown keys")
    enabled = value.get("enabled", False)
    paths = value.get("allowed_paths", [])
    limit = value.get("max_pages", 4)
    viewports = value.get("viewports", ["desktop"])
    shots = value.get("screenshots", False)
    if type(enabled) is not bool or type(shots) is not bool:
        raise ValueError("Discovery enabled/screenshots must be booleans")
    if (not isinstance(paths, list) or len(paths) > MAX_PATHS or
            len(set(map(str, paths))) != len(paths) or
            any(type(path) is not str or not path.startswith("/") or
                path.startswith("//") or len(path) > 150 or
                any(c in path for c in ("?", "#", "\\", "\x00")) or
                ".." in path or "% " in path or
                unquote(path) != path for path in paths)):
        raise ValueError("Discovery paths must be distinct literal absolute paths, no escapes/queries")
    if (type(limit) is not int or not 1 <= limit <= MAX_PAGES or
            not isinstance(viewports, list) or
            not 1 <= len(viewports) <= 3 or len(set(map(str, viewports))) != len(viewports) or
            any(v not in VIEWPORTS for v in viewports)):
        raise ValueError("Invalid discovery limits or viewport selection")
    if enabled and (not paths or "/" not in paths):
        raise ValueError("Enabled discovery requires explicitly approved '/' root path")
    return {"enabled": enabled, "allowed_paths": paths, "max_pages": limit,
            "viewports": viewports, "screenshots": shots}


def _route_path(base_url, href):
    """Only exact same-origin, query-free HTTP paths; no encoded surprises."""
    try:
        target_url = urljoin(base_url, href)
        target = urlsplit(target_url)
        base = urlsplit(base_url)
        if (target.scheme, target.hostname, target.port) != (
                base.scheme, base.hostname, base.port):
            return None
        if target.username or target.password or target.query:
            return None
        # Fragments only navigate within page; normalize to path.
        path = target.path or "/"
        if (not path.startswith("/") or path.startswith("//") or
                unquote(path) != path or
                ".." in path or "\\" in path or "\x00" in path):
            return None
        return path
    except (ValueError, TypeError):
        return None


def inspect_routes(url, discovery, evidence_dir):
    config = validate_discovery(discovery)
    if not config["enabled"]:
        return {"state": "not-configured", "pages": [],
                "findings": [], "navigation": []}
    local_url(url)
    parsed = urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1":
        # Phase 2 only: exact IPv4 loopback for an approved managed process.
        return {"state": "unsupported-origin", "pages": [], "findings": [],
                "navigation": []}
    if parsed.query or parsed.fragment or (parsed.path not in ("", "/")):
        # The app server may have ready_path=/index.html; construct root safely.
        origin = f"{parsed.scheme}://127.0.0.1:{parsed.port}"
    else:
        origin = f"{parsed.scheme}://127.0.0.1:{parsed.port}"
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {"state": "missing-playwright", "pages": [],
                "findings": [], "navigation": []}
    root = Path(evidence_dir)
    root.mkdir(parents=True, exist_ok=True)
    allowed = set(config["allowed_paths"])
    pending = deque(["/"])
    seen = set()
    pages = []
    findings = []
    links = []
    screenshot_count = 0
    blocked = 0
    try:
        with sync_playwright() as playwright:
            browser = launch_chromium(playwright)
            while pending and len(seen) < config["max_pages"]:
                path = pending.popleft()
                if path in seen or path not in allowed:
                    continue
                seen.add(path)
                for viewport_name in config["viewports"]:
                    width, height = VIEWPORTS[viewport_name]
                    context = browser.new_context(
                        viewport={"width": width, "height": height},
                        service_workers="block", accept_downloads=False)
                    # Prevent browser-initiated cross-origin or mutating requests.
                    def restrict(route):
                        nonlocal blocked
                        request = route.request
                        destination = urlsplit(request.url)
                        permitted = (
                            request.method == "GET" and
                            destination.scheme == parsed.scheme and
                            destination.hostname == "127.0.0.1" and
                            destination.port == parsed.port and
                            destination.username is None and
                            destination.password is None)
                        if permitted and request.is_navigation_request():
                            permitted = (_route_path(origin, request.url) in allowed
                                         and not destination.query)
                        if permitted:
                            route.continue_()
                        else:
                            blocked += 1
                            route.abort()
                    context.route("**/*", restrict)
                    # Prevent scripts opening WebSockets outside the route guard.
                    if hasattr(context, "route_web_socket"):
                        context.route_web_socket("**/*", lambda ws: ws.close())
                    page = context.new_page()
                    runtime_errors = []
                    request_failures = []
                    page.on("pageerror", lambda err: runtime_errors.append(str(err)[:200]))
                    page.on("console", lambda msg: runtime_errors.append(msg.text[:200])
                            if msg.type == "error" else None)
                    # Ignore intentionally blocked off-origin/unsafe traffic.
                    # A blocked third-party tracker is evidence of policy
                    # enforcement, not necessarily a defect in the web app.
                    def failed_request(req):
                        target = urlsplit(req.url)
                        if (req.method == "GET" and
                                target.scheme == parsed.scheme and
                                target.hostname == "127.0.0.1" and
                                target.port == parsed.port and
                                (not req.is_navigation_request() or
                                 target.path in allowed)):
                            request_failures.append({
                                "resource": req.resource_type[:30],
                                "path": target.path[:100]})
                    page.on("requestfailed", failed_request)
                    status = None
                    title = ""
                    body = 0
                    overflow = False
                    dom_elements = {"links": 0, "buttons": 0,
                                    "forms": 0, "inputs": 0}
                    link_paths = []
                    try:
                        response = page.goto(origin + path, timeout=15000,
                                             wait_until="domcontentloaded")
                        status = response.status if response else None
                        # A redirect could reach an unapproved route. Reject
                        # it as evidence, and NEVER traverse it further.
                        final_path = _route_path(origin, page.url)
                        redirected = final_path != path or urlsplit(page.url).query != ""
                        if redirected:
                            findings.append({"kind": "redirect",
                                             "path": path, "viewport": viewport_name})
                        title = page.title()[:100]
                        body = len(page.locator("body").inner_text(timeout=4000).strip())
                        metrics = page.evaluate("""() => ({
                          width: document.documentElement.scrollWidth,
                          viewport: window.innerWidth,
                          links: document.querySelectorAll('a[href]').length,
                          buttons: document.querySelectorAll('button').length,
                          forms: document.querySelectorAll('form').length,
                          inputs: document.querySelectorAll('input').length
                        })""")
                        overflow = metrics["width"] > metrics["viewport"] + 2
                        dom_elements = {
                            k: min(int(metrics[k]), 10000) for k in dom_elements}
                        if not redirected and viewport_name == config["viewports"][0]:
                            raw = page.locator("a[href]").evaluate_all(
                                "(items) => items.slice(0,40).map(a => a.getAttribute('href'))")
                            for href in raw:
                                if not isinstance(href, str):
                                    continue
                                resolved = _route_path(origin + path, href)
                                if resolved:
                                    links.append({"from": path, "to": resolved,
                                                  "approved": resolved in allowed})
                                    if (resolved in allowed and resolved not in seen and
                                            resolved not in pending):
                                        pending.append(resolved)
                        if config["screenshots"] and screenshot_count < MAX_SCREENSHOTS:
                            name = f"route-{len(seen)}-{viewport_name}.png"
                            dest = root / name
                            page.screenshot(path=str(dest), full_page=False, timeout=10000)
                            if dest.stat().st_size > 5000000:
                                dest.unlink(missing_ok=True)
                            else:
                                screenshot_count += 1
                    except Exception as exc:
                        findings.append({"kind": "navigation-error", "path": path,
                                         "viewport": viewport_name,
                                         "error_type": type(exc).__name__})
                    if status is None or status >= 400:
                        findings.append({"kind": "http-error", "path": path,
                                         "viewport": viewport_name,
                                         "http_status": status})
                    elif body == 0:
                        findings.append({"kind": "blank-page", "path": path,
                                         "viewport": viewport_name})
                    if overflow:
                        findings.append({"kind": "horizontal-overflow", "path": path,
                                         "viewport": viewport_name})
                    for error in runtime_errors[:5]:
                        findings.append({"kind": "javascript-error", "path": path,
                                         "viewport": viewport_name,
                                         "detail": error})
                    # Request failure details are diagnostic, not always an app
                    # defect (e.g. intentionally aborted 3rd-party tracking).
                    if request_failures:
                        findings.append({"kind": "network-request-failure",
                                         "path": path, "viewport": viewport_name,
                                         "count": len(request_failures[:20])})
                    pages.append({"path": path, "viewport": viewport_name,
                                  "status": status, "title": title,
                                  "body_text_length": body,
                                  "elements": dom_elements,
                                  "horizontal_overflow": overflow,
                                  "page_error_count": len(runtime_errors[:5])})
                    context.close()
            browser.close()
        return {"state": "captured", "pages": pages[:24],
                "findings": findings[:50], "navigation": links[:100],
                "visited_paths": sorted(seen), "blocked_requests": blocked,
                "screenshots": screenshot_count,
                "max_pages": config["max_pages"],
                "viewports": config["viewports"]}
    except Exception as exc:
        return {"state": "failed", "error_type": type(exc).__name__,
                "pages": pages[:24], "findings": findings[:50],
                "navigation": links[:100]}
