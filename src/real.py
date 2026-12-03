"""Real public companies: SEC XBRL figures + a SYNTHETIC term sheet and diligence report.

Company-level data (cash, revenue, burn, CFADS, backlog, near-term debt) comes from each
company's latest 10-K on sec.gov (src/sec.py). Loan-specific data (facility, tenor,
collateral, launch, license, SPV, step-in) is not in a 10-K, so it comes from invented
documents in data/real/<TICKER>/, each marked "not a real transaction".

Run the report:  SEC_CONTACT_EMAIL=you@example.com python -m src.real
"""

import os

from src.agents import run_pipeline
from src.extract import FIELD_NAMES
from src.sec import SecError, lookup_company

REAL_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "real")
TICKERS = ["RKLB", "IRDM", "ASTS", "BKSY", "FLY"]   # Donald's watchlist


def company_name(ticker):
    cik, title = lookup_company(ticker)
    return "{} ({})".format(title, ticker)


def run_real_company(ticker, **options):
    """Run the full pipeline for one ticker. Raises SecError if its SEC data won't load."""
    return run_pipeline(os.path.join(REAL_DIR, ticker), company_name(ticker), ticker=ticker, **options)


def field_sources(evidence):
    """Split fields into: from SEC, from the synthetic documents, missing, not applicable."""
    groups = {"sec": [], "documents": [], "missing": [], "not applicable": []}
    for f in FIELD_NAMES:
        method = evidence["fields"][f]["method"]
        if method in ("sec_xbrl", "calculated"):
            groups["sec"].append(f)
        elif method in ("missing", "not applicable"):
            groups[method].append(f)
        else:
            groups["documents"].append(f)
    return groups


def report(tickers=TICKERS):
    """Run every ticker and print where each field came from and the result."""
    for ticker in tickers:
        try:
            result = run_real_company(ticker, use_llm=False, writer="template")
        except SecError as error:
            print("{}: SKIPPED - {}".format(ticker, error))
            continue
        ev, score = result["evidence"], result["analysis"]["score"]
        groups = field_sources(ev)
        print("{}  [{} 10-K FY{}, filed {}]".format(ev["borrower"], ticker, ev["sec"]["filing"]["fiscal_year"],
                                                     ev["sec"]["filing"]["filed"]))
        for label, key in [("From SEC", "sec"), ("From synthetic docs", "documents"),
                           ("Missing", "missing"), ("Not applicable", "not applicable")]:
            print("  {:<20} {}".format(label + ":", ", ".join(groups[key]) or "-"))
        if ev["conflicts"]:
            print("  Conflicts:           " + ", ".join(c["field"] for c in ev["conflicts"]))
        print("  Result:              total {:.1f}, grade {}, {}   (run {})\n".format(
            score["total"], score["grade"], score["decision"], result["run_id"]))


if __name__ == "__main__":
    report()
