"""Credit metrics calculated from a Borrower.

Rule for every function: if an input is missing (None) or the math would
divide by zero, return None instead of crashing. None means "can't tell".
"""

from src.borrower import Borrower

# Runway we report when a company is not burning cash at all.
NO_BURN_RUNWAY_MONTHS = 99


def safe_divide(top, bottom):
    """Return top / bottom, or None if either is missing or bottom is 0."""
    if top is None or bottom is None or bottom == 0:
        return None
    return top / bottom


def runway_months(b: Borrower):
    """How many months the cash lasts at the current burn rate (at most 99)."""
    if b.cash is None or b.annual_burn is None:
        return None
    if b.annual_burn <= 0:
        # The company is not burning cash, so the cash never runs out.
        return NO_BURN_RUNWAY_MONTHS
    monthly_burn = b.annual_burn / 12
    # Cap at the same 99 used for "not burning", so a tiny burn never
    # looks safer than no burn at all.
    return min(b.cash / monthly_burn, NO_BURN_RUNWAY_MONTHS)


def dscr(b: Borrower):
    """Debt service coverage ratio: cash flow / debt payments. Below 1 = can't pay."""
    return safe_divide(b.cfads, b.debt_service)


def maturities_vs_cash(b: Borrower):
    """Debt due in 24 months / cash. Above 1 = not enough cash to repay it."""
    return safe_divide(b.debt_maturing_24m, b.cash)


def backlog_cover(b: Borrower):
    """Signed backlog / loan size. Higher = more contracted revenue behind the loan."""
    return safe_divide(b.backlog, b.loan)


def ltv_pct(b: Borrower):
    """Loan-to-value in %: loan / collateral value x 100. Above 100 = under-secured."""
    ratio = safe_divide(b.loan, b.collateral_value)
    if ratio is None:
        return None
    return ratio * 100


def life_buffer(b: Borrower):
    """Years the asset keeps working after the loan is repaid. Negative = it dies first."""
    if b.useful_life_years is None or b.tenor_years is None:
        return None
    return b.useful_life_years - b.tenor_years


def calculate_all(b: Borrower):
    """Return every metric in one dict (JSON-friendly)."""
    return {
        "runway_months": runway_months(b),
        "dscr": dscr(b),
        "maturities_vs_cash": maturities_vs_cash(b),
        "backlog_cover": backlog_cover(b),
        "ltv_pct": ltv_pct(b),
        "life_buffer": life_buffer(b),
    }
