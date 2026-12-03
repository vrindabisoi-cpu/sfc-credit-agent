"""Tests for src/stress.py."""

import copy
import json

import pytest

from src.borrower import Borrower
from src.scoring import score_borrower
from src.stress import Scenario, apply_scenario, lost_revenue, run_stress_tests, PRESETS
from src.samples import STRONG, WEAK, MIDDLE, ALL_SAMPLES

BASE = Scenario("Base")


def by_name(results):
    return {r["scenario"]: r for r in results}


# ---------- Base scenario changes nothing ----------

@pytest.mark.parametrize("b", ALL_SAMPLES)
def test_base_equals_unstressed_score(b):
    base = by_name(run_stress_tests(b))["Base"]
    plain = score_borrower(b)
    assert base["total"] == plain["total"]
    assert base["decision"] == plain["decision"]
    assert apply_scenario(b, BASE) == b


# ---------- The original borrower is never modified ----------

@pytest.mark.parametrize("b", ALL_SAMPLES)
def test_original_not_modified(b):
    before = copy.deepcopy(b)
    run_stress_tests(b)
    apply_scenario(b, Scenario("Huge", 90, 100, 12, 12, 90))
    assert b == before


def test_base_skips_stress_even_when_debt_is_not_covered():
    # Cash-generative but cfads < debt_service: stressing would create a burn.
    b = Borrower(name="t", revenue=100, cash=50, annual_burn=0, cfads=10, debt_service=15,
                 collateral_value=100, loan=60)
    assert apply_scenario(b, BASE) == b
    assert by_name(run_stress_tests(b))["Base"]["total"] == score_borrower(b)["total"]
    # Any real stress, however small, still applies the burn rule.
    tiny = apply_scenario(b, Scenario("tiny", collateral_haircut_pct=1))
    assert tiny.annual_burn == pytest.approx(5)


def test_apply_returns_a_new_object():
    assert apply_scenario(STRONG, BASE) is not STRONG


# ---------- Lost revenue ----------

def test_lost_revenue_adds_the_three_causes():
    b = Borrower(name="t", revenue=120, milestone_dependent_pct=50)
    s = Scenario("x", revenue_drop_pct=10, outage_months=1, payment_delay_months=6)
    # 12 (drop) + 10 (outage) + 120 * 6/12 * 50% = 30 (delay) = 52
    assert lost_revenue(b, s) == pytest.approx(52)


def test_lost_revenue_is_capped_at_total_revenue():
    b = Borrower(name="t", revenue=100, milestone_dependent_pct=100)
    s = Scenario("x", revenue_drop_pct=80, outage_months=6, payment_delay_months=12)
    assert lost_revenue(b, s) == 100


def test_cfads_and_collateral_change():
    b = Borrower(name="t", revenue=100, cfads=50, collateral_value=200, milestone_dependent_pct=0)
    stressed = apply_scenario(b, Scenario("x", revenue_drop_pct=10, extra_costs=5, collateral_haircut_pct=25))
    assert stressed.cfads == pytest.approx(50 - 10 * 0.6 - 5)   # 39
    assert stressed.collateral_value == pytest.approx(150)


# ---------- Burn rules ----------

def test_already_burning_adds_the_hit():
    b = Borrower(name="t", revenue=100, cfads=5, annual_burn=20)
    stressed = apply_scenario(b, Scenario("x", revenue_drop_pct=10, extra_costs=4))
    assert stressed.annual_burn == pytest.approx(20 + 6 + 4)


def test_cash_generative_no_burn_while_debt_is_covered():
    b = Borrower(name="t", revenue=100, cfads=30, annual_burn=0, debt_service=15)
    stressed = apply_scenario(b, Scenario("x", revenue_drop_pct=10, extra_costs=4))
    # new cfads = 30 - 6 - 4 = 20, still covers 15 of debt service
    assert stressed.annual_burn == 0


def test_cash_generative_debt_shortfall_becomes_burn():
    b = Borrower(name="t", revenue=100, cfads=30, annual_burn=0, debt_service=15)
    stressed = apply_scenario(b, Scenario("x", revenue_drop_pct=40, extra_costs=5))
    # new cfads = 30 - 24 - 5 = 1, so 15 - 1 = 14 of debt is paid from cash
    assert stressed.cfads == pytest.approx(1)
    assert stressed.annual_burn == pytest.approx(14)


def test_cash_generative_negative_cfads_burns_debt_plus_loss():
    b = Borrower(name="t", revenue=100, cfads=10, annual_burn=0, debt_service=15)
    stressed = apply_scenario(b, Scenario("x", revenue_drop_pct=50, extra_costs=10))
    # new cfads = 10 - 30 - 10 = -30, so burn = 15 - (-30) = 45
    assert stressed.annual_burn == pytest.approx(45)


def test_cash_generative_fallback_without_debt_service():
    b = Borrower(name="t", revenue=100, cfads=30, annual_burn=0)   # debt_service unknown
    small = apply_scenario(b, Scenario("x", revenue_drop_pct=10, extra_costs=4))   # hit = 10
    big = apply_scenario(b, Scenario("x", revenue_drop_pct=50, extra_costs=10))    # hit = 40
    assert small.annual_burn == 0
    assert big.annual_burn == pytest.approx(10)


def test_stressed_strong_sample_now_burns_cash():
    downside = PRESETS[1]
    stressed = apply_scenario(STRONG, downside)
    # Debt service 15 > stressed cfads 8.8, so the 6.2 gap is paid from cash.
    assert stressed.cfads < STRONG.debt_service
    assert stressed.annual_burn == pytest.approx(STRONG.debt_service - stressed.cfads)


# ---------- None handling ----------

def test_missing_revenue_leaves_cash_fields_unchanged():
    b = Borrower(name="t", cfads=30, annual_burn=0, collateral_value=100)
    stressed = apply_scenario(b, Scenario("x", 20, 5, 6, 0, 15))
    assert stressed.cfads == 30
    assert stressed.annual_burn == 0
    assert stressed.collateral_value == pytest.approx(85)   # still computable


def test_delay_with_missing_milestone_pct_leaves_cfads_unchanged():
    b = Borrower(name="t", revenue=100, cfads=30)
    assert apply_scenario(b, Scenario("x", payment_delay_months=6)).cfads == 30
    # Without a delay, milestone_dependent_pct isn't needed.
    assert apply_scenario(b, Scenario("x", revenue_drop_pct=10)).cfads == pytest.approx(24)


def test_empty_borrower_does_not_crash():
    results = run_stress_tests(Borrower(name="empty"))
    assert len(results) == len(PRESETS)
    json.dumps(results)


# ---------- Severe is never less risky than Downside ----------

@pytest.mark.parametrize("b", ALL_SAMPLES)
def test_scenarios_get_worse_in_order(b):
    r = by_name(run_stress_tests(b))
    assert r["Base"]["total"] <= r["Downside"]["total"] <= r["Severe"]["total"]


def test_results_are_json_friendly():
    for b in ALL_SAMPLES:
        json.dumps(run_stress_tests(b))
