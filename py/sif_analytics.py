"""SIF analytics: parse AMFI NAV files and compute risk/return metrics.

Used in two places:
  * scripts/fetch_nav.py  (GitHub Actions, plain CPython)
  * index.html            (in the browser, via Pyodide)
"""
import io
import json
import math
import re
from datetime import datetime

import numpy as np
import pandas as pd

RF = 0.053324            # RBI 91-day T-bill, same risk-free rate SIFPrime uses
ISSUE_PRICES = (10.0, 1000.0)  # SIF NFOs are issued at Rs 10 (most) or Rs 1,000 (e.g. Diviniti, Sapphire)


def issue_price(nav):
    """Pick the face value whose ratio to the NAV is closest to 1."""
    return min(ISSUE_PRICES, key=lambda p: abs(math.log(nav / p)))
MIN_OBS_FOR_RISK = 20    # need ~1 month of daily NAVs before vol/Sharpe mean anything
COLUMNS = ["date", "code", "scheme", "plan", "option", "category", "amc", "nav"]

DATE_FORMATS = ["%d-%b-%Y", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d %b %Y", "%d-%B-%Y"]


# ---------------------------------------------------------------- parsing
def parse_date(s):
    s = str(s).strip()
    for f in DATE_FORMATS:
        try:
            return datetime.strptime(s, f)
        except ValueError:
            pass
    return None


def to_float(s):
    try:
        v = float(str(s).replace(",", "").strip())
        return v if math.isfinite(v) else None
    except ValueError:
        return None


def category_from_section(line):
    """'Open Ended Schemes(Equity Oriented ... - Equity Ex-Top 100 Long-Short Fund)' -> 'Equity Ex-Top 100'"""
    low = line.lower()
    # Classify on the fund type after " - ", so "Hybrid Investment Strategies - Active Asset
    # Allocator Long-Short Fund" is an Asset Allocator, not a Hybrid Long-Short.
    if " - " in low:
        low = low.split(" - ", 1)[1]
    return category_from_name(low)


def category_from_name(name):
    """Guess the SIF strategy from a scheme or section name ('Altiva Equity Ex- Top 100 ...')."""
    low = str(name).lower()
    if re.search(r"ex-?\s*top", low):
        return "Equity Ex-Top 100"
    if "asset allocator" in low:
        return "Active Asset Allocator"
    if "hybrid" in low:
        return "Hybrid Long-Short"
    if "sector rotation" in low:
        return "Sector Rotation"
    if "sectoral debt" in low:
        return "Sectoral Debt Long-Short"
    if "debt" in low:
        return "Debt Long-Short"
    if "equity" in low:
        return "Equity Long-Short"
    return None


HEADER_KEYS = {
    "code": ["scheme code"],
    "scheme": ["scheme name"],
    "plan": ["plan"],
    "option": ["option"],
    "nav": ["net asset value", "nav"],
    "date": ["date"],
}


def header_index(parts):
    low = [p.strip().lower() for p in parts]
    idx = {}
    for key, names in HEADER_KEYS.items():
        for i, p in enumerate(low):
            if p in names:
                idx[key] = i
                break
    return idx if {"scheme", "nav", "date"} <= set(idx) else None


def _heuristic_row(parts):
    """Fallback for files without a header (e.g. a simple 'date,nav' CSV)."""
    di = next((i for i, p in enumerate(parts) if parse_date(p)), None)
    if di is None:
        return None
    ni = next((i for i, p in enumerate(parts)
               if i != di and re.search(r"[A-Za-z]{3,}", p)
               and not re.match(r"^(INF|SIF-?\d)", p.upper())), None)
    nav = None
    for i in range((ni + 1) if ni is not None else 0, len(parts)):
        if i != di:
            v = to_float(parts[i])
            if v is not None and v > 0:
                nav = v
                break
    if nav is None:
        return None
    name = parts[ni] if ni is not None else "Uploaded series"
    return {"code": name, "scheme": name, "plan": "", "option": "", "nav": nav,
            "date": parse_date(parts[di])}


def parse_amfi(text):
    """Parse AMFI SIF NAV text (latest or history) into a tidy DataFrame."""
    rows, idx, category, amc = [], None, None, None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        sep = ";" if ";" in line else ("\t" if "\t" in line else ("," if "," in line else None))
        if sep is None:                      # section or AMC heading
            cat = category_from_section(line) if "(" in line else None
            if cat:
                category = cat
            else:
                amc = line
            continue
        parts = [p.strip().strip('"') for p in line.split(sep)]
        h = header_index(parts)
        if h:
            idx = h
            continue
        if idx:
            try:
                nav = to_float(parts[idx["nav"]])
                d = parse_date(parts[idx["date"]])
            except IndexError:
                continue
            if nav is None or nav <= 0 or d is None:
                continue
            row = {"code": parts[idx["code"]] if "code" in idx else parts[idx["scheme"]],
                   "scheme": parts[idx["scheme"]],
                   "plan": parts[idx["plan"]] if "plan" in idx else "",
                   "option": parts[idx["option"]] if "option" in idx else "",
                   "nav": nav, "date": d}
        else:
            row = _heuristic_row(parts)
            if row is None:
                continue
        row["category"] = category or ""
        row["amc"] = amc or ""
        rows.append(row)
    df = pd.DataFrame(rows, columns=COLUMNS)
    if df.empty:
        return df
    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    df["option"] = df["option"].map(normalize_option)
    return df


def normalize_option(o):
    return "Growth" if str(o).lower() == "growth" else str(o).upper()


def parse_amfi_api(payload, categories=None):
    """Parse AMFI's SIF NAV-history JSON (www.amfiindia.com/api/sif-nav-history,
    query_type=all_for_date) into the same tidy DataFrame as parse_amfi.

    The API has no strategy field, so `categories` (scheme code -> category, e.g. from
    existing history) is used first and the scheme name is the fallback."""
    categories = categories or {}
    rows = []
    for amc in payload.get("data") or []:
        for scheme in amc.get("schemes") or []:
            for n in scheme.get("navs") or []:
                nav = to_float(n.get("hNAV_Amt"))
                d = str(n.get("hNAV_Date") or "")[:10]
                code = n.get("SD_ID")
                if not code or nav is None or nav <= 0 or not parse_date(d):
                    continue
                name = scheme.get("schemeName") or n.get("NAV_Name") or code
                rows.append({"date": d, "code": code, "scheme": name,
                             "plan": n.get("Plan") or "", "option": normalize_option(n.get("Option") or ""),
                             "category": categories.get(code) or category_from_name(name) or "",
                             "amc": amc.get("mfName") or "", "nav": nav})
    return pd.DataFrame(rows, columns=COLUMNS)


def merge_history(old, new):
    parts = [d for d in (old, new) if not d.empty]
    if not parts:
        return pd.DataFrame(columns=COLUMNS)
    df = pd.concat(parts, ignore_index=True)
    df = df.drop_duplicates(["code", "date"], keep="last")
    return df.sort_values(["code", "date"]).reset_index(drop=True)


# ---------------------------------------------------------------- metrics
def series_metrics(s):
    s = s.sort_index()
    r = s.pct_change().dropna()
    days = int((s.index[-1] - s.index[0]).days)
    total = s.iloc[-1] / s.iloc[0] - 1 if len(s) > 1 else None
    enough = len(r) >= MIN_OBS_FOR_RISK
    vol = float(r.std(ddof=1) * np.sqrt(252)) if enough else None
    ann = float(r.mean() * 252) if enough else None
    dd = s / s.cummax() - 1
    return {
        "from": s.index[0].strftime("%Y-%m-%d"), "to": s.index[-1].strftime("%Y-%m-%d"),
        "obs": int(len(s)), "days": days,
        "ret": None if total is None else float(total),
        "cagr": float((1 + total) ** (365 / days) - 1) if total is not None and days >= 365 else None,
        "vol": vol, "sharpe": (ann - RF) / vol if vol else None,
        "mdd": float(dd.min()) if len(s) > 1 else None,
        "cur_dd": float(dd.iloc[-1]) if len(s) > 1 else None,
        "chg_1d": float(s.iloc[-1] / s.iloc[-2] - 1) if len(s) > 1 else None,
        "ann_ret": float((1 + total) ** (365 / days) - 1) if total is not None and days >= GRADE_MIN_DAYS else None,
        "pos_months": _positive_month_share(s),
        **{f"r_{k}": _window_return(s, n) for k, n in WINDOWS.items()},
    }


WINDOWS = {"1m": 30, "3m": 91, "6m": 182, "1y": 365}


def _window_return(s, days):
    """Return over the last `days` calendar days, using the last NAV on or before the start."""
    start = s.index[-1] - pd.Timedelta(days=days)
    if s.index[0] > start:
        return None
    base = s[s.index <= start].iloc[-1]
    return float(s.iloc[-1] / base - 1)


def _positive_month_share(s):
    """Share of calendar months (first partial month excluded) with a positive NAV change."""
    try:
        m = s.resample("ME").last()          # pandas >= 2.2
    except ValueError:
        m = s.resample("M").last()
    r = m.pct_change(fill_method=None).dropna()
    return float((r > 0).mean()) if len(r) >= 2 else None


# ---------------------------------------------------------------- Opus grade
GRADE_MIN_DAYS = 60
GRADE_FIRM_DAYS = 180      # under ~6 months the grade is shown as provisional
GRADE_WEIGHTS = {"sharpe": 0.35, "mdd": 0.25, "pos_months": 0.20, "ann_ret": 0.20}
GRADE_BANDS = [(80, "A+"), (65, "A"), (45, "B"), (30, "C"), (0, "D")]


def add_grades(rows):
    """Opus grade: a 0-100 score from four history-based metrics, each ranked as a percentile
    half within the fund's strategy and half across all SIFs, then weighted and banded
    into A+ / A / B / C / D. Funds with under GRADE_MIN_DAYS of NAVs are graded "New".

    It is relative: it says how a fund compares with the other SIFs, not that it is good or bad
    in absolute terms."""
    df = pd.DataFrame(rows)
    if df.empty:
        return rows
    ok = (df["days"] >= GRADE_MIN_DAYS) & df[list(GRADE_WEIGHTS)].notna().all(axis=1)
    g = df[ok].copy()
    subs = {}
    for k in GRADE_WEIGHTS:          # higher is better for all four (mdd is negative: -3% beats -10%)
        uni = g[k].rank(pct=True)
        cat = g.groupby("category")[k].rank(pct=True)
        n_cat = g.groupby("category")[k].transform("count")
        subs[k] = (100 * ((uni + cat) / 2).where(n_cat >= 3, uni)).round(0)
    score = sum(subs[k] * w for k, w in GRADE_WEIGHTS.items())
    for i, r in enumerate(rows):
        if ok.iloc[i]:
            sc = float(score.loc[i])
            r["grade_score"] = round(sc)
            r["grade"] = next(b for lim, b in GRADE_BANDS if sc >= lim)
            r["grade_parts"] = {k: int(subs[k].loc[i]) for k in GRADE_WEIGHTS}
            r["grade_provisional"] = bool(r["days"] < GRADE_FIRM_DAYS)
        else:
            r["grade_score"], r["grade"], r["grade_parts"], r["grade_provisional"] = None, "New", None, True
    return rows


def summarize(df):
    """One row per scheme option: latest NAV, return vs issue price, tracked-period metrics."""
    out = []
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"])
    for code, g in df.groupby("code"):
        g = g.sort_values("date")
        s = g.set_index("date")["nav"]
        last = g.iloc[-1]
        m = series_metrics(s)
        out.append({"code": code, "scheme": last["scheme"], "plan": last["plan"],
                    "option": last["option"], "category": last["category"], "amc": last["amc"],
                    "nav": float(last["nav"]), "nav_date": m["to"],
                    "issue": issue_price(float(last["nav"])),
                    "vs_issue": float(last["nav"] / issue_price(float(last["nav"])) - 1), **m})
    return add_grades(out)


# ---------------------------------------------------------------- browser API (Pyodide)
STATE = {"hist": pd.DataFrame(columns=COLUMNS)}


def load_history_csv(csv_text):
    df = pd.read_csv(io.StringIO(csv_text), dtype={"code": str})
    STATE["hist"] = df.fillna("")
    return json.dumps({"rows": int(len(df)), "schemes": int(df["code"].nunique()) if len(df) else 0,
                       "last_date": str(df["date"].max()) if len(df) else None})


def add_upload(text):
    new = parse_amfi(text)
    if new.empty:
        raise ValueError("No NAV rows found. Expected AMFI SIF NAV text or a CSV with date and NAV columns.")
    before = len(STATE["hist"])
    STATE["hist"] = merge_history(STATE["hist"], new)
    return json.dumps({"parsed": int(len(new)), "added": int(len(STATE["hist"]) - before)})


def summary_json():
    if STATE["hist"].empty:
        return json.dumps([])
    return json.dumps(summarize(STATE["hist"]))


def series_json(code):
    g = STATE["hist"][STATE["hist"]["code"] == code].copy()
    g["date"] = pd.to_datetime(g["date"])
    s = g.sort_values("date").set_index("date")["nav"].astype(float)
    dd = s / s.cummax() - 1
    return json.dumps({"dates": [d.strftime("%Y-%m-%d") for d in s.index],
                       "nav": s.round(4).tolist(), "dd": (dd * 100).round(3).tolist()})


def sparks_json(points=90):
    """Last `points` NAVs per scheme, rebased to the first point, for list sparklines."""
    h = STATE["hist"]
    if h.empty:
        return json.dumps({})
    h = h.sort_values("date")
    out = {}
    for code, g in h.groupby("code"):
        v = g["nav"].astype(float).to_numpy()[-points:]
        out[code] = np.round(v / v[0], 5).tolist()
    return json.dumps(out)


def history_csv():
    return STATE["hist"].to_csv(index=False)


def analyze_snapshot(js, asof="2026-11-26", mature_days=180):
    df = pd.DataFrame(json.loads(js))
    df["days"] = (pd.Timestamp(asof) - pd.to_datetime(df["start"])).dt.days
    df["provisional"] = df["days"] < mature_days
    mature = df[~df["provisional"]]
    df["rank_cat"] = mature.groupby("cat")["sharpe"].rank(ascending=False, method="min")
    df["cat_size"] = df["cat"].map(mature.groupby("cat").size()).fillna(0).astype(int)
    cats = [{"cat": c, "n": int(len(g)), "med_si": float(g["si"].median()),
             "med_vol": None if g["vol"].isna().all() else float(g["vol"].median())}
            for c, g in df.groupby("cat", sort=False)]
    best = mature.sort_values("sharpe", ascending=False).iloc[0]
    worst = df.sort_values("si").iloc[0]
    kpis = {"n": int(len(df)), "n_mature": int(len(mature)), "aum": float(df["aum"].sum()),
            "med_si": float(df["si"].median()), "best_name": best["name"],
            "best_sharpe": float(best["sharpe"]), "worst_name": worst["name"],
            "worst_si": float(worst["si"])}
    return json.dumps({"rows": json.loads(df.to_json(orient="records")), "cats": cats, "kpis": kpis})
