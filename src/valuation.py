"""Asset valuation, kept separate from the credit-risk score.

Our midpoint report recommended valuing two things separately:
  1. Operating value: what the financed asset earns while it keeps operating.
  2. Recovery value: what SFC actually gets back after a default.

Operating value = present value of (asset revenue - asset operating costs) per year,
over the shorter of the useful life and the contract years remaining. A second
"with renewal" value assumes the contract is renewed for the full useful life.

Recovery value depends on the legal structure:
  - SPV AND step-in rights: the lender takes over the operating asset, so it gets the
    operating value, less recovery costs, received after the transfer delay.
  - Otherwise: only the hardware can be sold (equipment-only value), less recovery
    costs, after the delay. In orbit without an SPV or step-in rights the hardware
    cannot be repossessed at all, so the equipment-only value counts as 0.

Missing inputs give None with a plain-English reason; nothing here raises.
Money in US$ millions. The risk score does not use these figures yet.
"""

from src.borrower import Borrower

CONFIG = {
    # Defaults when the documents don't state them (each use is listed in "assumptions").
    "default_discount_rate_pct": 12,
    "default_recovery_cost_pct": 15,
    "default_transfer_delay_months": 12,
    # Flags.
    "max_loss_given_default_pct": 40,      # above this: flag and memo condition
    "appraisal_gap_flag_pct": 25,          # appraisal more than this % above recovery value: flag
}


# ---------------------------------------------------------------------
# Building blocks
# ---------------------------------------------------------------------

def present_value(cash_per_year, years, rate_pct):
    """Value today of the same cash flow at the end of each year, for `years` years.

    Uses the annuity formula: cash x (1 - (1 + r)^-years) / r. Fractional years are fine.
    """
    if years <= 0:
        return 0.0
    r = rate_pct / 100
    if r == 0:
        return cash_per_year * years
    return cash_per_year * (1 - (1 + r) ** -years) / r


def delay_factor(delay_months, rate_pct):
    """How much less money is worth when it arrives `delay_months` later."""
    return 1 / (1 + rate_pct / 100) ** (delay_months / 12)


def with_default(value, key, assumptions, label):
    """Use the document's value, or the CONFIG default (and note that we did)."""
    if value is not None:
        return value
    default = CONFIG[key]
    assumptions.append("{} not in the documents; default of {} used".format(label, default))
    return default


def rounded(x):
    return None if x is None else round(x, 2)


# ---------------------------------------------------------------------
# The valuation
# ---------------------------------------------------------------------

def value_asset(b: Borrower, discount_rate_pct=None, recovery_cost_pct=None):
    """Value the financed asset. Returns a JSON-friendly dict.

    discount_rate_pct / recovery_cost_pct: optional what-if overrides (the app's sliders);
    None uses the borrower's value, or the CONFIG default if the documents don't give one.
    """
    reasons = {}        # output -> why it could not be calculated
    assumptions = []    # defaults we had to use

    rate = discount_rate_pct if discount_rate_pct is not None else with_default(
        b.discount_rate_pct, "default_discount_rate_pct", assumptions, "Discount rate (%)")
    cost = recovery_cost_pct if recovery_cost_pct is not None else with_default(
        b.recovery_cost_pct, "default_recovery_cost_pct", assumptions, "Recovery costs (%)")
    delay = with_default(b.transfer_delay_months, "default_transfer_delay_months", assumptions,
                         "Transfer delay (months)")

    # --- 1. Operating value ---
    net_cash = None
    if b.asset_annual_revenue is None or b.asset_annual_opex is None:
        reasons["operating_value"] = "asset revenue or operating costs not in the documents"
    else:
        net_cash = b.asset_annual_revenue - b.asset_annual_opex

    years_contracted = None
    if b.useful_life_years is None or b.contract_years_remaining is None:
        reasons.setdefault("operating_value", "useful life or contract years remaining not in the documents")
    else:
        years_contracted = min(b.useful_life_years, b.contract_years_remaining)

    operating = None
    if net_cash is not None and years_contracted is not None:
        operating = present_value(net_cash, years_contracted, rate)

    renewal = None
    if net_cash is None:
        reasons["renewal_value"] = reasons["operating_value"]
    elif b.useful_life_years is None:
        reasons["renewal_value"] = "useful life not in the documents"
    else:
        renewal = present_value(net_cash, b.useful_life_years, rate)

    # --- 2. Recovery value after a default ---
    takeover = b.spv is True and b.step_in_rights is True
    stuck_in_orbit = b.collateral_location == "on-orbit" and b.spv is not True and b.step_in_rights is not True
    keep = (1 - cost / 100) * delay_factor(delay, rate)   # share of value that reaches the lender

    recovery = None
    if takeover:
        method = "takeover of the operating asset (SPV and step-in rights)"
        if operating is None:
            reasons["recovery_value"] = "operating value not available: " + reasons["operating_value"]
        else:
            recovery = max(0.0, operating * keep)
    elif stuck_in_orbit:
        method = "nothing recoverable: asset in orbit without an SPV or step-in rights"
        recovery = 0.0
    else:
        method = "sale of the equipment only (no SPV and step-in rights together)"
        if b.equipment_only_value is None:
            reasons["recovery_value"] = "equipment-only value not in the documents"
        else:
            recovery = max(0.0, b.equipment_only_value * keep)

    # --- 3. Against the loan and the appraisal ---
    ltv = lgd = None
    if recovery is None:
        reasons["ltv_on_recovery_pct"] = reasons["loss_given_default_pct"] = "recovery value not available"
    elif b.loan is None or b.loan <= 0:
        reasons["ltv_on_recovery_pct"] = reasons["loss_given_default_pct"] = "loan amount not in the documents"
    else:
        lgd = max(0.0, b.loan - recovery) / b.loan * 100
        if recovery > 0:
            ltv = b.loan / recovery * 100
        else:
            reasons["ltv_on_recovery_pct"] = "no recovery value, so the loan is fully exposed"

    appraisal_gap = None
    appraisal_too_high = None
    if recovery is None or b.collateral_value is None:
        reasons["appraisal_gap_pct"] = "appraised value or recovery value not available"
    else:
        appraisal_too_high = b.collateral_value > recovery * (1 + CONFIG["appraisal_gap_flag_pct"] / 100)
        if recovery > 0:
            appraisal_gap = (b.collateral_value - recovery) / recovery * 100
        else:
            reasons["appraisal_gap_pct"] = "recovery value is zero"

    result = {
        "operating_value": rounded(operating),
        "renewal_value": rounded(renewal),
        "recovery_value": rounded(recovery),
        "appraised_value": b.collateral_value,
        "ltv_on_recovery_pct": rounded(ltv),
        "loss_given_default_pct": rounded(lgd),
        "appraisal_gap_pct": rounded(appraisal_gap),
        "appraisal_above_recovery": appraisal_too_high,
        "recovery_method": method,
        "inputs": {
            "net_cash_per_year": rounded(net_cash),
            "years_valued": years_contracted,
            "useful_life_years": b.useful_life_years,
            "discount_rate_pct": rate,
            "recovery_cost_pct": cost,
            "transfer_delay_months": delay,
        },
        "assumptions": assumptions,
        "reasons": reasons,
        "max_loss_given_default_pct": CONFIG["max_loss_given_default_pct"],
        "appraisal_gap_flag_pct": CONFIG["appraisal_gap_flag_pct"],
    }
    result["flags"] = valuation_flags(result)
    return result


def valuation_flags(v):
    """Plain-English warnings from a valuation result."""
    flags = []
    lgd = v["loss_given_default_pct"]
    if v["recovery_value"] == 0 and lgd is not None:
        flags.append("Nothing recoverable after a default: loss given default 100%")
    elif lgd is not None and lgd > CONFIG["max_loss_given_default_pct"]:
        flags.append("Loss given default about {:.0f}%: recovery after a default covers less than {}% of the loan"
                     .format(lgd, 100 - CONFIG["max_loss_given_default_pct"]))
    if v["appraisal_above_recovery"]:
        flags.append("Appraised value is more than {}% above our recovery value"
                     .format(CONFIG["appraisal_gap_flag_pct"]))
    return flags


def max_loan_for_lgd(v):
    """Largest loan that keeps loss given default at or below the limit (None if unknown)."""
    if v["recovery_value"] is None:
        return None
    return v["recovery_value"] / (1 - CONFIG["max_loss_given_default_pct"] / 100)
