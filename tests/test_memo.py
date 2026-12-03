"""Tests for src/memo.py. The LLM is never called for real: a fake client is used."""

import json
import os
from types import SimpleNamespace

import pytest

from src.borrower import Borrower
from src.extract import extract_borrower
from src import memo
from src.memo import (build_credit_file, write_memo, write_template_memo, save_outputs,
                      unsupported_numbers, missing_sections, manual_evidence, SECTIONS, DISCLAIMER)
from src.samples import STRONG, WEAK, MIDDLE, ALL_SAMPLES

ROOT = os.path.dirname(os.path.dirname(__file__))
SAMPLE_DIR = os.path.join(ROOT, "data", "samples")
FOLDERS = {STRONG.name: "orbital_relay", WEAK.name: "nebula_launchworks", MIDDLE.name: "groundlink_stations"}

SPARSE = Borrower(name="Sparse Orbital (fictional)", revenue=12, loan=20, license="pending")


def extracted_file(sample):
    b, evidence = extract_borrower(os.path.join(SAMPLE_DIR, FOLDERS[sample.name]), sample.name, use_llm=False)
    return build_credit_file(b, evidence)


ALL_FILES = ([pytest.param(build_credit_file(s), id="manual-" + FOLDERS[s.name]) for s in ALL_SAMPLES]
             + [pytest.param(extracted_file(s), id="extracted-" + FOLDERS[s.name]) for s in ALL_SAMPLES]
             + [pytest.param(build_credit_file(SPARSE), id="sparse")])


# ---------- Structure ----------

@pytest.mark.parametrize("cf", ALL_FILES)
def test_all_eight_sections_and_disclaimer(cf):
    text = write_template_memo(cf)
    assert missing_sections(text) == []
    assert text.rstrip().endswith(DISCLAIMER)


@pytest.mark.parametrize("cf", ALL_FILES)
def test_every_number_in_memo_is_in_credit_file(cf):
    assert unsupported_numbers(write_template_memo(cf), cf) == []


@pytest.mark.parametrize("cf", ALL_FILES)
def test_credit_file_is_json_friendly(cf):
    json.dumps(cf)


def test_number_check_catches_an_invented_figure():
    cf = build_credit_file(MIDDLE)
    text = write_template_memo(cf).replace("$30.0M", "$31.0M")
    assert "31.0" in unsupported_numbers(text, cf)


# ---------- Citations ----------

def test_extracted_memo_cites_documents():
    text = write_template_memo(extracted_file(MIDDLE))
    assert "Cash on hand: $30.0M [10k_excerpt.txt]" in text
    assert "Collateral value: $55.0M [diligence_report.txt]" in text
    assert "[manual input]" not in text


def test_manual_memo_cites_manual_input():
    cf = build_credit_file(MIDDLE)
    assert cf["fields"]["cash"]["method"] == "manual"
    assert "Cash on hand: $30.0M [manual input]" in write_template_memo(cf)


def test_metrics_cite_calculated():
    assert "DSCR: 1.45x [calculated]" in write_template_memo(build_credit_file(MIDDLE))


# ---------- Conditions follow the flags ----------

def reasons(cf):
    return [c["reason"] for c in cf["conditions"]]


def test_groundlink_conditions():
    cf = build_credit_file(MIDDLE)
    assert reasons(cf) == ["loan above maximum advance", "debt due in 24 months exceeds cash", "no step-in rights"]
    assert "Reduce the loan to $37.8M" in cf["conditions"][0]["text"]
    assert "$45.0M" in cf["conditions"][1]["text"]


def test_nebula_conditions_capped_at_four():
    cf = build_credit_file(WEAK)
    assert len(cf["conditions"]) == 4
    assert reasons(cf)[:2] == ["loan above maximum advance", "DSCR below 1"]


def test_clean_borrower_gets_two_standard_conditions():
    assert reasons(build_credit_file(STRONG)) == ["standard", "standard"]


@pytest.mark.parametrize("cf", ALL_FILES)
def test_between_two_and_four_conditions(cf):
    assert 2 <= len(cf["conditions"]) <= 4


def test_conditions_appear_in_memo():
    cf = build_credit_file(MIDDLE)
    text = write_template_memo(cf)
    for c in cf["conditions"]:
        assert c["text"] in text


# ---------- Missing data ----------

def test_missing_data_listed_with_source():
    cf = extracted_file(WEAK)
    assert cf["missing"] == [{"field": "uptime_pct", "suggested_source": "technical diligence report"}]
    assert "- Uptime: request the technical diligence report." in write_template_memo(cf)


def test_no_missing_data():
    assert "No credit variables are missing." in write_template_memo(build_credit_file(STRONG))


def test_sparse_borrower_does_not_crash():
    cf = build_credit_file(SPARSE)
    text = write_template_memo(cf)
    assert len(cf["missing"]) == 26   # 19 credit fields + 7 valuation fields
    assert "not available" in text
    assert "- Cash on hand: request the 10-K (liquidity section)." in text
    assert "License grant as a condition precedent to drawdown." in text


def test_completely_empty_borrower_does_not_crash():
    cf = build_credit_file(Borrower(name="Empty"))
    text = write_template_memo(cf)
    assert missing_sections(text) == []
    assert unsupported_numbers(text, cf) == []


# ---------- Writers ----------

def fake_client(text=None, error=None):
    def create(**kwargs):
        if error:
            raise error
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)])
    return SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))


def test_template_is_used_without_api_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    _, writer = write_memo(build_credit_file(MIDDLE))
    assert writer == "template"


def test_llm_memo_used_when_it_passes_checks():
    cf = build_credit_file(MIDDLE)
    good = write_template_memo(cf).replace(DISCLAIMER, "").rstrip()   # pretend Claude wrote it
    text, writer = write_memo(cf, writer="llm", client=fake_client(good))
    assert writer == "llm"
    assert text.rstrip().endswith(DISCLAIMER)   # added if the model left it off


@pytest.mark.parametrize("client", [
    fake_client(error=ConnectionError("no network")),
    fake_client(text="## 1. Recommendation\nApprove."),                       # sections missing
    fake_client(text="\n".join("## " + s + "\nCash is $999.0M." for s in SECTIONS)),  # invented number
])
def test_llm_problems_fall_back_to_template(client):
    cf = build_credit_file(MIDDLE)
    text, writer = write_memo(cf, writer="llm", client=client)
    assert writer == "template"
    assert text == write_template_memo(cf)


# ---------- Saving ----------

def test_save_outputs(tmp_path):
    cf = build_credit_file(MIDDLE)
    text = write_template_memo(cf)
    memo_path, json_path = save_outputs(cf, text, str(tmp_path))
    assert os.path.basename(memo_path) == "groundlink_stations_memo.md"
    assert os.path.basename(json_path) == "groundlink_stations_credit_file.json"
    with open(json_path) as f:
        assert json.load(f)["borrower"] == MIDDLE.name
    with open(memo_path) as f:
        assert f.read() == text


# ---------- Launch agreement and collateral location ----------

def test_launch_agreement_condition_names_the_provider():
    # A borrower whose only issue is the missing launch agreement, so the condition isn't crowded out.
    b = Borrower(name="Prelaunch (fictional)", launch_status="proven", launch_provider="SpaceX Falcon 9",
                 launch_agreement_signed=False, collateral_location="on-orbit", spv=True, step_in_rights=True)
    texts = [c["text"] for c in build_credit_file(b)["conditions"]]
    assert "Signed launch services agreement with SpaceX Falcon 9 [manual input] before funding." in texts


def test_no_launch_condition_when_not_needed():
    for b in (STRONG, MIDDLE):
        assert "no signed launch services agreement" not in reasons(build_credit_file(b))


def test_memo_shows_new_fields_with_sources():
    text = write_template_memo(extracted_file(WEAK))
    assert "- Launch provider: Corvid Launch Aster-1 [diligence_report.txt]." in text
    assert "- Launch services agreement: not signed [10k_excerpt.txt]." in text
    assert "- Collateral location: on-orbit [term_sheet.txt]." in text


def test_memo_says_not_applicable():
    text = write_template_memo(extracted_file(MIDDLE))
    assert "- Launch provider: not applicable, as the collateral is on the ground." in text
    assert "- Launch services agreement: not applicable, as the collateral is on the ground." in text
    strong = write_template_memo(extracted_file(STRONG))
    assert "- Launch services agreement: not applicable, as the asset is already operational." in strong
    assert "launch_agreement_signed" not in text.split("## 9. Missing data")[1]


def test_liquidity_covenant_for_cash_rich_burner():
    """Negative DSCR but long runway: liquidity covenant instead of an equity injection."""
    rich = Borrower(name="Rich", cash=800, annual_burn=160, cfads=-140, debt_service=19, loan=90,
                    collateral_value=130, tenor_years=6)
    cf = build_credit_file(rich)
    texts = [c["text"] for c in cf["conditions"]]
    assert any(t.startswith("Minimum liquidity covenant: maintain cash of at least $38.0M (2 x annual "
                            "debt service of $19.0M") for t in texts)
    assert not any("equity injection" in t for t in texts)
    memo_text, _ = write_memo(cf, writer="template")
    assert unsupported_numbers(memo_text, cf) == []


def test_liquidity_covenant_multiple_is_config(monkeypatch):
    from src.scoring import CONFIG as SCORING_CONFIG
    monkeypatch.setitem(SCORING_CONFIG, "liquidity_covenant_x_debt_service", 3)
    rich = Borrower(name="Rich", cash=800, annual_burn=160, cfads=-140, debt_service=19, loan=90,
                    collateral_value=130)
    assert any("$57.0M (3 x" in c["text"] for c in build_credit_file(rich)["conditions"])


def test_short_runway_burner_still_gets_equity_injection():
    poor = Borrower(name="Poor", cash=100, annual_burn=160, cfads=-140, debt_service=19, loan=90,
                    collateral_value=130)
    texts = [c["text"] for c in build_credit_file(poor)["conditions"]]
    assert any("equity injection" in t for t in texts)
    assert not any("liquidity covenant" in t for t in texts)


def test_missing_customer_concentration_for_real_company():
    b = Borrower(name="Real Co", cash=50)
    evidence = manual_evidence(b)
    plain = build_credit_file(b, evidence)
    filing = {"form": "10-K", "fiscal_year": 2025, "accession": "0001234567-26-000002", "filed": "2026-02-19",
              "url": "https://www.sec.gov/Archives/edgar/data/1234567/000123456726000002/"}
    real = build_credit_file(b, dict(evidence, sec={"ticker": "TEST", "filing": filing}))
    real_memo = write_memo(real, writer="template")[0]
    assert "[TEST 10-K FY2025] (filed 2026-02-19, accession 0001234567-26-000002)" in real_memo
    assert unsupported_numbers(real_memo, real) == []
    line = "- Largest customer's share of revenue: request the customer revenue breakdown in due diligence " \
           "(10-Ks disclose major customers in text, not in XBRL)."
    assert line in write_memo(real, writer="template")[0]
    assert line not in write_memo(plain, writer="template")[0]


def test_memo_wording_fixes():
    from src.memo import money
    assert money(-141.0) == "-$141.0M"
    ground = Borrower(name="G", collateral_location="ground", cash=10, annual_burn=1, cfads=5, debt_service=2,
                      loan=10, collateral_value=50)
    text = write_memo(build_credit_file(ground), writer="template")[0]
    assert "ground collateral can be repossessed" in text
    assert "keep the satellite earning" not in text
    assert "Maintain property and third-party liability insurance" in text
    assert "not available of revenue" not in text


def test_every_field_has_a_plain_english_label():
    from src.extract import FIELD_NAMES
    from src.memo import FIELD_LABELS
    assert set(FIELD_LABELS) == set(FIELD_NAMES)
    # Labels must not add numbers the memo number check can't trace (24 is a known label number).
    assert all(n == "24" for v in FIELD_LABELS.values() for n in __import__("re").findall(r"\d+", v))
