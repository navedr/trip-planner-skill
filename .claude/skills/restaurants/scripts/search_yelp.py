"""Search Yelp for restaurants using Selenium Grid.

Usage:
    python search_yelp.py --destination "Salt Lake City, UT" --cuisine "Indian" --sort rating
    python search_yelp.py --destination "Salt Lake City, UT" --family-friendly --sort rating

Connects through create_driver() in .claude/skills/_selenium.py, which picks the least busy grid from the SELENIUM_GRID_URL(S) env vars
"""

import argparse
import os
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from _selenium import install_cleanup, run_parallel  # noqa: E402


def build_yelp_url(destination, cuisine, sort, family_friendly, price):
    desc = "Restaurants"
    if cuisine:
        desc = f"{cuisine} Restaurants"

    params = {
        "find_desc": desc,
        "find_loc": destination,
        "sortby": sort,
    }

    url = f"https://www.yelp.com/search?{urllib.parse.urlencode(params)}"

    if family_friendly:
        url += "&attrs=GoodForKids"
    if price:
        url += f"&l={price}"

    return url


def scrape(driver, job):
    """One Yelp search. job = (cuisine, url). Returns (url, results, screenshot)."""
    cuisine, url = job
    driver.get(url)
    time.sleep(8)
    results = driver.execute_script("""
        const restaurants = [];
        const items = document.querySelectorAll(
            '[data-testid="serp-ia-card"], li[class*="border"], [class*="searchResult"]'
        );
        items.forEach((item, i) => {
            if (i < 15) {
                const text = item.innerText.trim();
                if (text.length > 30) {
                    restaurants.push(text.substring(0, 500));
                }
            }
        });
        if (restaurants.length === 0) {
            restaurants.push(document.body.innerText.substring(0, 4000));
        }
        return restaurants;
    """)
    shot = f"/tmp/yelp-{urllib.parse.quote((cuisine or 'all').replace(' ', '-'))}-{abs(hash(url)) % 10**6}.png"
    driver.save_screenshot(shot)
    return url, [f"(page title: {driver.title})"] + results, shot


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
    cuisines = args.cuisine or [None]
    jobs = [(c, build_yelp_url(args.destination, c, args.sort, args.family_friendly, args.price)) for c in cuisines]
    runs = run_parallel(scrape, jobs, parallel=args.parallel)
    _report(runs, lambda j: f"{j[0] or 'Restaurants'} in {args.destination}", "results")
    return runs


if __name__ == "__main__":
    install_cleanup()
    parser = argparse.ArgumentParser(description="Search Yelp for restaurants")
    parser.add_argument("--destination", required=True, help="City, State (e.g., 'Salt Lake City, UT')")
    parser.add_argument("--cuisine", nargs="+",
                        help="Cuisine type(s) (e.g., Indian Thai Peruvian); several run in parallel")
    parser.add_argument("--parallel", type=int, help="Max searches at once (default: free grid slots)")
    parser.add_argument("--sort", default="rating", choices=["rating", "review_count", "recommended"])
    parser.add_argument("--family-friendly", action="store_true", help="Filter for kid-friendly restaurants")
    parser.add_argument("--price", type=int, choices=[1, 2, 3, 4], help="Price level (1=$, 2=$$, 3=$$$, 4=$$$$)")
    args = parser.parse_args()
    search(args)
