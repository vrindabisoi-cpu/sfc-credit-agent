# SFC Credit Agent (MVP)

An MVP credit agent for Space Finance Company. It reads a space borrower's documents and
extracts 22 credit variables, each with the exact quote and document it came from. It then scores
risk from 0 to 100 (higher = riskier), stress-tests the score, suggests loan pricing and drafts a
credit memo. Every number can be traced back to a source, and the same inputs always give the
same answer.

> Prototype for testing the pipeline; not a lending decision. Sample borrowers are fictional,
> and the loan terms for real companies are synthetic.

## Run it

```bash
cd sfc-credit-agent
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

pytest                     # run the tests (no network needed)
streamlit run app.py       # start the demo at http://localhost:8501
```

**Public companies (SEC data).** The SEC requires a contact email in every request. Set it in
your shell when you run the app. Don't put it in a file.

```bash
export SEC_CONTACT_EMAIL=you@example.com
python -m src.real         # fetch the 5 companies once and print a summary
streamlit run app.py
```

SEC responses are cached in `.cache/sec/`, which is not committed. Once they are cached, the app
works offline, and you don't need the email again until the cache is cleared.

**Optional: Claude.** If `ANTHROPIC_API_KEY` is set, extraction also asks Claude
(`claude-opus-5-5`), and the app offers to draft the memo with Claude. Claude's answers are
cached in `.cache/llm/`, so re-runs give the same result. Without a key, everything uses the
rule-based extractor and the template memo.

## How it works: three agents

| Agent | Input → output | What it does |
|---|---|---|
| **Collector** | documents → evidence | Reads PDF, HTML or TXT files and records each file's SHA-256 hash. Extracts each variable with its quote. For a real company, it also fetches the 10-K figures from SEC XBRL. |
| **Analyst** | evidence → analysis | Calculates the metrics, scores the risk, runs the stress tests and prices the loan. |
| **Underwriter** | analysis → credit file + memo | Builds a JSON credit file and writes the 8-section memo with a `[source]` on every figure. |

Every run has a **run ID** (a hash of the document hashes, the config version and any manual
edits) and an **audit trail** of what each agent did. Same inputs give the same run ID and the
same result. A person can override any value in the app; the override is marked `manual`,
logged, and included in the run ID.

Code: `src/agents.py` (agents), `src/extract.py`, `src/sec.py`, `src/metrics.py`,
`src/scoring.py`, `src/stress.py`, `src/pricing.py`, `src/memo.py`. The UI is `app.py`.

## Risk score: 5 categories

Each item is scored 0–100 against thresholds in `src/scoring.py` (`CONFIG`). A missing item
scores 60 (medium-high risk). Not-applicable items are left out of the average.

| Category (weight) | Items | Variables used |
|---|---|---|
| Financial (35) | runway, DSCR, debt due in 24 months vs cash | cash, annual burn, CFADS, debt service, debt maturing in 24 months |
| Contracts (20) | backlog cover, customer concentration, milestone dependence | backlog, loan, top customer %, milestone-dependent revenue % |
| Collateral (20) | LTV, life buffer, collateral location | collateral value, useful life, tenor, location, SPV, step-in rights |
| Technical (15) | uptime, insurance, launch risk | uptime %, insurance %, launch status, launch services agreement (launch provider is shown, not scored) |
| Legal (10) | license, structure | license status, SPV, step-in rights |

**Decision:** below 35 → Approve, 35–60 → Approve with conditions, 60 and above → Refer / decline.
Override rules can make the decision stricter, never safer:
- Negative DSCR with less than 24 months of runway → Refer / decline.
- Negative DSCR with at least 24 months of runway → at best "Approve with conditions", plus a
  minimum liquidity covenant of 2 × annual debt service.
- DSCR below 1 and runway under 12 months → Refer / decline.
- DSCR below 1, LTV above 100%, or debt due within 24 months above cash → no plain Approve.

**Stress tests:**
- Downside: revenue −20%, extra costs +$5M, 6-month payment delay, collateral −15%.
- Severe: revenue −40%, extra costs +$10M, 12-month payment delay, 3-month outage, collateral −35%.

**Pricing:**
- All-in rate = base rate (4.30%) + spread (150 bp + 9 bp per risk point).
- Advance rate = 85% minus 0.5% per risk point, with a 30% floor.

## Data sources

- **Fictional samples** (`data/samples/`): three invented borrowers.
  - Orbital Relay: strong.
  - Groundlink Stations: middle.
  - Nebula Launchworks: weak.
- **Real public companies:** RKLB, IRDM, ASTS, BKSY and FLY.
  - **Company-level figures** come from each company's latest 10-K through the SEC's free XBRL
    API: cash, revenue, operating cash flow (giving burn and CFADS), backlog and near-term debt.
    Each value records its XBRL tag, the accession number, the filing date and a link to the
    filing on sec.gov. We point to the filing rather than storing a copy.
  - **Loan terms** come from synthetic term sheets and diligence reports in `data/real/<TICKER>/`,
    each marked "not a real transaction". A 10-K doesn't contain them: facility, tenor,
    collateral, launch, license, SPV and step-in.
  - Where the SEC and the documents disagree, the SEC value wins and the conflict is recorded.

## What is verified, and what isn't

**Verified:**
- 969 automated tests cover:
  - every metric and override;
  - the stress tests and pricing;
  - extraction with source quotes;
  - the SEC tag mapping (with hand-made fixtures, no network);
  - memo number checks (every number in a memo must appear in the credit file);
  - run-ID repeatability;
  - a property test: making any input riskier never lowers the score or gives a safer decision;
  - headless clicks through the app.
- All 8 borrowers run end to end with stable run IDs.

**Not verified yet:**
- **The Claude (LLM) path has never been run against the real API.** It is tested only with fake
  clients, because no API key has been used.
- **The rule-based extractor is tuned to our sample wording.** On a real 10-K PDF it will miss most
  fields; that's why real companies use SEC XBRL for company figures.
- **Scores are not calibrated.** Weights and thresholds are reasonable starting points, not fitted to
  default data.
- **DGML (Docugami/Inveniam) and MongoDB on Inveniam's platform are not connected.** The evidence
  and credit file are plain JSON so that they can be plugged in later.
- Customer concentration is not available in XBRL, so it is missing for all real companies.

## Next steps

1. Run the Claude extraction and memo on real documents with an API key, and compare them with the rules.
2. Replace the document readers with DGML, and store evidence and credit files in MongoDB on Inveniam's platform.
3. Replace the synthetic loan terms with real term sheets for a pilot deal.
4. Calibrate weights and thresholds with SFC's credit team, and back-test on past deals.
5. Add reviewer sign-off and versioned history of the credit file.
