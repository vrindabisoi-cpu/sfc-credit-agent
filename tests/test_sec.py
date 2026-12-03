"""Tests for src/sec.py and src/real.py, using hand-made fixture JSON (no network).

conftest.py gives every test an empty SEC cache and makes any download fail, so
nothing here can reach sec.gov.
"""

import hashlib
import json
import os

import pytest

from src import sec
from src.agents import run_pipeline
from src.extract import extract_borrower, FIELD_NAMES
from src.real import REAL_DIR, TICKERS, field_sources

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "sec")
FULL_ACCN = "0001234567-26-000002"
# The real downloader, saved at import time (conftest swaps it for a stub during each test).
REAL_DOWNLOAD = sec._download


def load(name):
    with open(os.path.join(FIXTURES, name)) as f:
        return json.load(f)


@pytest.fixture
def full():
    return sec.sec_evidence_from_facts("TEST", 1234567, load("full_tags.json"))


@pytest.fixture
def fallback():
    return sec.sec_evidence_from_facts("FALL", 7654321, load("fallback_tags.json"))


def value(ev, field):
    return ev["fields"][field]["value"]


# ---------------------------------------------------------------------
# Picking the right filing and period
# ---------------------------------------------------------------------

def test_latest_10k_is_the_most_recently_filed():
    accession, filed, fy = sec.latest_10k(load("full_tags.json"))
    assert (accession, filed, fy) == (FULL_ACCN, "2026-02-19", 2025)


def test_10q_and_old_10k_values_are_ignored(full):
    # Cash: 10-Q (110) and the prior-year comparative (90) are ignored; FY2025 is 125.5.
    assert value(full, "cash") == 125.5


def test_quarter_inside_a_10k_is_not_taken_as_annual(full):
    # The 10-K also has Q4 revenue (20.0) and prior-year revenue (60.0); we want the full year.
    assert value(full, "revenue") == 75.25


def test_is_annual():
    assert sec.is_annual({"end": "2025-12-31"})
    assert sec.is_annual({"start": "2025-01-01", "end": "2025-12-31"})
    assert not sec.is_annual({"start": "2025-10-01", "end": "2025-12-31"})


def test_no_10k_raises_friendly_error():
    with pytest.raises(sec.SecError, match="no 10-K"):
        sec.sec_evidence_from_facts("NEW", 1111111, load("no_10k.json"))


# ---------------------------------------------------------------------
# Tag mapping and fallbacks
# ---------------------------------------------------------------------

def test_primary_tags_are_used_first(full):
    assert full["fields"]["cash"]["tag"] == "CashAndCashEquivalentsAtCarryingValue"
    assert full["fields"]["revenue"]["tag"] == "Revenues"
    assert full["fields"]["backlog"]["tag"] == "RevenueRemainingPerformanceObligation"


def test_fallback_tags_used_when_primary_missing(fallback):
    assert fallback["fields"]["cash"]["tag"] == "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"
    assert value(fallback, "cash") == 48.0
    assert fallback["fields"]["revenue"]["tag"] == "RevenueFromContractWithCustomerExcludingAssessedTax"
    assert value(fallback, "revenue") == 33.3


def test_debt_24m_is_next_12_months_plus_year_two(full):
    item = full["fields"]["debt_maturing_24m"]
    assert item["value"] == 25.0
    assert "InYearTwo" in item["tag"] and "note" not in item


def test_debt_falls_back_to_current_debt_as_12_month_proxy(fallback):
    item = fallback["fields"]["debt_maturing_24m"]
    assert item["value"] == 7.0
    assert item["tag"] == "LongTermDebtCurrent"
    assert "12-month proxy" in item["note"]


def test_missing_tags_leave_fields_out(fallback):
    for field in ["backlog", "top_customer_pct"]:
        assert field not in fallback["fields"]


def test_only_company_level_fields_come_from_sec(full):
    assert set(full["fields"]) == set(sec.SEC_FIELDS)
    assert set(sec.SEC_FIELDS) <= set(FIELD_NAMES)


# ---------------------------------------------------------------------
# Burn sign, CFADS and units
# ---------------------------------------------------------------------

def test_negative_operating_cash_flow_is_burn(full):
    assert value(full, "annual_burn") == 24.0


def test_positive_operating_cash_flow_means_no_burn(fallback):
    assert value(fallback, "annual_burn") == 0


def test_cfads_is_operating_cash_flow_plus_interest(full):
    item = full["fields"]["cfads"]
    assert item["value"] == -20.0          # -24 + 4
    assert item["method"] == "calculated"
    assert "InterestPaidNet" in item["tag"]


def test_cfads_without_interest_is_operating_cash_flow(fallback):
    item = fallback["fields"]["cfads"]
    assert item["value"] == 12.5
    assert item["method"] == "calculated"
    assert "not reported" in item["note"]


def test_units_usd_to_millions_and_pure_to_percent(full):
    assert value(full, "backlog") == 1200.0
    assert value(full, "top_customer_pct") == 42.0
    assert sec.to_millions({"unit": "USD", "val": 1_234_567}) == 1.2346


# ---------------------------------------------------------------------
# Source of each value
# ---------------------------------------------------------------------

def test_source_points_to_the_filing(full):
    item = full["fields"]["cash"]
    assert item["method"] == "sec_xbrl"
    assert item["document"] == "TEST 10-K FY2025"
    assert item["accession"] == FULL_ACCN
    assert item["filed"] == "2026-02-19"
    assert item["url"] == "https://www.sec.gov/Archives/edgar/data/1234567/000123456726000002/"
    assert "125,500,000" in item["quote"]
    json.dumps(full)   # JSON-friendly


# ---------------------------------------------------------------------
# Fetching: cache, SHA-256, User-Agent, rate limit
# ---------------------------------------------------------------------

def test_cached_response_is_read_without_network_and_hashed():
    raw = open(os.path.join(FIXTURES, "full_tags.json"), "rb").read()
    os.makedirs(sec.CONFIG["cache_dir"])
    with open(os.path.join(sec.CONFIG["cache_dir"], "CIK0001234567.json"), "wb") as f:
        f.write(raw)
    facts, record = sec.company_facts(1234567)   # conftest makes any download fail
    assert facts["entityName"] == "Test Satellite Co"
    assert record["sha256"] == hashlib.sha256(raw).hexdigest()
    assert record["url"] == "https://data.sec.gov/api/xbrl/companyfacts/CIK0001234567.json"


def test_download_is_saved_to_cache(monkeypatch):
    calls = []
    monkeypatch.setattr(sec, "_download", lambda url: calls.append(url) or b'{"0": {"cik_str": 42, '
                        b'"ticker": "ABC", "title": "ABC Space"}}')
    assert sec.lookup_company("abc") == (42, "ABC Space")
    assert sec.lookup_company("ABC") == (42, "ABC Space")
    assert len(calls) == 1                       # second lookup came from the cache
    assert os.path.exists(os.path.join(sec.CONFIG["cache_dir"], "company_tickers.json"))


def test_unknown_ticker(monkeypatch):
    monkeypatch.setattr(sec, "_download", lambda url: b'{}')
    with pytest.raises(sec.SecError, match="not in the SEC ticker list"):
        sec.lookup_company("ZZZZ")


def test_user_agent_comes_from_environment(monkeypatch):
    monkeypatch.delenv("SEC_CONTACT_EMAIL", raising=False)
    with pytest.raises(sec.SecError, match="SEC_CONTACT_EMAIL"):
        sec.user_agent()
    monkeypatch.setenv("SEC_CONTACT_EMAIL", "tester@example.com")
    assert sec.user_agent() == "SFC-AIBG MVP tester@example.com"


def test_rate_limit_waits_between_requests(monkeypatch):
    """The real _download (not the conftest stub) sleeps to stay under 10 requests/second."""
    real = REAL_DOWNLOAD
    monkeypatch.setenv("SEC_CONTACT_EMAIL", "tester@example.com")
    sleeps, sent = [], []

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b"{}"

    def fake_urlopen(request, timeout):
        sent.append(request.get_header("User-agent"))
        return FakeResponse()

    monkeypatch.setattr(sec.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(sec.time, "sleep", sleeps.append)
    real("https://example.test/a")
    real("https://example.test/b")
    assert sent == ["SFC-AIBG MVP tester@example.com"] * 2
    assert sleeps and 0 < sleeps[-1] <= sec.CONFIG["min_seconds_between_requests"]
    assert sec.CONFIG["min_seconds_between_requests"] >= 0.1   # at most 10 per second


def test_download_error_is_reported(monkeypatch):
    real = REAL_DOWNLOAD
    monkeypatch.setenv("SEC_CONTACT_EMAIL", "tester@example.com")

    def broken(request, timeout):
        raise OSError("network unreachable")

    monkeypatch.setattr(sec.urllib.request, "urlopen", broken)
    with pytest.raises(sec.SecError, match="OSError: network unreachable"):
        real("https://example.test/x")


# ---------------------------------------------------------------------
# Merging with the synthetic documents, and the full pipeline
# ---------------------------------------------------------------------

def fake_sec_evidence(ticker):
    ev = sec.sec_evidence_from_facts(ticker, 1234567, load("full_tags.json"))
    ev["company"] = "Test Satellite Co"
    ev["response"] = {"name": ticker + " XBRL company facts (sec.gov)", "sha256": "f" * 64,
                      "characters": 100, "url": "https://data.sec.gov/api/xbrl/companyfacts/CIK0001234567.json"}
    return ev


def test_merge_sec_wins_and_records_conflicts():
    _, doc_ev = extract_borrower(os.path.join(REAL_DIR, "IRDM"), "Test", use_llm=False)
    doc_ev["fields"]["cash"] = {"value": 99.0, "quote": "cash was $99.0 million", "document": "x.txt",
                                "method": "rules"}
    merged = sec.merge_evidence(doc_ev, fake_sec_evidence("TEST"))
    assert merged["fields"]["cash"]["value"] == 125.5
    assert merged["fields"]["cash"]["method"] == "sec_xbrl"
    assert [c["field"] for c in merged["conflicts"]] == ["cash"]
    assert merged["conflicts"][0]["kept"] == "sec_xbrl"
    assert merged["fields"]["loan"]["value"] == 120.0      # loan terms still from the documents
    assert "cash" not in merged["missing_fields"]
    assert merged["documents"][-1]["sha256"] == "f" * 64
    assert doc_ev["fields"]["cash"]["value"] == 99.0       # input not changed


def test_pipeline_with_ticker(monkeypatch):
    monkeypatch.setattr(sec, "sec_evidence", fake_sec_evidence)
    paths = os.path.join(REAL_DIR, "IRDM")
    first = run_pipeline(paths, "Test (IRDM docs)", ticker="TEST", use_llm=False, writer="template")
    second = run_pipeline(paths, "Test (IRDM docs)", ticker="TEST", use_llm=False, writer="template")
    assert first["run_id"] == second["run_id"]
    assert first["analysis"] == second["analysis"]
    ev = first["evidence"]
    assert ev["sec"]["filing"]["accession"] == FULL_ACCN
    assert "f" * 64 in first["audit_trail"]["document_hashes"]
    assert first["analysis"]["borrower"]["cash"] == 125.5
    assert any(e["step"] == "fetch SEC data" for e in first["audit_trail"]["entries"])
    assert "[TEST 10-K FY2025]" in first["memo"]
    groups = field_sources(ev)
    assert set(groups["sec"]) == set(sec.SEC_FIELDS)
    assert "loan" in groups["documents"]


def test_run_id_changes_when_sec_data_changes(monkeypatch):
    paths = os.path.join(REAL_DIR, "IRDM")
    monkeypatch.setattr(sec, "sec_evidence", fake_sec_evidence)
    a = run_pipeline(paths, "T", ticker="TEST", use_llm=False, writer="template")["run_id"]

    def changed(ticker):
        ev = fake_sec_evidence(ticker)
        ev["response"]["sha256"] = "e" * 64
        return ev

    monkeypatch.setattr(sec, "sec_evidence", changed)
    b = run_pipeline(paths, "T", ticker="TEST", use_llm=False, writer="template")["run_id"]
    assert a != b


# ---------------------------------------------------------------------
# The synthetic documents
# ---------------------------------------------------------------------

@pytest.mark.parametrize("ticker", TICKERS)
def test_synthetic_documents_are_labelled_and_extract(ticker):
    folder = os.path.join(REAL_DIR, ticker)
    for name in os.listdir(folder):
        text = open(os.path.join(folder, name)).read()
        assert "Synthetic term sheet for testing; not a real transaction." in text
    b, ev = extract_borrower(folder, ticker, use_llm=False)
    for field in ["loan", "tenor_years", "debt_service", "collateral_value", "useful_life_years",
                  "insurance_pct", "launch_status", "license", "spv", "step_in_rights",
                  "collateral_location", "milestone_dependent_pct"]:
        assert ev["fields"][field]["value"] is not None, field
    # Company-level figures must come only from the SEC, never from the synthetic text.
    for field in sec.SEC_FIELDS:
        assert ev["fields"][field]["value"] is None, field


def test_synthetic_documents_vary_structure_and_launch():
    seen = set()
    for ticker in TICKERS:
        _, ev = extract_borrower(os.path.join(REAL_DIR, ticker), ticker, use_llm=False)
        f = {k: v["value"] for k, v in ev["fields"].items()}
        seen.add((f["spv"], f["step_in_rights"], f["launch_agreement_signed"]))
    assert len(seen) == len(TICKERS)


def test_third_revenue_fallback_including_assessed_tax():
    facts = load("fallback_tags.json")
    gaap = facts["facts"]["us-gaap"]
    rows = gaap.pop("RevenueFromContractWithCustomerExcludingAssessedTax")
    gaap["RevenueFromContractWithCustomerIncludingAssessedTax"] = {"units": {"USD": [
        dict(rows["units"]["USD"][0], val=70918000)]}}
    ev = sec.sec_evidence_from_facts("FALL", 7654321, facts)
    assert ev["fields"]["revenue"]["tag"] == "RevenueFromContractWithCustomerIncludingAssessedTax"
    assert ev["fields"]["revenue"]["value"] == 70.918
