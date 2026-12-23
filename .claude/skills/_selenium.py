"""Shared Selenium WebDriver factory for remote grid connections.

Grids come only from environment variables (no built-in default), so work can be spread over several:

    SELENIUM_GRID_URLS="https://user:pass@grid-a.example.com,https://user:pass@grid-b.example.com"
    SELENIUM_GRID_URL="https://user:pass@grid-a.example.com"      # single grid (still supported)
    SELENIUM_GRID_URL_2=..., SELENIUM_GRID_URL_WORK=...           # any SELENIUM_GRID_URL_<suffix>

All of them are combined (duplicates dropped). With one grid, create_driver() connects to it directly.
With several, it asks each grid's /status for free slots, picks the one with the most (counting
sessions this process is still starting there), and moves on to the next grid if a session can't be
created. Threads calling create_driver() at the same time are spread across grids that way.

Pass grid_url to target specific grids: a URL, a comma-separated list, or a list of URLs.
"""

from __future__ import annotations

import base64
import json
import os
import re
import threading
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from selenium import webdriver
from selenium.webdriver.remote.client_config import ClientConfig


class GridNotConfigured(RuntimeError):
    """No Selenium Grid URL is set in the environment."""


_NOT_CONFIGURED = (
    "No Selenium Grid configured: set SELENIUM_GRID_URLS (comma-separated) or SELENIUM_GRID_URL "
    "(or SELENIUM_GRID_URL_<suffix>). There is no default grid."
)

_lock = threading.Lock()
_starting: dict[str, int] = {}  # sessions this process is creating right now, per grid
_turn = 0  # round-robin tie-breaker between equally free grids


def _split(value) -> list[str]:
    if not value:
        return []
    if isinstance(value, (list, tuple)):
        items = value
    else:
        items = re.split(r"[,\s]+", str(value))
    return [u.strip() for u in items if u and u.strip()]


def grid_urls(grid_url=None) -> list[str]:
    """The grid URLs to use: grid_url if given, else every SELENIUM_GRID_URL* variable, de-duplicated."""
    urls = _split(grid_url)
    if not urls:
        urls = _split(os.environ.get("SELENIUM_GRID_URLS"))
        urls += _split(os.environ.get("SELENIUM_GRID_URL"))
        for name in sorted(os.environ):
            if name.startswith("SELENIUM_GRID_URL_"):
                urls += _split(os.environ[name])
    seen, out = set(), []
    for u in urls:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def _prepare_grid_url(grid_url: str):
    """Extract (clean_url, username, password) and upgrade http→https for non-local hosts."""
    parsed = urllib.parse.urlparse(grid_url)
    hostname = parsed.hostname or ""
    is_local = (
        hostname in ("localhost", "127.0.0.1")
        or hostname.startswith("192.168.")
        or hostname.startswith("10.")
        or hostname.startswith("172.")
    )
    scheme = "https" if parsed.scheme == "http" and not is_local else parsed.scheme
    netloc = hostname
    if parsed.port:
        netloc += f":{parsed.port}"
    clean = urllib.parse.urlunparse(parsed._replace(scheme=scheme, netloc=netloc))
    username = parsed.username
    password = urllib.parse.unquote(parsed.password or "") if parsed.password else None
    return clean, username, password


def _label(grid_url: str) -> str:
    """A grid's address without credentials, safe for logs and error messages."""
    return _prepare_grid_url(grid_url)[0]


def grid_status(grid_url: str, timeout: float = 8) -> dict:
    """One grid's /status: {"grid", "ready", "free", "total", "error"}. Never raises."""
    clean, user, pw = _prepare_grid_url(grid_url)
    req = urllib.request.Request(clean.rstrip("/") + "/status")
    if user:
        req.add_header("Authorization", "Basic " + base64.b64encode(f"{user}:{pw or ''}".encode()).decode())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            value = json.load(resp).get("value", {})
        slots = [s for n in value.get("nodes", []) if n.get("availability", "UP") == "UP"
                 for s in n.get("slots", [])]
        free = sum(1 for s in slots if not s.get("session"))
        return {"grid": clean, "ready": bool(value.get("ready")), "free": free, "total": len(slots), "error": None}
    except Exception as exc:  # unreachable, auth failure, not a Selenium 4 grid...
        return {"grid": clean, "ready": False, "free": 0, "total": 0, "error": f"{type(exc).__name__}: {exc}"}


def _order(urls: list[str]) -> list[str]:
    """Grids sorted best-first: most free slots (minus sessions we're starting), then round-robin."""
    global _turn
    with ThreadPoolExecutor(max_workers=min(8, len(urls))) as pool:
        statuses = list(pool.map(grid_status, urls))
    with _lock:
        _turn += 1
        turn = _turn
        def key(i):
            st = statuses[i]
            free = st["free"] - _starting.get(urls[i], 0)
            return (0 if st["error"] is None else 1, -free, (i - turn) % len(urls))
        return [urls[i] for i in sorted(range(len(urls)), key=key)]


def _connect(grid_url: str) -> webdriver.Remote:
    options = webdriver.ChromeOptions()
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--window-size=1920,1080")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])

    clean_url, username, password = _prepare_grid_url(grid_url)
    if username:
        client_config = ClientConfig(remote_server_addr=clean_url, username=username, password=password)
        return webdriver.Remote(command_executor=clean_url, options=options, client_config=client_config)
    return webdriver.Remote(command_executor=clean_url, options=options)


def create_driver(grid_url=None) -> webdriver.Remote:
    """Create a Chrome Remote WebDriver (configured to avoid bot detection) on the least busy grid.

    grid_url: optional URL, comma-separated URLs or list; defaults to the SELENIUM_GRID_URL* env vars.
    The chosen grid's address (without credentials) is on driver.grid_url.
    """
    urls = grid_urls(grid_url)
    if not urls:
        raise GridNotConfigured(_NOT_CONFIGURED)
    order = urls if len(urls) == 1 else _order(urls)
    errors = []
    for url in order:
        with _lock:
            _starting[url] = _starting.get(url, 0) + 1
        try:
            driver = _connect(url)
            driver.grid_url = _label(url)
            return driver
        except Exception as exc:
            errors.append(f"{_label(url)}: {type(exc).__name__}: {str(exc).splitlines()[0] if str(exc) else ''}")
        finally:
            with _lock:
                _starting[url] -= 1
    raise RuntimeError("Could not start a browser on any Selenium Grid — " + "; ".join(errors))


if __name__ == "__main__":
    # `python3.13 .claude/skills/_selenium.py` — show the configured grids and their free slots.
    urls = grid_urls()
    if not urls:
        raise SystemExit(_NOT_CONFIGURED)
    for st in map(grid_status, urls):
        print(json.dumps(st))
