import os
import sys

from m1_menu_funcs import manage_financials_menu
from data_manager import fetch_quarterly_macro, load_data
from predictive_engine import forecast_portfolio_capex
from monte_carlo import run_covenant_monte_carlo
from dashboard import show_risk_dashboard
from report import export_underwriting_report

STRESS_HORIZON_QUARTERS = 8  # covenant stress test horizon (2 years)


# Function to print all menu options for the risk assessment tool
def show_menu():
    print("\n" + "="*45)
    print("  INSTITUTIONAL RISK & CAPEX FORECASTING")
    print("="*45)
    print("1. Input Company Financials, Covenants, & CapEx Plan")
    print("2. Run Liquidity & Covenant Stress Test")
    print("3. View Risk Assessment & Headroom Dashboards")
    print("4. Export Underwriting Risk Report")
    print("5. Save Session and Exit")
    print("="*45)

# Main function to run the menu loop until the user chooses to exit
def main():
    # Latest stress test (option 2), kept for the report (option 4). The report uses
    # the portfolio exactly as it was when the test ran, so its numbers match.
    last_run = None

    while True:
        show_menu()
        choice = input("Select a menu option (1-5): ").strip()
        
        if choice == '1':
            manage_financials_menu()
        elif choice == '2':
            print("\n--- Running Liquidity & Covenant Stress Test ---")
            quarterly_macro = fetch_quarterly_macro()

            if quarterly_macro is not None:
                portfolio_companies = load_data()

                # SARIMAX baseline: each company's real quarterly CapEx (Yahoo Finance
                # + SEC filings) with quarterly FRED macro data as regressors.
                # capex_forecasts maps ticker -> CapexForecast for downstream use.
                capex_forecasts = forecast_portfolio_capex(portfolio_companies.keys(),
                                                           macro_quarterly=quarterly_macro,
                                                           horizon=STRESS_HORIZON_QUARTERS)

                # Monte Carlo: 10,000 macro-shocked paths over the forecast horizon,
                # testing the leverage covenant every quarter.
                stress_results = run_covenant_monte_carlo(portfolio_companies, capex_forecasts,
                                                          quarterly_macro)
                if stress_results:
                    last_run = {"portfolio": portfolio_companies, "results": stress_results,
                                "forecasts": capex_forecasts}
            else:
                print(">> Simulation aborted: Could not retrieve macroeconomic baseline data.")
        elif choice == '3':
            portfolio = load_data()
            show_risk_dashboard(portfolio)
        elif choice == '4':
            print("\n--- Export Underwriting Risk Report ---")
            if last_run is None:
                print(">> No stress test results yet. Run option 2 first, then export.")
            else:
                path = export_underwriting_report(last_run["portfolio"], last_run["results"],
                                                  last_run["forecasts"])
                print(f">> Report saved to {os.path.abspath(path)}")
        elif choice == '5':
            print("Exiting application. Goodbye!")
            break
        else:
            print("Invalid option. Please choose a number from 1 to 5.")

if __name__ == "__main__":
    # The dashboard prints emoji status lights; Windows consoles and pipes
    # default to cp1252, which cannot encode them.
    sys.stdout.reconfigure(encoding="utf-8")
    main()