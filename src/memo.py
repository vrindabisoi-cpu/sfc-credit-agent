"""Write a credit memo for a borrower.

Step 1: build_credit_file() gathers everything the pipeline knows into one
        JSON-friendly dict: field values with their sources, metrics, score,
        stress results, pricing, conditions and missing data.
Step 2: write_memo() turns the credit file into markdown, either with a
        template (always works) or with Claude (only if ANTHROPIC_API_KEY is set).
Step 3: save_outputs() writes output/<borrower>_memo.md and _credit_file.json.

Every figure in the memo is followed by its source in [brackets].
"""

import json
import os
import re

from src.borrower import Borrower, FIELD_LABELS, label
from src import llm_cache
from src import metrics
from src.extract import FIELD_NAMES, mark_not_applicable
from src.pricing import price_loan
from src.scoring import score_borrower, launch_contract_needed, relies_on_cash_reserves, CONFIG as SCORING_CONFIG
from src.stress import run_stress_tests
from src.valuation import value_asset, max_loan_for_lgd

CONFIG = {
    "llm_model": "claude-opus-5-5",
    "llm_max_tokens": 16000,
    # Bump this whenever the memo prompt changes, so old cached memos are not reused.
    "prompt_version": "memo-v2",   # v2: added the Valuation section
    "llm_max_words": 450,
    "max_conditions": 4,
    "min_conditions": 2,
}

DISCLAIMER = "Prototype output for testing the pipeline; not a lending decision."

SECTIONS = [
    "1. Recommendation",
    "2. Repayment capacity",
    "3. Contracts and customers",
    "4. Collateral and recovery",
    "5. Valuation",
    "6. Space-specific risks",
    "7. Stress results",
    "8. Pricing and conditions",
    "9. Missing data",
]

# Which document would normally supply each field (used in the Missing data section).
WHERE_TO_FIND = {
    "cash": "10-K (liquidity section)",
    "annual_burn": "10-K (cash flow statement)",
    "revenue": "10-K (results of operations)",
    "backlog": "10-K (results of operations)",
    "top_customer_pct": "10-K (customer concentration disclosure)",
    "milestone_dependent_pct": "10-K (revenue recognition note)",
    "debt_maturing_24m": "10-K (debt maturity table)",
    "cfads": "term sheet or lender's financial model",
    "debt_service": "term sheet or lender's financial model",
    "loan": "term sheet",
    "tenor_years": "term sheet",
    "spv": "term sheet (structure section)",
    "step_in_rights": "term sheet (security section)",
    "collateral_value": "independent appraisal",
    "useful_life_years": "technical diligence report",
    "uptime_pct": "technical diligence report",
    "insurance_pct": "technical diligence report or insurance certificate",
    "launch_status": "technical diligence report or launch contract",
    "license": "legal diligence report",
    "launch_provider": "launch services agreement or technical diligence report",
    "launch_agreement_signed": "signed launch services agreement",
    "collateral_location": "term sheet (security section)",
    "asset_annual_revenue": "asset revenue contracts",
    "asset_annual_opex": "asset operating budget",
    "contract_years_remaining": "asset revenue contracts",
    "discount_rate_pct": "valuation report",
    "equipment_only_value": "independent liquidation appraisal",
    "recovery_cost_pct": "lender's recovery plan or valuation report",
    "transfer_delay_months": "lender's recovery plan or term sheet",
}


# For real public companies (SEC XBRL data), some fields need a different request.
WHERE_TO_FIND_SEC = {
    "top_customer_pct": "customer revenue breakdown in due diligence "
                        "(10-Ks disclose major customers in text, not in XBRL)",
}


# =====================================================================
# 1. Building the credit file
# =====================================================================

def manual_evidence(b: Borrower):
    """Evidence for a borrower typed in by hand (e.g. src/samples.py): no quotes or documents."""
    field_items = {}
    for f in FIELD_NAMES:
        value = getattr(b, f)
        method = "missing" if value is None else "manual"
        field_items[f] = {"value": value, "quote": None, "document": None, "method": method}
    return mark_not_applicable({
        "borrower": b.name,
        "documents": [],
        "fields": field_items,
        "conflicts": [],
    })


def generate_conditions(b: Borrower, m, pricing, fields_, valuation=None):
    """2-4 specific lending conditions, most important first. Each has text and the reason."""
    def src(field):
        return source_tag(fields_, field)

    candidates = []
    if pricing["over_max"]:
        candidates.append({
            "reason": "loan above maximum advance",
            "text": "Reduce the loan to {} [calculated] or add collateral to support the {} request{}.".format(
                money(pricing["max_loan"]), money(b.loan), src("loan")),
        })
    if m["maturities_vs_cash"] is not None and m["maturities_vs_cash"] > SCORING_CONFIG["max_maturities_vs_cash"]:
        candidates.append({
            "reason": "debt due in 24 months exceeds cash",
            "text": "Provide a refinancing plan for the {} of debt due within 24 months{} before drawdown.".format(
                money(b.debt_maturing_24m), src("debt_maturing_24m")),
        })
    if relies_on_cash_reserves(m["dscr"], m["runway_months"]):
        # Cash-rich but cash-burning: protect the cash pile rather than ask for new equity.
        multiple = SCORING_CONFIG["liquidity_covenant_x_debt_service"]
        candidates.append({
            "reason": "negative cash flow, repayment from cash reserves",
            "text": "Minimum liquidity covenant: maintain cash of at least {} ({} x annual debt service of {}{}).".format(
                money(multiple * b.debt_service), multiple, money(b.debt_service), src("debt_service")),
        })
    elif m["dscr"] is not None and m["dscr"] < SCORING_CONFIG["min_dscr"]:
        candidates.append({
            "reason": "DSCR below 1",
            "text": "Sponsor equity injection so that cash flow covers debt payments (DSCR now {} [calculated]).".format(
                ratio(m["dscr"])),
        })
    if m["runway_months"] is not None and m["runway_months"] < SCORING_CONFIG["short_runway_months"]:
        candidates.append({
            "reason": "short runway",
            "text": "Fund a debt service reserve account at closing; runway is only {} [calculated].".format(
                months(m["runway_months"])),
        })
    lgd = None if valuation is None else valuation["loss_given_default_pct"]
    if lgd is not None and lgd > valuation["max_loss_given_default_pct"]:
        limit = valuation["max_loss_given_default_pct"]
        lgd_loan = max_loan_for_lgd(valuation)
        if valuation["recovery_value"] == 0:
            candidates.append({"reason": "high loss given default", "text": (
                "Add recoverable security before funding: on current terms the lender would recover "
                "nothing after a default (loss given default 100% [calculated]).")})
        elif pricing["over_max"] and pricing["max_loan"] <= lgd_loan:
            # Cutting the loan to the maximum advance already fixes it: say so in that condition.
            candidates[0]["text"] += (" This also keeps loss given default within {}% (now {:.1f}% "
                                      "[calculated]).".format(limit, lgd))
        else:
            candidates.append({"reason": "high loss given default", "text": (
                "Limit the loan to {} [calculated] or add security, so that loss given default stays at or "
                "below {}% (now {:.1f}% [calculated]).".format(money(lgd_loan), limit, lgd))})
    if launch_contract_needed(b) and b.launch_agreement_signed is False:
        candidates.append({
            "reason": "no signed launch services agreement",
            "text": "Signed launch services agreement with {}{} before funding.".format(
                b.launch_provider or "the launch provider", src("launch_provider") if b.launch_provider else ""),
        })
    if b.spv is False:
        candidates.append({"reason": "no SPV",
                           "text": "Move the asset into a bankruptcy-remote special purpose vehicle."})
    if b.step_in_rights is False:
        candidates.append({"reason": "no step-in rights",
                           "text": "Require step-in rights for the lender in the security documents."})
    if b.license in ("pending", "not filed"):
        candidates.append({"reason": "license not granted",
                           "text": "License grant as a condition precedent to drawdown."})
    if b.launch_status in ("emerging", "unproven"):
        candidates.append({"reason": "launch risk",
                           "text": "Drawdown only after a successful launch, with launch insurance in place."})
    if b.top_customer_pct is not None and b.top_customer_pct >= SCORING_CONFIG["flag_top_customer_pct"]:
        candidates.append({"reason": "customer concentration",
                           "text": "Assignment of the largest customer contract to the lender as security."})

    conditions = candidates[:CONFIG["max_conditions"]]

    # A clean borrower still gets standard conditions, so there are always at least two.
    insurance = ("property" if b.collateral_location == "ground" else "in-orbit")
    standard = [
        {"reason": "standard",
         "text": "Maintain {} and third-party liability insurance for the life of the loan.".format(insurance)},
        {"reason": "standard", "text": "Quarterly financial and asset-performance reporting to the lender."},
    ]
    for item in standard:
        if len(conditions) < CONFIG["min_conditions"]:
            conditions.append(item)
    return conditions


def build_credit_file(b: Borrower, evidence=None, weights=None, base_rate_pct=None, analysis=None):
    """Combine evidence, metrics, score, stress tests and pricing into one JSON-friendly dict.

    weights and base_rate_pct are optional overrides (the app's sliders); None = defaults.
    analysis: the AnalystAgent's output (score, stress, pricing). If given, it is used
    as-is instead of being calculated again.
    """
    if evidence is None:
        evidence = manual_evidence(b)
    fields_ = evidence["fields"]

    m = metrics.calculate_all(b)
    if analysis is None:
        score = score_borrower(b, weights)
        stress = run_stress_tests(b, weights=weights)
        pricing = price_loan(b, score, base_rate_pct)
        valuation = value_asset(b)
    else:
        score, stress, pricing = analysis["score"], analysis["stress"], analysis["pricing"]
        valuation = analysis.get("valuation") or value_asset(b)

    where = dict(WHERE_TO_FIND, **(WHERE_TO_FIND_SEC if evidence.get("sec") else {}))
    missing = [{"field": f, "suggested_source": where.get(f, "borrower documents")}
               for f in evidence["missing_fields"]]

    return {
        "borrower": b.name,
        "documents": evidence.get("documents", []),
        "fields": fields_,
        "metrics": {k: (None if v is None else round(v, 4)) for k, v in m.items()},
        "score": score,
        "stress": stress,
        "pricing": pricing,
        "valuation": valuation,
        "conditions": generate_conditions(b, m, pricing, fields_, valuation),
        "missing": missing,
        "conflicts": evidence.get("conflicts", []),
        "sec": evidence.get("sec"),   # filing details for real companies, else None
        "disclaimer": DISCLAIMER,
    }


# =====================================================================
# 2. Formatting helpers
# =====================================================================

NA = "not available"


def money(x):
    if x is None:
        return NA
    if x < 0:
        return "-${:,.1f}M".format(-x)   # "-$141.0M", not "$-141.0M"
    return "${:,.1f}M".format(x)


def pct(x):
    return NA if x is None else "{:.1f}%".format(x)


def ratio(x):
    return NA if x is None else "{:.2f}x".format(x)


def years(x):
    return NA if x is None else "{:g} years".format(x)


def months(x):
    if x is None:
        return NA
    if x >= metrics.NO_BURN_RUNWAY_MONTHS:
        return "99+ months"
    return "{:.1f} months".format(x)


def yes_no(x):
    return NA if x is None else ("yes" if x else "no")


def source_tag(fields_, field):
    """The [source] to put after a figure taken from a borrower field."""
    item = fields_.get(field, {})
    method = item.get("method")
    if method in ("rules", "llm", "sec_xbrl"):
        return " [{}]".format(item["document"])
    if method == "calculated":   # e.g. CFADS worked out from two SEC XBRL tags
        return " [{}, calculated]".format(item["document"])
    if method == "manual":
        return " [manual input]"
    if method == "not applicable":
        return ""   # nothing to cite; the text says why the field is not needed
    return " [missing]"


# =====================================================================
# 3. Template writer
# =====================================================================

def describe_empty(cf, field):
    """Text for an empty field: why it is not applicable, or "not available"."""
    if cf["fields"][field]["method"] != "not applicable":
        return NA
    f = {k: v["value"] for k, v in cf["fields"].items()}
    if f["collateral_location"] in SCORING_CONFIG["launch_not_needed_locations"]:
        return "not applicable, as the collateral is on the ground"
    return "not applicable, as the asset is already {}".format(f["launch_status"])


def valuation_lines(cf):
    """The Valuation section: operating value, recovery value and loss given default."""
    v, f = cf["valuation"], {k: x["value"] for k, x in cf["fields"].items()}
    inputs, reasons = v["inputs"], v["reasons"]
    calc = " [calculated]"

    def src(field):
        # A default from the valuation settings is cited as [default], not [missing].
        if f[field] is None and field in ("discount_rate_pct", "recovery_cost_pct", "transfer_delay_months"):
            return " [default]"
        return source_tag(cf["fields"], field)

    def unavailable(key):
        return "not available ({})".format(reasons.get(key, "inputs missing"))

    lines = []
    if v["operating_value"] is None:
        lines.append("- Operating value: {}.".format(unavailable("operating_value")))
    else:
        lines.append("- Operating value: {}{}, the present value of {} a year of net asset cash flow ({}{} revenue "
                     "less {}{} operating costs) over {:g} years, the shorter of the useful life{} and the contract "
                     "term{}, at a {:g}% discount rate{}.".format(
                         money(v["operating_value"]), calc, money(inputs["net_cash_per_year"]),
                         money(f["asset_annual_revenue"]), src("asset_annual_revenue"),
                         money(f["asset_annual_opex"]), src("asset_annual_opex"), inputs["years_valued"],
                         src("useful_life_years"), src("contract_years_remaining"),
                         inputs["discount_rate_pct"], src("discount_rate_pct")))
    if v["renewal_value"] is None:
        lines.append("- With contract renewal: {}.".format(unavailable("renewal_value")))
    else:
        lines.append("- With contract renewal to the full useful life of {}: {}{}.".format(
            years(inputs["useful_life_years"]), money(v["renewal_value"]), calc))

    costs = "after recovery costs of {:g}%{} and a {:g}-month transfer delay{}".format(
        inputs["recovery_cost_pct"], src("recovery_cost_pct"),
        inputs["transfer_delay_months"], src("transfer_delay_months"))
    if v["recovery_value"] is None:
        lines.append("- Recovery value after a default: {}.".format(unavailable("recovery_value")))
    elif v["recovery_method"].startswith("sale of the equipment"):
        lines.append("- Recovery value after a default: {}{}, from selling the equipment alone (equipment-only "
                     "value {}{}), because the lender does not have both an SPV and step-in rights; {}.".format(
                         money(v["recovery_value"]), calc, money(f["equipment_only_value"]),
                         src("equipment_only_value"), costs))
    elif v["recovery_method"].startswith("nothing"):
        lines.append("- Recovery value after a default: {}{}: the asset is in orbit without an SPV or step-in "
                     "rights, so the lender cannot take it over or repossess the hardware.".format(
                         money(v["recovery_value"]), calc))
    else:
        lines.append("- Recovery value after a default: {}{}, from taking over the operating asset through the "
                     "SPV and step-in rights, {}.".format(money(v["recovery_value"]), calc, costs))

    if v["appraised_value"] is None or v["recovery_value"] is None:
        lines.append("- Appraised value compared with recovery: {}.".format(unavailable("appraisal_gap_pct")))
    elif v["appraisal_gap_pct"] is None:
        lines.append("- Appraised value: {}{}; with no recovery value, the appraisal cannot be relied on after "
                     "a default.".format(money(v["appraised_value"]), src("collateral_value")))
    else:
        note = (" (more than {}% above: treat the appraisal with caution)".format(v["appraisal_gap_flag_pct"])
                if v["appraisal_above_recovery"] else "")
        lines.append("- Appraised value: {}{}, which is {:.1f}%{} {} our recovery value{}.".format(
            money(v["appraised_value"]), src("collateral_value"), abs(v["appraisal_gap_pct"]), calc,
            "above" if v["appraisal_gap_pct"] >= 0 else "below", note))

    def figure(key):
        return pct(v[key]) + calc if v[key] is not None else unavailable(key)

    lines.append("- Loan-to-value on recovery value: {}. Loss given default: {}.".format(
        figure("ltv_on_recovery_pct"), figure("loss_given_default_pct")))
    for a in v["assumptions"]:
        lines.append("- Assumption: {}.".format(a))
    return lines


def write_template_memo(cf):
    """Fill the 8 sections from the credit file. Always works, even with missing data."""
    f = {k: v["value"] for k, v in cf["fields"].items()}
    m, s, p = cf["metrics"], cf["score"], cf["pricing"]

    def src(field):
        return source_tag(cf["fields"], field)

    calc = " [calculated]"
    lines = ["# Credit memo: {}".format(cf["borrower"]), ""]
    if cf["documents"]:
        lines.append("Documents reviewed: " + ", ".join("[{}]".format(d["name"]) for d in cf["documents"]))
    else:
        lines.append("Documents reviewed: none (figures entered manually) [manual input]")
    if cf.get("sec"):
        filing = cf["sec"]["filing"]
        lines.append("")
        lines.append("Company-level figures are from the [{} 10-K FY{}] (filed {}, accession {}): {}. "
                     "Loan terms are from synthetic documents, not a real transaction.".format(
                         cf["sec"]["ticker"], filing["fiscal_year"], filing["filed"], filing["accession"],
                         filing["url"]))
    lines.append("")

    # 1. Recommendation
    lines += ["## " + SECTIONS[0], ""]
    lines.append("**{}.** Grade {}, risk score {}{}, where a higher score means higher risk.".format(
        s["decision"], s["grade"], s["total"], calc))
    lines.append("Category scores{}: {}.".format(calc, ", ".join(
        "{} {}".format(k, v) for k, v in s["categories"].items())))
    if s["overrides"]:
        for o in s["overrides"]:
            lines.append("- Override: {}.".format(o))
    else:
        lines.append("No override rules changed the decision.")
    lines.append("")

    # 2. Repayment capacity
    lines += ["## " + SECTIONS[1], ""]
    lines.append("- Cash on hand: {}{}.".format(money(f["cash"]), src("cash")))
    if f["annual_burn"] == 0:
        lines.append("- Cash burn: none, as operating cash flow is positive{}.".format(src("annual_burn")))
    else:
        lines.append("- Annual cash burn: {}{}.".format(money(f["annual_burn"]), src("annual_burn")))
    lines.append("- Runway: {}{}.".format(months(m["runway_months"]), calc))
    lines.append("- DSCR: {}{}, from cash flow available for debt service of {}{} against annual debt "
                 "service of {}{}.".format(ratio(m["dscr"]), calc, money(f["cfads"]), src("cfads"),
                                           money(f["debt_service"]), src("debt_service")))
    debt_label = "Debt due within 24 months"
    if "12-month proxy" in (cf["fields"]["debt_maturing_24m"].get("note") or ""):
        debt_label = "Debt due within 12 months (used as a proxy; the 10-K does not report 24-month maturities)"
    lines.append("- {}: {}{}, which is {} cash on hand{}.".format(
        debt_label, money(f["debt_maturing_24m"]), src("debt_maturing_24m"), ratio(m["maturities_vs_cash"]), calc))
    lines.append("")

    # 3. Contracts and customers
    lines += ["## " + SECTIONS[2], ""]
    lines.append("- Revenue: {}{}.".format(money(f["revenue"]), src("revenue")))
    lines.append("- Backlog: {}{}, covering the loan {}{}.".format(
        money(f["backlog"]), src("backlog"), ratio(m["backlog_cover"]), calc))
    lines.append("- Largest customer's share of revenue: {}{}.".format(pct(f["top_customer_pct"]), src("top_customer_pct")))
    lines.append("- Revenue dependent on milestones: {}{}.".format(
        pct(f["milestone_dependent_pct"]), src("milestone_dependent_pct")))
    lines.append("")

    # 4. Collateral and recovery
    lines += ["## " + SECTIONS[3], ""]
    lines.append("- Collateral value: {}{}; loan-to-value {}{}.".format(
        money(f["collateral_value"]), src("collateral_value"), pct(m["ltv_pct"]), calc))
    lines.append("- Useful life {}{} against a tenor of {}{}, leaving a buffer of {}{}.".format(
        years(f["useful_life_years"]), src("useful_life_years"), years(f["tenor_years"]), src("tenor_years"),
        years(m["life_buffer"]), calc))
    lines.append("- Asset held in an SPV: {}{}. Lender step-in rights: {}{}.".format(
        yes_no(f["spv"]), src("spv"), yes_no(f["step_in_rights"]), src("step_in_rights")))
    lines.append("- Collateral location: {}{}.".format(f["collateral_location"] or NA, src("collateral_location")))
    if f["collateral_location"] == "ground":
        lines.append("- Why this matters: ground collateral can be repossessed and sold directly; an SPV and "
                     "step-in rights also let the lender take over the asset company and keep it earning "
                     "instead of selling at a distressed price.")
    else:
        lines.append("- Why this matters: with an SPV and step-in rights, the lender can take over the "
                     "asset company and keep the satellite earning instead of selling it at a distressed price. "
                     "For collateral in orbit this is the only practical way to recover it.")
    lines.append("")

    # 5. Valuation (separate from the risk score)
    lines += ["## " + SECTIONS[4], ""]
    lines += valuation_lines(cf)
    lines.append("")

    # 6. Space-specific risks
    lines += ["## " + SECTIONS[5], ""]
    lines.append("- Launch status: {}{}.".format(f["launch_status"] or NA, src("launch_status")))
    lines.append("- Launch provider: {}{}.".format(
        f["launch_provider"] or describe_empty(cf, "launch_provider"), src("launch_provider")))
    agreement = {True: "signed", False: "not signed", None: describe_empty(cf, "launch_agreement_signed")}
    lines.append("- Launch services agreement: {}{}.".format(
        agreement[f["launch_agreement_signed"]], src("launch_agreement_signed")))
    lines.append("- License: {}{}.".format(f["license"] or NA, src("license")))
    lines.append("- Uptime: {}{}.".format(pct(f["uptime_pct"]), src("uptime_pct")))
    lines.append("- Insurance: {} of asset value{}.".format(pct(f["insurance_pct"]), src("insurance_pct")))
    lines.append("")

    # 7. Stress results
    lines += ["## " + SECTIONS[6], ""]
    for r in cf["stress"]:
        # Say why when an override rule, not the score, set the decision.
        reason = "; ".join(o.split(":")[0] for o in r.get("overrides", []))
        decision = "{} (override: {})".format(r["decision"], reason) if reason else r["decision"]
        lines.append("- {}: score {}, {}, DSCR {}, runway {}{}.".format(
            r["scenario"], r["total"], decision, ratio(r["dscr"]), months(r["runway_months"]), calc))
    lines.append("")

    # 8. Pricing and conditions
    lines += ["## " + SECTIONS[7], ""]
    rate = NA if p["all_in_rate_pct"] is None else "{:.2f}%".format(p["all_in_rate_pct"])
    lines.append("- All-in rate: {}{}, which is the base rate of {} plus a spread of {} bp{}.".format(
        rate, calc, "{:.2f}%".format(p["base_rate_pct"]), p["spread_bp"], calc))
    interest = NA if p["annual_interest"] is None else "${:.2f}M".format(p["annual_interest"])
    lines.append("- Annual interest: {}{}.".format(interest, calc))
    lines.append("- Maximum loan: {} at an advance rate of {}{}, against {} requested{}.".format(
        money(p["max_loan"]), pct(p["advance_rate_pct"]), calc, money(p["loan"]), src("loan")))
    lines.append("")
    lines.append("Conditions:")
    for i, c in enumerate(cf["conditions"], start=1):
        lines.append("{}) {}".format(i, c["text"]))
    lines.append("")

    # 9. Missing data
    lines += ["## " + SECTIONS[8], ""]
    if cf["missing"]:
        for item in cf["missing"]:
            lines.append("- {}: request the {}.".format(label(item["field"]), item["suggested_source"]))
    else:
        lines.append("No credit variables are missing.")
    lines += ["", "---", "", DISCLAIMER, ""]
    return "\n".join(lines)


# =====================================================================
# 4. Checking a memo against the credit file
# =====================================================================

# Numbers that are part of labels, not figures (e.g. "debt due within 24 months").
LABEL_NUMBERS = {24}


def all_numbers(obj, found=None):
    """Every number anywhere in the credit file, including numbers inside text."""
    if found is None:
        found = set()
    if isinstance(obj, bool) or obj is None:
        return found
    if isinstance(obj, (int, float)):
        found.add(abs(float(obj)))
    elif isinstance(obj, str):
        for n in re.findall(r"\d[\d,]*(?:\.\d+)?", obj):
            found.add(float(n.replace(",", "")))
    elif isinstance(obj, dict):
        for v in obj.values():
            all_numbers(v, found)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            all_numbers(v, found)
    return found


def unsupported_numbers(memo_text, cf):
    """Numbers in the memo that can't be found in the credit file (should be empty).

    Headings and [source] tags are skipped; a memo number matches a credit-file
    number if they are equal after rounding to the memo's decimal places.
    """
    known = all_numbers(cf) | {float(n) for n in LABEL_NUMBERS}
    body = "\n".join(line for line in memo_text.splitlines() if not line.startswith("#"))
    body = re.sub(r"\[[^\]]*\]", "", body)          # remove [sources]
    body = re.sub(r"^\d+\) ", "", body, flags=re.M)  # remove "1) " list numbers
    bad = []
    for text in re.findall(r"\d[\d,]*(?:\.\d+)?", body):
        number = float(text.replace(",", ""))
        decimals = len(text.split(".")[1]) if "." in text else 0
        if not any(abs(round(k, decimals) - number) < 1e-9 for k in known):
            bad.append(text)
    return bad


def missing_sections(memo_text):
    return [s for s in SECTIONS if s not in memo_text]


# =====================================================================
# 5. LLM writer (optional)
# =====================================================================

def write_llm_memo(cf, client=None):
    """Ask Claude to write the memo from the credit file only. Raises on any problem.

    A memo that passes the checks is cached on disk, so the same credit file always
    gets the same memo. (No temperature is sent: claude-opus-5-5 rejects it.)
    """
    cf = {k: v for k, v in cf.items() if k != "audit_trail"}   # timestamps would break the cache key
    prompt = (
        "Write a credit memo for a lender to a space company, using ONLY the facts in the credit file "
        "below. Do not add any number that is not in the credit file.\n"
        "Use these exact markdown headings, in order:\n" + "\n".join("## " + s for s in SECTIONS) + "\n"
        "After every figure, cite its source in square brackets: the document name from the field's "
        "'document', [manual input] if the method is 'manual', or [calculated] for metrics, scores, "
        "stress results and pricing. In section 4, explain in one line that an SPV and step-in rights "
        "let the lender take over the asset company and keep the satellite earning. In section 7, list "
        "the conditions from the credit file. At most {} words. End with this exact line:\n{}\n\n"
        "Credit file (JSON):\n{}".format(CONFIG["llm_max_words"], DISCLAIMER,
                                         json.dumps(cf, indent=1, sort_keys=True))
    )
    key = llm_cache.make_key({"prompt_version": CONFIG["prompt_version"], "model": CONFIG["llm_model"],
                              "prompt": prompt})
    cached = llm_cache.load("memo", key)
    if cached is not None:
        return cached

    if client is None:
        import anthropic
        client = anthropic.Anthropic()
    response = client.beta.messages.create(
        model=CONFIG["llm_model"],
        max_tokens=CONFIG["llm_max_tokens"],
        messages=[{"role": "user", "content": prompt}],
        betas=["server-side-fallback-2026-07-01"],
        extra_body={"fallbacks": "default"},
    )
    if response.stop_reason == "refusal":
        raise ValueError("model declined the request")
    text = "".join(block.text for block in response.content if block.type == "text").strip()

    # Check the result before trusting it.
    if missing_sections(text):
        raise ValueError("LLM memo is missing sections: {}".format(missing_sections(text)))
    bad = unsupported_numbers(text, cf)
    if bad:
        raise ValueError("LLM memo has numbers not in the credit file: {}".format(bad))
    if not text.endswith(DISCLAIMER):
        text = text + "\n\n" + DISCLAIMER + "\n"
    llm_cache.save("memo", key, text)
    return text


def write_memo(cf, writer=None, client=None):
    """Return (memo text, writer used). writer: "template", "llm", or None for automatic."""
    if writer is None:
        writer = "llm" if os.environ.get("ANTHROPIC_API_KEY") else "template"
    if writer == "llm":
        try:
            return write_llm_memo(cf, client), "llm"
        except Exception as error:   # any problem: fall back to the template
            print("LLM memo failed, using template instead: {}".format(error))
    return write_template_memo(cf), "template"


# =====================================================================
# 6. Saving
# =====================================================================

def file_slug(name):
    """'Groundlink Stations (fictional)' -> 'groundlink_stations'."""
    name = re.sub(r"\(.*?\)", "", name)
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "borrower"


def save_outputs(cf, memo_text, out_dir="output"):
    """Write output/<borrower>_memo.md and output/<borrower>_credit_file.json. Returns both paths."""
    os.makedirs(out_dir, exist_ok=True)
    slug = file_slug(cf["borrower"])
    memo_path = os.path.join(out_dir, slug + "_memo.md")
    json_path = os.path.join(out_dir, slug + "_credit_file.json")
    with open(memo_path, "w", encoding="utf-8") as f:
        f.write(memo_text)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(cf, f, indent=2)
    return memo_path, json_path
