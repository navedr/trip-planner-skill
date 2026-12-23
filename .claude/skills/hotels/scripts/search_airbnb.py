"""Search Airbnb for vacation rentals using Selenium Grid.

Usage:
    python search_airbnb.py \
        --neighborhood "Sugar-House" --city "Salt-Lake-City" --state "UT" \
        --checkin 2026-05-26 --checkout 2026-06-02 \
        --adults 2 --children 2 --children-ages 2,9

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


def build_airbnb_url(neighborhood, city, state, checkin, checkout, adults, children, children_ages):
    location = f"{neighborhood}--{city}--{state}"
    url = f"https://www.airbnb.com/s/{location}/homes?checkin={checkin}&checkout={checkout}&adults={adults}"
    if children:
        url += f"&children={children}"
    if children_ages:
        ages_encoded = "%2C".join(str(a) for a in children_ages)
        url += f"&children_ages={ages_encoded}"
    url += "&flexible_cancellation=true"
    return url


def scrape(driver, job):
    """One Airbnb search. job = (neighborhood, checkin, checkout, url). Returns (url, results, screenshot)."""
    neighborhood, checkin, checkout, url = job
    driver.get(url)
    time.sleep(8)
    WebDriverWait(driver, 30).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, "[itemprop='itemListElement'], [data-testid='card-container']"))
    )
    results = driver.execute_script("""
        const listings = [];
        const cards = document.querySelectorAll('[itemprop="itemListElement"], [data-testid="card-container"]');
        cards.forEach((card, i) => {
            if (i >= 10) return;
            listings.push(card.innerText);
        });
        return listings;
    """)
    shot = f"/tmp/airbnb-{neighborhood}-{checkin}.png"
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
    children_ages = [int(a) for a in args.children_ages.split(",")] if args.children_ages else []
    ranges = [tuple(d.split(":", 1)) for d in args.dates] if args.dates else [(args.checkin, args.checkout)]
    # Every neighborhood × every date range, each in its own browser.
    jobs = [(n, ci, co, build_airbnb_url(n, args.city, args.state, ci, co, args.adults, args.children,
                                         children_ages))
            for n in args.neighborhood for ci, co in ranges]
    runs = run_parallel(scrape, jobs, parallel=args.parallel)
    _report(runs, lambda j: f"{j[0]}, {args.city} {j[1]} to {j[2]}", "Airbnb listings")
    return runs


if __name__ == "__main__":
    install_cleanup()
    parser = argparse.ArgumentParser(description="Search Airbnb for vacation rentals")
    parser.add_argument("--neighborhood", required=True, nargs="+",
                        help="Neighborhood(s) (e.g., Sugar-House Downtown); several run in parallel")
    parser.add_argument("--city", required=True, help="City (e.g., Salt-Lake-City)")
    parser.add_argument("--state", required=True, help="State/Country (e.g., UT)")
    parser.add_argument("--checkin", help="Check-in date (YYYY-MM-DD)")
    parser.add_argument("--checkout", help="Check-out date (YYYY-MM-DD)")
    parser.add_argument("--dates", nargs="+", metavar="CHECKIN:CHECKOUT",
                        help="Several stays to search in parallel, e.g. 2027-03-17:2027-03-24 2027-03-31:2027-04-07")
    parser.add_argument("--parallel", type=int, help="Max searches at once (default: free grid slots)")
    parser.add_argument("--adults", type=int, default=2, help="Number of adults")
    parser.add_argument("--children", type=int, default=0, help="Number of children")
    parser.add_argument("--children-ages", help="Comma-separated children ages (e.g., 2,9)")
    args = parser.parse_args()
    if not args.dates and not (args.checkin and args.checkout):
        parser.error("give --checkin and --checkout, or --dates")
    search(args)
