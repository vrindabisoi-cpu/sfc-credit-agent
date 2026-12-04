"""SFC Credit Agent: Streamlit demo.

Run with:  streamlit run app.py

This file only does screen layout. The work is done by the three agents in
src/agents.py (Collector -> Analyst -> Underwriter) through run_pipeline().
Colours and fonts are set in .streamlit/config.toml.
"""

import json
import os
import tempfile

import pandas as pd
import streamlit as st

from src.agents import run_pipeline
from src.edits import changed_values, value_to_text
from src.extract import borrower_from_evidence
from src.memo import file_slug, label, money, pct, ratio, months
from src.scoring import CONFIG as SCORING_CONFIG
from src.stress import Scenario, run_stress_tests
from src.samples import STRONG, WEAK, MIDDLE
from src.real import REAL_DIR, TICKERS, company_name
from src.sec import SecError
from src.valuation import value_asset, CONFIG as VALUATION_CONFIG

SAMPLE_DIR = os.path.join(os.path.dirname(__file__), "data", "samples")
SAMPLES = {
    STRONG.name: "orbital_relay",
    WEAK.name: "nebula_launchworks",
    MIDDLE.name: "groundlink_stations",
}
SAMPLE_OPTION = "Sample borrower"
REAL_OPTION = "Public company"
UPLOAD_OPTION = "Upload documents"
FOOTER = ("Prototype for testing the pipeline; not a lending decision. Sample borrowers are fictional. "
          "Real-company loan terms are synthetic, not real transactions.")

# How each extraction method is shown in the evidence table.
METHOD_LABELS = {
    "rules": "Document",
    "llm": "Document (AI-assisted)",
    "sec_xbrl": "SEC filing",
    "calculated": "SEC filing (calculated)",
    "manual": "Manual override",
    "missing": "Missing",
    "not applicable": "Not applicable",
}

# A little CSS for spacing only; everything else comes from the theme.
CSS = """
<style>
.block-container {padding-top: 4.5rem; max-width: 1280px;}  /* clears Streamlit's top bar */
h1 {font-size: 2.1rem !important; padding-bottom: 0.2rem !important;}
[data-testid="stMetricValue"] {font-size: 1.55rem;}
.eyebrow {font-size: 0.78rem; letter-spacing: 0.08em; text-transform: uppercase; color: #6b7280;
          margin-bottom: -0.6rem;}
</style>
"""


# ---------------------------------------------------------------------
# Small helpers (display only)
# ---------------------------------------------------------------------

def md(text):
    """Escape $ so Streamlit doesn't read '$30.0M ... $45.0M' as a math formula."""
    return text.replace("$", "\\$")


def rate(x):
    return "n/a" if x is None else "{:.2f}%".format(x)


def shown_value(field, value):
    """Evidence value for the table: numbers to one decimal place (828.66 -> 828.7)."""
    if isinstance(value, float):
        return "{:.1f}".format(value)
    return value_to_text(field, value)


def memo_for_screen(text):
    """Smaller memo headings on screen (the downloaded file keeps its own headings)."""
    lines = []
    for line in text.splitlines():
        if line.startswith("## "):
            line = "#### " + line[3:]
        elif line.startswith("# "):
            line = "### " + line[2:]
        lines.append(line)
    return "\n".join(lines)


def capitalized(value):
    return value[:1].upper() + value[1:] if isinstance(value, str) else value


def table(rows, **kwargs):
    """A plain read-only table without the index column."""
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", **kwargs)


@st.cache_data(show_spinner="Running the credit analysis...")
def cached_pipeline(name, files, ticker, weights_items, base_rate, writer, edits_items):
    """Run the three agents on (file name, bytes) pairs. Cached, so the same inputs
    return the same run (same run_id and log) without redoing the work.
    ticker: for a real company, its 10-K figures are also fetched from SEC XBRL."""
    if ticker:
        name = company_name(ticker)
    with tempfile.TemporaryDirectory() as folder:
        paths = []
        for file_name, data in files:
            path = os.path.join(folder, os.path.basename(file_name))
            with open(path, "wb") as f:
                f.write(data)
            paths.append(path)
        return run_pipeline(paths, name, weights=dict(weights_items), base_rate=base_rate,
                            writer=writer, manual_edits=dict(edits_items) or None, ticker=ticker)


def sample_files(folder, base=SAMPLE_DIR):
    """Read a sample folder as (file name, bytes) pairs."""
    full = os.path.join(base, folder)
    return tuple((n, open(os.path.join(full, n), "rb").read()) for n in sorted(os.listdir(full))
                 if not n.startswith("."))


# ---------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------

st.set_page_config(page_title="SFC Credit Analysis", layout="wide")
st.markdown(CSS, unsafe_allow_html=True)
st.markdown('<p class="eyebrow">Space Finance Company &middot; Credit analysis</p>', unsafe_allow_html=True)

# ----- Sidebar -----
with st.sidebar:
    st.subheader("Borrower")
    source = st.radio("Source", [SAMPLE_OPTION, REAL_OPTION, UPLOAD_OPTION], key="source",
                      label_visibility="collapsed")
    sample_name = ticker = uploads = upload_name = None
    if source == SAMPLE_OPTION:
        sample_name = st.selectbox("Sample", list(SAMPLES), key="sample",
                                   format_func=lambda n: n.replace(" (fictional)", ""))
    elif source == REAL_OPTION:
        ticker = st.selectbox("Ticker", TICKERS, key="ticker")
        st.caption("Company figures from the latest 10-K on sec.gov. Loan terms are synthetic.")
    else:
        upload_name = st.text_input("Borrower name", key="upload_name")
        uploads = st.file_uploader("PDF, HTML or TXT files", type=["pdf", "html", "htm", "txt"],
                                   accept_multiple_files=True, key="uploads")

    if st.button("Run analysis", type="primary", width="stretch"):
        if source == SAMPLE_OPTION:
            st.session_state["job"] = {"name": sample_name, "files": sample_files(SAMPLES[sample_name])}
        elif source == REAL_OPTION:
            st.session_state["job"] = {"name": ticker, "ticker": ticker,
                                       "files": sample_files(ticker, REAL_DIR)}
        elif not uploads or not upload_name.strip():
            st.warning("Add at least one file and a borrower name.")
        else:
            st.session_state["job"] = {"name": upload_name.strip(),
                                       "files": tuple((u.name, u.getvalue()) for u in uploads)}

    st.divider()
    with st.expander("Model settings"):
        st.caption("Category weights")
        defaults = SCORING_CONFIG["weights"]
        weights = {c: st.slider(c.capitalize(), 0, 50, int(w), key="w_" + c) for c, w in defaults.items()}
        base_rate = st.number_input("Base rate (%)", min_value=0.0, max_value=20.0, value=4.30,
                                    step=0.05, format="%.2f", key="base_rate")
        writer = "template"
        if os.environ.get("ANTHROPIC_API_KEY"):
            if st.toggle("Draft memo with Claude", key="use_llm",
                         help="Falls back to the template on any problem. Answers are cached, so re-runs match."):
                writer = "llm"

job = st.session_state.get("job")
if job is None:
    st.title("Credit analysis")
    st.write("Reads borrower documents, traces every figure to its source, scores risk, "
             "stress-tests, prices the loan and drafts the credit memo.")
    st.info("Choose a borrower in the sidebar, then click **Run analysis**.")
    st.caption(FOOTER)
    st.stop()

if sum(weights.values()) == 0:
    st.error("At least one category weight must be above 0.")
    st.caption(FOOTER)
    st.stop()

try:
    settings = (job["name"], job["files"], job.get("ticker"), tuple(sorted(weights.items())),
                round(base_rate, 4), writer)
    base_result = cached_pipeline(*settings, ())
    base_evidence = base_result["evidence"]
    borrower_name = base_evidence["borrower"]
    sec_info = base_evidence.get("sec")

    # ----- Header -----
    st.title(borrower_name)
    if sec_info:
        filing = sec_info["filing"]
        st.markdown("Company figures from the [{} 10-K FY{}]({}), filed {}. Loan terms are synthetic, "
                    "not a real transaction.".format(sec_info["ticker"], filing["fiscal_year"], filing["url"],
                                                     filing["filed"]))
    else:
        st.markdown("Fictional sample borrower · {} source documents".format(len(base_evidence["documents"])))

    # The headline numbers and overview depend on edits made in the Evidence tab, so
    # reserve their places now and fill them in once the edited result is known.
    kpi_area = st.container()
    notice_area = st.container()
    tab_overview, tab_evidence, tab_value, tab_stress, tab_pricing, tab_memo, tab_audit = st.tabs(
        ["Overview", "Evidence", "Asset valuation", "Stress test", "Pricing", "Credit memo", "Audit trail"])

    # ----- Evidence (first in code: edits here change everything else) -----
    with tab_evidence:
        rows = [{"field": f,
                 "variable": label(f),
                 "value": shown_value(f, item["value"]),
                 "source": METHOD_LABELS.get(item["method"], item["method"]),
                 "quote": item["quote"] or "",
                 "document": item["document"] or "",
                 # Only SEC values have these: the XBRL tag, filing date and a link to the filing.
                 "xbrl_tag": item.get("tag", ""),
                 "filed": item.get("filed", ""),
                 "link": item.get("url", "")}
                for f, item in base_evidence["fields"].items()]
        columns = ["variable", "value", "source", "quote", "document"]
        if sec_info:
            columns += ["xbrl_tag", "filed", "link"]
        # A new key per set of documents, so edits don't carry over to the next borrower.
        editor_key = "editor_" + "_".join(d["sha256"][:8] for d in base_evidence["documents"])

        st.caption("Every value with the quote and document it came from. Edit a value to override it; "
                   "the change is logged and all results update. Money in US$ millions.")
        edited_df = st.data_editor(
            pd.DataFrame(rows), key=editor_key, hide_index=True, width="stretch", height=600,
            column_order=columns,
            disabled=["field", "variable", "source", "quote", "document", "xbrl_tag", "filed", "link"],
            column_config={
                "variable": st.column_config.TextColumn("Variable", width=230),
                "value": st.column_config.TextColumn("Value", width="small"),
                "source": st.column_config.TextColumn("Source", width=165),
                "quote": st.column_config.TextColumn("Quote", width="large"),
                "document": st.column_config.TextColumn("Document", width="medium"),
                "xbrl_tag": st.column_config.TextColumn("XBRL tag", width="medium"),
                "filed": st.column_config.TextColumn("Filed", width="small"),
                "link": st.column_config.LinkColumn("Filing", display_text="View", width="small"),
            })

    # Only rows whose text was changed from what the table showed count as edits.
    shown_text = {r["field"]: r["value"] for r in rows}
    edits = changed_values(base_evidence, {f: t for f, t in zip(edited_df["field"], edited_df["value"])
                                           if t != shown_text[f]})
    result = base_result
    edit_error = None
    if edits:
        try:
            result = cached_pipeline(*settings, tuple(sorted(edits.items())))
        except ValueError as error:
            edit_error = "Edit not applied: {}.".format(error)

    evidence, analysis = result["evidence"], result["analysis"]
    score, pricing, m = analysis["score"], analysis["pricing"], analysis["metrics"]
    fields_ = evidence["fields"]

    with tab_evidence:
        if edit_error:
            st.error(edit_error)
        if result["audit_trail"]["manual_edits"]:
            st.caption("Manual overrides: " + ", ".join(label(f) for f in sorted(result["audit_trail"]["manual_edits"])))
        with st.expander("Source documents"):
            table([{"Document": d["name"], "Characters": "{:,}".format(d["characters"]),
                    "SHA-256": d["sha256"][:16] + "…", "Link": d.get("url", "")}
                   for d in evidence["documents"]],
                  column_config={"Link": st.column_config.LinkColumn("Link", display_text="View")})

    # ----- Headline numbers -----
    with kpi_area:
        k1, k2, k3, k4, k5 = st.columns([1, 0.7, 1.8, 1, 1])
        k1.metric("Risk score", "{:.1f}".format(score["total"]), border=True,
                  help="0 to 100; higher means riskier.")
        k2.metric("Grade", score["grade"], border=True)
        k3.metric("Decision", score["decision"], border=True)
        k4.metric("All-in rate", rate(pricing["all_in_rate_pct"]), border=True)
        k5.metric("Max loan", money(pricing["max_loan"]), border=True,
                  help="Requested: {}".format(money(pricing["loan"])))

    with notice_area:
        for o in score["overrides"]:
            st.warning(md("**Override:** " + o + "."))

    # ----- Overview -----
    with tab_overview:
        left, right = st.columns([1.1, 1], gap="large")
        with left:
            st.markdown("**Risk by category**")
            table([{"Category": c.capitalize(), "Weight": score["weights"][c], "Score": min(v, 100)}
                   for c, v in score["categories"].items()],
                  column_config={"Score": st.column_config.ProgressColumn(
                      "Score (0-100)", min_value=0, max_value=100, format="%.1f")})
            st.markdown("**Key ratios**")
            table([
                {"Measure": "DSCR", "Value": ratio(m["dscr"])},
                {"Measure": "Runway", "Value": months(m["runway_months"])},
                {"Measure": "Loan-to-value", "Value": pct(m["ltv_pct"])},
                {"Measure": "Debt due in 24 months / cash", "Value": ratio(m["maturities_vs_cash"])},
                {"Measure": "Backlog / loan", "Value": ratio(m["backlog_cover"])},
                {"Measure": "Useful life beyond tenor", "Value": "n/a" if m["life_buffer"] is None
                 else "{:g} years".format(m["life_buffer"])},
            ])
        with right:
            st.markdown("**Findings**")
            if score["flags"]:
                st.markdown("\n".join("- " + md(flag) for flag in score["flags"]))
            else:
                st.markdown("No red flags.")

            def shown(field, value):
                """Field value for display, or why it is empty."""
                if value is not None:
                    return capitalized(value)
                return "Not applicable" if fields_[field]["method"] == "not applicable" else "Not found"

            agreement = {True: "Signed", False: "Not signed"}.get(fields_["launch_agreement_signed"]["value"])
            st.markdown("**Asset and structure**")
            table([
                {"Item": "Collateral location", "Value": shown("collateral_location", fields_["collateral_location"]["value"])},
                {"Item": "Launch status", "Value": shown("launch_status", fields_["launch_status"]["value"])},
                {"Item": "Launch provider", "Value": shown("launch_provider", fields_["launch_provider"]["value"])},
                {"Item": "Launch services agreement", "Value": shown("launch_agreement_signed", agreement)},
                {"Item": "License", "Value": shown("license", fields_["license"]["value"])},
                {"Item": "SPV", "Value": shown("spv", {True: "Yes", False: "No"}.get(fields_["spv"]["value"]))},
                {"Item": "Lender step-in rights", "Value": shown(
                    "step_in_rights", {True: "Yes", False: "No"}.get(fields_["step_in_rights"]["value"]))},
            ])
            if evidence["missing_fields"]:
                st.caption("Missing data (scored as medium-high risk until supplied): "
                           + ", ".join(label(f) for f in evidence["missing_fields"]) + ".")

    # ----- Asset valuation (separate from the risk score) -----
    with tab_value:
        logged = analysis["valuation"]
        b_now = borrower_from_evidence(evidence)
        st.caption("Values the financed asset two ways: what it earns while operating, and what SFC would "
                   "recover after a default. Separate from the risk score, which does not use these figures yet.")

        # What-if sliders start at the run's values; a new key per borrower so they reset.
        a1, a2, _ = st.columns([1, 1, 1])
        disc = a1.slider("Discount rate (%)", 0.0, 30.0, float(logged["inputs"]["discount_rate_pct"]), 0.5,
                         format="%.1f", key="v_disc_" + editor_key)
        cost = a2.slider("Recovery costs (%)", 0.0, 60.0, float(logged["inputs"]["recovery_cost_pct"]), 1.0,
                         format="%.0f", key="v_cost_" + editor_key)
        what_if = (disc != logged["inputs"]["discount_rate_pct"] or cost != logged["inputs"]["recovery_cost_pct"])
        v = value_asset(b_now, disc, cost) if what_if else logged
        if what_if:
            st.caption("What-if values (not part of the logged run). Move the sliders back to "
                       "{:g}% and {:g}% to see the logged figures.".format(
                           logged["inputs"]["discount_rate_pct"], logged["inputs"]["recovery_cost_pct"]))

        def figure(key, kind):
            if v[key] is None:
                return "n/a"
            return money(v[key]) if kind == "money" else pct(v[key])

        tiles = [
            ("Operating value", "operating_value", "money",
             "Present value of the asset's net cash flow over its contract (or useful life, if shorter)."),
            ("With renewal", "renewal_value", "money",
             "The same, if the contract is renewed for the asset's full useful life."),
            ("Recovery value", "recovery_value", "money",
             "What SFC gets back after a default, net of recovery costs and the transfer delay."),
            ("Appraised value", "appraised_value", "money",
             "The independent appraisal in the documents, for comparison."),
            ("LTV on recovery value", "ltv_on_recovery_pct", "pct",
             "Loan divided by recovery value; above 100% means the loan exceeds what can be recovered."),
            ("Loss given default", "loss_given_default_pct", "pct",
             "Share of the loan SFC would lose after a default."),
        ]
        for row in (tiles[:3], tiles[3:]):
            cols = st.columns(3)
            for col, (title, key, kind, explain) in zip(cols, row):
                with col:
                    st.metric(title, figure(key, kind), border=True)
                    st.caption(explain)

        st.markdown("**How SFC recovers:** " + md(v["recovery_method"][:1].upper() + v["recovery_method"][1:]) + ".")
        notes = [md(f) for f in v["flags"]]          # warnings
        titles = {key: title for title, key, _, _ in tiles}
        titles["appraisal_gap_pct"] = "Appraisal comparison"
        for key, reason in v["reasons"].items():      # why a figure is n/a
            if key == "appraisal_gap_pct" and v["appraisal_above_recovery"]:
                continue                              # already covered by the flag above
            notes.append("{} not available: {}".format(titles.get(key, key), reason))
        notes += v["assumptions"]                     # defaults we used
        for note in notes:
            st.markdown("- " + note)

    # ----- Stress test -----
    with tab_stress:
        table([{"Scenario": r["scenario"], "Score": "{:.1f}".format(r["total"]), "Grade": r["grade"],
                "Decision": r["decision"], "DSCR": ratio(r["dscr"]),
                "Runway": months(r["runway_months"]), "LTV": pct(r["ltv_pct"])}
               for r in analysis["stress"]])
        st.caption(md("Downside: revenue -20%, costs +$5M, 6-month delay, collateral -15%. "
                      "Severe: revenue -40%, costs +$10M, 12-month delay, 3-month outage, collateral -35%."))

        st.markdown("**What-if scenario**")
        st.caption("Not part of the logged run.")
        s1, s2, s3, s4, s5 = st.columns(5)
        custom = Scenario(
            "Custom",
            revenue_drop_pct=s1.slider("Revenue drop (%)", 0, 80, 20, key="c_drop"),
            extra_costs=s2.slider("Extra costs ($M/yr)", 0, 30, 5, key="c_costs"),
            payment_delay_months=s3.slider("Payment delay (months)", 0, 24, 6, key="c_delay"),
            outage_months=s4.slider("Outage (months)", 0, 12, 0, key="c_outage"),
            collateral_haircut_pct=s5.slider("Collateral haircut (%)", 0, 80, 15, key="c_haircut"),
        )
        r = run_stress_tests(borrower_from_evidence(evidence), [custom], weights)[0]
        c1, c2, c3, c4, c5 = st.columns([1, 1.8, 1, 1, 1])
        c1.metric("Scenario score", "{:.1f}".format(r["total"]),
                  "{:+.1f} vs base".format(r["total"] - score["total"]), delta_color="inverse", border=True)
        c2.metric("Scenario decision", r["decision"], border=True)
        c3.metric("DSCR", ratio(r["dscr"]), border=True)
        c4.metric("Runway", months(r["runway_months"]), border=True)
        c5.metric("LTV", pct(r["ltv_pct"]), border=True)

    # ----- Pricing -----
    with tab_pricing:
        left, right = st.columns([1, 1.4], gap="large")
        with left:
            st.markdown("**Indicative terms**")
            table([
                {"Item": "Base rate", "Value": rate(pricing["base_rate_pct"])},
                {"Item": "Spread", "Value": "n/a" if pricing["spread_bp"] is None
                 else "{:.0f} bp".format(pricing["spread_bp"])},
                {"Item": "All-in rate", "Value": rate(pricing["all_in_rate_pct"])},
                {"Item": "Annual interest", "Value": money(pricing["annual_interest"])},
                {"Item": "Platform fee (per year)", "Value": "n/a" if pricing["platform_fee"] is None
                 else "${:.3f}M".format(pricing["platform_fee"])},
                {"Item": "Advance rate", "Value": pct(pricing["advance_rate_pct"])},
                {"Item": "Maximum loan", "Value": money(pricing["max_loan"])},
                {"Item": "Requested loan", "Value": money(pricing["loan"])},
                {"Item": "Requested / maximum", "Value": pct(pricing["requested_vs_max_pct"])},
            ])
            if pricing["over_max"]:
                st.caption(md("The requested loan is above the maximum advance: reduce it to {} or add "
                              "collateral.".format(money(pricing["max_loan"]))))
        with right:
            st.markdown("**Under stress**")
            table([{"Scenario": x["scenario"], "Score": "{:.1f}".format(x["total"]), "Decision": x["decision"],
                    "All-in rate": rate(x["pricing"]["all_in_rate_pct"]), "Max loan": money(x["pricing"]["max_loan"]),
                    "Over max": {True: "Yes", False: "No", None: "n/a"}[x["pricing"]["over_max"]]}
                   for x in analysis["pricing_under_stress"]])

    # ----- Credit memo -----
    with tab_memo:
        slug = file_slug(borrower_name)
        d1, d2, _ = st.columns([1.2, 1.5, 3])
        d1.download_button("Download memo (.md)", result["memo"], file_name=slug + "_memo.md",
                           mime="text/markdown", width="stretch")
        d2.download_button("Download credit file (.json)", json.dumps(result["credit_file"], indent=2),
                           file_name=slug + "_credit_file.json", mime="application/json", width="stretch")
        with st.container(border=True):
            st.markdown(md(memo_for_screen(result["memo"])))
        st.caption("Drafted by {}.".format("Claude" if result["memo_writer"] == "llm" else "the template writer"))

    # ----- Audit trail -----
    with tab_audit:
        trail = result["audit_trail"]
        st.caption("Run ID `{}` · Config version `{}` · The same documents and settings always give the "
                   "same run ID and the same result.".format(trail["run_id"], trail["config_version"]))
        table([{"Agent": e["agent"], "Step": e["step"], "Time (UTC)": e["timestamp"][11:19],
                "Summary": e["summary"]} for e in trail["entries"]])
        with st.expander("Input fingerprints (SHA-256)"):
            table([{"Input": d["name"], "SHA-256": d["sha256"]} for d in evidence["documents"]])

except SecError as error:
    st.error("Could not load SEC data for {}: {}".format(job.get("ticker"), error))
except Exception as error:   # never show a raw traceback to the client
    st.error("Sorry, something went wrong while analysing these documents. "
             "Please check the files and try again. (Details: {}: {})".format(type(error).__name__, error))

st.divider()
st.caption(FOOTER)
