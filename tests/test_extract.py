"""Tests for src/extract.py. The LLM is never called for real: use_llm=False or a fake client."""

import json
import os
from types import SimpleNamespace

import pytest

from src.borrower import Borrower
from src import extract
from src.extract import (extract_borrower, find_with_rules, verify_llm_fields, save_evidence,
                         read_document, sha256_of, FIELD_NAMES)
from src.samples import STRONG, WEAK, MIDDLE
from src.scoring import score_borrower

ROOT = os.path.dirname(os.path.dirname(__file__))
SAMPLE_DIR = os.path.join(ROOT, "data", "samples")
CASES = [("orbital_relay", STRONG), ("nebula_launchworks", WEAK), ("groundlink_stations", MIDDLE)]


def run(folder, sample):
    return extract_borrower(os.path.join(SAMPLE_DIR, folder), sample.name, use_llm=False)


def rules_on(text, doc="doc.txt"):
    """Run the rules on one piece of text and return {field: value}."""
    return {f: item["value"] for f, item in find_with_rules({doc: text}).items()}


# ---------- Sample folders reproduce src/samples.py ----------

@pytest.mark.parametrize("folder, sample", CASES)
def test_extraction_reproduces_sample(folder, sample):
    borrower, _ = run(folder, sample)
    assert borrower == sample


@pytest.mark.parametrize("folder, sample", CASES)
def test_extracted_borrower_scores_the_same(folder, sample):
    borrower, _ = run(folder, sample)
    assert score_borrower(borrower) == score_borrower(sample)


@pytest.mark.parametrize("folder, sample", CASES)
def test_every_value_has_a_quote_from_its_document(folder, sample):
    _, evidence = run(folder, sample)
    texts = {name: read_document(os.path.join(SAMPLE_DIR, folder, name))
             for name in os.listdir(os.path.join(SAMPLE_DIR, folder))}
    for field, item in evidence["fields"].items():
        if item["method"] in ("missing", "not applicable"):
            assert item["value"] is None and item["quote"] is None
        else:
            assert item["method"] == "rules"
            assert item["quote"] in texts[item["document"]], field


@pytest.mark.parametrize("folder, sample", CASES)
def test_document_hashes_recorded(folder, sample):
    _, evidence = run(folder, sample)
    assert len(evidence["documents"]) == 3
    for doc in evidence["documents"]:
        text = read_document(os.path.join(SAMPLE_DIR, folder, doc["name"]))
        assert doc["sha256"] == sha256_of(text)
        assert doc["characters"] == len(text)


# ---------- Yes/no phrasing ----------

def test_negative_spv_and_step_in_give_false():
    found = rules_on("Structure: There is no special purpose vehicle for this deal.\n"
                     "The facility does not include step-in rights for the lender.")
    assert found["spv"] is False
    assert found["step_in_rights"] is False


def test_positive_spv_and_step_in_give_true():
    found = rules_on("The satellites are held in Acme SPV LLC, a bankruptcy-remote special purpose entity.\n"
                     "The lender has step-in rights after default.")
    assert found["spv"] is True
    assert found["step_in_rights"] is True


def test_nebula_negative_phrasing_from_documents():
    _, evidence = run("nebula_launchworks", WEAK)
    assert evidence["fields"]["spv"]["value"] is False
    assert evidence["fields"]["step_in_rights"]["value"] is False
    assert "no special purpose vehicle" in evidence["fields"]["spv"]["quote"]


# ---------- Individual rules ----------

def test_billions_are_converted_to_millions():
    assert rules_on("Cash and cash equivalents were $1.25 billion.")["cash"] == pytest.approx(1250)


def test_commas_in_numbers():
    assert rules_on("Backlog totaled $1,200.5 million at year end.")["backlog"] == pytest.approx(1200.5)


def test_cash_provided_by_operations_means_zero_burn():
    assert rules_on("Net cash provided by operating activities was $12.0 million.")["annual_burn"] == 0


@pytest.mark.parametrize("sentence, status", [
    ("The fleet has been on orbit since 2019.", "operational"),
    ("The satellite will launch on Falcon 9.", "proven"),
    ("We booked a ride with an emerging launch provider.", "emerging"),
    ("The rocket has not completed its maiden flight.", "unproven"),
])
def test_launch_status_keywords(sentence, status):
    assert rules_on(sentence)["launch_status"] == status


def test_operational_beats_falcon_9_mention():
    assert rules_on("It was launched on Falcon 9.\nIt has been operational since 2020.")["launch_status"] == "operational"


# ---------- Missing data ----------

def test_missing_fields_are_reported_not_crashed_on(tmp_path):
    doc = tmp_path / "short.txt"
    doc.write_text("Total revenues were $12.0 million.\nTenor: 4 years\n")
    borrower, evidence = extract_borrower(str(doc), "Short Co", use_llm=False)
    assert borrower.revenue == 12 and borrower.tenor_years == 4
    assert borrower.cash is None
    assert "cash" in evidence["missing_fields"]
    assert len(evidence["missing_fields"]) == len(FIELD_NAMES) - 2
    assert evidence["fields"]["cash"] == {"value": None, "quote": None, "document": None, "method": "missing"}
    score_borrower(borrower)   # a mostly empty borrower still scores


def test_nebula_reports_missing_uptime():
    _, evidence = run("nebula_launchworks", WEAK)
    assert evidence["missing_fields"] == ["uptime_pct"]


def test_empty_document(tmp_path):
    doc = tmp_path / "empty.txt"
    doc.write_text("")
    borrower, evidence = extract_borrower(str(doc), "Empty", use_llm=False)
    assert evidence["missing_fields"] == FIELD_NAMES


# ---------- Other file types ----------

def test_html_document(tmp_path):
    page = tmp_path / "report.html"
    page.write_text("<html><body><p>Constellation <b>availability was 97.5%</b> last year.</p>"
                    "<p>Tenor: 6 years</p></body></html>")
    borrower, evidence = extract_borrower(str(page), "Html Co", use_llm=False)
    assert borrower.tenor_years == 6
    assert evidence["fields"]["tenor_years"]["document"] == "report.html"


def make_pdf(path, lines):
    """Write a tiny one-page PDF containing the given lines of text (no extra packages)."""
    content = "BT /F1 12 Tf 72 720 Td 14 TL " + " ".join("({}) '".format(l) for l in lines) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        "<< /Length {} >>\nstream\n{}\nendstream".format(len(content), content),
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = "%PDF-1.4\n"
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += "{} 0 obj\n{}\nendobj\n".format(i, body)
    xref = len(out)
    out += "xref\n0 {}\n0000000000 65535 f \n".format(len(objects) + 1)
    out += "".join("{:010d} 00000 n \n".format(o) for o in offsets)
    out += "trailer\n<< /Size {} /Root 1 0 R >>\nstartxref\n{}\n%%EOF\n".format(len(objects) + 1, xref)
    path.write_bytes(out.encode("latin-1"))


def test_pdf_document(tmp_path):
    pdf = tmp_path / "term_sheet.pdf"
    make_pdf(pdf, ["Facility Amount: US$75.0 million", "Tenor: 8 years"])
    borrower, _ = extract_borrower(str(pdf), "Pdf Co", use_llm=False)
    assert borrower.loan == 75
    assert borrower.tenor_years == 8


# ---------- LLM: quote verification (no real API call) ----------

DOCS = {"term_sheet.txt": "Facility Amount: US$58.0 million\nTenor: 7 years\n"}


def test_verified_llm_answer_is_kept():
    raw = {"loan": {"value": 58.0, "quote": "Facility Amount: US$58.0 million", "document": "term_sheet.txt"}}
    verified, dropped = verify_llm_fields(raw, DOCS)
    assert verified["loan"]["method"] == "llm"
    assert dropped == []


@pytest.mark.parametrize("item", [
    {"value": 60.0, "quote": "Facility Amount: US$60.0 million", "document": "term_sheet.txt"},  # invented quote
    {"value": 58.0, "quote": "Facility Amount: US$58.0 million", "document": "other.txt"},       # wrong document
    {"value": "58", "quote": "Facility Amount: US$58.0 million", "document": "term_sheet.txt"},  # wrong type
    {"value": 58.0, "quote": "", "document": "term_sheet.txt"},                                   # no quote
])
def test_unverified_llm_answers_are_dropped(item):
    verified, dropped = verify_llm_fields({"loan": item}, DOCS)
    assert verified == {}
    assert dropped[0]["field"] == "loan"


def fake_client(reply_text):
    """A stand-in for anthropic.Anthropic() that returns a fixed reply."""
    response = SimpleNamespace(stop_reason="end_turn",
                               content=[SimpleNamespace(type="text", text=reply_text)])
    create = lambda **kwargs: response
    return SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))


def test_llm_misreading_a_real_quote_is_dropped():
    folder = os.path.join(SAMPLE_DIR, "orbital_relay")
    reply = json.dumps({
        # Real quote, but 7.5 is not in it -> dropped, rule value 7 kept.
        "tenor_years": {"value": 7.5, "quote": "Tenor: 7 years", "document": "term_sheet.txt"},
        # Invented quote -> dropped, rule value kept.
        "cash": {"value": 999, "quote": "Cash was $999 million.", "document": "10k_excerpt.txt"},
    })
    borrower, evidence = extract_borrower(folder, STRONG.name, use_llm=True, client=fake_client(reply))
    assert borrower == STRONG
    assert evidence["fields"]["tenor_years"]["method"] == "rules"
    dropped = {d["field"]: d["reason"] for d in evidence["llm_dropped"]}
    assert set(dropped) == {"tenor_years", "cash"}
    assert "does not appear in its quote" in dropped["tenor_years"]
    assert evidence["conflicts"] == []


def test_llm_conflict_with_rules_keeps_rule_value():
    folder = os.path.join(SAMPLE_DIR, "orbital_relay")
    # Verified (real quote, 41 is in it) but wrong field: operating cash flow, not cash on hand.
    quote = "Net cash provided by operating activities was $41.0 million in 2025."
    reply = json.dumps({"cash": {"value": 41.0, "quote": quote, "document": "10k_excerpt.txt"}})
    borrower, evidence = extract_borrower(folder, STRONG.name, use_llm=True, client=fake_client(reply))
    assert borrower.cash == 80
    assert evidence["fields"]["cash"]["method"] == "rules"
    conflict = evidence["conflicts"][0]
    assert conflict["field"] == "cash" and conflict["kept"] == "rules"
    assert conflict["rules"]["value"] == 80 and conflict["llm"]["value"] == 41.0
    json.dumps(evidence)


def test_llm_agreeing_with_rules_is_not_a_conflict():
    folder = os.path.join(SAMPLE_DIR, "orbital_relay")
    reply = json.dumps({"tenor_years": {"value": 7, "quote": "Tenor: 7 years", "document": "term_sheet.txt"}})
    _, evidence = extract_borrower(folder, STRONG.name, use_llm=True, client=fake_client(reply))
    assert evidence["conflicts"] == []
    assert evidence["llm_dropped"] == []


def test_llm_fills_a_field_the_rules_missed(tmp_path):
    doc = tmp_path / "report.txt"
    doc.write_text("The constellation was available 97.5% of the time last year.\n")
    reply = json.dumps({"uptime_pct": {"value": 97.5, "document": "report.txt",
                                       "quote": "The constellation was available 97.5% of the time last year."}})
    borrower, evidence = extract_borrower(str(doc), "Fill Co", use_llm=True, client=fake_client(reply))
    assert borrower.uptime_pct == 97.5
    assert evidence["fields"]["uptime_pct"]["method"] == "llm"


@pytest.mark.parametrize("value, quote", [
    (58.0, "Facility Amount: US$58.0 million"),
    (1250, "Cash and cash equivalents were $1.25 billion."),
    (1200.5, "Backlog totaled $1,200.5 million."),
    (99.5, "Availability was 99.5% over the year."),
])
def test_number_found_in_quote(value, quote):
    assert any(extract.same_value(value, n) for n in extract.numbers_in(quote))


def test_number_not_found_in_quote():
    assert not any(extract.same_value(7.5, n) for n in extract.numbers_in("Tenor: 7 years"))


def test_llm_failure_falls_back_to_rules():
    def broken(**kwargs):
        raise ConnectionError("no network")
    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=broken)))
    borrower, evidence = extract_borrower(os.path.join(SAMPLE_DIR, "orbital_relay"), STRONG.name,
                                          use_llm=True, client=client)
    assert borrower == STRONG
    assert "no network" in evidence["llm_error"]


def test_llm_only_sees_credit_sentences():
    sentences = extract.credit_sentences({"a.txt": "The weather was nice.\nBacklog totaled $5.0 million."})
    assert sentences == ["[a.txt] Backlog totaled $5.0 million."]


# ---------- Saving ----------

def test_save_evidence_writes_json(tmp_path):
    _, evidence = run("orbital_relay", STRONG)
    path = save_evidence(evidence, str(tmp_path / "evidence.json"))
    with open(path) as f:
        loaded = json.load(f)
    assert loaded["borrower"] == STRONG.name
    assert loaded["fields"]["loan"]["value"] == 58
    assert loaded["missing_fields"] == []


# ---------- Launch agreement, launch provider and collateral location ----------

@pytest.mark.parametrize("sentence, value", [
    ("The company has not yet signed a launch services agreement.", False),
    ("A launch services agreement has not been signed.", False),
    ("There is no launch services agreement in place.", False),
    ("The company signed a launch services agreement with Corvid Launch in May.", True),
    ("A launch services agreement was executed in March.", True),
])
def test_launch_agreement_wording(sentence, value):
    assert rules_on(sentence)["launch_agreement_signed"] is value


def test_launch_provider_kept_as_written():
    assert rules_on("Launch provider: SpaceX Falcon 9.")["launch_provider"] == "SpaceX Falcon 9"
    assert rules_on("Launch provider: Corvid Launch Aster-1 (first flight 2026).")["launch_provider"] == \
        "Corvid Launch Aster-1"


@pytest.mark.parametrize("sentence, location", [
    ("The pledged collateral is in orbit.", "on-orbit"),
    ("After launch the collateral will be in orbit.", "on-orbit"),
    ("All collateral is ground-based.", "ground"),
    ("The collateral is split between ground stations and two satellites.", "mixed"),
])
def test_collateral_location_wording(sentence, location):
    assert rules_on(sentence)["collateral_location"] == location


def test_not_applicable_fields_reported_separately():
    _, evidence = run("groundlink_stations", MIDDLE)
    assert evidence["not_applicable_fields"] == ["launch_provider", "launch_agreement_signed"]
    assert evidence["fields"]["launch_agreement_signed"]["method"] == "not applicable"
    assert "launch_agreement_signed" not in evidence["missing_fields"]


def test_missing_launch_agreement_is_missing_when_needed(tmp_path):
    doc = tmp_path / "doc.txt"
    doc.write_text("We booked a ride with an emerging launch provider.\n")
    _, evidence = extract_borrower(str(doc), "Pre-launch Co", use_llm=False)
    assert "launch_agreement_signed" in evidence["missing_fields"]


def test_llm_launch_provider_must_appear_in_quote():
    docs = {"r.txt": "Launch provider: SpaceX Falcon 9.\n"}
    good = {"launch_provider": {"value": "SpaceX Falcon 9", "quote": "Launch provider: SpaceX Falcon 9.",
                                "document": "r.txt"}}
    bad = {"launch_provider": {"value": "Rocket Lab Electron", "quote": "Launch provider: SpaceX Falcon 9.",
                               "document": "r.txt"}}
    assert "launch_provider" in verify_llm_fields(good, docs)[0]
    assert verify_llm_fields(bad, docs)[1][0]["field"] == "launch_provider"
