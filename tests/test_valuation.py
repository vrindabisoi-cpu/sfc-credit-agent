"""Tests for src/valuation.py and how the valuation flows into flags, memo and agents."""

import json
from dataclasses import replace, fields as dataclass_fields

import pytest

from src.borrower import Borrower
from src.extract import find_with_rules
from src.memo import build_credit_file, write_memo, unsupported_numbers, SECTIONS
from src.samples import STRONG, WEAK, MIDDLE, ALL_SAMPLES
from src.scoring import score_borrower
from src import valuation
from src.valuation import value_asset, present_value, delay_factor, max_loan_for_lgd

VALUATION_FIELDS = ["asset_annual_revenue", "asset_annual_opex", "contract_years_remaining", "discount_rate_pct",
                    "equipment_only_value", "recovery_cost_pct", "transfer_delay_months"]

# A plain test asset: $10M a year net over 5 contract years (life 8) at 10%.
BASE = Borrower(name="Test", loan=30, collateral_value=60, useful_life_years=8, collateral_location="ground",
                asset_annual_revenue=15, asset_annual_opex=5, contract_years_remaining=5, discount_rate_pct=10,
                equipment_only_value=40, recovery_cost_pct=20, transfer_delay_months=12, spv=True,
                step_in_rights=True)


# ---------------------------------------------------------------------
# Building blocks
# ---------------------------------------------------------------------

def test_present_value_is_an_annuity():
    assert present_value(10, 5, 10) == pytest.approx(37.908, abs=0.001)
    assert present_value(10, 5, 0) == 50          # no discounting
    assert present_value(10, 0, 10) == 0


def test_delay_factor():
    assert delay_factor(12, 10) == pytest.approx(1 / 1.1)
    assert delay_factor(0, 10) == 1


# ---------------------------------------------------------------------
# Operating and renewal value
# ---------------------------------------------------------------------

def test_operating_value_uses_the_shorter_of_life_and_contract():
    v = value_asset(BASE)
    assert v["inputs"]["years_valued"] == 5
    assert v["operating_value"] == pytest.approx(37.91, abs=0.01)
    longer_contract = value_asset(replace(BASE, contract_years_remaining=20))
    assert longer_contract["inputs"]["years_valued"] == 8   # capped at the useful life


def test_renewal_value_runs_to_full_useful_life():
    assert value_asset(BASE)["renewal_value"] == pytest.approx(present_value(10, 8, 10), abs=0.01)


# ---------------------------------------------------------------------
# Recovery paths
# ---------------------------------------------------------------------

def test_spv_and_step_in_take_over_the_operating_asset():
    v = value_asset(BASE)
    expected = 37.908 * 0.8 / 1.1
    assert v["recovery_value"] == pytest.approx(expected, abs=0.01)
    assert v["recovery_method"].startswith("takeover")


@pytest.mark.parametrize("spv, step_in", [(True, False), (False, True), (False, False)])
def test_without_both_protections_only_equipment_is_sold(spv, step_in):
    v = value_asset(replace(BASE, spv=spv, step_in_rights=step_in))   # ground asset
    assert v["recovery_value"] == pytest.approx(40 * 0.8 / 1.1, abs=0.01)
    assert v["recovery_method"].startswith("sale of the equipment")


def test_in_orbit_without_spv_or_step_in_recovers_nothing():
    v = value_asset(replace(BASE, collateral_location="on-orbit", spv=False, step_in_rights=False))
    assert v["recovery_value"] == 0
    assert v["loss_given_default_pct"] == 100
    assert v["ltv_on_recovery_pct"] is None and "fully exposed" in v["reasons"]["ltv_on_recovery_pct"]
    assert "Nothing recoverable after a default: loss given default 100%" in v["flags"]


def test_in_orbit_with_one_protection_can_still_sell_equipment():
    v = value_asset(replace(BASE, collateral_location="on-orbit", spv=True, step_in_rights=False))
    assert v["recovery_value"] > 0


def test_mixed_location_without_protections_sells_equipment():
    v = value_asset(replace(BASE, collateral_location="mixed", spv=False, step_in_rights=False))
    assert v["recovery_value"] > 0


def test_negative_net_cash_flow_never_gives_negative_recovery():
    v = value_asset(replace(BASE, asset_annual_opex=50))
    assert v["operating_value"] < 0
    assert v["recovery_value"] == 0


# ---------------------------------------------------------------------
# Against the loan and the appraisal
# ---------------------------------------------------------------------

def test_ltv_and_loss_given_default():
    v = value_asset(BASE)
    recovery = v["recovery_value"]
    assert v["ltv_on_recovery_pct"] == pytest.approx(30 / recovery * 100, abs=0.01)
    assert v["loss_given_default_pct"] == pytest.approx((30 - recovery) / 30 * 100, abs=0.01)
    assert value_asset(replace(BASE, loan=10))["loss_given_default_pct"] == 0   # fully covered


def test_appraisal_flag_above_25_percent():
    recovery = value_asset(BASE)["recovery_value"]
    just_under = value_asset(replace(BASE, collateral_value=recovery * 1.24))
    just_over = value_asset(replace(BASE, collateral_value=recovery * 1.26))
    assert just_under["appraisal_above_recovery"] is False
    assert just_over["appraisal_above_recovery"] is True
    assert any("Appraised value is more than 25% above" in f for f in just_over["flags"])
    assert just_over["appraisal_gap_pct"] == pytest.approx(26, abs=0.05)


def test_high_loss_given_default_flag():
    v = value_asset(replace(BASE, loan=60))
    assert v["loss_given_default_pct"] > 40
    assert any(f.startswith("Loss given default about") for f in v["flags"])
    assert max_loan_for_lgd(v) == pytest.approx(v["recovery_value"] / 0.6)


# ---------------------------------------------------------------------
# Missing inputs and defaults: never crash
# ---------------------------------------------------------------------

def test_empty_borrower_gives_none_with_reasons():
    v = value_asset(Borrower(name="Empty"))
    for key in ["operating_value", "renewal_value", "ltv_on_recovery_pct", "loss_given_default_pct"]:
        assert v[key] is None
        assert v["reasons"][key]
    json.dumps(v)


def test_missing_equipment_value_explains_itself():
    v = value_asset(replace(BASE, step_in_rights=False, equipment_only_value=None))
    assert v["recovery_value"] is None
    assert "equipment-only value" in v["reasons"]["recovery_value"]


def test_missing_loan():
    v = value_asset(replace(BASE, loan=None))
    assert v["recovery_value"] is not None and v["loss_given_default_pct"] is None
    assert "loan" in v["reasons"]["loss_given_default_pct"]


def test_defaults_are_used_and_listed():
    b = replace(BASE, discount_rate_pct=None, recovery_cost_pct=None, transfer_delay_months=None)
    v = value_asset(b)
    assert v["inputs"]["discount_rate_pct"] == valuation.CONFIG["default_discount_rate_pct"] == 12
    assert v["inputs"]["recovery_cost_pct"] == 15 and v["inputs"]["transfer_delay_months"] == 12
    assert len(v["assumptions"]) == 3


def test_slider_overrides_beat_the_documents():
    v = value_asset(BASE, discount_rate_pct=5, recovery_cost_pct=30)
    assert v["inputs"]["discount_rate_pct"] == 5 and v["inputs"]["recovery_cost_pct"] == 30
    assert v["assumptions"] == []


# ---------------------------------------------------------------------
# Monotonicity: worse inputs never increase the recovery value
# ---------------------------------------------------------------------

VARIANTS = ALL_SAMPLES + [
    BASE,                                                               # takeover, ground
    replace(BASE, step_in_rights=False),                                # equipment only
    replace(BASE, collateral_location="on-orbit", spv=False, step_in_rights=False),   # nothing
    replace(BASE, asset_annual_opex=14.5),                              # thin margin
]
WORSE = {   # field -> ways to make it worse
    "asset_annual_opex": lambda x: [x + 0.5, x * 1.5, x + 20],
    "discount_rate_pct": lambda x: [x + 1, x * 2, 40],
    "transfer_delay_months": lambda x: [x + 1, x * 2, 60],
    "recovery_cost_pct": lambda x: [x + 5, x * 2, 100],
}


def monotonic_cases():
    for b in VARIANTS:
        for field, worse in WORSE.items():
            for value in worse(getattr(b, field)):
                yield pytest.param(b, field, value, id="{}-{}-{}".format(b.name.split()[0], field, value))


@pytest.mark.parametrize("b, field, worse_value", list(monotonic_cases()))
def test_worse_input_never_increases_recovery(b, field, worse_value):
    before = value_asset(b)
    after = value_asset(replace(b, **{field: worse_value}))
    assert after["recovery_value"] <= before["recovery_value"] + 1e-9
    assert after["loss_given_default_pct"] >= before["loss_given_default_pct"] - 1e-9


@pytest.mark.parametrize("b, field, worse_value",
                         [c for c in monotonic_cases() if c.values[1] in ("asset_annual_opex", "discount_rate_pct")])
def test_worse_input_never_increases_operating_value_when_profitable(b, field, worse_value):
    before = value_asset(b)["operating_value"]
    after = value_asset(replace(b, **{field: worse_value}))["operating_value"]
    if before > 0 and field == "asset_annual_opex":
        assert after <= before
    if before > 0 and field == "discount_rate_pct":
        assert after <= before


# ---------------------------------------------------------------------
# The samples tell the intended stories
# ---------------------------------------------------------------------

def test_nebula_recovers_almost_nothing():
    v = value_asset(WEAK)
    assert v["recovery_value"] == 0 and v["loss_given_default_pct"] == 100


def test_groundlink_relies_on_equipment_value():
    v = value_asset(MIDDLE)
    assert v["recovery_method"].startswith("sale of the equipment")
    assert v["loss_given_default_pct"] > 40
    assert value_asset(replace(MIDDLE, equipment_only_value=60))["loss_given_default_pct"] == 0


def test_orbital_relay_is_well_covered():
    v = value_asset(STRONG)
    assert v["recovery_method"].startswith("takeover") and v["loss_given_default_pct"] == 0
    assert v["flags"] == []


# ---------------------------------------------------------------------
# Rest of the pipeline
# ---------------------------------------------------------------------

def test_valuation_does_not_change_the_risk_score():
    for b in ALL_SAMPLES:
        stripped = replace(b, **{f: None for f in VALUATION_FIELDS})
        with_v, without_v = score_borrower(b), score_borrower(stripped)
        for key in ["total", "grade", "decision", "overrides", "categories", "sub_scores", "missing_data"]:
            assert with_v[key] == without_v[key], key


def test_valuation_flags_appear_with_the_risk_flags():
    flags = score_borrower(MIDDLE)["flags"]
    assert any(f.startswith("Loss given default about 43%") for f in flags)


def test_memo_has_a_valuation_section_between_collateral_and_space_risks():
    assert SECTIONS[3:6] == ["4. Collateral and recovery", "5. Valuation", "6. Space-specific risks"]
    for b in ALL_SAMPLES:
        cf = build_credit_file(b)
        text, _ = write_memo(cf, writer="template")
        section = text.split("## 5. Valuation")[1].split("## 6.")[0]
        assert "Operating value" in section and "Recovery value" in section and "Loss given default" in section
        assert unsupported_numbers(text, cf) == []


def test_memo_condition_when_loss_given_default_is_high():
    # Groundlink: cutting to the maximum advance also fixes the LGD, so it is one condition.
    texts = [c["text"] for c in build_credit_file(MIDDLE)["conditions"]]
    assert "This also keeps loss given default within 40% (now 43.1% [calculated])." in texts[0]
    assert not any(t.startswith("Limit the loan") for t in texts)
    # Nebula: nothing to recover.
    texts = [c["text"] for c in build_credit_file(WEAK)["conditions"]]
    assert any(t.startswith("Add recoverable security before funding") for t in texts)
    # A loan inside the maximum advance but with a high LGD gets its own condition.
    b = replace(BASE, loan=25, collateral_value=200, equipment_only_value=20, step_in_rights=False)
    v = value_asset(b)
    assert v["loss_given_default_pct"] > 40
    texts = [c["text"] for c in build_credit_file(b)["conditions"]]
    assert any(t.startswith("Limit the loan to ${:.1f}M".format(max_loan_for_lgd(v))) for t in texts)


def test_memo_cites_defaults_as_default():
    b = replace(MIDDLE, discount_rate_pct=None)
    text, _ = write_memo(build_credit_file(b), writer="template")
    assert "at a 12% discount rate [default]" in text
    assert "Assumption: Discount rate (%) not in the documents; default of 12 used." in text


def test_memo_handles_missing_valuation_inputs():
    b = replace(MIDDLE, **{f: None for f in VALUATION_FIELDS})
    cf = build_credit_file(b)
    text, _ = write_memo(cf, writer="template")
    assert "Operating value: not available (asset revenue or operating costs not in the documents)." in text
    assert unsupported_numbers(text, cf) == []


def test_extraction_rules_for_valuation_sentences():
    text = ("The financed stations earn contracted revenue of US$14.0 million per year, with asset operating "
            "costs of $5.0 million per year.\nThe remaining contract term is 8 years.\n"
            "After a default, the lender would need about 12 months to take over or sell the asset.\n"
            "Recovery costs, including legal, transition and remarketing costs, are estimated at 15% of the value.\n"
            "We use a discount rate of 12%.\nThe hardware has an equipment-only value of $30.0 million.")
    found = {f: item["value"] for f, item in find_with_rules({"doc.txt": text}).items()}
    assert {k: found.get(k) for k in VALUATION_FIELDS} == {
        "asset_annual_revenue": 14.0, "asset_annual_opex": 5.0, "contract_years_remaining": 8.0,
        "discount_rate_pct": 12.0, "equipment_only_value": 30.0, "recovery_cost_pct": 15.0,
        "transfer_delay_months": 12.0}
    # The new sentences must not be mistaken for existing fields.
    for field in ["revenue", "collateral_value", "insurance_pct", "cfads", "debt_service"]:
        assert field not in found


def test_every_valuation_field_is_on_the_borrower():
    names = {f.name for f in dataclass_fields(Borrower)}
    assert set(VALUATION_FIELDS) <= names


def test_analyst_agent_runs_the_valuation_and_logs_it():
    from src.agents import run_pipeline
    import os
    folder = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "samples", "groundlink_stations")
    result = run_pipeline(folder, MIDDLE.name, use_llm=False, writer="template")
    assert result["analysis"]["valuation"] == value_asset(MIDDLE)
    assert result["credit_file"]["valuation"] == result["analysis"]["valuation"]
    entry = next(e for e in result["audit_trail"]["entries"] if e["step"] == "value asset")
    assert entry["agent"] == "Analyst"
    assert entry["summary"] == "operating $44.7M, recovery $22.8M (sale of the equipment only), loss given default 43.1%"
