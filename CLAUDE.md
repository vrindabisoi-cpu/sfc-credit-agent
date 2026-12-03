# SFC Credit Agent — Project Context

## Who / what
- **Client:** Space Finance Company (SFC), a lender to space companies.
- **Product:** an MVP AI credit agent that does the following for one borrower:
  1. **Reads** the borrower's documents: 10-Ks, term sheets, technical reports, licenses.
  2. **Extracts** about 13 credit variables, each with the **exact source quote** (and document name) it came from.
  3. **Scores** risk from 0 to 100, where **higher = riskier**.
  4. **Stress-tests** the score by changing key variables and re-scoring.
  5. **Suggests loan pricing** (for example, a spread over a base rate) from the risk score.
  6. **Writes a credit memo** that summarizes all of the above.

## MVP priorities
- The point of this MVP is to **test the pipeline**. Data can be public filings or synthetic.
- Accurate numbers matter less than two things: the tool **correctly consumes the documents**, and
  **every number can be traced back to its source** (document plus quote). Never output a
  number with no source. If a variable can't be found, mark it missing and don't make one up.

## Future integration (design for it now)
- Later this will connect to **DGML** (the open-source document parser from Docugami/Inveniam)
  and a **MongoDB** database on Inveniam's platform.
- So **extraction output must be JSON** (plain dicts/lists that serialize with `json.dumps`).
  Keep each step's input and output as JSON-friendly data so a DGML parser or Mongo store can
  replace the current pieces later.
- Suggested shape for one extracted variable:
  ```json
  {
    "name": "cash_on_hand",
    "value": 125000000,
    "unit": "USD",
    "source_document": "acme_10k_2025.txt",
    "source_quote": "As of December 31, 2025, we had cash and cash equivalents of $125.0 million.",
    "confidence": "high"
  }
  ```

## Tech stack and conventions
- **Python 3** (the system Python is 3.9, so avoid 3.10+ only syntax like `match` or `X | Y` type hints).
- **Plain functions.** No classes unless they're clearly needed, and no frameworks beyond those listed here.
- **pytest** for tests, in `tests/`, named `test_<module>.py`.
- **Streamlit** for the demo UI.
- Keep the code **simple and well-commented**: a first-year engineering student should be
  able to read any function and explain it. Prefer clear names and short functions over clever code.

## Layout
```
sfc-credit-agent/
├── CLAUDE.md          # this file
├── requirements.txt
├── .venv/             # virtual environment (not committed)
├── src/               # pipeline code (extract → score → stress → price → memo)
├── tests/             # pytest tests
├── data/samples/      # one folder of fictional documents per sample borrower
└── data/real/<TICKER>/ # SYNTHETIC loan documents for real public companies
```

## Commands
```bash
source .venv/bin/activate         # activate the environment
pip install -r requirements.txt   # install dependencies
pytest                            # run tests (no network: SEC data comes from tests/fixtures/sec/)
SEC_CONTACT_EMAIL=<your email> python -m src.real   # real companies: fetch SEC data once, print results
streamlit run app.py              # run the demo UI (once app.py exists)
```

## Requirements from the client
- Donald (client) asked for "an MVP of AI agents". Jason: it must give **the same answer every
  time** with a **traceable chain of evidence**.
- So the pipeline runs as three agents in `src/agents.py`: Collector (documents → evidence),
  Analyst (evidence → score, stress, pricing), Underwriter (→ credit file + memo).
  Agents only wrap existing functions; credit logic stays in its own module.
- Every run has a `run_id` (document hashes + config version + manual edits) and an
  `audit_trail` in the credit file. Same inputs must give an identical result (timestamps aside).
- LLM answers are cached on disk in `.cache/llm/`, keyed by document hashes + prompt version.
  `claude-opus-5-5` rejects `temperature`, so the cache is what makes runs repeatable.
  Bump `prompt_version` in `src/extract.py` / `src/memo.py` whenever a prompt changes.

## Real companies (SEC XBRL)
- Donald: **point to public filings where they live, don't store copies.** `src/sec.py` reads the
  SEC's free XBRL `companyfacts` API; each value records its tag, accession, filing date and a
  link to the filing folder on sec.gov. Responses are cached in `.cache/sec/` (git-ignored)
  with their SHA-256, which joins the run's document hashes (so it is in the `run_id`).
- The SEC requires a contact email in the User-Agent. It comes from the `SEC_CONTACT_EMAIL`
  environment variable only. **Never write an email address into any committed file.**
- Only company-level fields come from the SEC; they win over the documents and disagreements
  are recorded in `conflicts`. Loan terms come from the synthetic documents in `data/real/`,
  each marked "Synthetic term sheet for testing; not a real transaction."
- Tests never touch the network (`tests/conftest.py` blocks downloads); fixture JSON in
  `tests/fixtures/sec/` is hand-made, not copies of real filings.

## Status
- Steps 1–10 done: metrics, scoring, stress, pricing, extraction with source quotes, memo,
  Streamlit app (`app.py`), explicit agents with audit trail, launch agreement + collateral location,
  real companies from SEC XBRL (RKLB, IRDM, ASTS, BKSY, FLY) with synthetic loan terms.
- Step 11: final review before the client demo; `README.md` (overview) and `DEMO.md` (demo script).
- Step 12: asset valuation (`src/valuation.py`): operating value, recovery value after default,
  LTV on recovery, loss given default. Kept separate from the risk score on purpose; the next step
  is to feed recovery-based LTV into the score.
- The LLM paths are tested only with fake clients; no real API call has been made yet.
