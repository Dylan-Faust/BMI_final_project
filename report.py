"""Menu option 4: PDF risk report — portfolio summary, then each company's risk profile and chart."""
import os
import textwrap
from datetime import datetime

import numpy as np
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter

import monte_carlo as mc

TEXT, MUTED = "#191919", "#666666"
# Risk rating by probability of default (share of paths that breach the covenant)
RATINGS = [(0.05, "LOW", "#0aac23"), (0.20, "MODERATE", "#fbb315"),
           (0.50, "HIGH", "#f18a59"), (float("inf"), "CRITICAL", "#dc3c3d")]
VIEWS = {"LOW": "Low default risk. Covenant capacity comfortably absorbs the stressed CapEx plan.",
         "MODERATE": "Moderate default risk. Breaches occur only in adverse scenarios; monitor closely.",
         "HIGH": "High default risk. Require a covenant reset, equity cure rights, or a smaller CapEx plan.",
         "CRITICAL": "Critical default risk. A breach is likely or in place; new capital needs a waiver first."}

def rating_for(p):
    return next((label, color) for bound, label, color in RATINGS if p < bound)

def money(x):
    a, sign = abs(x), "-" if x < 0 else ""
    return f"{sign}${a / 1e9:,.2f}B" if a >= 1e9 else f"{sign}${a / 1e6:,.0f}M" if a >= 1e6 else f"{sign}${a:,.0f}"

def pct_text(p):
    return "<0.1%" if 0 < p < 0.001 else f"{p * 100:.1f}%"

def company_summary(ticker, details, result, forecast=None):
    ebitda = float(details["ttm_ebitda"])
    net_debt = max(0.0, float(details["funded_debt"]) - float(details["total_cash"]))
    limit, h = ebitda * float(details["max_leverage"]), result["horizon"]
    idx = getattr(getattr(forecast, "forecast", None), "index", [])
    quarters = [str(q) for q in idx] if len(idx) == h else [f"Q{i}" for i in range(1, h + 1)]
    first = np.asarray(result["first_breach_quarter"])
    return {"ticker": ticker, "ebitda": ebitda, "net_debt": net_debt, "limit": limit,
            "headroom": limit - net_debt, "leverage": net_debt / ebitda if ebitda else float("inf"),
            "max_leverage": float(details["max_leverage"]), "pd": result["breach_probability"],
            "peak": quarters[int(first.argmax())] if first.sum() else None,
            "capex_p50": result["total_capex_percentiles"]["p50"],
            "capex_p95": result["total_capex_percentiles"]["p95"],
            "rating": rating_for(result["breach_probability"]), "quarters": quarters, "horizon": h}

def describe_risk_profile(s, r):
    """Plain-English default risk profile built from the company's numbers: [(title, text), ...]."""
    t, hp = s["ticker"], r["headroom_percentiles"]
    lev = f"{s['leverage']:.2f}x TTM EBITDA of {money(s['ebitda'])} against a {s['max_leverage']:.2f}x maximum"
    if s["headroom"] < 0:
        pos = f"{t} is already in breach: net debt of {money(s['net_debt'])} is {lev}, " \
              f"{money(-s['headroom'])} over the {money(s['limit'])} debt limit."
    elif s["net_debt"] == 0:
        pos = f"{t} holds more cash than funded debt, so net debt is zero and the full " \
              f"{money(s['limit'])} of covenant capacity is available."
    else:
        pos = f"{t} carries {money(s['net_debt'])} of net debt, {lev}, leaving " \
              f"{money(s['headroom'])} of headroom under the {money(s['limit'])} debt limit."
    out = f"Across {r['n_iterations']:,} simulated rate and material-cost paths over {s['horizon']} " \
          f"quarters, the covenant is breached in {pct_text(s['pd'])} of paths"
    if s["pd"] > 0:
        out += f", most often first in {s['peak']}, with an average worst-quarter shortfall of " \
               f"{money(r['expected_shortfall'])}"
    out += f". Median headroom moves from {money(s['headroom'])} today to {money(hp['p50'][-1])} " \
           f"by {s['quarters'][-1]}; the 5th-percentile path ends at {money(hp['p5'][-1])}."
    op, capex_q = s["ebitda"] / 4 * mc.CASH_CONVERSION, float(np.mean(r["capex_percentiles"]["p50"]))
    cap = f"Operating cash flow of about {money(op)} a quarter ({mc.CASH_CONVERSION:.0%} of EBITDA, " \
          f"before interest) {'covers' if op > capex_q else 'falls short of'} median forecast CapEx of " \
          f"{money(capex_q)} a quarter. Total CapEx over the horizon is {money(s['capex_p50'])} in the " \
          f"median case and {money(s['capex_p95'])} at the 95th percentile (worst-case burn)."
    return [("Current position", pos), ("Stress test outlook", out),
            ("CapEx & cash flow", cap), ("Underwriting view", VIEWS[s["rating"][0]])]

def _write(fig, x, y, text, width=92, size=8.5, **kw):
    """Wrapped text ("$" escaped so matplotlib doesn't read it as math); returns the y below it."""
    lines = textwrap.wrap(text, width)
    fig.text(x, y, "\n".join(lines).replace("$", r"\$"), fontsize=size, va="top", color=TEXT,
             linespacing=1.45, **kw)
    return y - len(lines) * size * 1.45 / 792 - 0.01

def _page(title, subtitle, rating=None):
    """A letter-size page with a title, subtitle and (for a company) its risk rating badge."""
    fig = Figure(figsize=(8.5, 11))
    fig.text(0.06, 0.95, title, fontsize=20, weight="bold", color=TEXT)
    fig.text(0.06, 0.928, subtitle, fontsize=9, color=MUTED)
    if rating:
        fig.text(0.94, 0.952, f"  {rating[0]} RISK  ", fontsize=10, weight="bold", ha="right", color=TEXT
                 if rating[0] == "MODERATE" else "white", bbox=dict(boxstyle="round", fc=rating[1], ec="none"))
    return fig

def _summary_page(pdf, summaries, skipped, generated):
    fig = _page("Underwriting Risk Report", f"Liquidity & covenant stress test | {generated:%B %d, %Y %H:%M}")
    rows = [[s["ticker"], f"{s['leverage']:.2f}x / {s['max_leverage']:.2f}x", pct_text(s["pd"]),
             s["peak"] or "None", money(s["capex_p95"]), s["rating"][0]] for s in summaries]
    rows += [[t, "", "Not simulated", "", "", ""] for t in skipped]
    height = 0.032 * (len(rows) + 1)
    ax = fig.add_axes([0.06, 0.89 - height, 0.88, height], frame_on=False, xticks=[], yticks=[])
    table = ax.table(rows, colLabels=["Company", "Leverage / max", "Default prob.", "Peak breach",
                                      "P95 CapEx burn", "Risk rating"],
                     cellLoc="left", edges="horizontal", bbox=[0, 0, 1, 1])
    table.auto_set_font_size(False)
    table.set_fontsize(8.5)
    _write(fig, 0.06, 0.86 - height, size=8, width=118, text=(
        f"Method: SARIMAX CapEx forecast per company, shocked by simulated SOFR and construction-material "
        f"PPI paths ({mc.STRESS_FACTOR:.1f}x historical volatility) through an XGBoost model when enough "
        f"CapEx history exists. Cash builds from {mc.CASH_CONVERSION:.0%} of EBITDA less CapEx and interest "
        f"at SOFR + {mc.CREDIT_SPREAD:.0%}. Probability of default is the share of paths where net debt "
        f"exceeds max leverage x TTM EBITDA in any quarter; P95 CapEx burn is the 95th percentile of total "
        f"CapEx over the horizon. Ratings: LOW < 5%, MODERATE 5-20%, HIGH 20-50%, CRITICAL >= 50%."))
    pdf.savefig(fig)

def _company_page(pdf, s, r):
    fig = _page(s["ticker"], f"{s['horizon']}-quarter covenant stress test | probability of default "
                             f"{pct_text(s['pd'])}", s["rating"])
    fig.text(0.06, 0.88, "Default risk profile", fontsize=12, weight="bold", color=TEXT)
    y = 0.855
    for title, text in describe_risk_profile(s, r):
        fig.text(0.06, y, title, fontsize=8.5, weight="bold", color=TEXT, va="top")
        y = _write(fig, 0.235, y, text)
    ax = fig.add_axes([0.12, 0.08, 0.82, y - 0.18])  # headroom fan chart, today to end of horizon
    hp = {k: np.concatenate([[s["headroom"]], v]) for k, v in r["headroom_percentiles"].items()}
    x = np.arange(s["horizon"] + 1)
    ax.fill_between(x, hp["p5"], hp["p95"], color="#cce3fd", lw=0, label="5th-95th percentile")
    ax.fill_between(x, hp["p25"], hp["p75"], color="#84b9f3", lw=0, label="25th-75th percentile")
    ax.plot(x, hp["p50"], color="#1757ac", lw=2, label="Median path")
    ax.axhline(0, color=RATINGS[-1][2], lw=1.5, label="Covenant limit (below = breach)")
    ax.set_xticks(x, ["Now"] + s["quarters"])
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: money(v)))
    ax.set_title("Covenant headroom by quarter", loc="left", fontsize=10, weight="bold", pad=24)
    ax.legend(fontsize=7.5, frameon=False, ncol=4, loc="lower left", bbox_to_anchor=(0, 1.0))
    ax.spines[["top", "right"]].set_visible(False)
    ax.tick_params(labelsize=8, colors=MUTED, length=0)
    ax.grid(axis="y", color="#e7e7e7", lw=0.6)
    pdf.savefig(fig)

def export_underwriting_report(portfolio_companies, stress_results, capex_forecasts,
                               out_dir="reports", generated=None):
    """Writes the PDF report for the latest stress test and returns its path."""
    generated = generated or datetime.now()
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"underwriting_risk_report_{generated:%Y%m%d_%H%M%S}.pdf")
    summaries = [company_summary(t, d, stress_results[t], capex_forecasts.get(t))
                 for t, d in portfolio_companies.items() if t in stress_results]
    with PdfPages(path) as pdf:
        _summary_page(pdf, summaries, [t for t in portfolio_companies if t not in stress_results], generated)
        for s in summaries:
            _company_page(pdf, s, stress_results[s["ticker"]])
    return path
