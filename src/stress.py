"""Stress testing: hit a borrower with a bad scenario and score it again.

A scenario describes things that can go wrong (revenue falls, costs rise,
customers pay late, the asset goes offline, the collateral loses value).
apply_scenario() builds a stressed COPY of the borrower; the original is
never changed. run_stress_tests() scores each scenario.

Money is in US$ millions.
"""

from dataclasses import dataclass, asdict, replace

from src.borrower import Borrower
from src import metrics
from src.scoring import score_borrower

CONFIG = {
    # Share of lost revenue that becomes lost cash. Below 1 because some
    # costs (e.g. sales commissions, ground-station fees) fall when revenue falls.
    "cash_flow_through": 0.6,

    # Preset scenarios. Each tuple is:
    # (revenue_drop_pct, extra_costs, payment_delay_months, outage_months, collateral_haircut_pct)
    "presets": {
        "Base":     (0, 0, 0, 0, 0),
        "Downside": (20, 5, 6, 0, 15),
        "Severe":   (40, 10, 12, 3, 35),
    },
}


@dataclass
class Scenario:
    name: str
    revenue_drop_pct: float = 0        # % of annual revenue lost
    extra_costs: float = 0             # extra costs per year, US$M
    payment_delay_months: float = 0   # months that milestone payments arrive late
    outage_months: float = 0          # months the asset produces no revenue
    collateral_haircut_pct: float = 0  # % fall in collateral value


def make_presets():
    """Build the preset Scenario list from CONFIG."""
    return [Scenario(name, *numbers) for name, numbers in CONFIG["presets"].items()]


PRESETS = make_presets()


def lost_revenue(b: Borrower, s: Scenario):
    """Revenue lost in one year under the scenario, or None if we can't tell.

    Three causes are added up, then capped at total revenue so that
    overlapping risks are only counted once:
      - a straight revenue drop
      - an outage (no revenue for some months)
      - late milestone payments (only the milestone-dependent share is delayed)
    """
    if b.revenue is None:
        return None

    from_drop = b.revenue * s.revenue_drop_pct / 100
    from_outage = b.revenue * s.outage_months / 12

    if s.payment_delay_months == 0:
        from_delay = 0
    elif b.milestone_dependent_pct is None:
        return None   # a delay matters, but we don't know how much revenue it affects
    else:
        from_delay = b.revenue * s.payment_delay_months / 12 * b.milestone_dependent_pct / 100

    total = from_drop + from_outage + from_delay
    return min(total, b.revenue)


def is_no_stress(s: Scenario):
    """True if every assumption in the scenario is zero."""
    return (s.revenue_drop_pct == 0 and s.extra_costs == 0 and s.payment_delay_months == 0
            and s.outage_months == 0 and s.collateral_haircut_pct == 0)


def apply_scenario(b: Borrower, s: Scenario):
    """Return a NEW stressed Borrower. Fields we can't compute are left unchanged."""
    # A scenario with nothing going wrong (like Base) skips the stress step,
    # so its score always equals the unstressed score.
    if is_no_stress(s):
        return replace(b)

    changes = {}

    lost_rev = lost_revenue(b, s)
    if lost_rev is None:
        lost_cash = None
    else:
        lost_cash = lost_rev * CONFIG["cash_flow_through"]

    # Cash flow available for debt service falls by lost cash and extra costs.
    if b.cfads is not None and lost_cash is not None:
        changes["cfads"] = b.cfads - lost_cash - s.extra_costs

    # Burn rate.
    if b.annual_burn is not None and lost_cash is not None:
        if b.annual_burn > 0:
            # Already burning: the hit adds straight on to the burn.
            changes["annual_burn"] = b.annual_burn + lost_cash + s.extra_costs
        elif b.debt_service is not None and "cfads" in changes:
            # Was making cash: any shortfall on debt payments is paid from cash,
            # so it becomes burn and shortens the runway.
            changes["annual_burn"] = max(0, b.debt_service - changes["cfads"])
        elif b.cfads is not None:
            # Fallback when debt_service is unknown: only burns if the hit
            # is bigger than its cash flow.
            changes["annual_burn"] = max(0, lost_cash + s.extra_costs - b.cfads)

    # Collateral loses value.
    if b.collateral_value is not None:
        changes["collateral_value"] = b.collateral_value * (1 - s.collateral_haircut_pct / 100)

    # replace() makes a copy with the changes; the original b is untouched.
    return replace(b, **changes)


def _round(value):
    return None if value is None else round(value, 2)


def run_stress_tests(b: Borrower, scenarios=None, weights=None):
    """Score the borrower under each scenario. Returns a JSON-friendly list of dicts."""
    if scenarios is None:
        scenarios = PRESETS

    results = []
    for s in scenarios:
        stressed = apply_scenario(b, s)
        score = score_borrower(stressed, weights)
        assumptions = asdict(s)
        del assumptions["name"]
        results.append({
            "scenario": s.name,
            "assumptions": assumptions,
            "total": score["total"],
            "grade": score["grade"],
            "decision": score["decision"],
            "dscr": _round(metrics.dscr(stressed)),
            "runway_months": _round(metrics.runway_months(stressed)),
            "ltv_pct": _round(metrics.ltv_pct(stressed)),
            "overrides": score["overrides"],
        })
    return results
