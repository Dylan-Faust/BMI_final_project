import warnings
from dataclasses import dataclass, field

import pandas as pd
import numpy as np
from statsmodels.tsa.statespace.sarimax import SARIMAX

from capex_data import get_quarterly_capex
from data_manager import fetch_quarterly_macro

MACRO_COLUMNS = ['SOFR_Rate', 'Material_PPI']


@dataclass
class CapexForecast:
    """
    SARIMAX CapEx forecast for one company, ready for downstream use
    (Monte Carlo, dashboards, reports). All money values are positive dollars.

    forecast / lower / upper are Series indexed by future quarter.
    lower and upper are the 95% interval. Because the model is fit on log CapEx,
    `forecast` is the median path, and the interval is not symmetric.
    """
    ticker: str
    history: pd.Series
    forecast: pd.Series
    lower: pd.Series
    upper: pd.Series
    order: tuple
    seasonal_order: tuple
    aic: float
    uses_macro: bool
    future_macro: pd.DataFrame = None
    results: object = field(default=None, repr=False)
    exog_mean: pd.Series = field(default=None, repr=False)
    exog_std: pd.Series = field(default=None, repr=False)

    def forecast_under(self, future_macro):
        """
        Re-forecast CapEx under a different macro path, e.g. a Monte Carlo shock.
        future_macro: DataFrame with columns SOFR_Rate and Material_PPI in raw
        units (percent, index level), one row per forecast quarter.
        Returns a Series of median CapEx in dollars per quarter.
        """
        steps = len(self.forecast)
        if self.uses_macro:
            exog = (pd.DataFrame(future_macro)[MACRO_COLUMNS].to_numpy()[:steps]
                    - self.exog_mean.to_numpy()) / self.exog_std.to_numpy()
            pred = self.results.get_forecast(steps=steps, exog=exog)
        else:
            pred = self.results.get_forecast(steps=steps)
        return pd.Series(np.exp(np.asarray(pred.predicted_mean)) * 1e6,
                         index=self.forecast.index, name=self.ticker)

    def to_frame(self):
        """One row per forecast quarter: ticker, quarter, capex, capex_low_95, capex_high_95."""
        return pd.DataFrame({
            'ticker': self.ticker,
            'quarter': self.forecast.index.astype(str),
            'capex': self.forecast.to_numpy(),
            'capex_low_95': self.lower.to_numpy(),
            'capex_high_95': self.upper.to_numpy(),
        })


def _candidate_specs(n_obs):
    """Small set of SARIMAX orders to compare by AIC, limited by how much history we have."""
    specs = [((0, 1, 1), (0, 0, 0, 0)),
             ((1, 1, 0), (0, 0, 0, 0)),
             ((1, 1, 1), (0, 0, 0, 0))]
    if n_obs >= 16:  # 4+ years: allow quarterly seasonality
        specs.append(((1, 1, 1), (1, 0, 0, 4)))
    if n_obs >= 24:  # 6+ years: allow seasonal differencing
        specs.append(((0, 1, 1), (0, 1, 1, 4)))
    return specs


def fit_sarimax_baseline(historical_capex, macro_quarterly=None, horizon=4, ticker=None):
    """
    Fit SARIMAX to one company's real quarterly CapEx, with quarterly macro data
    (SOFR and construction-material PPI) as exogenous regressors.

    historical_capex: positive-dollar Series indexed by quarter (PeriodIndex),
        as returned by capex_data.get_quarterly_capex.
    macro_quarterly: DataFrame from data_manager.fetch_quarterly_macro, or None.
    horizon: number of future quarters to forecast.

    The order is chosen by AIC from a few candidates. For forecast quarters, the
    macro inputs use any FRED data already published for that quarter, then hold
    the latest value flat (call CapexForecast.forecast_under to test other paths).
    Returns a CapexForecast, or None if there is too little history.
    """
    name = ticker or getattr(historical_capex, 'name', None) or 'CapEx'
    y = pd.Series(historical_capex, dtype=float).dropna()
    y = y[y > 0]
    if len(y) < 8:
        print(f"  {name}: only {len(y)} quarters of CapEx; need at least 8 to fit SARIMAX.")
        return None
    if not isinstance(y.index, pd.PeriodIndex):
        y.index = pd.PeriodIndex(y.index, freq='Q')

    future_index = pd.period_range(y.index[-1] + 1, periods=horizon, freq='Q')
    exog = future_exog = future_macro = exog_mean = exog_std = None

    if macro_quarterly is not None and not macro_quarterly.empty:
        macro = macro_quarterly[MACRO_COLUMNS]
        overlap = y.index.intersection(macro.index)
        if len(overlap) >= 12:
            y = y.loc[overlap]
            exog_mean, exog_std = macro.loc[overlap].mean(), macro.loc[overlap].std()
            exog = (macro.loc[overlap] - exog_mean) / exog_std
            future_index = pd.period_range(y.index[-1] + 1, periods=horizon, freq='Q')
            future_macro = macro.reindex(macro.index.union(future_index)).ffill().loc[future_index]
            future_exog = (future_macro - exog_mean) / exog_std
        else:
            print(f"  {name}: only {len(overlap)} quarters overlap with macro data; fitting without macro.")

    log_y = np.log(y / 1e6)  # log of $ millions keeps forecasts positive and the fit stable
    best = None
    for order, seasonal_order in _candidate_specs(len(log_y)):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                model = SARIMAX(log_y.to_numpy(),
                                exog=None if exog is None else exog.to_numpy(),
                                order=order, seasonal_order=seasonal_order)
                res = model.fit(disp=False)
        except Exception:
            continue
        if np.isfinite(res.aic) and (best is None or res.aic < best[0].aic):
            best = (res, order, seasonal_order)

    if best is None:
        print(f"  {name}: SARIMAX failed to fit.")
        return None
    res, order, seasonal_order = best

    pred = res.get_forecast(steps=horizon,
                            exog=None if future_exog is None else future_exog.to_numpy())
    mean = np.exp(np.asarray(pred.predicted_mean)) * 1e6
    ci = np.exp(np.asarray(pred.conf_int(alpha=0.05))) * 1e6

    return CapexForecast(
        ticker=name,
        history=y,
        forecast=pd.Series(mean, index=future_index, name=name),
        lower=pd.Series(ci[:, 0], index=future_index, name=name),
        upper=pd.Series(ci[:, 1], index=future_index, name=name),
        order=order,
        seasonal_order=seasonal_order,
        aic=float(res.aic),
        uses_macro=exog is not None,
        future_macro=future_macro,
        results=res,
        exog_mean=exog_mean,
        exog_std=exog_std,
    )


def forecast_portfolio_capex(tickers, macro_quarterly=None, horizon=4):
    """
    Pull real quarterly CapEx for each ticker and fit a SARIMAX forecast per company.
    Returns {ticker: CapexForecast}; companies without enough data are left out.
    """
    print("\n>> Building SARIMAX CapEx baselines from real company data...")
    if macro_quarterly is None:
        macro_quarterly = fetch_quarterly_macro()

    forecasts = {}
    for ticker in tickers:
        history = get_quarterly_capex(ticker)
        fc = fit_sarimax_baseline(history, macro_quarterly, horizon=horizon, ticker=ticker)
        if fc is not None:
            forecasts[ticker] = fc

    print_capex_forecasts(forecasts)
    return forecasts


def capex_forecasts_to_frame(forecasts):
    """Stack every company's forecast into one long DataFrame."""
    if not forecasts:
        return pd.DataFrame(columns=['ticker', 'quarter', 'capex', 'capex_low_95', 'capex_high_95'])
    return pd.concat([fc.to_frame() for fc in forecasts.values()], ignore_index=True)


def print_capex_forecasts(forecasts):
    for ticker, fc in forecasts.items():
        last_year = fc.history.iloc[-4:].sum()
        next_year = fc.forecast.iloc[:4].sum()
        seasonal = f" x {fc.seasonal_order}" if fc.seasonal_order[3] else ""
        print(f"\n--- {ticker} CapEx Forecast: SARIMAX{fc.order}{seasonal}"
              f"{' + macro' if fc.uses_macro else ''}, {len(fc.history)} quarters of history ---")
        for q in fc.forecast.index:
            print(f"  {q}: ${fc.forecast[q] / 1e6:,.0f}M  "
                  f"(95% range ${fc.lower[q] / 1e6:,.0f}M to ${fc.upper[q] / 1e6:,.0f}M)")
        if len(fc.forecast) >= 4:
            change = (next_year / last_year - 1) * 100
            print(f"  Next 4 quarters: ${next_year / 1e6:,.0f}M vs ${last_year / 1e6:,.0f}M "
                  f"in the last 4 ({change:+.1f}%)")
