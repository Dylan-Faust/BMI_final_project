"""Offline tests for the quarterly covenant Monte Carlo (no network needed).
Run from the repo root with:  python -m pytest tests"""
import os
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from predictive_engine import fit_sarimax_baseline
from monte_carlo import (build_training_set, quarterly_macro_features,
                         run_covenant_monte_carlo, N_ITERATIONS)


def _macro(n=72, seed=1):
    rng = np.random.default_rng(seed)
    idx = pd.period_range("2008Q1", periods=n, freq="Q")
    return pd.DataFrame({
        "SOFR_Rate": np.clip(2 + np.cumsum(rng.normal(0, 0.4, n)), 0, None),
        "Material_PPI": 200 + np.cumsum(rng.normal(1, 3, n)),
    }, index=idx)


def _capex(macro, scale, seed, rate_sensitivity=-0.08):
    """CapEx that falls when rates rise, so XGBoost has a real relationship to learn."""
    rng = np.random.default_rng(seed)
    n = len(macro)
    trend = np.exp(np.linspace(0, 0.5, n))
    rate_effect = np.exp(rate_sensitivity * (macro["SOFR_Rate"].to_numpy() - 2))
    return pd.Series(scale * trend * rate_effect * np.exp(rng.normal(0, 0.04, n)),
                     index=macro.index)


def _setup(horizon=8):
    macro = _macro()
    forecasts = {
        "SAFE": fit_sarimax_baseline(_capex(macro, 1e8, 2), macro, horizon=horizon, ticker="SAFE"),
        "RISKY": fit_sarimax_baseline(_capex(macro, 2e8, 3), macro, horizon=horizon, ticker="RISKY"),
    }
    portfolio = {
        # Cash-rich, little debt: should never breach
        "SAFE": {"ttm_ebitda": 5e9, "total_cash": 2e10, "funded_debt": 1e9, "max_leverage": 3.0},
        # Close to its limit and burning cash on CapEx: breaches in some paths, not all
        "RISKY": {"ttm_ebitda": 2e9, "total_cash": 1e9, "funded_debt": 8.5e9, "max_leverage": 4.0},
    }
    return portfolio, forecasts, macro


def test_real_target_comes_from_capex_history():
    portfolio, forecasts, macro = _setup()
    X, y = build_training_set({t: f.history for t, f in forecasts.items()},
                              quarterly_macro_features(macro))
    assert list(X.columns) == ["SOFR_Rate", "PPI_YoY"]
    assert len(X) > 100                      # pooled across both companies
    # Target is abnormal CapEx growth, not a formula of the inputs
    assert not np.allclose(y.values, X["SOFR_Rate"].values * 5e7 + X["PPI_YoY"].values * 1e7)


def test_results_shape_and_ordering():
    portfolio, forecasts, macro = _setup(horizon=8)
    res = run_covenant_monte_carlo(portfolio, forecasts, macro, seed=0, verbose=False)
    assert set(res) == {"SAFE", "RISKY"}
    for r in res.values():
        assert r["horizon"] == 8 and r["n_iterations"] == N_ITERATIONS
        assert r["model_used"] == "xgboost"
        assert len(r["breach_prob_by_quarter"]) == 8
        assert np.all(np.diff(r["breach_prob_by_quarter"]) >= 0)  # cumulative
        assert np.isclose(r["breach_prob_by_quarter"][-1], r["breach_probability"])
        assert r["first_breach_quarter"].sum() == round(r["breach_probability"] * N_ITERATIONS)
        hp = r["headroom_percentiles"]
        assert np.all(hp["p5"] <= hp["p50"]) and np.all(hp["p50"] <= hp["p95"])
    assert res["SAFE"]["breach_probability"] == 0.0
    assert 0.2 < res["RISKY"]["breach_probability"] < 0.99  # genuinely uncertain
    assert res["RISKY"]["expected_shortfall"] > 0


def test_capex_paths_center_on_sarimax_forecast():
    portfolio, forecasts, macro = _setup()
    res = run_covenant_monte_carlo(portfolio, forecasts, macro, seed=0, verbose=False)
    median = res["SAFE"]["capex_percentiles"]["p50"]
    np.testing.assert_allclose(median, forecasts["SAFE"].forecast.values, rtol=0.15)


def test_companies_without_forecast_are_skipped_and_seed_is_reproducible():
    portfolio, forecasts, macro = _setup()
    portfolio["NOFC"] = dict(portfolio["SAFE"])
    a = run_covenant_monte_carlo(portfolio, forecasts, macro, seed=7, verbose=False)
    b = run_covenant_monte_carlo(portfolio, forecasts, macro, seed=7, verbose=False)
    assert "NOFC" not in a
    assert a["RISKY"]["breach_probability"] == b["RISKY"]["breach_probability"]


def test_vectorized_run_is_fast():
    portfolio, forecasts, macro = _setup()
    t = time.perf_counter()
    run_covenant_monte_carlo(portfolio, forecasts, macro, seed=0, verbose=False)
    assert time.perf_counter() - t < 5.0
