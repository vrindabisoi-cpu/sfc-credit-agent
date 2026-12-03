"""Tests for src/pricing.py."""

import json

import pytest

from src.borrower import Borrower
from src.pricing import price_loan, price_under_stress, CONFIG
from src.scoring import score_borrower
from src.samples import STRONG, WEAK, MIDDLE, ALL_SAMPLES


def loan(**fields):
    return Borrower(name="t", **fields)


# ---------- Rate ----------

def test_zero_risk_gets_the_floor_spread():
    p = price_loan(loan(loan=100), {"total": 0})
    assert p["spread_bp"] == 150
    assert p["all_in_rate_pct"] == pytest.approx(4.30 + 1.50)


def test_spread_rises_with_risk():
    p = price_loan(loan(loan=100), {"total": 50})
    assert p["spread_bp"] == pytest.approx(150 + 9 * 50)        # 600 bp
    assert p["all_in_rate_pct"] == pytest.approx(4.30 + 6.00)
    assert p["annual_interest"] == pytest.approx(10.30)


def test_custom_base_rate():
    p = price_loan(loan(loan=100), {"total": 0}, base_rate_pct=5.0)
    assert p["all_in_rate_pct"] == pytest.approx(6.5)


# ---------- Advance rate and max loan ----------

def test_advance_rate_falls_with_risk():
    p = price_loan(loan(loan=50, collateral_value=100), {"total": 20})
    assert p["advance_rate_pct"] == pytest.approx(85 - 10)   # 75%
    assert p["max_loan"] == pytest.approx(75)
    assert p["requested_vs_max_pct"] == pytest.approx(66.7, abs=0.1)
    assert p["over_max"] is False


def test_worst_score_with_default_settings_stays_above_floor():
    # 85 - 0.5 x 100 = 35%, so the 30% floor is never reached with default settings.
    p = price_loan(loan(loan=50, collateral_value=100), {"total": 100})
    assert p["advance_rate_pct"] == pytest.approx(35)


def test_advance_rate_has_a_floor(monkeypatch):
    # Make the reduction steeper so the floor actually kicks in.
    monkeypatch.setitem(CONFIG, "advance_reduction_per_point", 1.0)
    p = price_loan(loan(loan=50, collateral_value=100), {"total": 80})   # 85 - 80 = 5%
    assert p["advance_rate_pct"] == CONFIG["min_advance_pct"]


def test_over_max_when_loan_too_big():
    p = price_loan(loan(loan=90, collateral_value=100), {"total": 0})   # max 85
    assert p["over_max"] is True
    assert p["requested_vs_max_pct"] > 100


def test_platform_fee():
    assert price_loan(loan(loan=100), {"total": 0})["platform_fee"] == pytest.approx(0.04)


# ---------- Missing data ----------

def test_missing_loan_and_collateral():
    p = price_loan(Borrower(name="empty"), {"total": 40})
    assert p["spread_bp"] is not None          # only needs the score
    for field in ["annual_interest", "max_loan", "requested_vs_max_pct", "over_max", "platform_fee"]:
        assert p[field] is None


def test_missing_score():
    p = price_loan(loan(loan=50, collateral_value=100), None)
    assert p["spread_bp"] is None
    assert p["annual_interest"] is None
    assert p["max_loan"] is None
    assert p["platform_fee"] == pytest.approx(0.02)


def test_zero_collateral_does_not_crash():
    p = price_loan(loan(loan=50, collateral_value=0), {"total": 10})
    assert p["max_loan"] == 0
    assert p["over_max"] is True
    assert p["requested_vs_max_pct"] is None


# ---------- Samples and stress ----------

def test_riskier_samples_pay_more():
    rates = [price_loan(b, score_borrower(b))["all_in_rate_pct"] for b in (STRONG, MIDDLE, WEAK)]
    assert rates[0] < rates[1] < rates[2]


def test_weak_sample_is_over_max():
    assert price_loan(WEAK, score_borrower(WEAK))["over_max"] is True


def test_price_under_stress_base_matches_plain_pricing():
    for b in ALL_SAMPLES:
        base = price_under_stress(b)[0]
        assert base["scenario"] == "Base"
        assert base["pricing"] == price_loan(b, score_borrower(b))


def test_stress_raises_rate_and_lowers_max_loan():
    results = {r["scenario"]: r["pricing"] for r in price_under_stress(STRONG)}
    assert results["Base"]["all_in_rate_pct"] < results["Severe"]["all_in_rate_pct"]
    assert results["Base"]["max_loan"] > results["Severe"]["max_loan"]


def test_everything_is_json_friendly():
    for b in ALL_SAMPLES:
        json.dumps(price_loan(b, score_borrower(b)))
        json.dumps(price_under_stress(b))
    json.dumps(price_loan(Borrower(name="empty"), None))
