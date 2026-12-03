"""Tests for src/metrics.py, including missing data and divide-by-zero cases."""

import json

import pytest

from src.borrower import Borrower
from src import metrics
from src.samples import STRONG, WEAK, MIDDLE, ALL_SAMPLES


# ---------- Normal calculations ----------

def test_runway_months_basic():
    b = Borrower(name="t", cash=30, annual_burn=60)  # burning 5/month
    assert metrics.runway_months(b) == pytest.approx(6)


def test_runway_is_capped_at_99_for_a_tiny_burn():
    b = Borrower(name="t", cash=80, annual_burn=6)   # 160 months uncapped
    assert metrics.runway_months(b) == 99


def test_runway_just_under_cap_is_not_changed():
    b = Borrower(name="t", cash=98, annual_burn=12)  # 98 months
    assert metrics.runway_months(b) == pytest.approx(98)


def test_runway_is_99_when_not_burning():
    b = Borrower(name="t", cash=30, annual_burn=0)
    assert metrics.runway_months(b) == 99


def test_dscr_basic():
    b = Borrower(name="t", cfads=30, debt_service=15)
    assert metrics.dscr(b) == pytest.approx(2.0)


def test_maturities_vs_cash_basic():
    b = Borrower(name="t", debt_maturing_24m=45, cash=30)
    assert metrics.maturities_vs_cash(b) == pytest.approx(1.5)


def test_backlog_cover_basic():
    b = Borrower(name="t", backlog=300, loan=60)
    assert metrics.backlog_cover(b) == pytest.approx(5.0)


def test_ltv_pct_basic():
    b = Borrower(name="t", loan=58, collateral_value=100)
    assert metrics.ltv_pct(b) == pytest.approx(58.0)


def test_life_buffer_basic_and_negative():
    assert metrics.life_buffer(Borrower(name="t", useful_life_years=15, tenor_years=7)) == 8
    assert metrics.life_buffer(Borrower(name="t", useful_life_years=4, tenor_years=7)) == -3


# ---------- Missing data: every metric returns None, nothing crashes ----------

def test_empty_borrower_gives_all_none():
    result = metrics.calculate_all(Borrower(name="empty"))
    assert all(value is None for value in result.values())


@pytest.mark.parametrize("func, fields", [
    (metrics.runway_months, {"annual_burn": 60}),            # cash missing
    (metrics.runway_months, {"cash": 30}),                   # burn missing
    (metrics.dscr, {"cfads": 30}),                           # debt_service missing
    (metrics.dscr, {"debt_service": 15}),                    # cfads missing
    (metrics.maturities_vs_cash, {"debt_maturing_24m": 45}),
    (metrics.backlog_cover, {"loan": 60}),
    (metrics.ltv_pct, {"loan": 58}),
    (metrics.life_buffer, {"tenor_years": 7}),
])
def test_one_input_missing_returns_none(func, fields):
    assert func(Borrower(name="t", **fields)) is None


# ---------- Divide by zero ----------

@pytest.mark.parametrize("func, fields", [
    (metrics.dscr, {"cfads": 30, "debt_service": 0}),
    (metrics.maturities_vs_cash, {"debt_maturing_24m": 45, "cash": 0}),
    (metrics.backlog_cover, {"backlog": 300, "loan": 0}),
    (metrics.ltv_pct, {"loan": 58, "collateral_value": 0}),
])
def test_zero_denominator_returns_none(func, fields):
    assert func(Borrower(name="t", **fields)) is None


def test_runway_with_zero_cash_and_burn_is_zero():
    assert metrics.runway_months(Borrower(name="t", cash=0, annual_burn=60)) == 0


# ---------- Sample borrowers hit their targets ----------

def test_strong_sample():
    assert metrics.dscr(STRONG) == pytest.approx(2.0)
    assert metrics.ltv_pct(STRONG) == pytest.approx(58.0)


def test_weak_sample():
    assert metrics.dscr(WEAK) == pytest.approx(0.4)
    assert metrics.ltv_pct(WEAK) > 100
    assert metrics.runway_months(WEAK) < 12


def test_middle_sample():
    assert metrics.dscr(MIDDLE) == pytest.approx(1.45)
    assert metrics.maturities_vs_cash(MIDDLE) > 1  # more debt due than cash


def test_results_are_json_friendly():
    for b in ALL_SAMPLES:
        json.dumps(metrics.calculate_all(b))
        json.dumps(b.to_dict())
