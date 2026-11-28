"""Offline tests for the CapEx pull and SARIMAX forecast (no network needed).
Run from the repo root with:  python -m pytest tests"""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import capex_data
from capex_data import quarterly_from_xbrl_facts, to_calendar_quarter
from predictive_engine import fit_sarimax_baseline, capex_forecasts_to_frame


def test_fiscal_end_dates_map_to_nearest_calendar_quarter():
    assert str(to_calendar_quarter("2026-09-26")) == "2026Q3"  # Apple 52-week year
    assert str(to_calendar_quarter("2025-10-02")) == "2025Q3"
    assert str(to_calendar_quarter("2025-12-31")) == "2025Q4"
    assert str(to_calendar_quarter("2026-03-28")) == "2026Q1"


def test_year_to_date_filings_are_split_into_quarters():
    # Apple-style fiscal year: 10-Qs report 3, 6 and 9 month totals; the 10-K reports 12 months
    facts = [
        {"start": "2025-09-28", "end": "2025-12-27", "val": 2373, "filed": "2026-01-30"},
        {"start": "2025-09-28", "end": "2026-03-28", "val": 4344, "filed": "2026-05-01"},
        {"start": "2025-09-28", "end": "2026-06-27", "val": 6799, "filed": "2026-07-31"},
        {"start": "2025-09-28", "end": "2026-09-26", "val": 9041, "filed": "2026-11-03"},
    ]
    q = quarterly_from_xbrl_facts(facts)
    assert list(q.index.astype(str)) == ["2025Q4", "2026Q1", "2026Q2", "2026Q3"]
    assert list(q.values) == [2373, 1971, 2455, 2242]
    assert q.sum() == 9041


def test_restated_values_use_latest_filing():
    facts = [
        {"start": "2026-01-01", "end": "2026-03-31", "val": 100, "filed": "2026-05-01"},
        {"start": "2026-01-01", "end": "2026-03-31", "val": 120, "filed": "2027-05-01"},
    ]
    assert quarterly_from_xbrl_facts(facts).iloc[0] == 120


def test_yahoo_overrides_sec_and_gaps_are_trimmed(monkeypatch):
    idx = pd.period_range("2020Q1", "2020Q4", freq="Q")
    sec = pd.Series([1.0, 2.0, 3.0, 4.0], index=idx).drop(idx[1])  # gap at 2020Q2
    yahoo = pd.Series([40.0], index=idx[3:])
    monkeypatch.setattr(capex_data, "fetch_sec_quarterly_capex", lambda t: sec)
    monkeypatch.setattr(capex_data, "fetch_yahoo_quarterly_capex", lambda t: yahoo)
    out = capex_data.get_quarterly_capex("TEST", verbose=False)
    assert list(out.index.astype(str)) == ["2020Q3", "2020Q4"]
    assert list(out.values) == [3.0, 40.0]


def _synthetic_inputs(n=60, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.period_range("2010Q1", periods=n, freq="Q")
    macro = pd.DataFrame({
        "SOFR_Rate": np.clip(2 + np.cumsum(rng.normal(0, 0.3, n)), 0, None),
        "Material_PPI": 200 + np.cumsum(rng.normal(1, 2, n)),
    }, index=idx)
    season = np.tile([0.9, 1.0, 1.05, 1.15], n // 4 + 1)[:n]
    capex = pd.Series(1e9 * np.exp(np.linspace(0, 0.6, n)) * season
                      * np.exp(rng.normal(0, 0.05, n)), index=idx, name="SYN")
    return capex, macro


def test_sarimax_forecast_shape_and_sanity():
    capex, macro = _synthetic_inputs()
    fc = fit_sarimax_baseline(capex, macro, horizon=6)
    assert fc is not None and fc.uses_macro
    assert list(fc.forecast.index.astype(str))[0] == "2025Q1"
    assert len(fc.forecast) == 6
    assert (fc.lower > 0).all() and (fc.lower <= fc.forecast).all() and (fc.forecast <= fc.upper).all()
    # Forecast should be in the same range as recent spending
    recent = capex.iloc[-4:].mean()
    assert 0.5 * recent < fc.forecast.mean() < 2 * recent

    frame = capex_forecasts_to_frame({"SYN": fc})
    assert list(frame.columns) == ["ticker", "quarter", "capex", "capex_low_95", "capex_high_95"]
    assert len(frame) == 6


def test_forecast_under_macro_shock_returns_same_quarters():
    capex, macro = _synthetic_inputs()
    fc = fit_sarimax_baseline(capex, macro, horizon=4)
    base = fc.forecast_under(fc.future_macro)
    np.testing.assert_allclose(base.values, fc.forecast.values, rtol=1e-9)
    shocked = fc.future_macro.copy()
    shocked["SOFR_Rate"] += 3
    assert list(fc.forecast_under(shocked).index) == list(fc.forecast.index)


def test_short_history_returns_none_and_no_macro_still_fits():
    capex, _ = _synthetic_inputs(n=40)
    assert fit_sarimax_baseline(capex.iloc[:5]) is None
    fc = fit_sarimax_baseline(capex, None, horizon=4)
    assert fc is not None and not fc.uses_macro
