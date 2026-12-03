"""Tests for src/scoring.py."""

import json
from dataclasses import replace

import pytest

from src.borrower import Borrower
from src import scoring
from src.scoring import score_borrower, interpolate, decide, APPROVE, CONDITIONS, DECLINE, CONFIG
from src.samples import STRONG, WEAK, MIDDLE, ALL_SAMPLES


# ---------- Interpolation edge cases ----------

def test_interpolate_endpoints():
    assert interpolate(2.0, good=2.0, bad=0.8) == 0      # DSCR at "good"
    assert interpolate(0.8, good=2.0, bad=0.8) == 100    # DSCR at "bad"


def test_interpolate_midpoint_both_directions():
    assert interpolate(75, good=50, bad=100) == pytest.approx(50)   # LTV: higher is worse
    assert interpolate(1.4, good=2.0, bad=0.8) == pytest.approx(50)  # DSCR: lower is worse


def test_interpolate_clamps_outside_range():
    assert interpolate(5.0, good=2.0, bad=0.8) == 0      # better than good
    assert interpolate(0.1, good=2.0, bad=0.8) == 100    # worse than bad
    assert interpolate(-10, good=3, bad=-1) == 100      # life buffer far negative


def test_interpolate_rejects_equal_endpoints():
    with pytest.raises(ValueError):
        interpolate(1, good=1, bad=1)


# ---------- Text and structure sub-scores ----------

def test_launch_and_license_lookup():
    b = Borrower(name="t", launch_status="emerging", license="pending",
                 launch_agreement_signed=True)   # signed: no agreement penalty, pure table lookup
    subs, _ = scoring.sub_scores(b)
    assert subs["launch_status"]["score"] == 55
    assert subs["license"]["score"] == 60


@pytest.mark.parametrize("spv, step_in, expected", [
    (True, True, 0), (True, False, 50), (False, True, 50), (False, False, 100), (None, True, 50),
])
def test_structure_score(spv, step_in, expected):
    assert scoring.structure_score(Borrower(name="t", spv=spv, step_in_rights=step_in)) == expected


# ---------- None handling ----------

def test_missing_inputs_score_60_and_are_listed():
    b = Borrower(name="t", cfads=30)   # debt_service missing, so DSCR is None
    subs, missing = scoring.sub_scores(b)
    assert subs["dscr"]["score"] == 60
    assert subs["dscr"]["missing"] is True
    assert "dscr" in missing


def test_unknown_text_value_counts_as_missing():
    subs, missing = scoring.sub_scores(Borrower(name="t", license="maybe"))
    assert subs["license"]["score"] == 60
    assert "license" in missing


def test_empty_borrower_does_not_crash():
    result = score_borrower(Borrower(name="empty"))
    assert 0 <= result["total"] <= 100
    assert len(result["missing_data"]) > 0
    assert any(f.startswith("Missing data:") for f in result["flags"])
    json.dumps(result)


def test_weak_sample_lists_missing_uptime():
    assert "uptime_pct" in score_borrower(WEAK)["missing_data"]


# ---------- Decision bands and grades ----------

@pytest.mark.parametrize("total, expected", [
    (10, APPROVE), (34.9, APPROVE), (35, CONDITIONS), (59.9, CONDITIONS), (60, DECLINE),
])
def test_decision_bands(total, expected):
    decision, overrides = decide(total, dscr=None, runway=None, ltv=None)
    assert decision == expected
    assert overrides == []


@pytest.mark.parametrize("total, grade", [
    (0, "A"), (19.9, "A"), (20, "B"), (34.9, "B"), (35, "C"), (50, "D"), (64.9, "D"), (65, "E"), (100, "E"),
])
def test_grades(total, grade):
    assert scoring.grade_for(total) == grade


# ---------- Override rules ----------

def test_override_low_dscr_blocks_approve():
    decision, overrides = decide(20, dscr=0.9, runway=99, ltv=50)
    assert decision == CONDITIONS
    assert len(overrides) == 1


def test_override_low_dscr_and_short_runway_declines():
    decision, overrides = decide(20, dscr=0.9, runway=6, ltv=50)
    assert decision == DECLINE
    assert len(overrides) == 1


def test_override_negative_dscr_with_short_runway_declines():
    # Runway 18 months: above the 12-month DSCR<1 rule, so only the negative-DSCR rule declines.
    decision, overrides = decide(20, dscr=-0.5, runway=18, ltv=50)
    assert decision == DECLINE
    assert overrides == ["Negative DSCR (cash flow below zero) and runway under 24 months: refer / decline"]


def test_negative_dscr_with_unknown_runway_declines():
    decision, _ = decide(20, dscr=-0.5, runway=None, ltv=50)
    assert decision == DECLINE


def test_negative_dscr_with_long_runway_is_capped_at_conditions():
    decision, overrides = decide(20, dscr=-0.5, runway=99, ltv=50)
    assert decision == CONDITIONS
    assert overrides == ["Negative DSCR with runway of 24 months or more: cannot be a plain Approve"]
    # Exactly at the threshold counts as long enough.
    assert decide(20, dscr=-0.5, runway=24, ltv=50)[0] == CONDITIONS
    assert decide(20, dscr=-0.5, runway=23.9, ltv=50)[0] == DECLINE
    # It only caps: a high score still declines.
    assert decide(70, dscr=-0.5, runway=99, ltv=50)[0] == DECLINE


def test_runway_threshold_is_in_config(monkeypatch):
    monkeypatch.setitem(CONFIG, "min_runway_for_negative_cfads", 36)
    assert decide(20, dscr=-0.5, runway=30, ltv=50)[0] == DECLINE


def test_cash_reserves_flag():
    rich = Borrower(name="Rich", cash=800, annual_burn=160, cfads=-140, debt_service=19, loan=90,
                    collateral_value=130)
    flags = score_borrower(rich)["flags"]
    assert "Negative operating cash flow; repayment relies on cash reserves" in flags
    poor = replace(rich, cash=100)   # runway 7.5 months
    assert "Negative operating cash flow; repayment relies on cash reserves" not in score_borrower(poor)["flags"]


def test_dscr_of_exactly_zero_is_not_negative():
    decision, _ = decide(20, dscr=0.0, runway=99, ltv=50)
    assert decision == CONDITIONS   # still blocked from Approve by DSCR < 1


def test_override_high_ltv_blocks_approve():
    decision, _ = decide(20, dscr=2.0, runway=99, ltv=101)
    assert decision == CONDITIONS


def test_override_debt_due_exceeds_cash_blocks_approve():
    decision, overrides = decide(20, dscr=2.0, runway=99, ltv=50, maturities=1.5)
    assert decision == CONDITIONS
    assert overrides == ["Debt due in 24 months exceeds cash: cannot be a plain Approve"]


def test_debt_due_equal_to_cash_does_not_trigger():
    decision, _ = decide(20, dscr=2.0, runway=99, ltv=50, maturities=1.0)
    assert decision == APPROVE


def test_middle_sample_needs_conditions():
    result = score_borrower(MIDDLE)
    assert result["decision"] == CONDITIONS
    assert len(result["overrides"]) == 1


def test_overrides_never_make_a_decision_better():
    decision, overrides = decide(70, dscr=0.5, runway=99, ltv=150)
    assert decision == DECLINE
    assert overrides == []


def test_overrides_ignore_missing_metrics():
    decision, _ = decide(20, dscr=None, runway=None, ltv=None)
    assert decision == APPROVE


# ---------- Custom weights ----------

def test_custom_weights_all_on_one_category():
    only_legal = {"financial": 0, "contracts": 0, "collateral": 0, "technical": 0, "legal": 1}
    result = score_borrower(WEAK, weights=only_legal)
    assert result["total"] == pytest.approx(result["categories"]["legal"], abs=0.1)


def test_weights_do_not_need_to_sum_to_100():
    defaults = score_borrower(MIDDLE)
    doubled = score_borrower(MIDDLE, weights={c: w * 2 for c, w in scoring.CONFIG["weights"].items()})
    assert doubled["total"] == defaults["total"]


def test_partial_weights_keep_other_defaults():
    result = score_borrower(MIDDLE, weights={"financial": 70})
    assert result["weights"]["financial"] == 70
    assert result["weights"]["legal"] == scoring.CONFIG["weights"]["legal"]


def test_zero_weights_rejected():
    with pytest.raises(ValueError):
        score_borrower(MIDDLE, weights={c: 0 for c in scoring.CONFIG["weights"]})


# ---------- Samples ----------

def test_samples_rank_in_order():
    assert score_borrower(STRONG)["total"] < score_borrower(MIDDLE)["total"] < score_borrower(WEAK)["total"]


def test_strong_approved_weak_declined():
    assert score_borrower(STRONG)["decision"] == APPROVE
    assert score_borrower(WEAK)["decision"] == DECLINE


def test_weak_flags_in_plain_english():
    flags = score_borrower(WEAK)["flags"]
    assert "DSCR 0.40x: cash flow does not cover debt payments" in flags
    assert "Runway about 4 months" in flags
    assert "Loan is larger than the collateral (LTV 125%)" in flags
    assert "One customer is 80% of revenue" in flags
    assert "License pending" in flags
    assert "No SPV" in flags
    assert "No step-in rights" in flags


def test_middle_flags_debt_due():
    assert "Debt due in 24 months exceeds cash on hand" in score_borrower(MIDDLE)["flags"]


def test_all_results_are_json_friendly():
    for b in ALL_SAMPLES:
        json.dumps(score_borrower(b))


# ---------- Launch risk (status + agreement penalty) and collateral location ----------

@pytest.mark.parametrize("fields, expected, agreement_missing", [
    ({"launch_status": "operational"}, 0, False),                                     # already launched
    ({"launch_status": "operational", "launch_agreement_signed": False}, 0, False),   # never a penalty
    ({"launch_status": "proven", "collateral_location": "ground"}, 15, False),       # ground: no penalty
    ({"launch_status": "proven", "launch_agreement_signed": True}, 15, False),       # signed: no penalty
    ({"launch_status": "proven", "launch_agreement_signed": False}, 40, False),      # 15 + 25
    ({"launch_status": "proven"}, 30, True),                                          # 15 + 15 (unknown)
    ({"launch_status": "emerging", "launch_agreement_signed": False}, 80, False),    # 55 + 25
    ({"launch_status": "unproven", "launch_agreement_signed": False}, 100, False),   # 90 + 25, capped
    ({"launch_status": None, "launch_agreement_signed": True}, 60, False),           # unknown status: 60
])
def test_launch_risk_score(fields, expected, agreement_missing):
    subs, missing_list = scoring.sub_scores(Borrower(name="t", **fields))
    assert subs["launch_status"]["score"] == expected
    assert ("launch_agreement_signed" in missing_list) is agreement_missing


def test_launch_risk_is_one_item():
    assert scoring.CONFIG["categories"]["technical"] == ["uptime_pct", "insurance_pct", "launch_status"]
    assert "launch_contract" not in score_borrower(MIDDLE)["sub_scores"]


def test_operational_signed_to_proven_never_lowers_technical():
    # The case that used to break: a signed agreement made a 0 appear in the average.
    before = Borrower(name="t", uptime_pct=95, insurance_pct=0, launch_status="operational",
                      launch_agreement_signed=True)
    after = replace(before, launch_status="proven")
    assert score_borrower(after)["categories"]["technical"] >= score_borrower(before)["categories"]["technical"]


@pytest.mark.parametrize("fields, expected", [
    ({"collateral_location": "ground"}, 0),
    ({"collateral_location": "mixed"}, 30),
    ({"collateral_location": "on-orbit", "spv": True, "step_in_rights": True}, 20),
    ({"collateral_location": "on-orbit", "spv": True, "step_in_rights": False}, 70),
    ({"collateral_location": "on-orbit", "spv": False, "step_in_rights": True}, 70),
    ({"collateral_location": "on-orbit"}, 70),   # unknown SPV / step-in is not protection
    ({"collateral_location": None}, 60),
    ({"collateral_location": "in space"}, 60),   # unknown value counts as missing
])
def test_collateral_location_score(fields, expected):
    subs, _ = scoring.sub_scores(Borrower(name="t", **fields))
    assert subs["collateral_location"]["score"] == expected


def test_collateral_location_is_in_collateral_category():
    assert "collateral_location" in scoring.CONFIG["categories"]["collateral"]


def test_not_applicable_fields():
    assert scoring.not_applicable_fields(STRONG) == ["launch_provider", "launch_agreement_signed"]
    assert scoring.not_applicable_fields(MIDDLE) == ["launch_provider", "launch_agreement_signed"]
    assert scoring.not_applicable_fields(WEAK) == []


def test_new_flags_for_nebula():
    flags = score_borrower(WEAK)["flags"]
    assert "No signed launch services agreement" in flags
    assert "Collateral is in orbit without SPV and step-in rights: hard to recover" in flags


def test_no_new_flags_when_protected_or_not_needed():
    for b in (STRONG, MIDDLE):
        flags = score_borrower(b)["flags"]
        assert "No signed launch services agreement" not in flags
        assert not any("hard to recover" in f for f in flags)


def test_not_applicable_fields_are_not_missing_data():
    assert "launch_agreement_signed" not in score_borrower(STRONG)["missing_data"]
    assert "launch_agreement_signed" not in score_borrower(MIDDLE)["missing_data"]


def test_unprotected_orbit_collateral_is_riskier_than_protected():
    protected = Borrower(name="t", collateral_location="on-orbit", spv=True, step_in_rights=True)
    exposed = Borrower(name="t", collateral_location="on-orbit", spv=True, step_in_rights=False)
    assert score_borrower(exposed)["categories"]["collateral"] > score_borrower(protected)["categories"]["collateral"]


# ---------- A known zero is not "unknown" ----------

def test_zero_cash_with_debt_due_is_worst_case_not_missing():
    result = score_borrower(Borrower(name="t", cash=0, debt_maturing_24m=45, annual_burn=0))
    sub = result["sub_scores"]["maturities_vs_cash"]
    assert sub["score"] == 100 and sub["missing"] is False and sub["value"] == "infinite"
    assert "maturities_vs_cash" not in result["missing_data"]
    assert "Debt due in 24 months exceeds cash on hand" in result["flags"]


def test_zero_collateral_is_worst_ltv():
    result = score_borrower(Borrower(name="t", loan=50, collateral_value=0))
    assert result["sub_scores"]["ltv_pct"]["score"] == 100
    assert "Loan is larger than the collateral (LTV infinite%)" in result["flags"]


def test_no_debt_service_is_best_dscr():
    assert score_borrower(Borrower(name="t", cfads=30, debt_service=0))["sub_scores"]["dscr"]["score"] == 0


def test_zero_over_zero_is_still_missing():
    result = score_borrower(Borrower(name="t", debt_maturing_24m=0, cash=0))
    assert result["sub_scores"]["maturities_vs_cash"]["missing"] is True


def test_zero_cash_blocks_plain_approve():
    decision = score_borrower(replace(STRONG, cash=0))["decision"]
    assert decision != "Approve"


def test_infinite_values_stay_json_friendly():
    import json
    json.dumps(score_borrower(Borrower(name="t", cash=0, debt_maturing_24m=10, loan=5, collateral_value=0)),
               allow_nan=False)
