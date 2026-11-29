"""Download today's SIF NAVs from AMFI and append them to data/nav_history.csv.

Run locally:   python scripts/fetch_nav.py
Run in CI:     .github/workflows/update-nav.yml (every evening, IST)
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "py"))
from sif_analytics import COLUMNS, merge_history, parse_amfi  # noqa: E402

URL = "https://portal.amfiindia.com/spages/SIF_NAVAll.txt"
HIST = ROOT / "data" / "nav_history.csv"
LATEST = ROOT / "data" / "latest.json"


def main():
    resp = requests.get(URL, timeout=60, headers={"User-Agent": "Mozilla/5.0 (sif-monitor; +github)"})
    resp.raise_for_status()
    new = parse_amfi(resp.text)
    if new.empty:
        sys.exit("AMFI file parsed to zero rows - format may have changed.")

    old = pd.read_csv(HIST, dtype={"code": str}).fillna("") if HIST.exists() else pd.DataFrame(columns=COLUMNS)
    hist = merge_history(old, new)
    hist.to_csv(HIST, index=False)

    LATEST.write_text(json.dumps({
        "fetched_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "nav_date": new["date"].max(),
        "schemes_today": int(new["code"].nunique()),
        "history_rows": int(len(hist)),
        "source": URL,
    }, indent=1))
    print(f"{len(new)} rows for {new['date'].max()}; history now {len(hist)} rows")


if __name__ == "__main__":
    main()
