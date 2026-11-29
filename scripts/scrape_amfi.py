"""Scrape historical SIF NAVs from AMFI and merge them into data/nav_history.csv.

AMFI's NAV-history page (https://www.amfiindia.com/sif/latest-nav/nav-history) is backed by a
JSON API that returns every SIF's NAV for one date:

    https://www.amfiindia.com/api/sif-nav-history?query_type=all_for_date&from_date=YYYY-MM-DD

This script walks a date range one weekday at a time, skips dates already in the history,
and merges the rest. Weekends and market holidays come back empty and are skipped.

Examples:
    python scripts/scrape_amfi.py                    # full backfill since the first SIF launch
    python scripts/scrape_amfi.py --days 10          # last 10 days (fills gaps; used by the daily Action)
    python scripts/scrape_amfi.py --start 2026-06-01 --end 2026-06-30
    python scripts/scrape_amfi.py --days 5 --force   # re-download dates that are already stored
"""
import argparse
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "py"))
from sif_analytics import COLUMNS, merge_history, parse_amfi_api  # noqa: E402

API = "https://www.amfiindia.com/api/sif-nav-history"
HIST = ROOT / "data" / "nav_history.csv"
FIRST_SIF_DATE = date(2025, 10, 1)   # first SIF NFOs (qSIF, Altiva) allotted in Oct 2025
HEADERS = {"User-Agent": "Mozilla/5.0 (sif-monitor; +github)",
           "Referer": "https://www.amfiindia.com/sif/latest-nav/nav-history"}


def fetch_day(session, d, retries=3):
    """Return the raw JSON for one date, or None when AMFI has no NAVs for it."""
    for attempt in range(retries):
        try:
            r = session.get(API, params={"query_type": "all_for_date", "from_date": d.isoformat()},
                            headers=HEADERS, timeout=30)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            j = r.json()
            return j if j.get("data") else None
        except (requests.RequestException, ValueError) as e:
            if attempt == retries - 1:
                print(f"  {d}: giving up ({e})", file=sys.stderr)
                return None
            time.sleep(2 * (attempt + 1))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", type=date.fromisoformat, help="first date (YYYY-MM-DD)")
    ap.add_argument("--end", type=date.fromisoformat, default=date.today(), help="last date (default today)")
    ap.add_argument("--days", type=int, help="scrape only the last N days up to --end")
    ap.add_argument("--force", action="store_true", help="re-download dates already in the history")
    ap.add_argument("--delay", type=float, default=0.4, help="seconds between requests (be polite)")
    a = ap.parse_args(argv)

    start = a.end - timedelta(days=a.days - 1) if a.days else (a.start or FIRST_SIF_DATE)
    old = pd.read_csv(HIST, dtype={"code": str}).fillna("") if HIST.exists() else pd.DataFrame(columns=COLUMNS)
    have = set() if a.force else set(old["date"].astype(str))
    categories = {c: cat for c, cat in zip(old["code"], old["category"]) if cat}

    days = [start + timedelta(days=i) for i in range((a.end - start).days + 1)]
    todo = [d for d in days if d.weekday() < 5 and d.isoformat() not in have]
    print(f"Scraping {len(todo)} weekdays from {start} to {a.end} ({len(days) - len(todo)} skipped)")

    frames, empty = [], 0
    with requests.Session() as s:
        for i, d in enumerate(todo, 1):
            j = fetch_day(s, d)
            df = parse_amfi_api(j, categories) if j else None
            if df is None or df.empty:
                empty += 1
            else:
                frames.append(df)
                print(f"  {d}: {len(df)} NAVs")
            if i < len(todo):
                time.sleep(a.delay)

    if not frames:
        print(f"No new NAVs ({empty} dates had none).")
        return 0
    new = pd.concat(frames, ignore_index=True)
    hist = merge_history(old, new)
    hist.to_csv(HIST, index=False)
    print(f"Added {len(hist) - len(old)} rows from {len(frames)} dates "
          f"({empty} empty); history now {len(hist)} rows, "
          f"{hist['date'].min()} to {hist['date'].max()}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
