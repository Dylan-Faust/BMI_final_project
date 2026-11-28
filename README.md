Institutional Risk & CapEx Forecasting Tool

Overview

The Institutional Risk & CapEx Forecasting Tool is a Python-based risk assessment application designed for private equity sponsors, commercial lenders, and capital decision-makers. It evaluates portfolio companies to forecast capital intensity, cash burn, and the probability of debt covenant breaches over a predefined time horizon.

run (pip install yfinance pandas pandas-datareader statsmodels xgboost numpy scikit-learn matplotlib requests) through your CLI to run the program

CapEx forecasting

Option 2 pulls each portfolio company's real quarterly CapEx: the latest ~5 quarters from Yahoo Finance, plus older quarters from the company's SEC 10-Q/10-K filings (SEC EDGAR, back to about 2008). It then fits a SARIMAX model per company on log CapEx, with quarterly FRED macro data (SOFR, spliced with Fed Funds before 2018, and the construction-materials PPI) as regressors, and forecasts the next 8 quarters with a 95% range.

The SEC asks every automated client for a contact email. Set it before running, for example: export SEC_USER_AGENT="Your Name you@school.edu"

In code, predictive_engine.forecast_portfolio_capex(tickers) returns {ticker: CapexForecast}. Each CapexForecast has .forecast, .lower and .upper (dollars per quarter), .to_frame(), and .forecast_under(macro_path) to re-forecast under a shocked macro scenario for the Monte Carlo.

The stress test then runs monte_carlo.run_covenant_monte_carlo: 10,000 paths per company over that 8-quarter horizon. An XGBoost model, trained on the portfolio's real CapEx history (each company's abnormal year-over-year CapEx growth against SOFR and the PPI's yearly change in the same quarter), turns simulated rate and material-price paths into CapEx shocks on top of the SARIMAX forecast and its own uncertainty band. Each quarter, cash rolls forward as 70% of quarterly EBITDA, less CapEx and interest at SOFR + 2% on funded debt, and the leverage covenant (net debt <= max leverage x EBITDA) is checked. It returns, per company, the breach probability, cumulative breach probability by quarter, when paths first breach, headroom and CapEx percentiles per quarter (for fan charts), and the average shortfall in breaching paths. The cash flow assumptions are constants at the top of monte_carlo.py.

Tests: python -m pytest tests
