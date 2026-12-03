"""Read borrower documents and fill a Borrower, keeping the source of every value.

For every Borrower field we record:
    {"value": ..., "quote": exact sentence, "document": file name, "method": "rules" | "llm" | "missing"}

Two methods:
  1. rules (always runs): regular expressions for common filing and term-sheet phrasing.
  2. llm (optional): only if ANTHROPIC_API_KEY is set. Claude reads the credit-related
     sentences and returns value + verbatim quote. A quote that does not appear word for
     word in the document is thrown away, so the LLM can't invent a source.

The evidence dict is plain JSON so it can later be stored in MongoDB or replaced
by DGML (Docugami) parsing output.
"""

import hashlib
import json
import math
import os
import re
from dataclasses import fields

from src.borrower import Borrower
from src import llm_cache
from src.scoring import not_applicable_fields

CONFIG = {
    "llm_model": "claude-opus-5-5",
    "llm_max_tokens": 16000,
    # Bump this whenever build_prompt() changes, so old cached answers are not reused.
    "prompt_version": "extract-v3",   # v3: added asset-valuation fields
    # Only sentences containing one of these words are sent to the LLM (keeps the request small).
    "llm_keywords": [
        "cash", "revenue", "backlog", "customer", "milestone", "facility", "tenor",
        "debt", "notes", "loan", "matur", "apprais", "useful life", "availability",
        "uptime", "insurance", "license", "launch", "orbit", "operational", "rocket",
        "falcon", "special purpose", "spv", "step-in",
        "contracted revenue", "operating costs", "contract term", "discount rate", "equipment-only",
        "recovery costs", "take over",
    ],
}

# Every Borrower field except "name".
FIELD_NAMES = [f.name for f in fields(Borrower) if f.name != "name"]

TEXT_CHOICES = {
    "launch_status": ["operational", "proven", "emerging", "unproven"],
    "license": ["granted", "pending", "not filed"],
    "collateral_location": ["ground", "on-orbit", "mixed"],
}
BOOL_FIELDS = ["spv", "step_in_rights", "launch_agreement_signed"]
FREE_TEXT_FIELDS = ["launch_provider"]   # any text, kept exactly as written


# =====================================================================
# 1. Reading documents
# =====================================================================

def read_document(path):
    """Return the text of a PDF, HTML or text file."""
    lower = path.lower()
    if lower.endswith(".pdf"):
        import pdfplumber
        with pdfplumber.open(path) as pdf:
            pages = [page.extract_text() or "" for page in pdf.pages]
        return "\n".join(pages)
    if lower.endswith((".html", ".htm")):
        from bs4 import BeautifulSoup
        with open(path, encoding="utf-8") as f:
            soup = BeautifulSoup(f.read(), "html.parser")
        return soup.get_text("\n")
    with open(path, encoding="utf-8") as f:
        return f.read()


def sha256_of(text):
    """Fingerprint of the text, so we can prove later which version we read."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def split_sentences(text):
    """Split text into sentences: each line, then at '. ', '! ' or '? '.

    Each sentence is an exact piece of the original text, so it can be used as a quote.
    """
    sentences = []
    for line in text.splitlines():
        for piece in re.split(r"(?<=[.!?])\s+", line):
            piece = piece.strip()
            if piece:
                sentences.append(piece)
    return sentences


def expand_paths(paths):
    """Accept one folder, one file, or a list of files. Return a sorted list of files."""
    if isinstance(paths, str):
        paths = [paths]
    files = []
    for p in paths:
        if os.path.isdir(p):
            for name in sorted(os.listdir(p)):
                full = os.path.join(p, name)
                if os.path.isfile(full) and not name.startswith("."):
                    files.append(full)
        else:
            files.append(p)
    return files


# =====================================================================
# 2. Method 1: rules (regular expressions)
# =====================================================================

# A money amount like "$80.0 million", "US$58.0 million" or "$1.2 billion".
MONEY = r"(?:US)?\$\s?([\d,]+(?:\.\d+)?)\s*(million|billion)?"
# A percentage like "25%" or "99.5%".
PCT = r"(\d+(?:\.\d+)?)\s?%"
# Up to 80 characters of other words between a keyword and its number (no "$" in between).
GAP = r"[^$\n]{0,80}?"


def to_millions(match):
    """Turn a MONEY match into US$ millions (billions x 1000)."""
    number = float(match.group(1).replace(",", ""))
    unit = (match.group(2) or "million").lower()
    if unit == "billion":
        number = number * 1000
    return number


def first_number(match):
    return float(match.group(1))


def always(value):
    """Make a converter that ignores the match and returns a fixed value."""
    return lambda match: value


# Each rule: (field, regex, converter). Several rules can fill the same field;
# the first sentence (in document order) that matches any of them wins.
RULES = [
    ("cash", r"cash and cash equivalents (?:were|was|of|totaled|totaling)\s+" + MONEY, to_millions),
    ("annual_burn", r"net cash used in operating activities (?:was|were|of|totaled)\s+" + MONEY, to_millions),
    ("annual_burn", r"net cash provided by operating activities", always(0)),
    ("cfads", r"cash flow available for debt service" + GAP + MONEY, to_millions),
    ("debt_service", r"annual debt service" + GAP + MONEY, to_millions),
    ("debt_maturing_24m",
     MONEY + r"\s+of\s+(?:[\w-]+\s+){0,3}?(?:notes|debt|loans?)\b[^.\n]{0,60}?\bmatur\w*\s+within\s+"
     r"(?:the\s+next\s+)?24\s+months", to_millions),
    ("revenue", r"total revenues? (?:were|was|of|totaled)\s+" + MONEY, to_millions),
    ("backlog", r"backlog (?:totaled|was|of|stood at)\s+" + MONEY, to_millions),
    ("top_customer_pct", r"largest customer accounted for (?:approximately\s+)?" + PCT, first_number),
    ("milestone_dependent_pct", PCT + r" of (?:our\s+)?revenues? (?:is|was|are)\s+dependent on", first_number),
    ("loan", r"facility amount:\s*" + MONEY, to_millions),
    ("tenor_years", r"tenor:\s*(\d+(?:\.\d+)?)\s*years?", first_number),
    ("collateral_value", r"apprais(?:al|ed) value" + GAP + MONEY, to_millions),
    ("useful_life_years", r"remaining useful life of (?:approximately\s+)?(\d+(?:\.\d+)?)\s*years", first_number),
    ("uptime_pct", r"(?:availability|uptime) (?:was|of)\s+" + PCT, first_number),
    ("insurance_pct", r"insurance (?:covers|coverage of)\s+" + PCT, first_number),
    ("license", r"license status:\s*(granted|pending|not filed)", lambda m: m.group(1).lower()),
    ("launch_provider", r"launch provider:\s*([^.;(\n]+?)\s*(?:[.;(]|$)", lambda m: m.group(1).strip()),
    # Asset valuation inputs.
    ("asset_annual_revenue", r"earns? contracted revenue of\s+" + MONEY, to_millions),
    ("asset_annual_opex", r"asset operating costs (?:of|are)\s+" + MONEY, to_millions),
    ("contract_years_remaining", r"remaining contract term (?:is|of)\s+(\d+(?:\.\d+)?)\s*years", first_number),
    ("discount_rate_pct", r"discount rate of\s+" + PCT, first_number),
    ("equipment_only_value", r"equipment-only value of\s+" + MONEY, to_millions),
    ("recovery_cost_pct", r"recovery costs[^%\n]{0,80}?" + PCT, first_number),
    ("transfer_delay_months", r"(\d+(?:\.\d+)?)\s*months to take over or sell", first_number),
]

# Keyword choices, in priority order. For each field, the first choice with any match
# anywhere in the documents wins (so "on orbit since" beats a passing mention of "Falcon 9").
CHOICE_KEYWORDS = {
    "launch_status": [
        ("operational", [r"on orbit since", r"operational since"]),
        ("proven", [r"falcon 9"]),
        ("emerging", [r"emerging launch provider"]),
        ("unproven", [r"maiden flight", r"unproven"]),
    ],
    "collateral_location": [
        ("mixed", [r"collateral (?:is )?(?:split|mixed) between", r"both (?:on|in)-orbit and ground"]),
        ("on-orbit", [r"collateral (?:is|will be|remains) (?:located )?(?:on|in) orbit",
                      r"(?:on|in)-orbit collateral"]),
        ("ground", [r"collateral (?:is|consists of)[^.\n]{0,40}\bground(?:-based)?\b",
                    r"ground-based collateral"]),
    ],
}

# Yes/no fields: negative phrasing is checked FIRST, because a negative sentence
# often contains the positive words too ("no special purpose vehicle").
YES_NO_RULES = {
    "spv": {
        "negative": [r"no special purpose vehicle", r"not (?:be )?held in an? (?:SPV|special purpose)",
                     r"without an? (?:SPV|special purpose)"],
        "positive": [r"bankruptcy-remote special purpose (?:entity|vehicle)",
                     r"held in [^.\n]*\bSPV\b"],
    },
    "step_in_rights": {
        "negative": [r"(?:does|do|will) not (?:include|provide|grant) (?:any )?step-in",
                     r"no step-in rights", r"without step-in"],
        "positive": [r"(?:lender|agent) (?:has|have|will have|shall have) step-in rights"],
    },
    "launch_agreement_signed": {
        "negative": [r"(?:has|have) not (?:yet )?signed an? launch services agreement",
                     r"launch services agreement (?:has|have) not (?:yet )?been signed",
                     r"no (?:signed )?launch services agreement",
                     r"without an? (?:signed )?launch services agreement"],
        "positive": [r"(?:signed|executed|entered into) an? launch services agreement",
                     r"launch services agreement (?:was|has been|is) (?:signed|executed)"],
    },
}


def evidence_item(value, quote, document, method):
    return {"value": value, "quote": quote, "document": document, "method": method}


def missing_item():
    return evidence_item(None, None, None, "missing")


def find_with_rules(docs):
    """Run every rule over every sentence. docs = {file name: text}.

    Returns {field: evidence item} for the fields that were found.
    """
    found = {}

    # Number and text rules.
    for doc_name, text in docs.items():
        for sentence in split_sentences(text):
            for field, pattern, convert in RULES:
                if field in found:
                    continue
                match = re.search(pattern, sentence, re.IGNORECASE)
                if match:
                    found[field] = evidence_item(convert(match), sentence, doc_name, "rules")

    # Keyword choices (launch status, collateral location): try choices in priority order.
    for field, choices in CHOICE_KEYWORDS.items():
        for choice, patterns in choices:
            if field in found:
                break
            for doc_name, text in docs.items():
                if field in found:
                    break
                for sentence in split_sentences(text):
                    if any(re.search(p, sentence, re.IGNORECASE) for p in patterns):
                        found[field] = evidence_item(choice, sentence, doc_name, "rules")
                        break

    # Yes/no fields.
    for field, rule in YES_NO_RULES.items():
        for doc_name, text in docs.items():
            if field in found:
                break
            for sentence in split_sentences(text):
                if any(re.search(p, sentence, re.IGNORECASE) for p in rule["negative"]):
                    found[field] = evidence_item(False, sentence, doc_name, "rules")
                    break
                if any(re.search(p, sentence, re.IGNORECASE) for p in rule["positive"]):
                    found[field] = evidence_item(True, sentence, doc_name, "rules")
                    break

    return found


# =====================================================================
# 3. Method 2: LLM (optional)
# =====================================================================

FIELD_DESCRIPTIONS = {
    "cash": "cash and cash equivalents, US$ millions",
    "annual_burn": "cash burned per year in operations, US$ millions (0 if operating cash flow is positive)",
    "cfads": "cash flow available for debt service per year, US$ millions",
    "debt_service": "annual debt service including the proposed loan, US$ millions",
    "debt_maturing_24m": "debt maturing within 24 months, US$ millions",
    "revenue": "annual revenue, US$ millions",
    "backlog": "contracted backlog, US$ millions",
    "top_customer_pct": "largest customer's share of revenue, percent",
    "milestone_dependent_pct": "share of revenue dependent on milestones, percent",
    "loan": "proposed facility amount, US$ millions",
    "collateral_value": "appraised value of the collateral, US$ millions",
    "useful_life_years": "remaining useful life of the asset, years",
    "tenor_years": "loan tenor, years",
    "uptime_pct": "asset availability or uptime, percent",
    "insurance_pct": "share of asset value that is insured, percent",
    "launch_status": "one of: operational, proven, emerging, unproven",
    "license": "one of: granted, pending, not filed",
    "spv": "true if the asset is held in a special purpose vehicle, false if the documents say it is not",
    "step_in_rights": "true if the lender has step-in rights, false if the documents say it does not",
    "launch_provider": "launch company and rocket, as written (e.g. SpaceX Falcon 9)",
    "launch_agreement_signed": "true if a launch services agreement is signed, false if the documents say it is not",
    "collateral_location": "one of: ground, on-orbit, mixed",
    "asset_annual_revenue": "contracted revenue the financed asset earns per year, US$ millions",
    "asset_annual_opex": "operating costs of the financed asset per year, US$ millions",
    "contract_years_remaining": "years remaining on the asset's revenue contract",
    "discount_rate_pct": "discount rate used to value the asset, percent",
    "equipment_only_value": "resale value of the hardware alone (equipment-only or liquidation value), US$ millions",
    "recovery_cost_pct": "legal, transition and remarketing costs of recovering the asset, percent of value",
    "transfer_delay_months": "months the lender needs to take over or sell the asset after a default",
}


def credit_sentences(docs):
    """Pick only the sentences that mention a credit keyword, tagged with their document."""
    lines = []
    for doc_name, text in docs.items():
        for sentence in split_sentences(text):
            lower = sentence.lower()
            if any(k in lower for k in CONFIG["llm_keywords"]):
                lines.append("[{}] {}".format(doc_name, sentence))
    return lines


def build_prompt(docs):
    field_list = "\n".join("- {}: {}".format(k, v) for k, v in FIELD_DESCRIPTIONS.items())
    sentences = "\n".join(credit_sentences(docs))
    return (
        "You are extracting credit variables for a lender to a space company.\n"
        "Below are sentences from the borrower's documents. Each starts with [document name].\n\n"
        "Fields to extract:\n" + field_list + "\n\n"
        "Return ONLY a JSON object with one key per field. Each value is either null (not found) or\n"
        '{"value": ..., "quote": "...", "document": "..."} where quote is copied WORD FOR WORD\n'
        "from one sentence (without the [document name] tag) and document is that sentence's\n"
        "document name. Money in US$ millions as a number. Percent as a number (25 for 25%).\n\n"
        "Sentences:\n" + sentences
    )


def parse_json_reply(text):
    """Pull the JSON object out of the model's reply (it may be wrapped in ``` fences)."""
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1:
        return {}
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return {}


def value_is_valid(field, value):
    """Check the LLM's value has the right type for the field."""
    if value is None:
        return False
    if field in TEXT_CHOICES:
        return value in TEXT_CHOICES[field]
    if field in BOOL_FIELDS:
        return isinstance(value, bool)
    if field in FREE_TEXT_FIELDS:
        return isinstance(value, str) and value.strip() != ""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def numbers_in(quote):
    """Every number in a quote, in US$ millions where a unit is given.

    "$1.25 billion" -> 1250, "US$58.0 million" -> 58, "99.5%" -> 99.5, "1,200" -> 1200.
    """
    numbers = []
    for match in re.finditer(r"(\d[\d,]*(?:\.\d+)?)\s*(billion|million)?", quote, re.IGNORECASE):
        number = float(match.group(1).replace(",", ""))
        if (match.group(2) or "").lower() == "billion":
            number = number * 1000
        numbers.append(number)
    return numbers


def same_value(a, b):
    """True if two values are equal (numbers compared with a tiny tolerance)."""
    numeric = (int, float)
    if isinstance(a, numeric) and isinstance(b, numeric) and not isinstance(a, bool) and not isinstance(b, bool):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
    return a == b


def verify_llm_fields(raw, docs):
    """Keep only LLM answers whose quote really appears in the named document,
    and, for numbers, whose value appears in that quote.

    Returns (verified {field: evidence item}, dropped [{"field", "reason"}]).
    """
    verified = {}
    dropped = []
    for field in FIELD_NAMES:
        item = raw.get(field)
        if not item:
            continue
        if not isinstance(item, dict):
            dropped.append({"field": field, "reason": "answer was not an object"})
            continue
        value, quote, document = item.get("value"), item.get("quote"), item.get("document")
        if not value_is_valid(field, value):
            dropped.append({"field": field, "reason": "value has the wrong type: {!r}".format(value)})
        elif document not in docs:
            dropped.append({"field": field, "reason": "unknown document: {!r}".format(document)})
        elif not quote or quote not in docs[document]:
            dropped.append({"field": field, "reason": "quote not found word for word in " + str(document)})
        elif field in FREE_TEXT_FIELDS and value not in quote:
            dropped.append({"field": field, "reason": "text {!r} does not appear in its quote".format(value)})
        elif (field not in TEXT_CHOICES and field not in BOOL_FIELDS and field not in FREE_TEXT_FIELDS
              and not any(same_value(value, n) for n in numbers_in(quote))):
            dropped.append({"field": field, "reason": "value {} does not appear in its quote".format(value)})
        else:
            verified[field] = evidence_item(value, quote, document, "llm")
    return verified, dropped


def ask_llm(docs, client=None):
    """Ask Claude for the fields. Returns the parsed (unverified) JSON dict.

    client can be passed in (tests use a fake one); otherwise a real one is made.
    No temperature is sent: claude-opus-5-5 rejects it. Repeatability comes from the
    disk cache in find_with_llm() instead.
    """
    if client is None:
        import anthropic
        client = anthropic.Anthropic()   # reads ANTHROPIC_API_KEY from the environment
    response = client.beta.messages.create(
        model=CONFIG["llm_model"],
        max_tokens=CONFIG["llm_max_tokens"],
        messages=[{"role": "user", "content": build_prompt(docs)}],
        # If the model declines, the API retries on a fallback model in the same call.
        betas=["server-side-fallback-2026-07-01"],
        extra_body={"fallbacks": "default"},
    )
    if response.stop_reason == "refusal":
        return {}
    text = "".join(block.text for block in response.content if block.type == "text")
    return parse_json_reply(text)


def llm_cache_key(docs):
    """Same documents + same prompt version + same model -> same key."""
    return llm_cache.make_key({
        "prompt_version": CONFIG["prompt_version"],
        "model": CONFIG["llm_model"],
        "documents": sorted((name, sha256_of(text)) for name, text in docs.items()),
    })


def find_with_llm(docs, client=None):
    """Run the LLM (or reuse its cached answer) and verify its quotes.

    Returns (verified, dropped, error message or None, came_from_cache).
    """
    key = llm_cache_key(docs)
    raw = llm_cache.load("extract", key)
    from_cache = raw is not None
    if raw is None:
        try:
            raw = ask_llm(docs, client)
        except Exception as error:   # network, auth, missing package: fall back to rules only
            return {}, [], "{}: {}".format(type(error).__name__, error), False
        if raw:                      # only cache real answers, never failures or refusals
            llm_cache.save("extract", key, raw)
    verified, dropped = verify_llm_fields(raw, docs)
    return verified, dropped, None, from_cache


# =====================================================================
# 4. Putting it together
# =====================================================================

def extract_borrower(paths, name, use_llm=None, client=None):
    """Read the documents and build a Borrower plus its evidence.

    paths:   a folder, a file, or a list of files
    use_llm: True / False, or None to use the LLM only when ANTHROPIC_API_KEY is set
    Returns (Borrower, evidence dict).
    """
    # Read every document.
    docs = {}
    documents = []
    for path in expand_paths(paths):
        text = read_document(path)
        doc_name = os.path.basename(path)
        docs[doc_name] = text
        documents.append({"name": doc_name, "sha256": sha256_of(text), "characters": len(text)})

    # Method 1: rules.
    found = find_with_rules(docs)

    # Method 2: LLM. A verified LLM answer fills a field the rules missed.
    # If it disagrees with a rule value, the rule value is kept and the conflict is recorded.
    if use_llm is None:
        use_llm = bool(os.environ.get("ANTHROPIC_API_KEY"))
    llm_dropped, llm_error, conflicts, llm_cached = [], None, [], False
    if use_llm:
        verified, llm_dropped, llm_error, llm_cached = find_with_llm(docs, client)
        for field, llm_item in verified.items():
            rule_item = found.get(field)
            if rule_item is None:
                found[field] = llm_item
            elif not same_value(rule_item["value"], llm_item["value"]):
                conflicts.append({"field": field, "kept": "rules", "rules": rule_item, "llm": llm_item})

    # Every field gets an entry, found or missing.
    field_evidence = {f: found.get(f, missing_item()) for f in FIELD_NAMES}

    evidence = {
        "borrower": name,
        "documents": documents,
        "fields": field_evidence,
        "llm_used": bool(use_llm),
        "llm_cached": llm_cached,
        "llm_dropped": llm_dropped,
        "conflicts": conflicts,
        "llm_error": llm_error,
    }
    evidence = mark_not_applicable(evidence)
    return borrower_from_evidence(evidence), evidence


def mark_not_applicable(evidence):
    """Label empty fields as "missing" or "not applicable", and list both.

    Example: launch_agreement_signed is not applicable when the satellite is already
    operational. Returns a NEW evidence dict; the one passed in is not changed.
    """
    not_needed = not_applicable_fields(borrower_from_evidence(evidence))
    fields_ = {}
    for f in FIELD_NAMES:
        item = evidence["fields"][f]
        if item["value"] is None and item["method"] in ("missing", "not applicable"):
            item = dict(item, method="not applicable" if f in not_needed else "missing")
        fields_[f] = item
    return dict(evidence, fields=fields_,
                missing_fields=[f for f in FIELD_NAMES if fields_[f]["method"] == "missing"],
                not_applicable_fields=[f for f in FIELD_NAMES if fields_[f]["method"] == "not applicable"])


def borrower_from_evidence(evidence):
    """Build the Borrower record from an evidence dict (one value per field)."""
    values = {f: evidence["fields"][f]["value"] for f in FIELD_NAMES}
    return Borrower(name=evidence["borrower"], **values)


def save_evidence(evidence, path="evidence.json"):
    """Write the evidence dict to a JSON file."""
    with open(path, "w", encoding="utf-8") as f:
        json.dump(evidence, f, indent=2)
    return path
