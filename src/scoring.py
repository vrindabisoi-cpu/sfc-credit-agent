"""Turn a Borrower's metrics into a 0-100 risk score (higher = riskier).

How it works:
  1. Each variable gets a sub-score from 0 (low risk) to 100 (high risk).
  2. Sub-scores are averaged into 5 categories.
  3. Categories are combined with weights into one total score.
  4. The total gives a grade and a decision; a few hard rules can override the decision.
  5. Plain-English red flags explain what is wrong.

Every threshold and weight lives in CONFIG so the team can tweak them in one place.
"""

import math

from src.borrower import Borrower, label
from src.valuation import value_asset
from src import metrics

CONFIG = {
    # Sub-score given to any variable whose input is missing (None).
    "missing_score": 60,

    # Numeric variables: (good value -> score 0, bad value -> score 100).
    # Values in between are interpolated in a straight line; outside, clamped to 0-100.
    "linear": {
        "runway_months":           (24, 6),
        "dscr":                    (2.0, 0.8),
        "maturities_vs_cash":      (0, 1.5),
        "backlog_cover":           (3, 0),
        "top_customer_pct":        (15, 60),
        "milestone_dependent_pct": (0, 80),
        "ltv_pct":                 (50, 100),
        "life_buffer":             (3, -1),
        "uptime_pct":              (99.5, 95),
        "insurance_pct":           (100, 0),
    },

    # Text variables: fixed score for each allowed value.
    "launch_status": {"operational": 0, "proven": 15, "emerging": 55, "unproven": 90},
    "license": {"granted": 0, "pending": 60, "not filed": 100},

    # Structure: start at 0, add these points when protection is not in place.
    "structure": {"no_spv": 50, "no_step_in_rights": 50},

    # Launch risk is ONE sub-score: the launch_status score above plus a penalty when a launch
    # is still needed and no launch services agreement is confirmed signed. Capped at 100.
    # Keeping it as one item means nothing ever switches between "not applicable" and counted.
    "launch_agreement_penalty": {"not_signed": 25, "unknown": 15},
    # No launch is needed (so never a penalty) when the asset is already operational or the
    # collateral is on the ground.
    "launch_not_needed_statuses": ["operational"],
    "launch_not_needed_locations": ["ground"],

    # Collateral location: an in-orbit asset can only be recovered by taking over the
    # company that owns it, so it is low risk only with an SPV AND step-in rights.
    "collateral_location": {
        "ground": 0,
        "mixed": 30,
        "on-orbit, with SPV and step-in rights": 20,
        "on-orbit, without them": 70,
    },

    # Which sub-scores belong to which category.
    "categories": {
        "financial":  ["runway_months", "dscr", "maturities_vs_cash"],
        "contracts":  ["backlog_cover", "top_customer_pct", "milestone_dependent_pct"],
        "collateral": ["ltv_pct", "life_buffer", "collateral_location"],
        "technical":  ["uptime_pct", "insurance_pct", "launch_status"],
        "legal":      ["license", "structure"],
    },

    # Category weights. They don't need to add to 100.
    "weights": {"financial": 35, "contracts": 20, "collateral": 20, "technical": 15, "legal": 10},

    # Decision bands on the total score.
    "approve_below": 35,   # total < 35  -> Approve
    "decline_at": 60,      # total >= 60 -> Refer / decline

    # Grades: first band whose limit the total is below. Anything higher is "E".
    "grades": [(20, "A"), (35, "B"), (50, "C"), (65, "D")],

    # Override rules.
    "min_dscr": 1.0,             # DSCR below this can't be "Approve"
    "short_runway_months": 12,   # DSCR < 1 AND runway below this -> "Refer / decline"
    "max_ltv_pct": 100,          # LTV above this can't be "Approve"
    "max_maturities_vs_cash": 1, # debt due in 24m / cash above this can't be "Approve"
    "decline_dscr_below": 0,     # DSCR below this (negative cash flow) -> "Refer / decline" ...
    "min_runway_for_negative_cfads": 24,  # ... unless runway is at least this many months:
                                          # then at best "Approve with conditions"
    "liquidity_covenant_x_debt_service": 2,  # memo condition: keep cash >= this x annual debt service

    # Red-flag thresholds (beyond the override rules above).
    "flag_top_customer_pct": 50,  # one customer at or above this % of revenue
    "flag_life_buffer": 0,        # asset life buffer at or below this many years
}

APPROVE = "Approve"
CONDITIONS = "Approve with conditions"
DECLINE = "Refer / decline"


# ---------- Step 1: sub-scores ----------

def interpolate(value, good, bad):
    """Score a value on a straight line: good -> 0, bad -> 100, clamped to 0-100.

    Works whichever way round the scale goes (e.g. DSCR: high is good;
    LTV: low is good).
    """
    if good == bad:
        raise ValueError("good and bad values must be different")
    fraction = (value - good) / (bad - good)   # 0 at good, 1 at bad
    score = fraction * 100
    return max(0.0, min(100.0, score))         # clamp to 0-100


def structure_score(b: Borrower):
    """0 if both SPV and step-in rights are in place, +50 for each one missing."""
    score = 0
    if b.spv is not True:
        score += CONFIG["structure"]["no_spv"]
    if b.step_in_rights is not True:
        score += CONFIG["structure"]["no_step_in_rights"]
    return score


def launch_contract_needed(b: Borrower):
    """False if the asset is already operational or the collateral is on the ground."""
    return (b.launch_status not in CONFIG["launch_not_needed_statuses"]
            and b.collateral_location not in CONFIG["launch_not_needed_locations"])


def not_applicable_fields(b: Borrower):
    """Fields that don't need a value for this borrower (so they are not "missing")."""
    if launch_contract_needed(b):
        return []
    return ["launch_provider", "launch_agreement_signed"]


def recovery_protected(b: Borrower):
    """True only if the lender can take over the asset company: SPV AND step-in rights."""
    return b.spv is True and b.step_in_rights is True


def launch_agreement_penalty(b: Borrower):
    """Extra launch risk when a launch is still needed and no agreement is confirmed signed."""
    if not launch_contract_needed(b) or b.launch_agreement_signed is True:
        return 0
    penalty = CONFIG["launch_agreement_penalty"]
    return penalty["not_signed"] if b.launch_agreement_signed is False else penalty["unknown"]


def launch_risk_score(b: Borrower):
    """Return (score, status_missing): launch status score + agreement penalty, capped at 100.

    An unknown launch status gets the usual missing score (60) as its base.
    """
    table = CONFIG["launch_status"]
    status_missing = b.launch_status not in table
    base = CONFIG["missing_score"] if status_missing else table[b.launch_status]
    return min(100, base + launch_agreement_penalty(b)), status_missing


def collateral_location_score(b: Borrower):
    """Return (score, is_missing) for where the collateral is."""
    table = CONFIG["collateral_location"]
    if b.collateral_location == "ground":
        return table["ground"], False
    if b.collateral_location == "mixed":
        return table["mixed"], False
    if b.collateral_location == "on-orbit":
        if recovery_protected(b):
            return table["on-orbit, with SPV and step-in rights"], False
        return table["on-orbit, without them"], False
    return CONFIG["missing_score"], True   # None or an unknown value


# Ratio metrics and their (numerator, denominator) inputs. metrics.py returns None when the
# denominator is 0, but for scoring a known zero is not "unknown": e.g. debt due with zero cash
# is the worst case, not a missing value.
RATIO_INPUTS = {
    "dscr": ("cfads", "debt_service"),
    "maturities_vs_cash": ("debt_maturing_24m", "cash"),
    "backlog_cover": ("backlog", "loan"),
    "ltv_pct": ("loan", "collateral_value"),
}


def fill_zero_denominators(b: Borrower, values):
    """Replace None with +/- infinity where both inputs are known and only the denominator is 0.

    Example: debt due $45M / cash $0 -> infinity (worst); backlog $90M / loan $0 -> infinity (best).
    0 / 0 stays None (truly undefined).
    """
    for name, (top, bottom) in RATIO_INPUTS.items():
        numerator, denominator = getattr(b, top), getattr(b, bottom)
        if values[name] is None and numerator is not None and denominator == 0 and numerator != 0:
            values[name] = math.inf if numerator > 0 else -math.inf
    return values


def show(x, fmt):
    """Format a number for a flag, writing infinity as words."""
    if x is not None and math.isinf(x):
        return "infinite" if x > 0 else "minus infinite"
    return fmt.format(x)


def raw_values(b: Borrower):
    """Collect the value behind each sub-score: calculated metrics plus raw borrower fields."""
    values = fill_zero_denominators(b, metrics.calculate_all(b))
    values["top_customer_pct"] = b.top_customer_pct
    values["milestone_dependent_pct"] = b.milestone_dependent_pct
    values["uptime_pct"] = b.uptime_pct
    values["insurance_pct"] = b.insurance_pct
    values["launch_status"] = {"status": b.launch_status,
                               "launch_agreement_signed": b.launch_agreement_signed,
                               "agreement_penalty": launch_agreement_penalty(b)}
    values["license"] = b.license
    values["structure"] = {"spv": b.spv, "step_in_rights": b.step_in_rights}
    values["collateral_location"] = b.collateral_location
    return values


def sub_scores(b: Borrower):
    """Return ({name: {"value", "score", "missing"}}, missing_data list)."""
    values = raw_values(b)
    results = {}
    missing = []

    # Numeric variables: straight-line interpolation.
    for name, (good, bad) in CONFIG["linear"].items():
        value = values[name]
        if value is None:
            score = CONFIG["missing_score"]
            missing.append(name)
        else:
            score = interpolate(value, good, bad)
        results[name] = {"value": value, "score": score, "missing": value is None}

    # License: look the value up in its table.
    # A value that isn't in the table (e.g. a typo) is treated as missing.
    for name in ["license"]:
        value = values[name]
        table = CONFIG[name]
        if value in table:
            score = table[value]
            is_missing = False
        else:
            score = CONFIG["missing_score"]
            is_missing = True
            missing.append(name)
        results[name] = {"value": value, "score": score, "missing": is_missing}

    # Structure: its own rule (None counts as "not in place"),
    # but unknown fields are still reported as missing data.
    for field in ["spv", "step_in_rights"]:
        if getattr(b, field) is None:
            missing.append(field)
    results["structure"] = {
        "value": values["structure"],
        "score": structure_score(b),
        "missing": b.spv is None or b.step_in_rights is None,
    }

    # Launch risk and collateral location: their own rules (see the functions above).
    score, status_missing = launch_risk_score(b)
    if status_missing:
        missing.append("launch_status")
    if launch_contract_needed(b) and b.launch_agreement_signed is None:
        missing.append("launch_agreement_signed")
    results["launch_status"] = {"value": values["launch_status"], "score": score, "missing": status_missing}

    score, is_missing = collateral_location_score(b)
    if is_missing:
        missing.append("collateral_location")
    results["collateral_location"] = {"value": values["collateral_location"], "score": score,
                                      "missing": is_missing}

    return results, missing


# ---------- Step 2: categories and total ----------

def category_scores(subs):
    """Average the sub-scores in each category."""
    result = {}
    for category, names in CONFIG["categories"].items():
        scores = [subs[name]["score"] for name in names]
        result[category] = sum(scores) / len(scores)
    return result


def total_score(categories, weights):
    """Weighted average of the category scores (divides by the sum of the weights)."""
    weight_sum = sum(weights[c] for c in categories)
    if weight_sum <= 0:
        raise ValueError("category weights must add up to more than 0")
    weighted = sum(categories[c] * weights[c] for c in categories)
    return weighted / weight_sum


# ---------- Step 3: grade and decision ----------

def grade_for(total):
    for limit, grade in CONFIG["grades"]:
        if total < limit:
            return grade
    return "E"


def relies_on_cash_reserves(dscr, runway):
    """Negative cash flow, but enough cash to keep paying for a long time (runway >= 24 months).

    Unknown runway counts as NOT enough: we can't rely on reserves we can't see.
    """
    return (dscr is not None and dscr < CONFIG["decline_dscr_below"]
            and runway is not None and runway >= CONFIG["min_runway_for_negative_cfads"])


def decide(total, dscr, runway, ltv, maturities=None):
    """Return (decision, list of overrides applied).

    maturities = debt due in 24 months / cash (metrics.maturities_vs_cash).
    """
    # Start from the score bands.
    if total < CONFIG["approve_below"]:
        decision = APPROVE
    elif total < CONFIG["decline_at"]:
        decision = CONDITIONS
    else:
        decision = DECLINE

    overrides = []
    weak_dscr = dscr is not None and dscr < CONFIG["min_dscr"]
    short_runway = runway is not None and runway < CONFIG["short_runway_months"]
    high_ltv = ltv is not None and ltv > CONFIG["max_ltv_pct"]
    debt_wall = maturities is not None and maturities > CONFIG["max_maturities_vs_cash"]

    negative_dscr = dscr is not None and dscr < CONFIG["decline_dscr_below"]

    # Hardest rules first.
    # Cash flow is negative even before paying any debt.
    if negative_dscr and not relies_on_cash_reserves(dscr, runway) and decision != DECLINE:
        decision = DECLINE
        overrides.append("Negative DSCR (cash flow below zero) and runway under {} months: refer / decline"
                         .format(CONFIG["min_runway_for_negative_cfads"]))
    # Negative cash flow but large cash reserves: repayment relies on cash, so never a plain Approve.
    if relies_on_cash_reserves(dscr, runway) and decision == APPROVE:
        decision = CONDITIONS
        overrides.append("Negative DSCR with runway of {} months or more: cannot be a plain Approve"
                         .format(CONFIG["min_runway_for_negative_cfads"]))

    # Can't cover debt AND cash is running out.
    if weak_dscr and short_runway and decision != DECLINE:
        decision = DECLINE
        overrides.append("DSCR below 1 and runway under 12 months: refer / decline")

    # These two only stop an outright "Approve".
    if weak_dscr and decision == APPROVE:
        decision = CONDITIONS
        overrides.append("DSCR below 1: cannot be a plain Approve")
    if high_ltv and decision == APPROVE:
        decision = CONDITIONS
        overrides.append("LTV above 100%: cannot be a plain Approve")
    if debt_wall and decision == APPROVE:
        decision = CONDITIONS
        overrides.append("Debt due in 24 months exceeds cash: cannot be a plain Approve")

    return decision, overrides


# ---------- Step 4: red flags ----------

def red_flags(b: Borrower, values, missing):
    """Plain-English list of what is wrong with this borrower."""
    flags = []
    dscr = values["dscr"]
    runway = values["runway_months"]
    ltv = values["ltv_pct"]

    if dscr is not None and dscr < CONFIG["min_dscr"]:
        flags.append("DSCR {}x: cash flow does not cover debt payments".format(show(dscr, "{:.2f}")))
    if runway is not None and runway < CONFIG["short_runway_months"]:
        flags.append("Runway about {:.0f} months".format(runway))
    if relies_on_cash_reserves(dscr, runway):
        flags.append("Negative operating cash flow; repayment relies on cash reserves")
    if ltv is not None and ltv > CONFIG["max_ltv_pct"]:
        flags.append("Loan is larger than the collateral (LTV {}%)".format(show(ltv, "{:.0f}")))
    if (values["maturities_vs_cash"] is not None
            and values["maturities_vs_cash"] > CONFIG["max_maturities_vs_cash"]):
        flags.append("Debt due in 24 months exceeds cash on hand")
    if b.top_customer_pct is not None and b.top_customer_pct >= CONFIG["flag_top_customer_pct"]:
        flags.append("One customer is {:.0f}% of revenue".format(b.top_customer_pct))
    if values["life_buffer"] is not None and values["life_buffer"] <= CONFIG["flag_life_buffer"]:
        flags.append("Asset may wear out before the loan is repaid (life buffer {:g} years)"
                     .format(values["life_buffer"]))
    if b.launch_status in ("emerging", "unproven"):
        flags.append("Launch relies on an {} rocket".format(b.launch_status))
    if b.license == "pending":
        flags.append("License pending")
    if b.license == "not filed":
        flags.append("License not filed")
    if b.spv is False:
        flags.append("No SPV")
    if b.step_in_rights is False:
        flags.append("No step-in rights")
    if launch_contract_needed(b) and b.launch_agreement_signed is False:
        flags.append("No signed launch services agreement")
    if b.collateral_location == "on-orbit" and not recovery_protected(b):
        flags.append("Collateral is in orbit without SPV and step-in rights: hard to recover")
    if missing:
        flags.append("Missing data: " + ", ".join(label(f) for f in missing))
    return flags


# ---------- Step 5: put it all together ----------

def json_safe(value):
    """Infinity is not valid JSON, so report it as the word "infinite"."""
    if isinstance(value, float) and math.isinf(value):
        return "infinite" if value > 0 else "-infinite"
    return value


def score_borrower(b: Borrower, weights=None):
    """Score one borrower. Returns a JSON-friendly dict.

    weights: optional dict of category weights, e.g. {"financial": 50}.
    Any category you leave out keeps its default weight.
    """
    all_weights = dict(CONFIG["weights"])
    if weights:
        all_weights.update(weights)

    subs, missing = sub_scores(b)
    categories = category_scores(subs)
    total = round(total_score(categories, all_weights), 1)

    values = raw_values(b)
    decision, overrides = decide(total, values["dscr"], values["runway_months"],
                                 values["ltv_pct"], values["maturities_vs_cash"])

    return {
        "borrower": b.name,
        "total": total,
        "grade": grade_for(total),
        "decision": decision,
        "overrides": overrides,
        "categories": {c: round(s, 1) for c, s in categories.items()},
        "weights": all_weights,
        "sub_scores": {
            name: {"value": json_safe(s["value"]), "score": round(s["score"], 1), "missing": s["missing"]}
            for name, s in subs.items()
        },
        # Valuation warnings are listed with the flags, but do not change the score.
        "flags": red_flags(b, values, missing) + value_asset(b)["flags"],
        "missing_data": missing,
    }
