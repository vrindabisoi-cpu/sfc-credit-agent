"""Company-level credit data for real public companies, from the SEC's free XBRL API.

We point to filings where they live (sec.gov) rather than storing copies in the repo:
each value records its XBRL tag, the 10-K accession number, filing date and a link
to the filing folder. Responses are cached in .cache/sec/ (not committed) with their
SHA-256, so a re-run reads the same bytes and gives the same answer.

The SEC requires a User-Agent with a contact email. It is read from the
SEC_CONTACT_EMAIL environment variable and is never written into code or files.
"""

import hashlib
import json
import os
import time
import urllib.request
from datetime import date

from src.extract import FIELD_NAMES, mark_not_applicable, same_value

CONFIG = {
    "tickers_url": "https://www.sec.gov/files/company_tickers.json",
    "facts_url": "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json",
    "filing_url": "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/",
    "user_agent": "SFC-AIBG MVP {email}",
    "contact_env": "SEC_CONTACT_EMAIL",
    "cache_dir": os.path.join(os.path.dirname(os.path.dirname(__file__)), ".cache", "sec"),
    "min_seconds_between_requests": 0.15,   # at most ~7 requests/second (SEC limit is 10)
    "timeout_seconds": 30,
    # An annual value must cover roughly one year.
    "annual_days": (330, 400),
}

# Company-level fields: XBRL tags to try, in order.
FIELD_TAGS = {
    "cash": ["CashAndCashEquivalentsAtCarryingValue",
             "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"],
    "revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                "RevenueFromContractWithCustomerIncludingAssessedTax"],
    "backlog": ["RevenueRemainingPerformanceObligation"],
    "top_customer_pct": ["ConcentrationRiskPercentage1"],
}
OPERATING_CASH_FLOW = "NetCashProvidedByUsedInOperatingActivities"
INTEREST_PAID = "InterestPaidNet"
DEBT_NEXT_12M = "LongTermDebtMaturitiesRepaymentsOfPrincipalInNextTwelveMonths"
DEBT_YEAR_TWO = "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearTwo"
DEBT_CURRENT = "LongTermDebtCurrent"

# The whole mapping in one place, so config_version changes if any tag changes.
TAG_MAPPING = dict(FIELD_TAGS, annual_burn=[OPERATING_CASH_FLOW], cfads=[OPERATING_CASH_FLOW, INTEREST_PAID],
                   debt_maturing_24m=[DEBT_NEXT_12M, DEBT_YEAR_TWO, DEBT_CURRENT])

# Fields that come from the SEC and win over the synthetic documents.
SEC_FIELDS = ["cash", "annual_burn", "cfads", "revenue", "backlog", "top_customer_pct", "debt_maturing_24m"]


class SecError(Exception):
    """A friendly error for anything that stops us loading SEC data."""


# =====================================================================
# 1. Fetching (with disk cache and rate limit)
# =====================================================================

_last_request = [0.0]


def user_agent():
    email = os.environ.get(CONFIG["contact_env"], "").strip()
    if not email:
        raise SecError("Set the {} environment variable to a contact email; the SEC requires it "
                       "in the User-Agent header.".format(CONFIG["contact_env"]))
    return CONFIG["user_agent"].format(email=email)


def _download(url):
    """GET a URL politely: SEC User-Agent and no more than ~7 requests per second."""
    wait = CONFIG["min_seconds_between_requests"] - (time.time() - _last_request[0])
    if wait > 0:
        time.sleep(wait)
    request = urllib.request.Request(url, headers={"User-Agent": user_agent(), "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=CONFIG["timeout_seconds"]) as response:
            return response.read()
    except Exception as error:
        raise SecError("Could not download {}: {}: {}".format(url, type(error).__name__, error))
    finally:
        _last_request[0] = time.time()


def fetch_json(url, cache_name):
    """Return (parsed JSON, record) for a URL, using the disk cache if we have it.

    record = {"name", "url", "sha256", "characters"}: the SHA-256 is of the exact bytes
    we read, so it identifies the data a run was based on.
    """
    path = os.path.join(CONFIG["cache_dir"], cache_name)
    if os.path.exists(path):
        with open(path, "rb") as f:
            raw = f.read()
    else:
        raw = _download(url)
        os.makedirs(CONFIG["cache_dir"], exist_ok=True)
        with open(path, "wb") as f:
            f.write(raw)
    record = {"name": cache_name, "url": url, "sha256": hashlib.sha256(raw).hexdigest(), "characters": len(raw)}
    return json.loads(raw.decode("utf-8")), record


def lookup_company(ticker):
    """Return (cik, company title) for a ticker."""
    tickers, _ = fetch_json(CONFIG["tickers_url"], "company_tickers.json")
    for row in tickers.values():
        if row["ticker"].upper() == ticker.upper():
            return int(row["cik_str"]), row["title"]
    raise SecError("Ticker {} is not in the SEC ticker list.".format(ticker))


def company_facts(cik):
    return fetch_json(CONFIG["facts_url"].format(cik=cik), "CIK{:010d}.json".format(cik))


# =====================================================================
# 2. Picking values from the most recent 10-K
# =====================================================================

def tag_values(facts, tag):
    """All reported values for a us-gaap tag, each with its unit added."""
    entry = facts.get("facts", {}).get("us-gaap", {}).get(tag)
    if not entry:
        return []
    values = []
    for unit, rows in entry.get("units", {}).items():
        values.extend(dict(row, unit=unit) for row in rows)
    return values


def latest_10k(facts):
    """(accession, filed date, fiscal year) of the most recently filed 10-K, or None."""
    best = None
    for entry in facts.get("facts", {}).get("us-gaap", {}).values():
        for rows in entry.get("units", {}).values():
            for row in rows:
                if row.get("form") == "10-K" and row.get("fp") == "FY":
                    key = (row["filed"], row["accn"], row.get("fy"))
                    if best is None or key > best:
                        best = key
    if best is None:
        return None
    filed, accession, fy = best
    return accession, filed, fy


def is_annual(row):
    """Instant values (no start date) are fine; durations must be about one year."""
    if "start" not in row:
        return True
    days = (date.fromisoformat(row["end"]) - date.fromisoformat(row["start"])).days
    low, high = CONFIG["annual_days"]
    return low <= days <= high


def value_in_filing(facts, tag, accession):
    """The tag's value for the latest period in one 10-K (ignoring prior-year comparatives)."""
    rows = [r for r in tag_values(facts, tag)
            if r.get("accn") == accession and r.get("form") == "10-K" and r.get("fp") == "FY" and is_annual(r)]
    if not rows:
        return None
    return max(rows, key=lambda r: r["end"])


def to_millions(row):
    """USD -> US$ millions; a "pure" ratio (0.25) -> percent (25)."""
    if row["unit"] == "pure":
        return round(row["val"] * 100, 4)
    return round(row["val"] / 1e6, 4)


def describe(tag, row):
    """A readable 'quote' for an XBRL value."""
    return "us-gaap:{} = {:,} {} for the period ending {}".format(tag, row["val"], row["unit"], row["end"])


# =====================================================================
# 3. Building the evidence for one company
# =====================================================================

def sec_evidence_from_facts(ticker, cik, facts):
    """Map the latest 10-K's XBRL values to Borrower fields. No network here.

    Returns {"ticker", "cik", "company", "filing", "fields": {field: evidence item}}.
    """
    found = latest_10k(facts)
    if found is None:
        raise SecError("{} has no 10-K annual (FY) data in its XBRL company facts.".format(ticker))
    accession, filed, fy = found
    url = CONFIG["filing_url"].format(cik=cik, accession=accession.replace("-", ""))
    document = "{} 10-K FY{}".format(ticker, fy)

    def item(value, tag, quote, method="sec_xbrl", note=None):
        result = {"value": value, "quote": quote, "document": document, "method": method,
                  "tag": tag, "accession": accession, "filed": filed, "url": url}
        if note:
            result["note"] = note
        return result

    fields_ = {}

    # Simple fields: first tag in the fallback list that the 10-K reports.
    for field, tags in FIELD_TAGS.items():
        for tag in tags:
            row = value_in_filing(facts, tag, accession)
            if row is not None:
                fields_[field] = item(to_millions(row), tag, describe(tag, row))
                break

    # Operating cash flow -> burn (negative cash flow = burn) and CFADS.
    ocf = value_in_filing(facts, OPERATING_CASH_FLOW, accession)
    if ocf is not None:
        ocf_m = to_millions(ocf)
        fields_["annual_burn"] = item(round(-ocf_m, 4) if ocf_m < 0 else 0, OPERATING_CASH_FLOW,
                                      describe(OPERATING_CASH_FLOW, ocf),
                                      note="burn = minus operating cash flow when negative, else 0")
        interest = value_in_filing(facts, INTEREST_PAID, accession)
        if interest is not None:
            fields_["cfads"] = item(round(ocf_m + to_millions(interest), 4),
                                    OPERATING_CASH_FLOW + " + " + INTEREST_PAID,
                                    describe(OPERATING_CASH_FLOW, ocf) + "; " + describe(INTEREST_PAID, interest),
                                    method="calculated", note="operating cash flow plus interest paid")
        else:
            fields_["cfads"] = item(ocf_m, OPERATING_CASH_FLOW, describe(OPERATING_CASH_FLOW, ocf),
                                    method="calculated",
                                    note="operating cash flow only; InterestPaidNet not reported")

    # Debt maturing within 24 months: next 12 months + year two; else a 12-month proxy.
    next12 = value_in_filing(facts, DEBT_NEXT_12M, accession)
    year2 = value_in_filing(facts, DEBT_YEAR_TWO, accession)
    if next12 is not None and year2 is not None:
        fields_["debt_maturing_24m"] = item(round(to_millions(next12) + to_millions(year2), 4),
                                            DEBT_NEXT_12M + " + " + DEBT_YEAR_TWO,
                                            describe(DEBT_NEXT_12M, next12) + "; " + describe(DEBT_YEAR_TWO, year2))
    else:
        for tag, row in [(DEBT_CURRENT, value_in_filing(facts, DEBT_CURRENT, accession)), (DEBT_NEXT_12M, next12)]:
            if row is not None:
                fields_["debt_maturing_24m"] = item(to_millions(row), tag, describe(tag, row),
                                                    note="12-month proxy: 24-month maturities not reported")
                break

    return {"ticker": ticker, "cik": cik,
            "filing": {"form": "10-K", "fiscal_year": fy, "accession": accession, "filed": filed, "url": url},
            "fields": fields_}


def sec_evidence(ticker):
    """Look up the company, fetch (or read cached) XBRL facts and map them. May raise SecError."""
    cik, title = lookup_company(ticker)
    facts, record = company_facts(cik)
    evidence = sec_evidence_from_facts(ticker.upper(), cik, facts)
    evidence["company"] = title
    record = dict(record, name="{} XBRL company facts (sec.gov)".format(ticker.upper()))
    evidence["response"] = record
    return evidence


# =====================================================================
# 4. Merging SEC data with the synthetic loan documents
# =====================================================================

def merge_evidence(doc_evidence, sec_ev):
    """SEC values win for company-level fields; disagreements are recorded as conflicts.

    Returns a NEW evidence dict. The SEC response is listed as an input document
    (name, sha256, url) so the run_id changes if the SEC data changes.
    """
    fields_ = dict(doc_evidence["fields"])
    conflicts = list(doc_evidence.get("conflicts", []))
    for field, sec_item in sec_ev["fields"].items():
        doc_item = fields_[field]
        if doc_item["value"] is not None and not same_value(doc_item["value"], sec_item["value"]):
            conflicts.append({"field": field, "kept": "sec_xbrl", "sec": sec_item, "documents": doc_item})
        fields_[field] = sec_item
    documents = list(doc_evidence["documents"]) + [sec_ev["response"]]
    merged = dict(doc_evidence, fields=fields_, conflicts=conflicts, documents=documents,
                  sec={k: sec_ev[k] for k in ("ticker", "cik", "company", "filing")})
    return mark_not_applicable(merged)


def sec_field_count(evidence):
    return len([f for f in FIELD_NAMES if evidence["fields"][f]["method"] in ("sec_xbrl", "calculated")])
