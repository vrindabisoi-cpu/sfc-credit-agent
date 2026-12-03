# 5-minute demo script

**Before the call:**
- Run `streamlit run app.py` and open http://localhost:8501.
- The SEC data for the 5 companies is already cached in `.cache/sec/`, so the demo needs no internet.
- Leave the weights and base rate at their defaults. Changing either one changes the config
  version, and so the run IDs quoted below.

Expected results at the default settings:

| Borrower | Score | Decision | Run ID |
|---|---|---|---|
| Groundlink Stations | 32.6 (B) | Approve with conditions | `249c1c9dddbe` |
| RKLB | 23.1 (B) | Approve with conditions | `9ca7e64afb1c` |

---

## 1. Groundlink Stations: a fictional sample (about 2 minutes)

**Click:** sidebar → Documents: **Sample borrower** → Sample: **Groundlink Stations (fictional)** → **Run agents**.

1. **Section 1, Documents.**
   - Say: "The agent read three documents and fingerprinted each one, so we can prove later exactly what it read."
2. **Section 3, Evidence.** Scroll to `debt_maturing_24m`.
   - Say: "Every number has its source. Here's $45M of debt due in 24 months, with the exact sentence from the 10-K excerpt."
   - Say: "Anything the agent couldn't find is marked MISSING, never guessed."
3. **Section 2, Risk score.** Scroll back up.
   - Say: "The score is 32.6, which on its own would be close to a plain Approve. But an override fires: debt due in 24 months ($45M) is larger than cash ($30M). So it's capped at Approve with conditions. Hard rules beat the score."
4. **Section 4, Stress test.**
   - Say: "Under the Severe scenario (revenue down 40%, costs up, a 12-month delay) cash flow goes negative and runway falls to about 10 months. That turns the decision to **Refer / decline**."
   - *Optional:* drag **Revenue drop** in the custom scenario to 60%.
   - Say: "Any what-if, live."
5. **Optional: a human edit.** In Section 3, change `cash` from 30 to 60 and press Enter.
   - Say: "A credit officer can override any value. It's marked manual, logged under 'Human reviewer', and the run ID changes."
   - Then change it back to 30.
6. **Section 6, Credit memo.**
   - Say: "The memo is drafted automatically. Every figure carries its [source], and the conditions follow from the findings: reduce the loan to the maximum advance, a refinancing plan for the $45M, and step-in rights."

## 2. RKLB: a real company from SEC data (about 2 minutes)

**Click:** sidebar → Documents: **Real companies (SEC data + synthetic loan terms)** → Ticker: **RKLB** → **Run agents**.

1. **Top of the page.**
   - Say: "Company figures come straight from Rocket Lab's FY2025 10-K on sec.gov. Here's the link to the filing itself. We point to it rather than keep a copy."
   - Click the 10-K link to show it opens on sec.gov.
2. **Section 3, Evidence.** Look at `cash` and `revenue`.
   - Say: "For SEC values you see the XBRL tag, the filing date and a link to the filing. The loan terms ($90M facility, collateral, SPV) are from a synthetic term sheet, clearly labelled as not a real transaction."
3. **Section 2, Risk score.**
   - Say: "Rocket Lab burns cash from operations, so its DSCR is negative. But it holds $829M of cash, about 60 months of runway. So it isn't declined outright: it's capped at Approve with conditions."
4. **Section 6, Credit memo**, condition 1.
   - Say: "Because repayment relies on cash reserves, the memo asks for a minimum liquidity covenant: keep at least $38M of cash, which is 2× annual debt service."
   - Also point at Missing data: "Customer concentration isn't in XBRL, so the memo asks for it in due diligence."

## 3. Same answer every time (about 1 minute)

**Click:** scroll to **Section 7, Agent run log**.

- Say: "This is the chain of evidence. The Collector read and hashed the documents and fetched the SEC data. The Analyst scored, stress-tested and priced. The Underwriter wrote the memo."
- Say: "The run ID is a fingerprint of the inputs and every setting. Same documents and settings, same run ID, same result. It's also stamped at the bottom of the memo."
- **Click:** switch back to **Sample borrower → Groundlink → Run agents**.
- Say: "Back to Groundlink: same run ID as before, `249c1c9dddbe`."
- **Click:** **Download credit file (.json)**.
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
