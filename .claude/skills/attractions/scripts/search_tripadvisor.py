"""Search TripAdvisor for attractions using Selenium Grid.

Usage:
    python search_tripadvisor.py --destination "Salt Lake City" --interest "museums"

Connects through create_driver() in .claude/skills/_selenium.py, which picks the least busy grid from the SELENIUM_GRID_URL(S) env vars
"""

import argparse
import os
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from _selenium import install_cleanup, run_parallel  # noqa: E402

from selenium.webdriver.common.by import By


def scrape(driver, job):
    """One TripAdvisor search. job = (interest, url). Returns (url, results, screenshot)."""
    term, url = job
    driver.get(url)
    # Handle cookie consent
    time.sleep(3)
    try:
        driver.find_element(By.CSS_SELECTOR, "#onetrust-accept-btn-handler").click()
        time.sleep(1)
    except Exception:
        pass  # No cookie banner
    time.sleep(5)
    results = driver.execute_script("""
        const attractions = [];
        const cards = document.querySelectorAll('[data-test-target="attractions-list"] > div, .result-card, .search-results-list .result');
        cards.forEach((card, i) => {
            if (i >= 10) return;
            attractions.push(card.innerText);
        });
        if (attractions.length === 0) {
            const fallback = document.querySelectorAll('.search-results-list li, [class*="result"]');
            fallback.forEach((el, i) => {
                if (i >= 10) return;
                const text = el.innerText.trim();
                if (text.length > 20) attractions.push(text);
            });
        }
        return attractions;
    """)
    shot = f"/tmp/tripadvisor-attractions-{urllib.parse.quote((term or 'all').replace(' ', '-'))}.png"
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
    terms = args.interest or [None]
    jobs = []
    for t in terms:
        query = f"{args.destination} attractions" + (f" {t}" if t else "")
        jobs.append((t, f"https://www.tripadvisor.com/Search?q={urllib.parse.quote(query)}"))
    runs = run_parallel(scrape, jobs, parallel=args.parallel)
    _report(runs, lambda j: f"{args.destination} attractions {j[0] or ''}".strip(), "attraction results")
    return runs


if __name__ == "__main__":
    install_cleanup()
    parser = argparse.ArgumentParser(description="Search TripAdvisor for attractions")
    parser.add_argument("--destination", required=True, help="City/destination")
    parser.add_argument("--interest", nargs="+", help="Interest(s) (e.g., museums nature); several run in parallel")
    parser.add_argument("--parallel", type=int, help="Max searches at once (default: free grid slots)")
    args = parser.parse_args()
    search(args)
