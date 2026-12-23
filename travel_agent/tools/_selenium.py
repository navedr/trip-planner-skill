"""Shared Selenium WebDriver factory for remote grid connections.

Grids come only from environment variables (no built-in default), so work can be spread over several:

    SELENIUM_GRID_URLS="https://user:pass@grid-a.example.com,https://user:pass@grid-b.example.com"
    SELENIUM_GRID_URL="https://user:pass@grid-a.example.com"      # single grid (still supported)
    SELENIUM_GRID_URL_2=..., SELENIUM_GRID_URL_WORK=...           # any SELENIUM_GRID_URL_<suffix>

All of them are combined (duplicates dropped). With one grid, create_driver() connects to it directly.
With several, it asks each grid's /status for free slots, picks the one with the most (counting
sessions this process is still starting there; ties broken at random so separate processes spread
out), and moves on to the next grid if a session can't be created. Threads calling create_driver()
at the same time are spread across grids that way. free_slots() totals the free slots, to size a
thread pool so no session has to queue.

Pass grid_url to target specific grids: a URL, a comma-separated list, or a list of URLs.

Several searches at once: run_parallel(fn, items) gives each item its own browser (fn(driver, item)),
as many at a time as the grids have free slots. Every browser create_driver() opens is closed when the
process exits; call install_cleanup() in a script's __main__ so a kill (timeout, Ctrl-C) closes them
too, instead of leaving grid slots held until the grid's session timeout.
"""

from __future__ import annotations

import atexit
import base64
import json
import os
import random
import re
import signal
import sys
import threading
import time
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
    # A named User-Agent: Cloudflare-fronted grids reject Python's default one (error 1010, HTTP 403).
    req = urllib.request.Request(clean.rstrip("/") + "/status", headers={"User-Agent": "trip-planner-grid-check/1.0"})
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
    """Grids sorted best-first: reachable, most free slots (minus sessions we're starting), then random.

    The random tie-break spreads separate processes (e.g. two scripts started at once) across equally
    free grids instead of all picking the first one.
    """
    with ThreadPoolExecutor(max_workers=min(8, len(urls))) as pool:
        statuses = list(pool.map(grid_status, urls))
    with _lock:
        def key(i):
            st = statuses[i]
            free = st["free"] - _starting.get(urls[i], 0)
            return (0 if st["error"] is None else 1, -free, random.random())
        return [urls[i] for i in sorted(range(len(urls)), key=key)]


def free_slots(grid_url=None) -> int:
    """Total free browser slots across the configured grids (0 if none answer)."""
    urls = grid_urls(grid_url)
    if not urls:
        return 0
    with ThreadPoolExecutor(max_workers=min(8, len(urls))) as pool:
        return sum(st["free"] for st in pool.map(grid_status, urls))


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


_open_drivers: set = set()  # browsers this process has open, closed on exit or kill


def _track(driver: webdriver.Remote) -> webdriver.Remote:
    """Register the driver and make its quit() unregister it (and never raise twice)."""
    quit_ = driver.quit

    def quit_and_forget():
        with _lock:
            _open_drivers.discard(driver)
        try:
            quit_()
        except Exception:
            pass

    driver.quit = quit_and_forget
    with _lock:
        _open_drivers.add(driver)
    return driver


def close_all_browsers(timeout: float = 10) -> None:
    """Quit every browser this process still has open, in parallel, waiting at most `timeout` seconds.

    The cap matters: when a grid is slow, a quit() can hang on its HTTP call, and a kill handler that
    waits on it would never exit. Unfinished quits are left to the grid's own session timeout.
    """
    with _lock:
        drivers = list(_open_drivers)
    threads = [threading.Thread(target=d.quit, daemon=True) for d in drivers]
    for t in threads:
        t.start()
    deadline = time.monotonic() + timeout
    for t in threads:
        t.join(max(0, deadline - time.monotonic()))


atexit.register(close_all_browsers)


def install_cleanup() -> None:
    """Close this process's browsers on SIGTERM / Ctrl-C too (call from a script's __main__)."""
    def handler(signum, _frame):
        close_all_browsers()
        sys.stdout.flush()
        os._exit(128 + signum)  # don't wait for worker threads stuck in a page load or sleep
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, handler)
        except ValueError:  # not the main thread
            pass


def page_text(driver) -> str:
    """The page's visible text, fast. Use this instead of driver.find_element("tag name", "body").text.

    element.text runs Selenium's getVisibleText atom, which walks every node in JavaScript; on heavy pages
    like Kayak results it takes minutes (and a Cloudflare-fronted grid cuts any command off at 120 s).
    The browser's own innerText returns the same text in well under a second.
    """
    return driver.execute_script("return document.body ? document.body.innerText : ''") or ""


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
            return _track(driver)
        except Exception as exc:
            errors.append(f"{_label(url)}: {type(exc).__name__}: {str(exc).splitlines()[0] if str(exc) else ''}")
        finally:
            with _lock:
                _starting[url] -= 1
    raise RuntimeError("Could not start a browser on any Selenium Grid — " + "; ".join(errors))


def run_parallel(fn, items, parallel=None, grid_url=None) -> list[dict]:
    """Run fn(driver, item) for each item, each with its own browser on the least busy grid.

    At most `parallel` at once (default: the grids' free slots, at least 1), so no session waits in a
    grid's queue. Returns one dict per item, in input order:
    {"item", "result", "error" (None or "Type: message"), "grid" (address the browser ran on)}.
    """
    items = list(items)

    def work(item):
        try:
            driver = create_driver(grid_url)
        except Exception as exc:
            return {"item": item, "result": None, "error": f"{type(exc).__name__}: {exc}", "grid": None}
        try:
            return {"item": item, "result": fn(driver, item), "error": None, "grid": driver.grid_url}
        except Exception as exc:
            return {"item": item, "result": None, "error": f"{type(exc).__name__}: {exc}", "grid": driver.grid_url}
        finally:
            driver.quit()

    workers = parallel or (free_slots(grid_url) if len(items) > 1 else 1)
    workers = max(1, min(len(items), workers))
    if workers == 1:
        return [work(i) for i in items]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(work, items))


if __name__ == "__main__":
    # `python3.13 .claude/skills/_selenium.py` — show the configured grids and their free slots.
    urls = grid_urls()
    if not urls:
        raise SystemExit(_NOT_CONFIGURED)
    for st in map(grid_status, urls):
        print(json.dumps(st))

