"""Offline tests for the underwriting risk report (menu option 4).
Run from the repo root with:  python -m pytest tests"""
import os
import re
import sys
from datetime import datetime

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from monte_carlo import run_covenant_monte_carlo
from report import (company_summary, describe_risk_profile, export_underwriting_report,
                    pct_text, rating_for)
from test_monte_carlo import _setup


def _run():
    portfolio, forecasts, macro = _setup(horizon=8)
    results = run_covenant_monte_carlo(portfolio, forecasts, macro, n_iterations=2000,
                                       seed=0, verbose=False)
    return portfolio, forecasts, macro, results


def test_total_capex_p95_is_percentile_of_path_totals():
    _, _, _, results = _run()
    for r in results.values():
        tot = r["total_capex_percentiles"]
        assert tot["p5"] < tot["p50"] < tot["p95"]
        # The 95th pct of totals is below the sum of per-quarter 95th pcts (tails don't all line up)
        assert tot["p95"] < r["capex_percentiles"]["p95"].sum()


def test_rating_thresholds():
    assert rating_for(0.0)[0] == "LOW"
    assert rating_for(0.049)[0] == "LOW"
    assert rating_for(0.05)[0] == "MODERATE"
    assert rating_for(0.2)[0] == "HIGH"
    assert rating_for(0.5)[0] == "CRITICAL"
    assert rating_for(1.0)[0] == "CRITICAL"


def test_summary_uses_forecast_quarters():
    portfolio, forecasts, _, results = _run()
    s = company_summary("RISKY", portfolio["RISKY"], results["RISKY"], forecasts["RISKY"])
    assert s["quarters"] == [str(q) for q in forecasts["RISKY"].forecast.index]
    assert s["capex_p95"] == results["RISKY"]["total_capex_percentiles"]["p95"]
    assert s["pd"] == results["RISKY"]["breach_probability"]


def test_risk_profile_matches_each_companys_position():
    portfolio, forecasts, _, results = _run()
    portfolio = dict(portfolio)
    # Same simulation, three balance sheets: in breach, net cash, and normally levered
    cases = {
        "breached": {"ttm_ebitda": 2e9, "total_cash": 1e8, "funded_debt": 1e10, "max_leverage": 4.0},
        "net_cash": {"ttm_ebitda": 5e9, "total_cash": 2e10, "funded_debt": 1e9, "max_leverage": 3.0},
        "levered": portfolio["RISKY"],
    }
    profiles = {}
    for name, details in cases.items():
        s = company_summary("RISKY", details, results["RISKY"], forecasts["RISKY"])
        sections = describe_risk_profile(s, results["RISKY"])
        assert [t for t, _ in sections] == ["Current position", "Stress test outlook",
                                            "CapEx & cash flow", "Underwriting view"]
        assert all(p.strip() for _, p in sections)
        profiles[name] = dict(sections)

    assert "already in breach" in profiles["breached"]["Current position"]
    assert "net debt is zero" in profiles["net_cash"]["Current position"]
    assert "of headroom" in profiles["levered"]["Current position"]
    # The outlook quotes the simulated probability, and the view follows the rating
    s = company_summary("RISKY", cases["levered"], results["RISKY"], forecasts["RISKY"])
    assert pct_text(s["pd"]) in profiles["levered"]["Stress test outlook"]
    assert profiles["levered"]["Underwriting view"].startswith(s["rating"][0].capitalize())


def test_export_writes_one_page_per_company_plus_summary(tmp_path):
    portfolio, forecasts, macro, results = _run()
    # A company with no forecast is listed on the summary page but gets no page
    portfolio = dict(portfolio, NOHIST={"ttm_ebitda": 1e9, "total_cash": 1e8,
                                        "funded_debt": 2e9, "max_leverage": 3.0})
    path = export_underwriting_report(portfolio, results, forecasts, out_dir=str(tmp_path),
                                      generated=datetime(2026, 11, 28, 9, 30))
    assert os.path.basename(path) == "underwriting_risk_report_20261128_093000.pdf"
    data = open(path, "rb").read()
    assert data.startswith(b"%PDF")
    pages = len(re.findall(rb"/Type\s*/Page[^s]", data))
    assert pages == 1 + len(results)
