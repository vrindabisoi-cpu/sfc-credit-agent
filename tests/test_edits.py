"""Tests for src/edits.py (manual overrides typed into the app's evidence table)."""

import os

import pytest

from src.edits import apply_edits, text_to_value, value_to_text
from src.extract import extract_borrower
from src.memo import build_credit_file, write_template_memo
from src.samples import MIDDLE
from src.scoring import score_borrower

FOLDER = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "samples", "groundlink_stations")


@pytest.fixture
def extracted():
    return extract_borrower(FOLDER, MIDDLE.name, use_llm=False)


def test_no_edits_changes_nothing(extracted):
    borrower, evidence = extracted
    new_borrower, new_evidence = apply_edits(MIDDLE.name, evidence, {})
    assert new_borrower == borrower
    assert new_evidence["fields"] == evidence["fields"]


def test_edited_value_is_manual_and_recalculates(extracted):
    _, evidence = extracted
    borrower, new_evidence = apply_edits(MIDDLE.name, evidence, {"debt_maturing_24m": "10"})
    item = new_evidence["fields"]["debt_maturing_24m"]
    assert item == {"value": 10.0, "quote": None, "document": None, "method": "manual"}
    assert new_evidence["fields"]["cash"]["method"] == "rules"     # untouched fields keep their source
    # $10M due against $30M cash no longer blocks a plain Approve.
    assert score_borrower(borrower)["decision"] == "Approve"
    assert "$10.0M [manual input]" in write_template_memo(build_credit_file(borrower, new_evidence))


def test_clearing_a_value_makes_it_missing(extracted):
    _, evidence = extracted
    borrower, new_evidence = apply_edits(MIDDLE.name, evidence, {"cash": ""})
    assert borrower.cash is None
    assert "cash" in new_evidence["missing_fields"]


@pytest.mark.parametrize("field, text, value", [
    ("cash", "1,250.5", 1250.5), ("cash", "$30", 30.0), ("uptime_pct", "97.5%", 97.5),
    ("spv", "Yes", True), ("step_in_rights", "no", False),
    ("license", "Granted", "granted"), ("launch_status", "proven", "proven"), ("cash", "  ", None),
])
def test_text_to_value(field, text, value):
    assert text_to_value(field, text) == value


@pytest.mark.parametrize("field, text", [("cash", "lots"), ("spv", "maybe"), ("license", "approved")])
def test_bad_input_gives_friendly_error(field, text):
    with pytest.raises(ValueError, match=field):
        text_to_value(field, text)


@pytest.mark.parametrize("field, value", [("cash", 30.0), ("spv", True), ("license", "granted"), ("uptime_pct", None)])
def test_value_round_trip(field, value):
    assert text_to_value(field, value_to_text(field, value)) == value
