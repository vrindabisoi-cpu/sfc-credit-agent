# 5-minute demo script

**Before the call:**
- Run `streamlit run app.py` and open http://localhost:8501.
- The SEC data for the 5 companies is already cached in `.cache/sec/`, so the demo needs no internet.
- Leave **Model settings** (weights and base rate) at their defaults. Changing either one changes the config
  version, and so the run IDs quoted below.

Expected results at the default settings:

| Borrower | Score | Decision | Run ID |
|---|---|---|---|
| Groundlink Stations | 32.6 (B) | Approve with conditions | `07c2e7509ae3` |
| RKLB | 23.1 (B) | Approve with conditions | `ad2cc5a53800` |

---

## 1. Groundlink Stations: a fictional sample (about 2 minutes)

**Click:** sidebar → **Sample borrower** → Sample: **Groundlink Stations** → **Run analysis**.

1. **Header and headline numbers.**
   - Say: "One screen: risk score 32.6, grade B, Approve with conditions, an 8.73% all-in rate and a $37.8M maximum loan."
   - Point at the yellow override line: "The score alone would be close to a plain Approve. But debt due in 24 months ($45M) is larger than cash ($30M), so a hard rule caps it at Approve with conditions."
2. **Overview tab.**
   - Say: "Risk by category, the key ratios and the findings, each from the documents."
3. **Evidence tab.** Point at the row **Debt due within 24 months**.
   - Say: "Every number has its source: here's the $45M, with the exact sentence from the 10-K excerpt."
   - Say: "Anything the agent can't find is marked Missing, never guessed."
4. **Stress test tab.**
   - Say: "Under the Severe scenario (revenue down 40%, costs up, a 12-month delay) cash flow goes negative and runway falls to about 10 months. That turns the decision to **Refer / decline**."
   - *Optional:* drag **Revenue drop** to 60%.
   - Say: "Any what-if, live."
5. **Optional: a human edit.** In the Evidence tab, change **Cash on hand** from 30.0 to 60 and press Enter.
   - Say: "A credit officer can override any value. The decision moves to Approve, the change is logged under 'Human reviewer', and the run ID changes."
   - Then change it back to 30.
6. **Optional: Asset valuation tab.**
   - Say: "Separately from the score, we value the asset two ways. Groundlink has an SPV but no step-in rights, so after a default SFC could only sell the equipment: $22.8M back on a $40M loan, a 43% loss given default. That's why the memo also asks for step-in rights."
7. **Credit memo tab.**
   - Say: "The memo is drafted automatically. Every figure carries its [source], and the conditions follow from the findings: reduce the loan to the maximum advance, a refinancing plan for the $45M, and step-in rights."

## 2. RKLB: a real company from SEC data (about 2 minutes)

**Click:** sidebar → **Public company** → Ticker: **RKLB** → **Run analysis**.

1. **Header.**
   - Say: "Company figures come straight from Rocket Lab's FY2025 10-K on sec.gov. We point to the filing rather than keep a copy."
   - Click the **RKLB 10-K FY2025** link to show it opens on sec.gov.
2. **Evidence tab.** Look at **Cash on hand** and **Revenue**, then scroll right.
   - Say: "For SEC values you see the XBRL tag, the filing date and a link to the filing. The loan terms ($90M facility, collateral, SPV) come from a synthetic term sheet, clearly labelled as not a real transaction."
3. **Headline numbers and override.**
   - Say: "Rocket Lab burns cash from operations, so its DSCR is negative. But it holds $829M of cash, about 60 months of runway. So it isn't declined outright: it's capped at Approve with conditions."
4. **Credit memo tab**, condition 1.
   - Say: "Because repayment relies on cash reserves, the memo asks for a minimum liquidity covenant: keep at least $38M of cash, which is 2× annual debt service."
   - At Missing data: "Customer concentration isn't in XBRL, so the memo asks for it in due diligence."

## 3. Same answer every time (about 1 minute)

**Click:** the **Audit trail** tab.

- Say: "This is the chain of evidence. The Collector read and hashed the documents and fetched the SEC data. The Analyst scored, stress-tested and priced. The Underwriter wrote the memo."
- Say: "The run ID is a fingerprint of the inputs and every setting. Same documents and settings, same run ID, same result. It's also stamped at the bottom of the memo."
- **Click:** sidebar → **Sample borrower** → **Groundlink Stations** → **Run analysis** → **Audit trail** tab.
- Say: "Back to Groundlink: the same run ID as before, `07c2e7509ae3`."
- **Click:** **Credit memo** tab → **Download credit file (.json)**.
- Say: "Everything is also available as JSON, ready for a database."

---

## Likely questions

**Is this connected to Inveniam?**
Not yet. DGML and MongoDB on Inveniam's platform aren't connected. We built every step to produce
plain JSON (the evidence, the credit file and the audit trail) so that DGML can replace our document
reader and MongoDB can store the results without a redesign.

**Where do the loan terms come from?**
For the real companies, from synthetic term sheets we wrote, each marked "not a real transaction".
A 10-K doesn't contain loan terms. The company figures (cash, revenue, cash flow, backlog, debt)
are real and come from the SEC.

**How accurate are the scores?**
They aren't calibrated yet. The weights and thresholds are reasonable starting points, all in one
settings file. What we have tested is that the pipeline uses the documents correctly, traces every
number to its source, gives the same answer every time, and never scores a riskier borrower as safer.
Calibration with SFC's credit team is the next step.

**What happens with a real 10-K PDF?**
The tool reads PDFs. But our rule-based extractor is tuned to our sample wording, so on a real 10-K
it would miss most fields and mark them missing; it wouldn't guess. That's why company figures for
real companies come from SEC XBRL. The Claude extraction path is built to handle real documents, and
every answer is checked against its quote, but it hasn't been run with a real API key yet.

**What's next?**
1. Run the Claude path on real documents.
2. Connect DGML and MongoDB on Inveniam.
3. Use real term sheets for a pilot deal.
4. Calibrate the scoring with SFC's credit team.
