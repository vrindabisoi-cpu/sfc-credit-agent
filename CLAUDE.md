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
└── data/samples/      # one folder of fictional documents per sample borrower
```

## Commands
```bash
source .venv/bin/activate         # activate the environment
pip install -r requirements.txt   # install dependencies
pytest                            # run tests
streamlit run app.py              # run the demo UI (once app.py exists)
```

## Status
- Project scaffold set up (venv, requirements, folders, git). **The model and pipeline are not written yet.**
