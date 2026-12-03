"""SFC Credit Agent: Streamlit demo.

Run with:  streamlit run app.py

This file only does screen layout. The work is done by the three agents in
src/agents.py (Collector -> Analyst -> Underwriter) through run_pipeline().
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

SAMPLE_DIR = os.path.join(os.path.dirname(__file__), "data", "samples")
SAMPLES = {
    STRONG.name: "orbital_relay",
    WEAK.name: "nebula_launchworks",
    MIDDLE.name: "groundlink_stations",
}
FOOTER = ("Prototype for testing the pipeline; not a lending decision. Sample borrowers are fictional. "
          "Real-company loan terms are synthetic, not real transactions.")
REAL_OPTION = "Real companies (SEC data + synthetic loan terms)"


# ---------------------------------------------------------------------
# Small helpers (display only)
# ---------------------------------------------------------------------

def md(text):
    """Escape $ so Streamlit doesn't read '$30.0M ... $45.0M' as a math formula."""
    return text.replace("$", "\\$")


def rate(x):
    return "n/a" if x is None else "{:.2f}%".format(x)


@st.cache_data(show_spinner="Agents are reading, analysing and writing...")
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

st.set_page_config(page_title="SFC Credit Agent", layout="wide")
st.title("SFC Credit Agent (MVP)")
st.write("Reads borrower documents, traces every figure to its source, scores risk, "
         "stress-tests, prices the loan and drafts the credit memo.")

# ----- Sidebar -----
with st.sidebar:
    st.header("Borrower")
    source = st.radio("Documents", ["Sample borrower", REAL_OPTION, "Upload files"], key="source")
    sample_name = ticker = uploads = upload_name = None
    if source == "Sample borrower":
        sample_name = st.selectbox("Sample", list(SAMPLES), key="sample")
    elif source == REAL_OPTION:
        ticker = st.selectbox("Ticker", TICKERS, key="ticker")
        st.caption("Company figures: latest 10-K on sec.gov (XBRL). Loan terms: SYNTHETIC documents "
                   "in data/real/, for testing only.")
    else:
        upload_name = st.text_input("Borrower name", key="upload_name")
        uploads = st.file_uploader("PDF, HTML or TXT files", type=["pdf", "html", "htm", "txt"],
                                   accept_multiple_files=True, key="uploads")

    if st.button("Run agents", type="primary", width="stretch"):
        if source == "Sample borrower":
            st.session_state["job"] = {"name": sample_name, "files": sample_files(SAMPLES[sample_name])}
        elif source == REAL_OPTION:
            st.session_state["job"] = {"name": ticker, "ticker": ticker,
                                       "files": sample_files(ticker, REAL_DIR)}
        elif not uploads or not upload_name.strip():
            st.warning("Add at least one file and a borrower name.")
        else:
            st.session_state["job"] = {"name": upload_name.strip(),
                                       "files": tuple((u.name, u.getvalue()) for u in uploads)}

    st.header("Category weights")
    defaults = SCORING_CONFIG["weights"]
    weights = {c: st.slider(c.capitalize(), 0, 50, int(w), key="w_" + c) for c, w in defaults.items()}
    st.header("Pricing")
    base_rate = st.number_input("Base rate (%)", min_value=0.0, max_value=20.0, value=4.30,
                                step=0.05, format="%.2f", key="base_rate")
    writer = "template"
    if os.environ.get("ANTHROPIC_API_KEY"):
        st.header("Memo")
        if st.toggle("Draft memo with Claude", key="use_llm",
                     help="Falls back to the template on any problem. Answers are cached, so re-runs match."):
            writer = "llm"

job = st.session_state.get("job")
if job is None:
    st.info("Choose a sample borrower or upload documents in the sidebar, then click **Run agents**.")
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

    st.subheader(borrower_name)
    sec_info = base_evidence.get("sec")
    if sec_info:
        filing = sec_info["filing"]
        st.markdown("Company-level figures from the [{} 10-K FY{}]({}) (filed {}, accession {}) via SEC "
                    "XBRL. Loan terms come from **synthetic** documents: not a real transaction.".format(
                        sec_info["ticker"], filing["fiscal_year"], filing["url"], filing["filed"],
                        filing["accession"]))
    run_info = st.empty()   # run_id and config_version, filled in once edits are known

    # ----- 1. Documents -----
    st.header("1. Documents")
    st.dataframe(
        pd.DataFrame([{"Document": d["name"], "Characters": "{:,}".format(d["characters"]),
                       "SHA-256": d["sha256"][:12] + "…", "Link": d.get("url", "")}
                      for d in base_evidence["documents"]]),
        hide_index=True, width="stretch")
    if base_evidence.get("llm_error"):
        st.caption("LLM extraction was skipped ({}); rule-based values shown.".format(base_evidence["llm_error"]))

    # ----- 2. Risk score -----
    # The score depends on edits made in section 3 below, so we reserve this spot
    # now and fill it in once the edited values are known.
    st.header("2. Risk score")
    placeholder_score = st.empty()

    # ----- 3. Evidence -----
    rows = [{"field": f,
             "value": value_to_text(f, item["value"]),
             "status": {"missing": "MISSING", "not applicable": "n/a"}.get(item["method"], ""),
             "quote": item["quote"] or "",
             "document": item["document"] or "",
             "method": item["method"],
             # Only SEC values have these: the XBRL tag, filing date and a link to the filing.
             "xbrl_tag": item.get("tag", ""),
             "filed": item.get("filed", ""),
             "link": item.get("url", "")}
            for f, item in base_evidence["fields"].items()]
    # A new key per set of documents, so edits don't carry over to the next borrower.
    editor_key = "editor_" + "_".join(d["sha256"][:8] for d in base_evidence["documents"])

    st.header("3. Evidence")
    st.caption("Edit a value to override it: it is marked **manual**, logged in the run log, and every "
               "section recalculates. Money in US$ millions, percentages as numbers, yes/no for SPV "
               "and step-in rights.")
    edited_df = st.data_editor(
        pd.DataFrame(rows), key=editor_key, hide_index=True, width="stretch",
        disabled=["field", "status", "quote", "document", "method", "xbrl_tag", "filed", "link"],
        column_config={
            "field": st.column_config.TextColumn("Field", width="medium"),
            "value": st.column_config.TextColumn("Value (editable)", width="small"),
            "status": st.column_config.TextColumn("Status", width="small"),
            "quote": st.column_config.TextColumn("Source quote", width="large"),
            "document": st.column_config.TextColumn("Document", width="medium"),
            "method": st.column_config.TextColumn("Method", width="small"),
            "xbrl_tag": st.column_config.TextColumn("XBRL tag", width="medium"),
            "filed": st.column_config.TextColumn("Filed", width="small"),
            "link": st.column_config.LinkColumn("Filing", display_text="sec.gov", width="small"),
        })
    if sec_info:
        st.caption("Method **sec_xbrl** = value read from the 10-K's XBRL data; **calculated** = worked out "
                   "from XBRL tags (see the quote). Values in US$ millions.")

    edits = changed_values(base_evidence, dict(zip(edited_df["field"], edited_df["value"])))
    result = base_result
    if edits:
        try:
            result = cached_pipeline(*settings, tuple(sorted(edits.items())))
        except ValueError as error:
            st.error("Edit not applied: {}.".format(error))

    evidence, analysis = result["evidence"], result["analysis"]
    score, pricing = analysis["score"], analysis["pricing"]

    if result["audit_trail"]["manual_edits"]:
        st.info("Manual overrides: " + ", ".join(sorted(result["audit_trail"]["manual_edits"])))
    if evidence.get("not_applicable_fields"):
        st.caption("Not applicable for this borrower: " + ", ".join(label(f) for f in evidence["not_applicable_fields"]))
    if evidence["missing_fields"]:
        st.warning("Missing data: " + ", ".join(label(f) for f in evidence["missing_fields"])
                   + ". Each is scored as medium-high risk until supplied.")

    run_info.caption("Run ID `{}` · Config version `{}` · same documents and settings always give "
                     "the same run ID and result".format(result["run_id"], result["config_version"]))

    # Fill in section 2 now that the score is known.
    with placeholder_score.container():
        c1, c2, c3 = st.columns([1, 1, 2])
        c1.metric("Risk score (0-100, higher = riskier)", "{:.1f}".format(score["total"]))
        c2.metric("Grade", score["grade"])
        c3.metric("Decision", score["decision"])

        def shown(field, value):
            """Field value for display, or why it is empty."""
            if value is not None:
                return value
            return "not applicable" if evidence["fields"][field]["method"] == "not applicable" else "not found"

        agreement = evidence["fields"]["launch_agreement_signed"]["value"]
        l1, l2, l3 = st.columns(3)
        l1.metric("Launch provider", shown("launch_provider", evidence["fields"]["launch_provider"]["value"]))
        l2.metric("Launch services agreement",
                  shown("launch_agreement_signed", {True: "signed", False: "not signed"}.get(agreement)))
        l3.metric("Collateral location", shown("collateral_location",
                                               evidence["fields"]["collateral_location"]["value"]))
        for o in score["overrides"]:
            st.warning("Override: " + o)
        left, right = st.columns(2)
        with left:
            st.markdown("**Category scores**")
            for cat, value in score["categories"].items():
                st.progress(min(value, 100) / 100, text="{}: {:.1f}  (weight {})".format(
                    cat.capitalize(), value, score["weights"][cat]))
        with right:
            st.markdown("**Red flags**")
            if score["flags"]:
                for flag in score["flags"]:
                    st.markdown("- " + md(flag))
            else:
                st.markdown("None")

    # ----- 4. Stress test -----
    st.header("4. Stress test")
    stress_rows = [{"Scenario": r["scenario"], "Score": "{:.1f}".format(r["total"]), "Grade": r["grade"],
                    "Decision": r["decision"], "DSCR": ratio(r["dscr"]),
                    "Runway": months(r["runway_months"]), "LTV": pct(r["ltv_pct"])}
                   for r in analysis["stress"]]
    st.dataframe(pd.DataFrame(stress_rows), hide_index=True, width="stretch")

    st.markdown("**Custom scenario** (what-if; not part of the logged run)")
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
    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Score", "{:.1f}".format(r["total"]), "{:+.1f} vs base".format(r["total"] - score["total"]),
              delta_color="inverse")
    k2.metric("Decision", r["decision"])
    k3.metric("DSCR", ratio(r["dscr"]))
    k4.metric("Runway", months(r["runway_months"]))
    k5.metric("LTV", pct(r["ltv_pct"]))

    # ----- 5. Pricing -----
    st.header("5. Pricing")
    p1, p2, p3, p4 = st.columns(4)
    p1.metric("All-in rate", rate(pricing["all_in_rate_pct"]))
    p2.metric("Spread", "n/a" if pricing["spread_bp"] is None else "{:.0f} bp".format(pricing["spread_bp"]))
    p3.metric("Annual interest", money(pricing["annual_interest"]))
    p4.metric("Platform fee (per year)", "n/a" if pricing["platform_fee"] is None
              else "${:.3f}M".format(pricing["platform_fee"]))
    q1, q2, q3, q4 = st.columns(4)
    q1.metric("Advance rate", pct(pricing["advance_rate_pct"]))
    q2.metric("Max loan", money(pricing["max_loan"]))
    q3.metric("Requested loan", money(pricing["loan"]))
    q4.metric("Requested vs max", pct(pricing["requested_vs_max_pct"]))
    if pricing["over_max"]:
        st.warning(md("Requested loan of {} is above the maximum of {}: reduce the loan or add collateral.".format(
            money(pricing["loan"]), money(pricing["max_loan"]))))

    st.markdown("**Under stress**")
    st.dataframe(pd.DataFrame([{
        "Scenario": x["scenario"], "Score": "{:.1f}".format(x["total"]), "Decision": x["decision"],
        "All-in rate": rate(x["pricing"]["all_in_rate_pct"]), "Max loan": money(x["pricing"]["max_loan"]),
        "Over max": {True: "Yes", False: "No", None: "n/a"}[x["pricing"]["over_max"]],
    } for x in analysis["pricing_under_stress"]]), hide_index=True, width="stretch")

    # ----- 6. Credit memo -----
    st.header("6. Credit memo")
    st.caption("Written by: {}".format("Claude" if result["memo_writer"] == "llm" else "template"))
    with st.container(border=True):
        st.markdown(md(result["memo"]))
    slug = file_slug(borrower_name)
    d1, d2, _ = st.columns([1, 1, 3])
    d1.download_button("Download memo (.md)", result["memo"], file_name=slug + "_memo.md",
                       mime="text/markdown")
    d2.download_button("Download credit file (.json)", json.dumps(result["credit_file"], indent=2),
                       file_name=slug + "_credit_file.json", mime="application/json")

    # ----- 7. Agent run log -----
    st.header("7. Agent run log")
    trail = result["audit_trail"]
    st.caption("Run ID `{}` · Config version `{}` · Input documents: {}".format(
        trail["run_id"], trail["config_version"],
        ", ".join("`{}…`".format(h[:12]) for h in trail["document_hashes"])))
    st.dataframe(pd.DataFrame([{
        "Agent": e["agent"], "Step": e["step"], "Time (UTC)": e["timestamp"][11:19], "Summary": e["summary"],
    } for e in trail["entries"]]), hide_index=True, width="stretch")

except SecError as error:
    st.error("Could not load SEC data for {}: {}".format(job.get("ticker"), error))
except Exception as error:   # never show a raw traceback to the client
    st.error("Sorry, something went wrong while analysing these documents. "
             "Please check the files and try again. (Details: {}: {})".format(type(error).__name__, error))

st.divider()
st.caption(FOOTER)
