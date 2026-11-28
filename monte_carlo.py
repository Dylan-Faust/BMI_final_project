"""
Quarterly Monte Carlo covenant stress test.

Takes the SARIMAX CapEx forecast for each company (predictive_engine.CapexForecast),
shocks it with macro scenarios scored by an XGBoost model trained on the companies'
real CapEx history, and runs 10,000 vectorized cash paths over the forecast's
quarterly horizon. Every path is tested against the max leverage covenant
(Net Debt <= max_leverage * EBITDA) at each quarter end.
"""

import numpy as np
import pandas as pd
from xgboost import XGBRegressor

N_ITERATIONS = 10_000
FEATURES = ["SOFR_Rate", "PPI_YoY"]

# Cash flow assumptions (documented so they can be changed in one place)
CASH_CONVERSION = 0.70   # share of EBITDA that becomes cash before CapEx and interest (taxes, working capital)
CREDIT_SPREAD = 0.02     # spread over SOFR paid on funded debt, annual
STRESS_FACTOR = 1.5      # widens historical macro volatility for the stress test


# ---------------------------------------------------------------- macro prep
def quarterly_macro_features(macro_q):
    """
    Quarterly FRED data (data_manager.fetch_quarterly_macro: PeriodIndex, SOFR_Rate in
    percent, Material_PPI index level) -> model features: SOFR as a decimal and the
    year-over-year change in construction-material PPI. Daily data is also accepted.
    """
    q = macro_q[["SOFR_Rate", "Material_PPI"]].copy()
    if not isinstance(q.index, pd.PeriodIndex):
        q = q.resample("QE").mean()
        q.index = q.index.to_period("Q")
    out = pd.DataFrame(index=q.index)
    out["SOFR_Rate"] = q["SOFR_Rate"] / 100.0
    out["PPI_YoY"] = q["Material_PPI"].pct_change(4)
    return out.dropna()


def _to_quarters(series):
    s = pd.Series(series, dtype=float).dropna()
    if not isinstance(s.index, pd.PeriodIndex):
        s.index = pd.PeriodIndex(pd.to_datetime(s.index), freq="Q")
    return s.groupby(level=0).sum().sort_index()


# ---------------------------------------------------------------- XGBoost target
def build_training_set(capex_histories, macro_q):
    """
    Real target: abnormal CapEx growth.
    y = log YoY CapEx growth for a company minus that company's average log YoY growth,
    pooled across the portfolio and joined to the macro conditions of the same quarter.
    This isolates how much a quarter's CapEx moved away from the company's normal trend
    when rates and material prices looked a certain way.
    """
    rows = []
    for ticker, hist in capex_histories.items():
        if hist is None:
            continue
        s = _to_quarters(hist)
        s = s[s > 0]
        if len(s) < 6:
            continue
        growth = np.log(s).diff(4).dropna()
        if growth.empty:
            continue
        abnormal = (growth - growth.mean()).rename("y").to_frame()
        abnormal["ticker"] = ticker
        rows.append(abnormal)
    if not rows:
        return None, None
    panel = pd.concat(rows)
    joined = panel.join(macro_q, how="inner").dropna()
    if len(joined) < 8:
        return None, None
    return joined[FEATURES], joined["y"]


def train_capex_shock_model(capex_histories, macro_q):
    """Returns (model, residual_std) or (None, None) if there is not enough real history."""
    X, y = build_training_set(capex_histories, macro_q)
    if X is None:
        return None, None
    model = XGBRegressor(n_estimators=200, learning_rate=0.05, max_depth=2,
                         subsample=0.8, min_child_weight=3, random_state=0)
    model.fit(X, y)
    resid_std = float(np.std(y - model.predict(X)))
    return model, resid_std


# ---------------------------------------------------------------- scenarios
def simulate_macro_paths(macro_q, horizon, n=N_ITERATIONS, rng=None, stress=STRESS_FACTOR):
    """
    Random-walk macro scenarios starting from the latest quarter, using the historical
    quarterly change volatility widened by the stress factor. Shape: (n, horizon) per feature.
    """
    rng = rng or np.random.default_rng()
    last = macro_q.iloc[-1]
    diffs = macro_q.diff().dropna()
    paths = {}
    for col in FEATURES:
        sigma = float(diffs[col].std()) if len(diffs) > 1 else 0.0
        steps = rng.normal(0.0, sigma * stress, size=(n, horizon))
        paths[col] = last[col] + np.cumsum(steps, axis=1)
    paths["SOFR_Rate"] = np.clip(paths["SOFR_Rate"], 0.0, None)
    return paths, last


def _normalize_forecast(fc):
    """
    CapexForecast -> (median path $, log-scale sd per quarter or None, history).
    SARIMAX is fit on log CapEx, so the 95% interval gives the log sd as
    (log(upper) - log(lower)) / (2 * 1.96). Plain dicts/arrays are accepted for tests.
    """
    if hasattr(fc, "forecast"):
        mean = np.asarray(fc.forecast, dtype=float)
        log_sd = (np.log(np.asarray(fc.upper, dtype=float)) - np.log(np.asarray(fc.lower, dtype=float))) / (2 * 1.96)
        return mean, log_sd, fc.history
    if isinstance(fc, dict):
        mean = np.asarray(fc["mean"], dtype=float)
        log_sd = fc.get("log_sd")
        return mean, None if log_sd is None else np.asarray(log_sd, dtype=float), fc.get("history")
    return np.asarray(fc, dtype=float), None, None


# ---------------------------------------------------------------- main entry
def run_covenant_monte_carlo(portfolio_companies, capex_forecasts, macro_quarterly,
                             n_iterations=N_ITERATIONS, seed=None, verbose=True):
    """
    Runs the quarterly Monte Carlo for every company that has a CapEx forecast.

    portfolio_companies: dict from data_manager.load_data()
    capex_forecasts:     {ticker: CapexForecast} from predictive_engine.forecast_portfolio_capex
    macro_quarterly:     DataFrame from data_manager.fetch_quarterly_macro

    Returns {ticker: result} where result contains:
        breach_probability        share of paths that breach in any quarter (0-1)
        breach_prob_by_quarter    cumulative breach probability at each quarter (length H)
        first_breach_quarter      count of paths whose first breach is at quarter 1..H
        headroom_percentiles      {p5, p25, p50, p75, p95}: covenant headroom ($) per quarter
        capex_percentiles         same percentiles for simulated quarterly CapEx
        total_capex_percentiles   {p5..p95} of total CapEx over the whole horizon ($)
        expected_shortfall        mean worst-quarter headroom deficit among breaching paths ($)
        horizon, n_iterations, model_used
    """
    rng = np.random.default_rng(seed)
    macro_q = quarterly_macro_features(macro_quarterly)
    if macro_q.empty:
        raise ValueError("Macro data has no complete quarters to build features from.")

    parsed = {t: _normalize_forecast(fc) for t, fc in capex_forecasts.items() if fc is not None}
    histories = {t: p[2] for t, p in parsed.items()}
    model, resid_std = train_capex_shock_model(histories, macro_q)
    if verbose:
        if model is not None:
            print(f">> XGBoost trained on real CapEx history ({len(histories)} companies), residual std {resid_std:.3f}.")
        else:
            print(">> Not enough CapEx history to train XGBoost; using SARIMAX forecast uncertainty only.")

    results = {}
    for ticker, (mean, log_sd, _) in parsed.items():
        if ticker not in portfolio_companies:
            continue
        details = portfolio_companies[ticker]
        horizon = len(mean)
        paths, last = simulate_macro_paths(macro_q, horizon, n_iterations, rng)

        # 1. Macro shock to CapEx: XGBoost scores all n*H scenarios in one call, relative to
        #    the "macro holds steady" conditions the SARIMAX baseline assumes.
        if model is not None:
            X = np.column_stack([paths[c].ravel() for c in FEATURES])
            shock = model.predict(X).reshape(n_iterations, horizon)
            base = model.predict(np.asarray([[last[c] for c in FEATURES]]))[0]
            macro_mult = np.exp(shock - base)
        else:
            macro_mult = np.ones((n_iterations, horizon))

        # 2. Forecast uncertainty: lognormal around the SARIMAX median, using its own
        #    interval width (falls back to the XGBoost residual sd if none is given).
        sd = log_sd if log_sd is not None and len(log_sd) == horizon else (resid_std or 0.0)
        noise = np.exp(rng.standard_normal((n_iterations, horizon)) * sd)
        capex = mean * macro_mult * noise

        # 3. Quarterly cash roll-forward.
        ebitda = float(details["ttm_ebitda"])
        funded_debt = float(details["funded_debt"])
        max_leverage = float(details["max_leverage"])
        interest = funded_debt * (paths["SOFR_Rate"] + CREDIT_SPREAD) / 4.0
        quarterly_cash_flow = ebitda / 4.0 * CASH_CONVERSION - capex - interest
        cash = float(details["total_cash"]) + np.cumsum(quarterly_cash_flow, axis=1)

        # 4. Covenant test every quarter.
        net_debt = np.clip(funded_debt - cash, 0.0, None)
        limit = ebitda * max_leverage
        headroom = limit - net_debt
        breached = headroom < 0
        ever = breached.any(axis=1)
        first = np.where(ever, breached.argmax(axis=1) + 1, 0)
        worst = headroom.min(axis=1)

        pct = lambda a: {f"p{p}": np.percentile(a, p, axis=0) for p in (5, 25, 50, 75, 95)}
        results[ticker] = {
            "breach_probability": float(ever.mean()),
            "breach_prob_by_quarter": np.maximum.accumulate(breached, axis=1).mean(axis=0),
            "first_breach_quarter": np.bincount(first, minlength=horizon + 1)[1:],
            "headroom_percentiles": pct(headroom),
            "capex_percentiles": pct(capex),
            # Percentiles of each path's total CapEx over the horizon (not the sum of
            # per-quarter percentiles, which would overstate the tails).
            "total_capex_percentiles": {k: float(v) for k, v in pct(capex.sum(axis=1)).items()},
            "expected_shortfall": float(-worst[ever].mean()) if ever.any() else 0.0,
            "covenant_limit": limit,
            "horizon": horizon,
            "n_iterations": n_iterations,
            "model_used": "xgboost" if model is not None else "sarimax_only",
        }
        if verbose:
            r = results[ticker]
            print(f"\n--- {ticker}: {horizon}-quarter covenant stress test ---")
            print(f"  Probability of Covenant Breach: {r['breach_probability'] * 100:.2f}%")
            print(f"  Median headroom at Q{horizon}: ${r['headroom_percentiles']['p50'][-1]:,.0f}")
            print(f"  5th pct headroom at Q{horizon}: ${r['headroom_percentiles']['p5'][-1]:,.0f}")
            if ever.any():
                print(f"  Avg shortfall in breaching paths: ${r['expected_shortfall']:,.0f}")

    if verbose:
        print("\n>> Simulation complete.")
    return results
