"""The Borrower record: every credit variable for one space company.

All money amounts are in US$ millions.
Any field can be None, which means "we could not find this in the documents".
"""

from dataclasses import dataclass, asdict
from typing import Optional


@dataclass
class Borrower:
    name: str

    # --- Liquidity ---
    cash: Optional[float] = None                # cash on hand
    annual_burn: Optional[float] = None         # cash burned per year (0 if the company makes cash)

    # --- Debt service ---
    cfads: Optional[float] = None               # cash flow available for debt service, per year
    debt_service: Optional[float] = None        # annual interest + principal, including the proposed loan
    debt_maturing_24m: Optional[float] = None   # debt that comes due in the next 24 months

    # --- Revenue quality ---
    revenue: Optional[float] = None             # annual revenue
    backlog: Optional[float] = None             # signed contracts not yet delivered
    top_customer_pct: Optional[float] = None    # % of revenue from the largest customer
    milestone_dependent_pct: Optional[float] = None  # % of revenue that depends on hitting milestones

    # --- Loan and collateral ---
    loan: Optional[float] = None                # size of the proposed loan
    collateral_value: Optional[float] = None    # value of the assets pledged as security
    useful_life_years: Optional[float] = None   # how long the asset (e.g. satellite) is expected to work
    tenor_years: Optional[float] = None         # length of the loan in years
    collateral_location: Optional[str] = None   # "ground" | "on-orbit" | "mixed"

    # --- Technical / operational ---
    uptime_pct: Optional[float] = None          # % of time the asset is working
    insurance_pct: Optional[float] = None       # % of asset value that is insured
    launch_status: Optional[str] = None         # "operational" | "proven" | "emerging" | "unproven"
    launch_provider: Optional[str] = None       # e.g. "SpaceX Falcon 9" (display and memo only, not scored)
    launch_agreement_signed: Optional[bool] = None  # is a launch services agreement signed?
    license: Optional[str] = None               # "granted" | "pending" | "not filed"

    # --- Structure ---
    spv: Optional[bool] = None                  # is the asset held in a special purpose vehicle?
    step_in_rights: Optional[bool] = None       # can the lender step in and run the asset?

    # --- Asset valuation (src/valuation.py; not used in the risk score yet) ---
    asset_annual_revenue: Optional[float] = None    # contracted revenue the financed asset earns per year
    asset_annual_opex: Optional[float] = None       # cost of operating the financed asset per year
    contract_years_remaining: Optional[float] = None  # years left on the asset's revenue contract
    discount_rate_pct: Optional[float] = None       # rate for present values (default in valuation CONFIG)
    equipment_only_value: Optional[float] = None    # resale value of the hardware alone
    recovery_cost_pct: Optional[float] = None       # legal, transition and remarketing costs, % of value
    transfer_delay_months: Optional[float] = None   # time to take over or sell after a default

    def to_dict(self):
        """Return the borrower as a plain dict, ready for json.dumps (or MongoDB later)."""
        return asdict(self)


# Plain-English names for the memo and app (the field IDs stay as they are in the data).
FIELD_LABELS = {
    "cash": "Cash on hand",
    "annual_burn": "Annual cash burn",
    "cfads": "Cash flow available for debt service",
    "debt_service": "Annual debt service",
    "debt_maturing_24m": "Debt due within 24 months",
    "revenue": "Revenue",
    "backlog": "Backlog",
    "top_customer_pct": "Largest customer's share of revenue",
    "milestone_dependent_pct": "Revenue dependent on milestones",
    "loan": "Loan amount",
    "collateral_value": "Collateral value",
    "useful_life_years": "Useful life",
    "tenor_years": "Tenor",
    "collateral_location": "Collateral location",
    "uptime_pct": "Uptime",
    "insurance_pct": "Insurance coverage",
    "launch_status": "Launch status",
    "launch_provider": "Launch provider",
    "launch_agreement_signed": "Launch services agreement",
    "license": "License",
    "spv": "SPV",
    "step_in_rights": "Lender step-in rights",
    "asset_annual_revenue": "Asset revenue per year",
    "asset_annual_opex": "Asset operating costs per year",
    "contract_years_remaining": "Contract years remaining",
    "discount_rate_pct": "Discount rate",
    "equipment_only_value": "Equipment-only value",
    "recovery_cost_pct": "Recovery costs",
    "transfer_delay_months": "Transfer delay after default",
}


def label(field):
    return FIELD_LABELS.get(field, field)
