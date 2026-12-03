"""The credit pipeline as three explicit agents, with an audit trail.

    CollectorAgent   documents -> evidence    (read, hash, extract every field with its quote)
    AnalystAgent     evidence  -> analysis    (score, stress-test, price)
    UnderwriterAgent evidence + analysis -> credit file + memo

Each agent only wraps functions that already exist in src/; no credit logic lives here.
Every step is written to a RunLog. Same documents + same config = same run_id = same result.
"""

import hashlib
import json
from datetime import datetime, timezone

from src import extract, memo, pricing, scoring, sec, stress, valuation
from src.edits import apply_edits, changed_values
from src.extract import extract_borrower, borrower_from_evidence, FIELD_NAMES
from src.memo import build_credit_file, write_memo, missing_sections, money, DISCLAIMER, SECTIONS
from src.metrics import calculate_all
from src.pricing import price_loan, price_under_stress
from src.scoring import score_borrower
from src.stress import run_stress_tests
from src.valuation import value_asset


# ---------------------------------------------------------------------
# Versions and IDs
# ---------------------------------------------------------------------

def count(n, word):
    """'1 override', '2 overrides' (adds an s for anything but 1)."""
    return "{} {}{}".format(n, word, "" if n == 1 else "s")


def short_hash(obj, length=12):
    """A short, stable fingerprint of any JSON-friendly value."""
    text = json.dumps(obj, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:length]


def resolve_weights(weights=None):
    """The weights actually used: defaults, with any overrides applied."""
    return dict(scoring.CONFIG["weights"], **(weights or {}))


def resolve_base_rate(base_rate=None):
    return pricing.CONFIG["base_rate_pct"] if base_rate is None else base_rate


def config_version(weights=None, base_rate=None):
    """Fingerprint of every setting that can change the result.

    Covers the scoring, stress and pricing CONFIG dicts and the weights, plus the base
    rate, the extraction and memo settings (which include the LLM prompt versions) and
    the SEC XBRL tag mapping.
    """
    return short_hash({
        "scoring": scoring.CONFIG,
        "stress": stress.CONFIG,
        "pricing": pricing.CONFIG,
        "extract": extract.CONFIG,
        "memo": memo.CONFIG,
        "valuation": valuation.CONFIG,
        "sec_tags": sec.TAG_MAPPING,
        "weights": resolve_weights(weights),
        "base_rate_pct": resolve_base_rate(base_rate),
    })


class RunLog:
    """The audit trail for one pipeline run."""

    def __init__(self, config_version):
        self.config_version = config_version
        self.document_hashes = []   # filled in by the Collector
        self.manual_edits = {}      # filled in if a person overrides values
        self.entries = []

    @property
    def run_id(self):
        """Same documents + same config + same manual edits -> same run_id."""
        return short_hash({"documents": self.document_hashes, "config_version": self.config_version,
                           "manual_edits": self.manual_edits})

    def add(self, agent, step, summary):
        self.entries.append({
            "agent": agent,
            "step": step,
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "input_document_hashes": list(self.document_hashes),
            "summary": summary,
            "config_version": self.config_version,
        })

    def to_dict(self):
        return {
            "run_id": self.run_id,
            "config_version": self.config_version,
            "document_hashes": list(self.document_hashes),
            "manual_edits": dict(self.manual_edits),
            "entries": [dict(e) for e in self.entries],
        }


# ---------------------------------------------------------------------
# The three agents
# ---------------------------------------------------------------------

class CollectorAgent:
    """Reads the documents, hashes them and extracts every field with its source quote."""
    name = "Collector"

    def __init__(self, use_llm=None, client=None, ticker=None):
        self.use_llm = use_llm
        self.client = client
        self.ticker = ticker   # a real public company: also pull its 10-K figures from SEC XBRL

    def run(self, paths, borrower_name, log):
        # extract_borrower reads each file, records its SHA-256 hash and runs the rules (+ LLM).
        _, evidence = extract_borrower(paths, borrower_name, use_llm=self.use_llm, client=self.client)
        docs = evidence["documents"]
        log.document_hashes = [d["sha256"] for d in docs]
        log.add(self.name, "read documents", "{} documents read and hashed ({:,} characters)".format(
            len(docs), sum(d["characters"] for d in docs)))
        if self.ticker:
            # SEC values win for company-level fields; the SEC response's SHA-256 joins the
            # document hashes, so the run_id changes if the SEC data changes.
            sec_ev = sec.sec_evidence(self.ticker)
            evidence = sec.merge_evidence(evidence, sec_ev)
            filing = sec_ev["filing"]
            log.document_hashes.append(sec_ev["response"]["sha256"])
            log.add(self.name, "fetch SEC data", "{} fields from {} 10-K FY{} (accession {}, filed {})".format(
                len(sec_ev["fields"]), self.ticker, filing["fiscal_year"], filing["accession"], filing["filed"]))

        if not evidence["llm_used"]:
            llm = "off"
        elif evidence["llm_error"]:
            llm = "failed, rules only"
        elif evidence["llm_cached"]:
            llm = "on (cached answer reused)"
        else:
            llm = "on"
        not_applicable = len(evidence["not_applicable_fields"])
        needed = len(FIELD_NAMES) - not_applicable
        found = needed - len(evidence["missing_fields"])
        log.add(self.name, "extract fields", "{}/{} fields found ({} not applicable), {}, LLM {}".format(
            found, needed, not_applicable, count(len(evidence["conflicts"]), "conflict"), llm))
        return evidence


class AnalystAgent:
    """Builds the Borrower from the evidence, then scores, stress-tests and prices it."""
    name = "Analyst"

    def __init__(self, weights=None, base_rate=None):
        self.weights = weights
        self.base_rate = base_rate

    def run(self, evidence, log):
        b = borrower_from_evidence(evidence)

        score = score_borrower(b, self.weights)
        log.add(self.name, "score risk", "score {}, grade {}, {}; {}, {}".format(
            score["total"], score["grade"], score["decision"], count(len(score["overrides"]), "override"),
            count(len(score["flags"]), "flag")))

        stress_results = run_stress_tests(b, weights=self.weights)
        log.add(self.name, "stress test", ", ".join(
            "{} {} ({})".format(r["scenario"], r["total"], r["decision"]) for r in stress_results))

        pricing_result = price_loan(b, score, self.base_rate)
        under_stress = price_under_stress(b, self.weights, base_rate_pct=self.base_rate)
        all_in = pricing_result["all_in_rate_pct"]
        log.add(self.name, "price loan", "all-in rate {}, max loan {} vs {} requested".format(
            "n/a" if all_in is None else "{:.2f}%".format(all_in),
            money(pricing_result["max_loan"]), money(pricing_result["loan"])))

        # Asset valuation: separate from the risk score (it does not change it yet).
        asset_value = value_asset(b)
        log.add(self.name, "value asset", "operating {}, recovery {} ({}), loss given default {}".format(
            money(asset_value["operating_value"]), money(asset_value["recovery_value"]),
            asset_value["recovery_method"].split(" (")[0].split(":")[0],
            "n/a" if asset_value["loss_given_default_pct"] is None
            else "{:.1f}%".format(asset_value["loss_given_default_pct"])))

        return {
            "borrower": b.to_dict(),
            "metrics": calculate_all(b),
            "valuation": asset_value,
            "score": score,
            "stress": stress_results,
            "pricing": pricing_result,
            "pricing_under_stress": under_stress,
        }


class UnderwriterAgent:
    """Builds the credit file and writes the memo."""
    name = "Underwriter"

    def __init__(self, writer=None, client=None):
        self.writer = writer
        self.client = client

    def run(self, evidence, analysis, log):
        b = borrower_from_evidence(evidence)
        credit_file = build_credit_file(b, evidence, analysis=analysis)
        log.add(self.name, "build credit file", "{}, {}".format(
            count(len(credit_file["conditions"]), "condition"), count(len(credit_file["missing"]), "missing field")))

        memo_text, used = write_memo(credit_file, writer=self.writer, client=self.client)
        log.add(self.name, "write memo", "{} writer, {}/{} sections, {} words".format(
            used, len(SECTIONS) - len(missing_sections(memo_text)), len(SECTIONS), len(memo_text.split())))

        # Stamp the memo with the run it came from, just above the closing disclaimer.
        stamp = "Audit trail: run ID [{}], config version [{}].\n\n".format(log.run_id, log.config_version)
        cut = memo_text.rfind(DISCLAIMER)
        memo_text = memo_text[:cut] + stamp + memo_text[cut:]

        credit_file["audit_trail"] = log.to_dict()
        return {"memo": memo_text, "memo_writer": used, "credit_file": credit_file}


# ---------------------------------------------------------------------
# Running all three
# ---------------------------------------------------------------------

def run_pipeline(paths, name, weights=None, base_rate=None, use_llm=None, writer=None,
                 client=None, manual_edits=None, ticker=None):
    """Run Collector -> Analyst -> Underwriter and return everything as one dict.

    manual_edits: optional {field: text} typed by a person (e.g. in the app). They are
    applied after collection, marked "manual", logged, and included in the run_id.
    ticker: optional; for a real public company, its 10-K figures are fetched from SEC
    XBRL and win over the documents for company-level fields (see src/sec.py).
    """
    log = RunLog(config_version(weights, base_rate))

    evidence = CollectorAgent(use_llm, client, ticker).run(paths, name, log)

    if manual_edits:
        changes = changed_values(evidence, manual_edits)
        if changes:
            _, evidence = apply_edits(name, evidence, changes)   # raises ValueError on bad input
            log.manual_edits = changes
            log.add("Human reviewer", "manual edits", "{} value(s) overridden: {}".format(
                len(changes), ", ".join(sorted(changes))))

    analysis = AnalystAgent(weights, base_rate).run(evidence, log)
    written = UnderwriterAgent(writer, client).run(evidence, analysis, log)

    return {
        "run_id": log.run_id,
        "config_version": log.config_version,
        "evidence": evidence,
        "analysis": analysis,
        "memo": written["memo"],
        "memo_writer": written["memo_writer"],
        "credit_file": written["credit_file"],
        "audit_trail": written["credit_file"]["audit_trail"],
    }
