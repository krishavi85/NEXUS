"""Phase 3: owner-authorized read-only quality checks on a managed worktree.

No arbitrary endpoint crawling, credentials, test writes, payment flows or
production services. The browser and health probes remain loopback-only; the
project's trusted server process is NOT a network/OS sandbox.

Rule-based accessibility checks are intentionally a *subset*, not a WCAG
certification. Timing and screenshot hashes are diagnostic, not a guarantee of
performance or perceptual visual equivalence.
"""
import hashlib
import json
import re
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import build_opener, ProxyHandler, HTTPRedirectHandler, Request
from urllib.error import HTTPError, URLError

from supervisor_core import launch_chromium, local_url
from supervisor_discovery import _route_path, validate_discovery

MAX_API = 5
MAX_RULES = 30
MAX_BASELINES = 4
MAX_READ_BYTES = 65536
MAX_RESPONSE_MS = 15000
SEVERITY = {
    "api-http-error": "high",
    "api-unreachable": "high",
    "api-invalid-json": "high",
    "api-schema-mismatch": "high",
    "accessibility-missing-alt": "medium",
    "accessibility-unlabeled-input": "high",
    "accessibility-missing-title": "low",
    "accessibility-missing-main": "low",
    "accessibility-heading-order": "low",
    "keyboard-no-focus-target": "medium",
    "broken-local-resource": "medium",
    "slow-navigation": "low",
    "visual-baseline-mismatch": "medium",
    "visual-baseline-missing": "low",
    "visual-baseline-invalid": "medium",
    "quality-navigation-error": "high",
    "quality-unexpected-navigation": "high",
    "quality-page-http-error": "high",
    "quality-resource-http-error": "medium",
    "quality-resource-unavailable": "medium",
}
DEFAULT = {"enabled": False, "api_checks": [], "accessibility": False,
           "keyboard": False, "max_load_ms": None, "visual_baselines": []}


def _safe_path(value):
    if not isinstance(value, str) or not value.startswith("/") or value.startswith("//"):
        return False
    if len(value) > 150 or any(c in value for c in ("?", "#", "\\", "\x00")):
        return False
    if "%" in value or ".." in value:
        return False
    return bool(re.fullmatch(r"/[A-Za-z0-9_./-]*", value))


def validate_quality(value):
    if value is None:
        return dict(DEFAULT)
    if not isinstance(value, dict) or set(value) - set(DEFAULT):
        raise ValueError("Unknown Phase 3 quality policy keys")
    policy = dict(DEFAULT, **value)
    if type(policy["enabled"]) is not bool or any(
            type(policy[k]) is not bool for k in ("accessibility", "keyboard")):
        raise ValueError("Phase 3 quality switches must be explicit booleans")
    limit = policy["max_load_ms"]
    if limit is not None and (type(limit) is not int or not 100 <= limit <= 30000):
        raise ValueError("max_load_ms must be 100–30000 or null")
    apis = policy["api_checks"]
    if not isinstance(apis, list) or len(apis) > MAX_API:
        raise ValueError("At most five explicit API checks")
    seen = set()
    for item in apis:
        if not isinstance(item, dict) or set(item) != {"path", "expected_status", "json_keys"}:
            raise ValueError("API check requires path, expected_status and json_keys")
        path = item["path"]
        if not _safe_path(path) or path in seen:
            raise ValueError("API paths must be distinct, safe literal paths")
        seen.add(path)
        if type(item["expected_status"]) is not int or not 200 <= item["expected_status"] <= 299:
            raise ValueError("API expected_status must be 2xx")
        keys = item["json_keys"]
        if (not isinstance(keys, list) or len(keys) > 10 or
                any(type(k) is not str or not re.fullmatch(
                    r"[A-Za-z_][A-Za-z0-9_]{0,59}", k) for k in keys) or
                len(set(keys)) != len(keys)):
            raise ValueError("json_keys must be up to ten distinct top-level names")
    baselines = policy["visual_baselines"]
    if not isinstance(baselines, list) or len(baselines) > MAX_BASELINES:
        raise ValueError("At most four explicit visual baseline records")
    baseline_pairs = set()
    for item in baselines:
        if not isinstance(item, dict) or set(item) != {"path", "viewport", "sha256"}:
            raise ValueError("Baseline requires approved path, viewport and sha256")
        path = item["path"]
        vp = item["viewport"]
        digest = item["sha256"]
        pair = (path, vp)
        if (not _safe_path(path) or vp not in ("desktop", "tablet", "mobile") or
                type(digest) is not str or not re.fullmatch(r"[0-9a-f]{64}", digest) or
                pair in baseline_pairs):
            raise ValueError("Invalid or repeated visual baseline")
        baseline_pairs.add(pair)
    if policy["enabled"] and not (
            apis or baselines or policy["accessibility"] or policy["keyboard"]
            or limit is not None):
        raise ValueError("Enabled Phase 3 quality needs at least one check")
    return policy


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):
        return None


def _api_probe(base_url, rule):
    """One bounded, no-cookie, no-proxy, no-redirect GET against exact loopback."""
    url = base_url + rule["path"]
    local_url(url)
    opener = build_opener(ProxyHandler({}), NoRedirect())
    req = Request(url, headers={"Accept": "application/json",
                                "User-Agent": "BridgeQuality/0.5"},
                  method="GET")
    data = b""
    status = None
    try:
        with opener.open(req, timeout=5) as response:
            status = response.status
            # Up to 64 KiB; do not return payload, even upon failure.
            data = response.read(MAX_READ_BYTES + 1)
    except HTTPError as exc:
        status = exc.code
    except (URLError, OSError, ValueError):
        return {"path": rule["path"], "state": "unreachable",
                "expected_status": rule["expected_status"]}
    result = {"path": rule["path"], "status": status,
              "expected_status": rule["expected_status"],
              "state": "passed" if status == rule["expected_status"] else "http-error"}
    if result["state"] == "passed" and rule["json_keys"]:
        if len(data) > MAX_READ_BYTES:
            result["state"] = "response-too-large"
        else:
            try:
                obj = json.loads(data)
                if not isinstance(obj, dict):
                    result["state"] = "invalid-json"
                else:
                    absent = [key for key in rule["json_keys"] if key not in obj]
                    if absent:
                        result["state"] = "schema-mismatch"
                        result["missing_keys"] = absent[:10]
            except (ValueError, UnicodeDecodeError):
                result["state"] = "invalid-json"
    return result


# A limited deterministic DOM audit: useful findings but NOT full WCAG.
AUDIT_JS = """() => {
    const badAlt = Array.from(document.querySelectorAll('img'))
      .filter(el => !el.hasAttribute('alt')).length;
    const inputs = Array.from(document.querySelectorAll('input,textarea,select'))
      .filter(el => el.type !== 'hidden');
    const unlabeled = inputs.filter(el => {
      if (el.getAttribute('aria-label')?.trim() ||
          el.getAttribute('aria-labelledby')?.trim() ||
          el.labels?.length || el.getAttribute('title')?.trim()) return false;
      return true;
    }).length;
    const headings = Array.from(document.querySelectorAll('h1,h2,h3,h4,h5,h6'))
      .map(el => Number(el.tagName.slice(1)));
    let skipped = 0;
    for (let i=1; i<headings.length; i++)
      if (headings[i] > headings[i-1]+1) skipped++;
    return {
      missing_alt: Math.min(badAlt, 100),
      unlabeled_controls: Math.min(unlabeled, 100),
      heading_skips: Math.min(skipped, 100),
      missing_main: document.querySelectorAll('main,[role="main"]').length===0,
      missing_title: !document.title.trim()
    };
}"""


def add_finding(findings, kind, path, viewport="desktop", **kwargs):
    if len(findings) < MAX_RULES:
        entry = {"kind": kind, "severity": SEVERITY.get(kind, "medium"),
                 "path": path, "viewport": viewport}
        entry.update(kwargs)
        findings.append(entry)


def inspect_quality(base_url, policy, discovery_policy, discovery_result, evidence_dir):
    """Run only approved managed-app checks. Evidence contains no API bodies."""
    config = validate_quality(policy)
    if not config["enabled"]:
        return {"state": "not-configured", "findings": [], "api": [],
                "pages": []}
    routes = validate_discovery(discovery_policy)
    if not routes["enabled"] or discovery_result.get("state") != "captured":
        return {"state": "invalid-configuration", "findings": [],
                "api": [], "pages": []}
    local_url(base_url)
    origin = urlsplit(base_url)
    if origin.scheme != "http" or origin.hostname != "127.0.0.1":
        return {"state": "unsupported-origin", "findings": [],
                "api": [], "pages": []}
    site = f"http://127.0.0.1:{origin.port}"
    findings = []
    apis = []
    # Explicit additional GETs require a separately authorized Phase 3
    # policy, and cannot silently fall through from link discovery.
    for rule in config["api_checks"]:
        result = _api_probe(site, rule)
        apis.append(result)
        state = result["state"]
        if state != "passed":
            kind = {"unreachable": "api-unreachable",
                    "invalid-json": "api-invalid-json",
                    "schema-mismatch": "api-schema-mismatch"}.get(
                        state, "api-http-error")
            add_finding(findings, kind, rule["path"],
                        detail=state, expected_status=rule["expected_status"],
                        actual_status=result.get("status"))
    use_pages = bool(config["accessibility"] or config["keyboard"]
                     or config["max_load_ms"] is not None or
                     config["visual_baselines"])
    if not use_pages:
        return {"state": "captured", "findings": findings, "api": apis, "pages": [],
                "checks": {"api_probes": len(apis), "pages": 0}}
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {"state": "missing-playwright", "findings": findings,
                "api": apis, "pages": []}
    approved = set(routes["allowed_paths"])
    visited = set()
    inspected = []
    baselines = {(x["path"], x["viewport"]): x["sha256"]
                 for x in config["visual_baselines"]}
    # Only pages actually visited by Phase 2, and explicitly approved.
    for path in discovery_result.get("visited_paths", [])[:8]:
        if path in approved:
            visited.add(path)
    if not visited:
        return {"state": "no-discovery-pages", "findings": findings,
                "api": apis, "pages": []}
    for path, viewport in baselines:
        if path not in visited:
            add_finding(findings, "visual-baseline-missing", path, viewport,
                        detail="Reference route was not discovered this round")
    Path(evidence_dir).mkdir(parents=True, exist_ok=True)
    try:
        with sync_playwright() as pw:
            browser = launch_chromium(pw)
            for path in sorted(visited)[:8]:
                for viewport in routes["viewports"]:
                    from supervisor_discovery import VIEWPORTS
                    width, height = VIEWPORTS[viewport]
                    context = browser.new_context(
                        viewport={"width": width, "height": height},
                        service_workers="block", accept_downloads=False)
                    # Do not navigate links, allow POST, or visit other routes.
                    def guard(route):
                        request = route.request
                        parsed = urlsplit(request.url)
                        allowed = (request.method == "GET"
                                   and parsed.scheme == "http"
                                   and parsed.hostname == "127.0.0.1"
                                   and parsed.port == origin.port
                                   and parsed.username is None
                                   and parsed.password is None)
                        if allowed and request.is_navigation_request():
                            allowed = (_route_path(site, request.url) == path
                                       and not parsed.query)
                        if allowed:
                            route.continue_()
                        else:
                            route.abort()
                    context.route("**/*", guard)
                    if hasattr(context, "route_web_socket"):
                        context.route_web_socket("**/*", lambda ws: ws.close())
                    page = context.new_page()
                    resources = []
                    def asset_response(response):
                        req = response.request
                        addr = urlsplit(response.url)
                        if (req.resource_type in ("stylesheet", "script", "image", "font")
                                and addr.scheme == "http"
                                and addr.hostname == "127.0.0.1"
                                and addr.port == origin.port
                                and response.status >= 400
                                and len(resources) < 8):
                            resources.append((response.status, req.resource_type))
                    def asset_failure(req):
                        addr = urlsplit(req.url)
                        if (req.resource_type in ("stylesheet", "script", "image", "font")
                                and addr.scheme == "http"
                                and addr.hostname == "127.0.0.1"
                                and addr.port == origin.port
                                and len(resources) < 8):
                            resources.append((None, req.resource_type))
                    page.on("response", asset_response)
                    page.on("requestfailed", asset_failure)
                    status = None
                    try:
                        began = time.monotonic()
                        response = page.goto(site + path,
                                             wait_until="domcontentloaded",
                                             timeout=15000)
                        elapsed = round((time.monotonic() - began) * 1000, 1)
                        status = response.status if response else None
                        if status is None or status >= 400:
                            add_finding(findings, "quality-page-http-error", path,
                                        viewport, http_status=status)
                        if _route_path(site, page.url) != path:
                            add_finding(findings, "quality-unexpected-navigation",
                                        path, viewport)
                        # Small bounded observation window for subresources.
                        # DOMContentLoaded can precede a failed image/font
                        # response; without this the inspector can miss it.
                        page.wait_for_timeout(150)
                        if (config["accessibility"] or config["keyboard"]):
                            metrics = page.evaluate(AUDIT_JS)
                            if config["accessibility"]:
                                for key, kind in (
                                        ("missing_alt", "accessibility-missing-alt"),
                                        ("unlabeled_controls",
                                         "accessibility-unlabeled-input"),
                                        ("heading_skips", "accessibility-heading-order")):
                                    if metrics[key]:
                                        add_finding(findings, kind, path,
                                                    viewport, count=metrics[key])
                                for key, kind in (
                                        ("missing_main", "accessibility-missing-main"),
                                        ("missing_title", "accessibility-missing-title")):
                                    if metrics[key]:
                                        add_finding(findings, kind, path, viewport)
                            if config["keyboard"]:
                                focusable = page.locator(
                                    'a[href],button,input:not([type="hidden"]),'
                                    'select,textarea,[tabindex]:not([tabindex="-1"])'
                                ).count()
                                if focusable:
                                    # One TAB from a fresh page; no activation.
                                    page.keyboard.press("Tab")
                                    focus = page.evaluate(
                                        "() => document.activeElement !== document.body &&"
                                        "document.activeElement !== document.documentElement")
                                    if not focus:
                                        add_finding(findings,
                                                    "keyboard-no-focus-target",
                                                    path, viewport)
                        if config["max_load_ms"] is not None and (
                                elapsed > config["max_load_ms"]):
                            add_finding(findings, "slow-navigation", path,
                                        viewport, duration_ms=elapsed,
                                        max_ms=config["max_load_ms"])
                        pair = (path, viewport)
                        if pair in baselines:
                            # Hashes of Chromium PNG bytes are *strict* equality,
                            # not similarity scores. Never learn baselines from a
                            # broken application or overwrite trusted hashes.
                            shot = page.screenshot(full_page=False)
                            actual = hashlib.sha256(shot).hexdigest()
                            if actual != baselines[pair]:
                                add_finding(findings, "visual-baseline-mismatch",
                                            path, viewport)
                        inspected.append({"path": path, "viewport": viewport,
                                          "http_status": status,
                                          "nav_duration_ms": elapsed})
                    except Exception as exc:
                        add_finding(findings, "quality-navigation-error",
                                    path, viewport,
                                    error_type=type(exc).__name__)
                    finally:
                        for code, category in resources[:8]:
                            add_finding(
                                findings,
                                "quality-resource-unavailable" if code is None
                                else "quality-resource-http-error",
                                path, viewport, resource_type=category,
                                http_status=code)
                        context.close()
            browser.close()
        return {"state": "captured", "findings": findings, "api": apis,
                "pages": inspected[:24],
                "checks": {"api_probes": len(apis),
                           "pages": len(inspected)}}
    except Exception as exc:
        return {"state": "failed", "error_type": type(exc).__name__,
                "findings": findings, "api": apis, "pages": inspected[:24]}
