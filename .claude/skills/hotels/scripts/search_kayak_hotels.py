"""Search Kayak for hotels using Selenium Grid.

Usage:
    python search_kayak_hotels.py \
        --city "Salt-Lake-City,Utah,United-States" \
        --checkin 2026-05-26 --checkout 2026-06-02 \
        --adults 2 --children 2,9 \
        --sort rank_a

Connects through create_driver() in .claude/skills/_selenium.py, which picks the least busy grid from the SELENIUM_GRID_URL(S) env vars
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from _selenium import install_cleanup, run_parallel  # noqa: E402

from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC


def build_kayak_hotel_url(city, city_id, checkin, checkout, adults, children, sort, map_view):
    city_part = city
    if city_id:
        city_part += f"-c{city_id}"
    url = f"https://www.kayak.com/hotels/{city_part}/{checkin}/{checkout}/{adults}adults"
    if children:
        ages = "-".join(str(a) for a in children)
        url += f"/{len(children)}children-{ages}"
    if map_view:
        url += ";map"
    url += f"?sort={sort}"
    return url


def scrape(driver, job):
    """One Kayak Hotels search. job = (checkin, checkout, url). Returns (url, results, screenshot)."""
    checkin, checkout, url = job
    driver.get(url)
    time.sleep(8)
    WebDriverWait(driver, 30).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, "[class*='resultInner'], [class*='FLpo']"))
    )
    results = driver.execute_script("""
        const hotels = [];
        const cards = document.querySelectorAll('[class*="resultInner"], [class*="FLpo"]');
        cards.forEach((card, i) => {
            if (i >= 10) return;
            hotels.push(card.innerText);
        });
        return hotels;
    """)
    shot = f"/tmp/kayak-hotels-{checkin}-{checkout}.png"
    driver.save_screenshot(shot)
    return url, results, shot


def _report(runs, label, noun):
    for run in runs:
        if len(runs) > 1:
            print(f"\n=== {label(run['item'])}  (grid {run['grid'] or '-'})")
        if run["error"]:
            print(f"  Error: {run['error']}")
            continue
        url, results, shot = run["result"]
        print(f"Search URL: {url}")
        print(f"\nFound {len(results)} {noun}:\n")
        for i, r in enumerate(results, 1):
            print(f"--- {noun.split()[-1].rstrip('s').capitalize()} {i} ---")
            print(r)
            print()
        print(f"Screenshot saved: {shot}")


def search(args):
    children = [int(a) for a in args.children.split(",")] if args.children else []
    ranges = [tuple(d.split(":", 1)) for d in args.dates] if args.dates else [(args.checkin, args.checkout)]
    jobs = [(ci, co, build_kayak_hotel_url(args.city, args.city_id, ci, co, args.adults, children,
                                           args.sort, args.map)) for ci, co in ranges]
    runs = run_parallel(scrape, jobs, parallel=args.parallel)
    _report(runs, lambda j: f"{args.city} {j[0]} to {j[1]}", "hotel results")
    return runs


if __name__ == "__main__":
    install_cleanup()
    parser = argparse.ArgumentParser(description="Search Kayak for hotels")
    parser.add_argument("--city", required=True, help="City (e.g., Salt-Lake-City,Utah,United-States)")
    parser.add_argument("--city-id", help="Kayak city ID (e.g., 31915)")
    parser.add_argument("--checkin", help="Check-in date (YYYY-MM-DD)")
    parser.add_argument("--checkout", help="Check-out date (YYYY-MM-DD)")
    parser.add_argument("--dates", nargs="+", metavar="CHECKIN:CHECKOUT",
                        help="Several stays to search in parallel, e.g. 2027-03-17:2027-03-24 2027-03-31:2027-04-07")
    parser.add_argument("--parallel", type=int, help="Max searches at once (default: free grid slots)")
    parser.add_argument("--adults", type=int, default=2, help="Number of adults")
    parser.add_argument("--children", help="Comma-separated children ages (e.g., 2,9)")
    parser.add_argument("--sort", default="rank_a", help="Sort: rank_a, price_a, review_a")
    parser.add_argument("--map", action="store_true", help="Show map view")
    args = parser.parse_args()
    if not args.dates and not (args.checkin and args.checkout):
        parser.error("give --checkin and --checkout, or --dates")
    search(args)
