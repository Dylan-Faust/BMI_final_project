# Institutional Risk & CapEx Forecasting Tool

A Python command-line app that forecasts each portfolio company's capital expenditures (CapEx) from real
financial data, stress-tests those forecasts against changing interest rates and material costs, and
estimates the probability that the company breaches its debt covenant.

## Business Problem

Private equity sponsors, commercial lenders, and other capital decision-makers take on large risks when
they underwrite credit facilities or put capital into portfolio companies. If a company's CapEx runs
higher than planned while rates or material costs rise, it can burn through its cash and breach its
debt covenants. That forces an unplanned equity injection, a covenant waiver, or a default. These
decision-makers need a tool that forecasts a company's CapEx and cash burn and shows how likely, and
how soon, a covenant breach becomes.

## Business Question

What is the probability that a company's capital expenditures, under varying macroeconomic conditions
(interest rates and construction-material prices), push it into a breach of its maximum leverage
covenant over the next two years (8 quarters)?

## How to Run

You need **Python 3.12 or newer** (tested on 3.12 and 3.15), **Git**, and an internet connection (the app
pulls live data from Yahoo Finance, SEC EDGAR, and FRED).

1. **Download the project**
   ```
   git clone https://github.com/Dylan-Faust/BMI_final_project.git
   cd BMI_final_project
   ```

2. **Create and activate a virtual environment**

   Windows (PowerShell):
   ```
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```
   Mac / Linux:
   ```
   python3 -m venv .venv
   source .venv/bin/activate
   ```
   Your prompt should now start with `(.venv)`.

3. **Install the required packages**
   ```
   pip install -r requirements.txt
   ```

4. **Set a contact for SEC EDGAR.** The SEC rejects automated requests that don't include a name and
   email. Use your own:

   Windows (PowerShell):
   ```
   $env:SEC_USER_AGENT = "Your Name you@school.edu"
   ```
   Mac / Linux:
   ```
   export SEC_USER_AGENT="Your Name you@school.edu"
   ```
   This lasts until you close the terminal, so set it again in each new terminal.

5. **Start the app**
   ```
   python Menu.py
   ```
   (The file name has a capital M, which matters on Mac and Linux.)

6. **Use it.** Choose **2** to run the stress test (it takes a minute or two while it downloads data and
   fits the models), then **3** for the dashboard or **4** to export the PDF report.

Optional: run the automated tests with `python -m pytest tests`.

## Menu Options

1. **Input Company Financials, Covenants, & CapEx Plan.** Opens a sub-menu to view the portfolio, add or
   update a company (TTM EBITDA, total cash and book value are pulled from Yahoo Finance, with manual
   entry if the data is missing; you enter funded debt and the max leverage covenant), refresh all
   companies' live data, or return to the main menu. Changes are saved to `portfolio_companies.csv`.
2. **Run Liquidity & Covenant Stress Test.** Downloads quarterly macro data and each company's CapEx
   history, forecasts 8 quarters of CapEx with SARIMAX, then runs a 10,000-path Monte Carlo simulation
   per company and prints its probability of covenant breach and covenant headroom.
3. **View Risk Assessment & Headroom Dashboards.** Prints each company's covenant debt limit, net debt,
   headroom and risk status, and opens a bar chart of net debt against each company's limit.
4. **Export Underwriting Risk Report.** Saves a PDF report of the most recent stress test to the
   `reports/` folder: a portfolio summary page, then one page per company with a written default risk
   profile and a covenant headroom chart. Run option 2 first.
5. **Save Session and Exit.** Closes the app. Portfolio changes are already saved to the CSV when you
   make them in option 1.

## Files

| File | What it does |
|---|---|
| `Menu.py` | Entry point. Shows the main menu and runs each option, and keeps the latest stress test results for the report. |
| `m1_menu_funcs.py` | Option 1 sub-menu: view companies, add or update a company, and refresh live data from Yahoo Finance. |
| `data_manager.py` | Loads and saves `portfolio_companies.csv`, and downloads quarterly macro data from FRED (SOFR, Fed Funds rate, construction-materials PPI). |
| `capex_data.py` | Gets each company's real quarterly CapEx: recent quarters from Yahoo Finance, older ones (back to about 2008) from SEC 10-Q/10-K filings. |
| `predictive_engine.py` | Fits a SARIMAX model per company on its CapEx history with FRED macro regressors and forecasts the next 8 quarters with a 95% range. |
| `monte_carlo.py` | The covenant stress test: trains XGBoost on real CapEx history, simulates 10,000 macro paths per company, and checks the leverage covenant every quarter. |
| `dashboard.py` | Option 3: prints each company's risk profile and draws the covenant headroom bar chart. |
| `report.py` | Option 4: builds the PDF underwriting risk report with written risk profiles and headroom fan charts. |
| `portfolio_companies.csv` | The portfolio: each company's ticker, TTM EBITDA, total cash, book value, funded debt, max leverage covenant, and revolver limit. |
| `tests/test_capex_forecast.py` | Tests for CapEx data parsing and the SARIMAX forecast (offline, no internet needed). |
| `tests/test_monte_carlo.py` | Tests for the Monte Carlo stress test. |
| `tests/test_report.py` | Tests for the PDF report and the written risk profiles. |
| `images/dashboard_headroom.png` | Screenshot of the option 3 dashboard chart, used in this README. |
| `images/report_page_orcl.png` | Screenshot of one company page from the option 4 PDF report, used in this README. |
| `images/headroom_fan_chart_orcl.png` | The covenant headroom fan chart from that page, used in this README. |
| `requirements.txt` | The Python packages to install. |

The `Proposal/` folder holds the project proposal and the development blog.

## Charts

All images below come from one run on December 2, 2026. The app uses live data, so your numbers will
differ.

### Covenant headroom dashboard (option 3)

![Covenant headroom dashboard](images/dashboard_headroom.png)

Each bar compares a company's current net debt (colored by risk: green low, yellow moderate, orange
high, red already in breach) with the maximum debt its covenant allows (gray), so you can see at a
glance how much room each company has before it breaches.

### Underwriting risk report page (option 4)

![Report page for ORCL](images/report_page_orcl.png)

Each company's page in the PDF report gives a written default risk profile (current position, stress
test outlook, CapEx versus cash flow, and an underwriting view), followed by its covenant headroom fan
chart, which shows the range of simulated outcomes quarter by quarter.

## Simulation

**Question.** For each company, what is the probability that its leverage covenant (net debt at most the
maximum leverage multiple × TTM EBITDA) is breached in any of the next 8 quarters, given uncertain CapEx
and changing interest rates and material costs?

**How it works.**
1. **Data:** quarterly CapEx history for each company (Yahoo Finance and SEC filings) and quarterly macro
   data from FRED (SOFR and the construction-materials price index).
2. **Baseline forecast:** a SARIMAX model per company forecasts the next 8 quarters of CapEx, using the
   macro data as regressors.
3. **Macro scenarios:** 10,000 random paths for interest rates and material-price inflation, built from
   their historical quarter-to-quarter volatility widened 1.5x for stress.
4. **CapEx shocks:** an XGBoost model, trained on how far each company's real CapEx growth moved from its
   normal trend under past rate and price conditions, turns every macro path into a CapEx shock on top of
   the SARIMAX forecast and its own uncertainty.
5. **Cash and covenant test:** each quarter, cash grows by 70% of quarterly EBITDA and falls by CapEx and
   interest (SOFR + 2% on funded debt). The leverage covenant is checked every quarter. The probability
   of default is the share of the 10,000 paths that breach at least once.

**Chart.** The covenant headroom fan chart for Oracle (ORCL), the clearest example in this run:

![ORCL covenant headroom fan chart](images/headroom_fan_chart_orcl.png)

The dark line is the median path, and the shaded bands hold the middle 50% and 90% of the 10,000 paths.
ORCL starts with $53B of headroom, but its reported CapEx has risen from about $2B a quarter in 2024 to
$28.5B in 2026Q3, while its operating cash flow is about $6B a quarter. The median path crosses the
covenant limit (red line) between 2027Q1 and 2027Q2, most breaching paths first cross in 2027Q2, and
99.9% of paths breach within the 8 quarters.

**Results and recommendation (December 2, 2026 run).**

| Company | Probability of default | Risk rating |
|---|---|---|
| AAPL | 0.0% | LOW |
| NVDA | 0.0% | LOW |
| DAL | 0.0% | LOW |
| AMD | 0.5% | LOW |
| AAL | 37.8% | HIGH |
| ORCL | 99.9% | CRITICAL |
| F | 100.0% | CRITICAL |

*Recommendation:* AAPL, NVDA, DAL and AMD can support their CapEx plans within their covenants and need
only standard monitoring. American Airlines (AAL) has no net debt today, but its CapEx burns through its
cash cushion and 37.8% of paths breach its 2.8x covenant by 2028, so a lender should require a covenant
reset, equity cure rights, or a smaller CapEx plan first. Ford is already over its leverage limit today, so no new capital should be
committed without a covenant waiver or amendment and a plan to reduce leverage. Oracle is not in breach
today, but its forecast CapEx is about four times its operating cash flow, so a breach is nearly certain
within about a year unless the lender requires a CapEx limit, a covenant reset, or new equity before
extending credit.

**One key assumption.** Companies raise no new financing during the 8 quarters: any CapEx and interest
above operating cash flow is paid out of cash, which raises net debt. In reality a company like Oracle
might raise money. New debt would not help, because it adds as much debt as cash and the spending still
raises net debt, but new equity would delay the breach.

## Author

Dylan Faust
