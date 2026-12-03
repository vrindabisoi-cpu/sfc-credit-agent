"""Three fictional borrowers for testing. Names and numbers are made up.

Money is in US$ millions.
"""

from src.borrower import Borrower

# Strong: a satellite operator already in orbit and making cash.
# DSCR = 30 / 15 = 2.0, LTV = 58 / 100 = 58%
STRONG = Borrower(
    name="Orbital Relay Corp (fictional)",
    cash=80,
    annual_burn=0,
    cfads=30,
    debt_service=15,
    debt_maturing_24m=10,
    revenue=120,
    backlog=300,
    top_customer_pct=25,
    milestone_dependent_pct=5,
    loan=58,
    collateral_value=100,
    useful_life_years=15,
    tenor_years=7,
    collateral_location="on-orbit",
    uptime_pct=99.5,
    insurance_pct=100,
    launch_status="operational",
    launch_provider="SpaceX Falcon 9",
    launch_agreement_signed=None,   # not applicable: the satellites are already in orbit
    license="granted",
    spv=True,
    step_in_rights=True,
    # Valuation: takeover via SPV + step-in, so recovery follows the operating value.
    asset_annual_revenue=22,
    asset_annual_opex=6,
    contract_years_remaining=12,
    discount_rate_pct=10,
    equipment_only_value=35,
    recovery_cost_pct=15,
    transfer_delay_months=9,
)

# Weak: pre-launch startup burning cash, waiting on an emerging rocket.
# DSCR = 4 / 10 = 0.4, LTV = 50 / 40 = 125%
WEAK = Borrower(
    name="Nebula Launchworks (fictional)",
    cash=20,
    annual_burn=60,
    cfads=4,
    debt_service=10,
    debt_maturing_24m=15,
    revenue=5,
    backlog=10,
    top_customer_pct=80,
    milestone_dependent_pct=70,
    loan=50,
    collateral_value=40,
    useful_life_years=5,
    tenor_years=5,
    collateral_location="on-orbit",   # once launched
    uptime_pct=None,          # no asset operating yet
    insurance_pct=30,
    launch_status="emerging",
    launch_provider="Corvid Launch Aster-1",
    launch_agreement_signed=False,
    license="pending",
    spv=False,
    step_in_rights=False,
    # Valuation: in orbit with no SPV or step-in, so almost nothing is recoverable.
    asset_annual_revenue=12,
    asset_annual_opex=5,
    contract_years_remaining=4,
    discount_rate_pct=15,
    equipment_only_value=18,
    recovery_cost_pct=20,
    transfer_delay_months=18,
)

# Middle: ground-station operator, healthy cash flow but big debt due soon.
# DSCR = 29 / 20 = 1.45, maturities 45 vs cash 30
MIDDLE = Borrower(
    name="Groundlink Stations (fictional)",
    cash=30,
    annual_burn=0,
    cfads=29,
    debt_service=20,
    debt_maturing_24m=45,
    revenue=70,
    backlog=90,
    top_customer_pct=40,
    milestone_dependent_pct=15,
    loan=40,
    collateral_value=55,
    useful_life_years=20,
    tenor_years=6,
    collateral_location="ground",
    uptime_pct=98,
    insurance_pct=80,
    launch_status="proven",
    launch_provider=None,           # not applicable: ground collateral needs no launch
    launch_agreement_signed=None,
    license="granted",
    spv=True,
    step_in_rights=False,
    # Valuation: SPV but no step-in rights, so only the equipment can be sold.
    asset_annual_revenue=14,
    asset_annual_opex=5,
    contract_years_remaining=8,
    discount_rate_pct=12,
    equipment_only_value=30,
    recovery_cost_pct=15,
    transfer_delay_months=12,
)

ALL_SAMPLES = [STRONG, WEAK, MIDDLE]
