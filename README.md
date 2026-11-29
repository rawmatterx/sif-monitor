# SIF Monitor

A web app that tracks every **Specialised Investment Fund (SIF)** in India: live NAVs, return since the NFO issue price, daily moves, volatility, Sharpe ratio and drawdowns, an **Opus grade** (A+ to D) for quick quality screening, plus a research snapshot of risk vs return across all 38 strategies.

- **No server.** It's a static site, so it can be hosted free on GitHub Pages.
- **Python everywhere.** A GitHub Action runs `scripts/fetch_nav.py` every evening (IST) to pull AMFI's SIF NAV file and append it to `data/nav_history.csv`. The browser then runs the same `py/sif_analytics.py` with pandas through [Pyodide](https://pyodide.org).
- **History grows on its own.** Each day's NAVs are committed to the repo, so volatility, Sharpe and drawdowns get more meaningful over time. You can backfill older history by uploading AMFI NAV-history files on the page.

> This is a monitoring tool, not investment advice.

## Project layout

```
index.html                  the web app (Plotly charts + Pyodide)
py/sif_analytics.py         parsing + metrics (shared by the app and the fetch script)
scripts/fetch_nav.py        downloads https://portal.amfiindia.com/spages/SIF_NAVAll.txt
scripts/scrape_amfi.py      scrapes past NAVs from AMFI's NAV-history API, one date at a time
data/nav_history.csv        accumulated daily NAVs (date, code, scheme, plan, option, category, amc, nav)
data/latest.json            info about the last fetch
data/snapshot.json          research snapshot (26 Nov 2026): returns, AUM, volatility, Sharpe
tests/test_parser.py        parser and metric tests
.github/workflows/update-nav.yml   daily NAV fetch (Mon–Sat, 23:37 IST)
```

## Run it on your computer

```bash
git clone https://github.com/rawmatterx/sif-monitor.git
cd sif-monitor
pip install -r requirements.txt
python scripts/fetch_nav.py        # pulls today's SIF NAVs into data/
python scripts/scrape_amfi.py      # optional: backfill/repair all history since Oct 2025
python -m http.server 8000         # then open http://localhost:8000
```

Opening `index.html` directly with a double-click won't work, because the browser blocks it from loading the data files. Use the `http.server` command above.

Run the tests with:

```bash
python tests/test_parser.py
```

## Put it online (GitHub Pages)

1. Repo **Settings → Pages → Build and deployment**: Source **Deploy from a branch**, branch **main**, folder **/ (root)**.
2. The app goes live at `https://rawmatterx.github.io/sif-monitor/`.
3. GitHub Pages on a free account needs the repo to be **public**. With a private repo, run the app locally instead.

## Fill the NAV history

- **Now:** go to **Actions → Update SIF NAVs → Run workflow**. It fetches today's NAVs and commits them.
- **Every evening:** the workflow runs on its own from Monday to Saturday.
- **Gaps:** the workflow also runs `scrape_amfi.py --days 10`, so days a run missed are filled in the next evening.
- **Older history:** the repo already holds every NAV since the first SIFs launched (Oct 2025). To rebuild or repair it, run the scraper:

```bash
python scripts/scrape_amfi.py                                  # everything since 1 Oct 2025, skips stored dates
python scripts/scrape_amfi.py --start 2026-06-01 --end 2026-06-30
python scripts/scrape_amfi.py --days 5 --force                 # re-download recent dates
```

  It calls `https://www.amfiindia.com/api/sif-nav-history?query_type=all_for_date&from_date=YYYY-MM-DD` (the API behind AMFI's NAV-history page), which returns every SIF's NAV for that date. Weekends and holidays return nothing and are skipped. A full backfill makes about 300 requests and takes about 3 minutes.
- **Manual upload:** you can still upload AMFI NAV-history files or a `date,nav` CSV on the page and click **Download merged CSV**.

## Opus grade

Each fund with 60+ days of NAVs gets a 0-100 score and a letter grade, computed in `py/sif_analytics.py` (`add_grades`):

| Part | Metric | Weight |
|---|---|---|
| Risk-adjusted return | Sharpe ratio | 35% |
| Drawdown | max drawdown (smaller is better) | 25% |
| Consistency | share of calendar months with a gain | 20% |
| Return | annualised return since first NAV | 20% |

Each metric is turned into a percentile: half against funds of the same strategy, half against all SIFs (strategies with fewer than 3 graded funds use all SIFs only). Bands: A+ ≥ 80, A ≥ 65, B ≥ 45, C ≥ 30, D below. Under 6 months of history the grade is marked provisional (dashed badge); under 60 days it shows **New**. The grade is relative to other SIFs and is a screening aid, not advice.

## How the metrics are calculated

| Metric | Method |
|---|---|
| vs issue | latest NAV ÷ issue price − 1 (₹10 for most SIFs; ₹1,000 for funds such as Diviniti and Sapphire, inferred from the NAV) |
| 1D | latest NAV ÷ previous NAV in history − 1 |
| Tracked return | last ÷ first NAV in this app's history − 1 |
| Volatility | stdev of daily returns × √252 (needs 20+ NAVs) |
| Sharpe | (mean daily return × 252 − 5.3324%) ÷ volatility, using the RBI 91-day T-bill rate, same as SIFPrime |
| Max drawdown | worst fall from a running NAV peak |

The research snapshot comes from sifindia.com (returns, AUM; Direct plans) and SIFPrime (volatility, Sharpe), as of 26 Nov 2026.
