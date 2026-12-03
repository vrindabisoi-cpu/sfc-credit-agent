"""Property test: making any single input riskier must never LOWER the total score,
and never move the decision to a safer one (Refer / decline -> Approve, say).

For each of the 3 sample borrowers, plus one test-only borrower with a SIGNED launch
agreement and status "proven", every input is pushed in its risky direction
(small and large steps), one at a time, and re-scored with the current model.
Equal is allowed (e.g. a sub-score already at its 100 cap can't go higher).

Unknown values (None) are skipped: "unknown" is not a direction of risk.
"""

from dataclasses import replace

import pytest

from src.borrower import Borrower
from src.samples import ALL_SAMPLES
from src.scoring import score_borrower

# Test-only borrower (not in src/samples.py, so not shown in the app). None of the 3 samples
# has a signed launch agreement, so this one covers the signed-agreement paths: losing the
# agreement, and a worse launch status while the agreement is signed. Mid-range values
# keep most sub-scores away from their 0 and 100 caps, so changes are visible.
SIGNED_PROVEN = Borrower(
    name="Signed Payload Co (fictional, test only)",
    cash=40, annual_burn=12, cfads=18, debt_service=12, debt_maturing_24m=20,
    revenue=60, backlog=120, top_customer_pct=35, milestone_dependent_pct=30,
    loan=45, collateral_value=70, useful_life_years=10, tenor_years=6, collateral_location="on-orbit",
    uptime_pct=97, insurance_pct=70, launch_status="proven", launch_provider="SpaceX Falcon 9",
    launch_agreement_signed=True, license="granted", spv=True, step_in_rights=True,
)
# Test-only, like a cash-rich growth company: negative cash flow (DSCR < 0) but about
# 60 months of runway, so the decision sits just on the "relies on cash reserves" side of the
# 24-month line. Lower cash or higher burn must push it to decline, never the other way.
CASH_RICH_BURNER = Borrower(
    name="Reserve Rocket Co (fictional, test only)",
    cash=800, annual_burn=160, cfads=-140, debt_service=19, debt_maturing_24m=0,
    revenue=600, backlog=1800, top_customer_pct=20, milestone_dependent_pct=25,
    loan=90, collateral_value=130, useful_life_years=20, tenor_years=6, collateral_location="ground",
    uptime_pct=97, insurance_pct=100, launch_status="operational", license="granted",
    spv=True, step_in_rights=True,
)
BORROWERS = ALL_SAMPLES + [SIGNED_PROVEN, CASH_RICH_BURNER]

# Numeric inputs where LOWER is riskier, and where HIGHER is riskier.
LOWER_IS_RISKIER = ["cash", "cfads", "revenue", "backlog", "collateral_value",
                    "useful_life_years", "uptime_pct", "insurance_pct"]
HIGHER_IS_RISKIER = ["annual_burn", "debt_service", "debt_maturing_24m", "top_customer_pct",
                     "milestone_dependent_pct", "loan", "tenor_years"]
PERCENT_FIELDS = ["top_customer_pct", "milestone_dependent_pct", "uptime_pct", "insurance_pct"]

# Text inputs: safest first, riskiest last.
LADDERS = {
    "launch_status": ["operational", "proven", "emerging", "unproven"],
    "license": ["granted", "pending", "not filed"],
    "collateral_location": ["ground", "mixed", "on-orbit"],
}

# Yes/no protections: losing them is riskier.
PROTECTIONS = ["spv", "step_in_rights", "launch_agreement_signed"]


def riskier_values(field, value):
    """Every riskier value to try for one field, or [] if there is nothing riskier."""
    if field in LOWER_IS_RISKIER:
        candidates = [value * 0.9, value * 0.5, value - 1, 0]
        return sorted({v for v in candidates if 0 <= v < value})
    if field in HIGHER_IS_RISKIER:
        candidates = [value * 1.1, value * 2, value + 1, value + 50]
        if field in PERCENT_FIELDS:
            candidates = [min(v, 100) for v in candidates]
        return sorted({v for v in candidates if v > value})
    if field in LADDERS:
        ladder = LADDERS[field]
        return ladder[ladder.index(value) + 1:]
    if field in PROTECTIONS:
        return [False] if value is True else []
    return []


def cases():
    for b in BORROWERS:
        for field in LOWER_IS_RISKIER + HIGHER_IS_RISKIER + list(LADDERS) + PROTECTIONS:
            value = getattr(b, field)
            if value is None:
                continue
            for risky in riskier_values(field, value):
                yield pytest.param(b, field, risky, id="{}-{}-{}".format(b.name.split()[0], field, risky))


def test_every_field_is_covered():
    """If a new Borrower field is added, this test makes us decide its risky direction."""
    from src.extract import FIELD_NAMES
    covered = set(LOWER_IS_RISKIER + HIGHER_IS_RISKIER + list(LADDERS) + PROTECTIONS)
    not_scored = {"launch_provider"}   # display only
    # Valuation inputs don't change the score yet; their direction is tested in test_valuation.py.
    not_scored |= {"asset_annual_revenue", "asset_annual_opex", "contract_years_remaining", "discount_rate_pct",
                   "equipment_only_value", "recovery_cost_pct", "transfer_delay_months"}
    assert set(FIELD_NAMES) == covered | not_scored


def test_each_sample_has_cases_for_most_fields():
    fields_tested = {(c.values[0].name, c.values[1]) for c in cases()}
    for b in BORROWERS:
        assert len([f for name, f in fields_tested if name == b.name]) >= 15


def test_signed_borrower_covers_the_signed_paths():
    tested = {(c.values[1], c.values[2]) for c in cases() if c.values[0] is SIGNED_PROVEN}
    assert ("launch_agreement_signed", False) in tested
    assert ("launch_status", "emerging") in tested and ("launch_status", "unproven") in tested


@pytest.mark.parametrize("borrower, field, risky_value", list(cases()))
def test_riskier_input_never_lowers_total(borrower, field, risky_value):
    before = score_borrower(borrower)["total"]
    after = score_borrower(replace(borrower, **{field: risky_value}))["total"]
    assert after >= before, "{}: {} -> {} lowered the score {} -> {}".format(
        borrower.name, field, risky_value, before, after)


DECISION_RANK = {"Approve": 0, "Approve with conditions": 1, "Refer / decline": 2}


@pytest.mark.parametrize("borrower, field, risky_value", list(cases()))
def test_riskier_input_never_gives_a_safer_decision(borrower, field, risky_value):
    before = score_borrower(borrower)["decision"]
    after = score_borrower(replace(borrower, **{field: risky_value}))["decision"]
    assert DECISION_RANK[after] >= DECISION_RANK[before], "{}: {} -> {} moved decision {} -> {}".format(
        borrower.name, field, risky_value, before, after)


def test_cash_rich_burner_crosses_the_runway_line():
    """Its base decision relies on cash reserves; enough lost cash must flip it to decline."""
    assert score_borrower(CASH_RICH_BURNER)["decision"] == "Approve with conditions"
    tested = {(c.values[1], c.values[2]) for c in cases() if c.values[0] is CASH_RICH_BURNER}
    assert ("cash", 0) in tested
    assert score_borrower(replace(CASH_RICH_BURNER, cash=0))["decision"] == "Refer / decline"
