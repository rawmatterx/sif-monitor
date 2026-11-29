"""Run with:  python tests/test_parser.py   (or pytest)"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "py"))
import sif_analytics as sa  # noqa: E402

SAMPLE = """Scheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;Scheme Name;Plan;Option;Net Asset Value;Date

Open Ended Schemes(Equity Oriented Investment Strategies - Equity Ex-Top 100 Long-Short Fund)

Altiva SIF

SIF-120;INF754K30094;-;Altiva Equity Ex- Top 100 Long - Short Fund;Direct Plan;Growth;10.7987;27-Nov-2026
SIF-121;INF754K30102;INF754K30110;Altiva Equity Ex- Top 100 Long - Short Fund;Direct Plan;IDCW;10.7989;27-Nov-2026

Apex SIF

SIF-155;INF209K30073;-;Apex Equity Ex-Top 100 Long-short Fund;Direct Plan;GROWTH;10.19;27-Nov-2026
SIF-156;INF209K30081;-;Apex Equity Ex-Top 100 Long-short Fund;Regular Plan;GROWTH;N.A.;27-Nov-2026
"""


def test_parse_latest():
    df = sa.parse_amfi(SAMPLE)
    assert len(df) == 3, df
    r = df.iloc[0]
    assert r.code == "SIF-120" and r.plan == "Direct Plan" and r.option == "Growth"
    assert r.category == "Equity Ex-Top 100" and r.amc == "Altiva SIF"
    assert r.nav == 10.7987 and r.date == "2026-11-27"
    assert df.iloc[2].option == "Growth" and df.iloc[2].amc == "Apex SIF"


def test_history_and_metrics():
    a = sa.parse_amfi(SAMPLE)
    b = sa.parse_amfi(SAMPLE.replace("27-Nov-2026", "28-Nov-2026").replace("10.7987", "10.9"))
    hist = sa.merge_history(a, b)
    assert len(hist) == 6
    sa.STATE["hist"] = hist
    summ = {s["code"]: s for s in json.loads(sa.summary_json())}
    s = summ["SIF-120"]
    assert abs(s["chg_1d"] - (10.9 / 10.7987 - 1)) < 1e-9
    assert abs(s["vs_issue"] - 0.09) < 1e-9
    assert s["vol"] is None  # not enough observations yet
    ser = json.loads(sa.series_json("SIF-120"))
    assert ser["nav"] == [10.7987, 10.9]


def test_simple_csv_upload():
    sa.STATE["hist"] = sa.pd.DataFrame(columns=sa.COLUMNS)
    out = json.loads(sa.add_upload("date,nav\n2026-01-01,10\n2026-01-02,10.2\n2026-01-05,9.9"))
    assert out["parsed"] == 3


def test_categories():
    c = sa.category_from_section
    assert c("Interval Fund Schemes(Hybrid Investment Strategies - Active Asset Allocator Long-Short Fund)") == "Active Asset Allocator"
    assert c("Interval Fund Schemes(Hybrid Investment Strategies - Hybrid Long-Short Fund)") == "Hybrid Long-Short"
    assert c("Open Ended Schemes(Equity Oriented Investment Strategies - Sector Rotation Long-Short Fund)") == "Sector Rotation"
    assert c("Open Ended Schemes(Equity Oriented Investment Strategies - Equity Long-Short Fund)") == "Equity Long-Short"


def test_issue_price_1000():
    assert sa.issue_price(10.79) == 10.0
    assert sa.issue_price(934.85) == 1000.0
    sa.STATE["hist"] = sa.parse_amfi(SAMPLE.replace("10.7987", "934.8457"))
    s = {r["code"]: r for r in json.loads(sa.summary_json())}["SIF-120"]
    assert s["issue"] == 1000.0 and abs(s["vs_issue"] - (0.9348457 - 1)) < 1e-9


API_SAMPLE = {"data": [{"mfName": "Altiva SIF", "schemes": [{
    "schemeName": "Altiva Equity Ex- Top 100 Long - Short Fund", "navs": [
        {"SD_ID": "SIF-120", "hNAV_Amt": "10.7544", "hNAV_Date": "2026-11-20T00:00:00.000Z",
         "Plan": "Direct Plan", "Option": "Growth"},
        {"SD_ID": "SIF-122", "hNAV_Amt": "N.A.", "hNAV_Date": "2026-11-20T00:00:00.000Z",
         "Plan": "Regular Plan", "Option": "Growth Option"}]}]},
    {"mfName": "qsif SIF", "schemes": [{"schemeName": "qsif Active Asset Allocator Long-Short Fund", "navs": [
        {"SD_ID": "SIF-50", "hNAV_Amt": "12.5", "hNAV_Date": "2026-11-20T00:00:00.000Z",
         "Plan": "Direct Plan", "Option": "Growth Option"}]}]}]}


def test_parse_api():
    df = sa.parse_amfi_api(API_SAMPLE, {"SIF-50": "Active Asset Allocator"})
    assert len(df) == 2, df
    r = df.iloc[0]
    assert (r.date, r.code, r.nav, r.amc, r.option) == ("2026-11-20", "SIF-120", 10.7544, "Altiva SIF", "Growth")
    assert r.category == "Equity Ex-Top 100"
    assert df.iloc[1].category == "Active Asset Allocator" and df.iloc[1].option == "GROWTH OPTION"
    assert sa.parse_amfi_api({"message": "no data"}).empty


def test_opus_grade():
    import numpy as np
    import pandas as pd
    dates = pd.bdate_range("2026-01-01", periods=220)
    rows = []
    for i, (code, drift, noise) in enumerate([("S1", 6e-4, 2e-3), ("S2", 3e-4, 4e-3), ("S3", -2e-4, 6e-3), ("S4", 4e-4, 3e-3)]):
        rng = np.random.default_rng(i)
        nav = 10 * np.cumprod(1 + drift + rng.normal(0, noise, len(dates)))
        rows += [{"date": d.strftime("%Y-%m-%d"), "code": code, "scheme": code, "plan": "Direct Plan", "option": "Growth",
                  "category": "Hybrid Long-Short", "amc": "X", "nav": float(v)} for d, v in zip(dates, nav)]
    rows += [{"date": d.strftime("%Y-%m-%d"), "code": "NEW", "scheme": "NEW", "plan": "Direct Plan", "option": "Growth",
              "category": "Hybrid Long-Short", "amc": "X", "nav": 10 + i / 100} for i, d in enumerate(dates[-20:])]
    sa.STATE["hist"] = pd.DataFrame(rows)
    g = {r["code"]: r for r in json.loads(sa.summary_json())}
    assert g["NEW"]["grade"] == "New" and g["NEW"]["grade_score"] is None
    assert g["S1"]["grade_score"] > g["S3"]["grade_score"]
    assert g["S3"]["grade"] in ("C", "D") and g["S1"]["grade"] in ("A+", "A")
    assert set(g["S1"]["grade_parts"]) == {"sharpe", "mdd", "pos_months", "ann_ret"}
    assert g["S1"]["grade_provisional"] is False
    assert g["S1"]["r_1m"] is not None and g["S1"]["r_1y"] is None
    assert len(json.loads(sa.sparks_json())["S1"]) == 90


if __name__ == "__main__":
    test_opus_grade()
    test_parse_api()
    test_categories()
    test_issue_price_1000()
    test_parse_latest()
    test_history_and_metrics()
    test_simple_csv_upload()
    print("all tests passed")
