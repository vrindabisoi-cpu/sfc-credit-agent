"""Suggest loan pricing from the risk score.

  - Riskier borrower -> wider spread over the base rate -> higher interest rate.
  - Riskier borrower -> lower advance rate -> we lend less against the same collateral.

Money is in US$ millions. "bp" = basis points (100 bp = 1%).
"""

from src.borrower import Borrower
from src.stress import PRESETS, apply_scenario, run_stress_tests

CONFIG = {
    "base_rate_pct": 4.30,               # reference rate the spread is added to
    "spread_floor_bp": 150,              # minimum spread, even for a risk score of 0
    "spread_per_risk_point_bp": 9,       # extra spread for each point of risk score
    "max_advance_pct": 85,               # best-case % of collateral we lend (EXIM aircraft-finance cap, as an analog)
    "advance_reduction_per_point": 0.5,  # advance rate falls this many % per risk point
    "min_advance_pct": 30,               # advance rate never goes below this
    "platform_fee_bp": 4,                # Inveniam's yearly fee on value held on its platform
}


def _round(value, digits=2):
    return None if value is None else round(value, digits)


def price_loan(b: Borrower, score_result, base_rate_pct=None):
    """Price one loan. score_result is the dict from score_borrower (needs "total").

    Returns a JSON-friendly dict. Anything that needs a missing input is None.
    """
    if base_rate_pct is None:
        base_rate_pct = CONFIG["base_rate_pct"]
    total = score_result.get("total") if score_result else None

    # --- Interest rate ---
    if total is None:
        spread_bp = None
        all_in_rate_pct = None
    else:
        spread_bp = CONFIG["spread_floor_bp"] + CONFIG["spread_per_risk_point_bp"] * total
        all_in_rate_pct = base_rate_pct + spread_bp / 100

    if b.loan is None or all_in_rate_pct is None:
        annual_interest = None
    else:
        annual_interest = b.loan * all_in_rate_pct / 100

    # --- How much we will lend against the collateral ---
    if total is None:
        advance_rate_pct = None
    else:
        reduced = CONFIG["max_advance_pct"] - CONFIG["advance_reduction_per_point"] * total
        advance_rate_pct = max(CONFIG["min_advance_pct"], reduced)

    if b.collateral_value is None or advance_rate_pct is None:
        max_loan = None
    else:
        max_loan = b.collateral_value * advance_rate_pct / 100

    # --- Is the requested loan bigger than what we'd lend? ---
    if b.loan is None or max_loan is None:
        requested_vs_max_pct = None
        over_max = None
    else:
        over_max = b.loan > max_loan
        if max_loan == 0:
            requested_vs_max_pct = None   # can't divide by zero
        else:
            requested_vs_max_pct = b.loan / max_loan * 100

    # --- Platform fee ---
    if b.loan is None:
        platform_fee = None
    else:
        platform_fee = b.loan * CONFIG["platform_fee_bp"] / 10000

    return {
        "risk_score": total,
        "base_rate_pct": base_rate_pct,
        "spread_bp": _round(spread_bp, 1),
        "all_in_rate_pct": _round(all_in_rate_pct, 3),
        "loan": b.loan,
        "annual_interest": _round(annual_interest, 2),
        "advance_rate_pct": _round(advance_rate_pct, 2),
        "collateral_value": _round(b.collateral_value, 2),
        "max_loan": _round(max_loan, 2),
        "requested_vs_max_pct": _round(requested_vs_max_pct, 1),
        "over_max": over_max,
        "platform_fee": _round(platform_fee, 4),
    }


def price_under_stress(b: Borrower, weights=None, scenarios=None, base_rate_pct=None):
    """Price the loan under each stress scenario. Returns a JSON-friendly list.

    The stressed borrower is used, so a collateral haircut lowers max_loan too.
    """
    if scenarios is None:
        scenarios = PRESETS

    stress_results = run_stress_tests(b, scenarios, weights)
    priced = []
    for s, result in zip(scenarios, stress_results):
        stressed = apply_scenario(b, s)
        priced.append({
            "scenario": s.name,
            "total": result["total"],
            "decision": result["decision"],
            "pricing": price_loan(stressed, result, base_rate_pct),
        })
    return priced
