"""
Pulls each portfolio company's real quarterly Capital Expenditure history.

Two sources are combined:
  1. Yahoo Finance (yfinance) - the most recent ~5 quarters of the cash flow statement.
  2. SEC EDGAR XBRL "company facts" - every 10-Q / 10-K the company has filed
     (roughly 2009 onward), which gives SARIMAX enough history to fit.

Yahoo values win wherever both sources report the same quarter.
CapEx is returned as a positive number of dollars (cash spent), indexed by
calendar quarter (pandas PeriodIndex, freq 'Q').
"""
import os
import pandas as pd
import requests
import yfinance as yf

# The SEC rejects requests whose User-Agent has no contact email. Set the
# SEC_USER_AGENT environment variable to "Your Name your.email@school.edu"
# to follow their fair-access policy; the placeholder below works but is anonymous.
SEC_USER_AGENT = os.environ.get("SEC_USER_AGENT", "BMI_final_project research@example.com")
SEC_TICKER_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"

# XBRL tags companies use for CapEx, in order of preference
# (Ford, for example, reports PaymentsToAcquireProductiveAssets).
CAPEX_CONCEPTS = [
    "PaymentsToAcquirePropertyPlantAndEquipment",
    "PaymentsToAcquireProductiveAssets",
    "PaymentsForCapitalImprovements",
]

_cik_cache = {}


def to_calendar_quarter(end_date):
    """Map a fiscal period end date to the nearest calendar quarter.
    Handles 52/53-week fiscal calendars, e.g. Apple's 2026-09-26 -> 2026Q3."""
    ts = pd.Timestamp(end_date)
    return (ts + pd.Timedelta(days=45)).to_period("Q") - 1


def _sec_get(url):
    resp = requests.get(url, headers={"User-Agent": SEC_USER_AGENT}, timeout=30)
    resp.raise_for_status()
    return resp.json()


def lookup_cik(ticker):
    """Return the SEC Central Index Key for a ticker, or None if not listed."""
    if not _cik_cache:
        for row in _sec_get(SEC_TICKER_URL).values():
            _cik_cache[row["ticker"].upper()] = int(row["cik_str"])
    return _cik_cache.get(ticker.upper().replace(".", "-"))


def quarterly_from_xbrl_facts(facts):
    """
    Convert a list of XBRL duration facts (dicts with start, end, val, filed)
    into one CapEx value per quarter.

    Cash flow statements in 10-Qs are year-to-date, so Q2 is reported as a
    6-month total, Q3 as 9 months, and Q4 only appears inside the 10-K annual
    figure. Each quarter is recovered as YTD(this quarter) - YTD(previous quarter).
    """
    # Keep the most recently filed value for each (start, end) span (restatements win)
    spans = {}
    for f in sorted(facts, key=lambda f: f.get("filed", "")):
        if "start" not in f or "end" not in f:
            continue
        spans[(f["start"], f["end"])] = float(f["val"])

    quarters = {}
    # Direct 3-month facts
    for (start, end), val in spans.items():
        days = (pd.Timestamp(end) - pd.Timestamp(start)).days
        if 80 <= days <= 100:
            quarters[to_calendar_quarter(end)] = val

    # Year-to-date facts grouped by fiscal year start
    by_start = {}
    for (start, end), val in spans.items():
        days = (pd.Timestamp(end) - pd.Timestamp(start)).days
        if 80 <= days <= 380:
            by_start.setdefault(start, []).append((pd.Timestamp(end), val))
    for start, rows in by_start.items():
        rows.sort()
        for (prev_end, prev_val), (end, val) in zip(rows, rows[1:]):
            gap = (end - prev_end).days
            q = to_calendar_quarter(end)
            if 80 <= gap <= 100 and q not in quarters:
                quarters[q] = val - prev_val

    if not quarters:
        return pd.Series(dtype=float)
    series = pd.Series(quarters).sort_index()
    series.index = pd.PeriodIndex(series.index, freq="Q")
    return series


def fetch_sec_quarterly_capex(ticker):
    """Full quarterly CapEx history from SEC filings (positive dollars)."""
    cik = lookup_cik(ticker)
    if cik is None:
        return pd.Series(dtype=float)
    gaap = _sec_get(SEC_FACTS_URL.format(cik=cik)).get("facts", {}).get("us-gaap", {})

    combined = pd.Series(dtype=float)
    for concept in CAPEX_CONCEPTS:
        facts = gaap.get(concept, {}).get("units", {}).get("USD", [])
        series = quarterly_from_xbrl_facts(facts)
        if series.empty:
            # Skip: an empty Series has an integer index, and merging it into a
            # PeriodIndex makes pandas cast integers to periods (deprecated).
            continue
        # Earlier concepts take priority; later ones only fill gaps
        combined = series if combined.empty else combined.combine_first(series)
    return combined.abs().sort_index()


def fetch_yahoo_quarterly_capex(ticker):
    """Most recent quarters of CapEx from Yahoo Finance (positive dollars)."""
    cashflow = yf.Ticker(ticker).quarterly_cashflow
    if cashflow is None or cashflow.empty or "Capital Expenditure" not in cashflow.index:
        return pd.Series(dtype=float)
    series = cashflow.loc["Capital Expenditure"].dropna()
    series.index = pd.PeriodIndex([to_calendar_quarter(d) for d in series.index], freq="Q")
    return series.abs().astype(float).sort_index()


def get_quarterly_capex(ticker, verbose=True):
    """
    Real quarterly CapEx for one company: SEC history plus the latest Yahoo quarters.
    Returns a positive-dollar Series indexed by calendar quarter, oldest first.
    If the history has a gap, only the quarters after the most recent gap are
    kept, because SARIMAX needs an unbroken series.
    """
    try:
        yahoo = fetch_yahoo_quarterly_capex(ticker)
    except Exception as e:
        if verbose:
            print(f"  {ticker}: Yahoo Finance CapEx unavailable ({e})")
        yahoo = pd.Series(dtype=float)
    try:
        sec = fetch_sec_quarterly_capex(ticker)
    except Exception as e:
        if verbose:
            print(f"  {ticker}: SEC EDGAR CapEx unavailable ({e})")
        sec = pd.Series(dtype=float)

    if yahoo.empty and sec.empty:
        return pd.Series(dtype=float, name=ticker)
    combined = yahoo if sec.empty else (sec if yahoo.empty else yahoo.combine_first(sec))
    combined = combined.sort_index()

    # Keep only the most recent unbroken run of quarters
    full_index = pd.period_range(combined.index.min(), combined.index.max(), freq="Q")
    combined = combined.reindex(full_index)
    missing = combined.index[combined.isna()]
    if len(missing):
        combined = combined[combined.index > missing.max()]

    if verbose:
        print(f"  {ticker}: {len(combined)} quarters of CapEx "
              f"({combined.index.min()} to {combined.index.max()}; "
              f"{yahoo.index.isin(combined.index).sum()} from Yahoo, rest from SEC filings)")
    combined.name = ticker
    return combined
