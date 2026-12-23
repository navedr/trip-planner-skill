"""Search Kayak for flights using Selenium Grid.

Usage:
    python search_kayak.py --origin SEA --dest SLC \
        --depart 2026-05-26 --return-date 2026-06-02 \
        --adults 2 --children 2,9 \
        --nonstop --sort bestflight_a

    # Several date ranges at once, run in parallel across the grids (one browser per free slot):
    python search_kayak.py --origin SEA --dest KOA --adults 2 --children 10,3 --nonstop \
        --dates 2027-03-17:2027-03-24 2027-03-24:2027-03-31 2027-03-31:2027-04-07

Connects through create_driver() in .claude/skills/_selenium.py, which picks the least busy grid from the SELENIUM_GRID_URL(S) env vars
"""

import argparse
import os
import re
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from _selenium import grid_urls, install_cleanup, page_text, run_parallel  # noqa: E402


_TIME_RE = re.compile(r'^\d+:\d+\s*(am|pm)\s*[–\-]\s*\d+:\d+\s*(am|pm)', re.I)
_NAME_LINE_RE = re.compile(r'^[A-Za-z][A-Za-z &\.\-]{2,49}$')  # text-only line, no digits/$
_PRICE_PP_RE = re.compile(r'\$([0-9,]+)\s*/\s*person', re.I)
_PRICE_TOTAL_RE = re.compile(r'\$([0-9,]+)\s*total', re.I)
_PRICE_BARE_RE = re.compile(r'^\s*\$([0-9,]+)\s*$', re.M)
_STOPS_RE = re.compile(r'(nonstop|\d+\s*stop)', re.I)
_DURATION_RE = re.compile(r'(\d+h\s*\d*m?)', re.I)


def build_kayak_url(origin, dest, depart, return_date, adults, children, nonstop, sort, depart_after=None):
    url = f"https://www.kayak.com/flights/{origin}-{dest}/{depart}"
    if return_date:
        url += f"/{return_date}"
    url += f"/{adults}adults"
    if children:
        ages = "-".join(str(a) for a in children)
        url += f"/children-{ages}"
    params = [f"sort={sort}"]
    fs_filters = []
    if nonstop:
        fs_filters.append("stops%3D0")
    if depart_after:
        # depart_after is "HH:MM" or "HHMM" — e.g. "12:00" or "1200"
        hhmm = depart_after.replace(":", "")
        # Format: takeoff=OUT_START,OUT_END@RET_START__RET_START,RET_END
        # 2359 = rest of day; @0000__0000,2359 = no return filter
        fs_filters.append(f"takeoff%3D{hhmm}%2C2359%400000__0000%2C2359")
    if fs_filters:
        params.append("fs=" + "%3B".join(fs_filters))
    url += "?" + "&".join(params)
    return url


def _depart_hour(times_str):
    """Return departure hour as float (24h) from '1:30 pm – 9:30 pm', or -1 on failure."""
    m = re.match(r'^(\d+):(\d+)\s*(am|pm)', times_str.strip(), re.I)
    if not m:
        return -1
    h, mi, period = int(m.group(1)), int(m.group(2)), m.group(3).lower()
    if period == 'pm' and h != 12:
        h += 12
    elif period == 'am' and h == 12:
        h = 0
    return h + mi / 60


def parse_flights(body_text, max_results=15, depart_after=None):
    """Extract flight records from Kayak body text using regex.

    depart_after: "HH:MM" string (24h) — skip flights departing before this time.
    """
    min_hour = -1
    if depart_after:
        parts = depart_after.replace(":", "")
        min_hour = int(parts[:2]) + int(parts[2:]) / 60

    lines = body_text.split('\n')
    flights = []
    seen = set()

    for i, line in enumerate(lines):
        stripped = line.strip()
        if not _TIME_RE.match(stripped):
            continue
        if stripped in seen:
            continue
        seen.add(stripped)

        block = '\n'.join(lines[i:i + 20])

        flight = {"times": stripped}

        # Airline is the first text-only line after the time line (works for any carrier)
        for j in range(1, 5):
            if i + j >= len(lines):
                break
            candidate = lines[i + j].strip()
            if candidate and _NAME_LINE_RE.match(candidate):
                flight["airline"] = candidate
                break

        m = _STOPS_RE.search(block)
        if m:
            flight["stops"] = m.group(1)

        m = _DURATION_RE.search(block)
        if m:
            flight["duration"] = m.group(1)

        m = _PRICE_PP_RE.search(block)
        if m:
            flight["price_per_person"] = "$" + m.group(1)

        m = _PRICE_TOTAL_RE.search(block)
        if m:
            flight["price_total"] = "$" + m.group(1)

        if "price_per_person" not in flight and "price_total" not in flight:
            # One traveler: Kayak shows a bare "$501" line, with no "/ person" or "total".
            m = _PRICE_BARE_RE.search(block)
            if m:
                flight["price_per_person"] = flight["price_total"] = "$" + m.group(1)

        if "price_per_person" in flight or "price_total" in flight:
            if min_hour < 0 or _depart_hour(stripped) >= min_hour:
                flights.append(flight)

        if len(flights) >= max_results:
            break

    return flights


def _wait_for_prices(driver, depart_after, log):
    """Wait for Kayak's results, then poll until the prices stop changing; return the page text."""
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.support.ui import WebDriverWait

    time.sleep(15)
    # Wait for Kayak's loading spinner to disappear
    try:
        WebDriverWait(driver, 30).until_not(
            EC.presence_of_element_located((By.CSS_SELECTOR, "[class*='loading'], [class*='spinner'], [class*='progress']"))
        )
    except Exception:
        pass

    # Poll until price data is stable — Kayak lazy-loads prices after spinner clears.
    # Compare both count and price fingerprint across consecutive reads; stop when
    # both are identical for two reads in a row or 60s hard timeout.
    deadline = time.time() + 60
    prev_sig = None
    body_text = ""
    while time.time() < deadline:
        body_text = page_text(driver)
        cur = parse_flights(body_text, depart_after=depart_after)
        sig = (len(cur), tuple(f.get("price_total") or f.get("price_per_person", "") for f in cur))
        if sig[0] > 0 and sig == prev_sig:
            log(f"  Prices stable at {sig[0]} results.")
            break
        log(f"  Waiting for prices... ({sig[0]} so far)")
        prev_sig = sig
        time.sleep(3)
    return body_text


def scrape(driver, job, depart_after=None):
    """One Kayak search in an open browser. job = (depart, return, url). Returns (flights, log lines)."""
    lines = []
    url = job[2]
    lines.append(f"Navigating to: {url}  [grid {getattr(driver, 'grid_url', '?')}]")
    driver.get(url)
    lines.append("Waiting for results to load...")
    body_text = _wait_for_prices(driver, depart_after, lines.append)
    return parse_flights(body_text, depart_after=depart_after), lines


def _print_table(flights):
    print(f"{'#':<4} {'Times':<30} {'Airline':<22} {'Stops':<12} {'Duration':<12} {'$/person':<12} {'Total'}")
    print("-" * 105)
    for i, f in enumerate(flights, 1):
        print(
            f"{i:<4} {f.get('times',''):<30} {f.get('airline','?'):<22} "
            f"{f.get('stops','?'):<12} {f.get('duration','?'):<12} "
            f"{f.get('price_per_person','?'):<12} {f.get('price_total','?')}"
        )


def search(args):
    children = [int(a) for a in args.children.split(",")] if args.children else []
    # One search per date range: --dates DEPART[:RETURN] ... or the single --depart/--return-date.
    ranges = [tuple((d.split(":", 1) + [None])[:2]) for d in args.dates] if args.dates else \
        [(args.depart, args.return_date)]
    jobs = [
        (dep, ret, build_kayak_url(args.origin, args.dest, dep, ret, args.adults, children,
                                   args.nonstop, args.sort, depart_after=args.depart_after))
        for dep, ret in ranges
    ]
    if len(jobs) > 1:
        print(f"Running {len(jobs)} searches across {len(grid_urls())} grid(s), "
              f"{args.parallel or 'one per free slot'} at a time...", flush=True)

    runs = run_parallel(lambda d, j: scrape(d, j, args.depart_after), jobs, parallel=args.parallel)
    cheapest = {}
    for run in runs:
        dep, ret, url = run["item"]
        if len(jobs) > 1:
            print(f"\n=== {args.origin}-{args.dest} {dep}{' to ' + ret if ret else ''}  (grid {run['grid'] or '-'})")
        if run["error"]:
            print(f"  Error: {run['error']}")
            continue
        flights, _lines = run["result"]
        print(f"\nFound {len(flights)} flight results:\n")
        _print_table(flights)
        print(f"\nSearch URL: {url}")
        prices = [int(f["price_per_person"].strip("$").replace(",", "")) for f in flights if f.get("price_per_person")]
        cheapest[(dep, ret)] = min(prices) if prices else None

    if len(jobs) > 1:
        print("\nCheapest per date range:")
        for (dep, ret), price in cheapest.items():
            print(f"  {dep}{' to ' + ret if ret else ''}: {'$' + format(price, ',') + '/person' if price else 'no prices'}")
    return runs


if __name__ == "__main__":
    install_cleanup()
    parser = argparse.ArgumentParser(description="Search Kayak for flights")
    parser.add_argument("--origin", required=True, help="Origin airport code (e.g., SEA)")
    parser.add_argument("--dest", required=True, help="Destination airport code (e.g., SLC)")
    parser.add_argument("--depart", help="Departure date (YYYY-MM-DD)")
    parser.add_argument("--return-date", help="Return date (YYYY-MM-DD), omit for one-way")
    parser.add_argument("--dates", nargs="+", metavar="DEPART[:RETURN]",
                        help="Several date ranges to search in parallel, e.g. 2027-03-17:2027-03-24 2027-03-24:2027-03-31")
    parser.add_argument("--parallel", type=int, help="Max searches at once (default: free grid slots)")
    parser.add_argument("--adults", type=int, default=1, help="Number of adults")
    parser.add_argument("--children", help="Comma-separated children ages (e.g., 2,9)")
    parser.add_argument("--nonstop", action="store_true", help="Nonstop flights only")
    parser.add_argument("--sort", default="bestflight_a", help="Sort order")
    parser.add_argument("--depart-after", help="Earliest departure time HH:MM (e.g. 12:00)")
    args = parser.parse_args()
    if not args.dates and not args.depart:
        parser.error("give --depart (with optional --return-date) or --dates")
    search(args)
