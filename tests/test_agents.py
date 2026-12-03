"""Tests for src/agents.py: the three agents, the audit trail and repeatable runs."""

import json
import os
import shutil
from types import SimpleNamespace

import pytest

from src import agents, scoring
from src.agents import (run_pipeline, config_version, RunLog, CollectorAgent, AnalystAgent,
                        UnderwriterAgent)
from src.extract import extract_borrower
from src.memo import build_credit_file, write_template_memo, missing_sections, DISCLAIMER
from src.pricing import price_loan
from src.samples import STRONG, WEAK, MIDDLE
from src.scoring import score_borrower

SAMPLE_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "samples")
CASES = [("orbital_relay", STRONG), ("nebula_launchworks", WEAK), ("groundlink_stations", MIDDLE)]


def folder(name):
    return os.path.join(SAMPLE_DIR, name)


def run(name, sample, **kwargs):
    kwargs.setdefault("use_llm", False)
    kwargs.setdefault("writer", "template")
    return run_pipeline(folder(name), sample.name, **kwargs)


def without_timestamps(obj):
    """Copy of obj with every "timestamp" key removed (the only part allowed to differ)."""
    if isinstance(obj, dict):
        return {k: without_timestamps(v) for k, v in obj.items() if k != "timestamp"}
    if isinstance(obj, list):
        return [without_timestamps(v) for v in obj]
    return obj


# ---------- Repeatability ----------

@pytest.mark.parametrize("name, sample", CASES)
def test_same_inputs_give_identical_results(name, sample):
    first = run(name, sample)
    second = run(name, sample)
    assert json.dumps(without_timestamps(first), sort_keys=True) == \
        json.dumps(without_timestamps(second), sort_keys=True)


def test_run_id_changes_with_config():
    base = run("groundlink_stations", MIDDLE)
    assert run("groundlink_stations", MIDDLE, base_rate=5.0)["run_id"] != base["run_id"]
    assert run("groundlink_stations", MIDDLE, weights={"financial": 50})["run_id"] != base["run_id"]


def test_default_weights_passed_explicitly_give_same_run_id():
    explicit = dict(scoring.CONFIG["weights"])
    assert run("groundlink_stations", MIDDLE, weights=explicit)["run_id"] == run("groundlink_stations", MIDDLE)["run_id"]


def test_run_id_changes_when_a_document_changes(tmp_path):
    copy = tmp_path / "docs"
    shutil.copytree(folder("groundlink_stations"), str(copy))
    before = run_pipeline(str(copy), MIDDLE.name, use_llm=False, writer="template")
    with open(str(copy / "term_sheet.txt"), "a") as f:
        f.write("\nGoverning law: New York.\n")
    after = run_pipeline(str(copy), MIDDLE.name, use_llm=False, writer="template")
    assert after["run_id"] != before["run_id"]
    assert after["config_version"] == before["config_version"]


def test_config_version_changes_when_a_setting_changes(monkeypatch):
    before = config_version()
    monkeypatch.setitem(scoring.CONFIG, "missing_score", 70)
    assert config_version() != before


# ---------- Results match the existing functions ----------

@pytest.mark.parametrize("name, sample", CASES)
def test_pipeline_matches_existing_functions(name, sample):
    result = run(name, sample)
    assert result["analysis"]["score"] == score_borrower(sample)
    assert result["analysis"]["pricing"] == price_loan(sample, score_borrower(sample))
    b, evidence = extract_borrower(folder(name), sample.name, use_llm=False)
    expected = build_credit_file(b, evidence)
    cf = dict(result["credit_file"])
    cf.pop("audit_trail")
    assert cf == expected


def test_memo_has_sections_audit_stamp_and_disclaimer():
    result = run("groundlink_stations", MIDDLE)
    assert missing_sections(result["memo"]) == []
    assert "run ID [{}]".format(result["run_id"]) in result["memo"]
    assert result["memo"].rstrip().endswith(DISCLAIMER)


# ---------- Audit trail ----------

def test_audit_trail_records_every_agent_step():
    result = run("groundlink_stations", MIDDLE)
    trail = result["credit_file"]["audit_trail"]
    steps = [(e["agent"], e["step"]) for e in trail["entries"]]
    assert steps == [
        ("Collector", "read documents"), ("Collector", "extract fields"),
        ("Analyst", "score risk"), ("Analyst", "stress test"), ("Analyst", "price loan"), ("Analyst", "value asset"),
        ("Underwriter", "build credit file"), ("Underwriter", "write memo"),
    ]
    hashes = [d["sha256"] for d in result["evidence"]["documents"]]
    for entry in trail["entries"]:
        assert entry["input_document_hashes"] == hashes
        assert entry["config_version"] == result["config_version"]
        assert entry["timestamp"].endswith("+00:00")
    # Groundlink has ground collateral, so the two launch-contract fields are not applicable.
    assert trail["entries"][1]["summary"] == "27/27 fields found (2 not applicable), 0 conflicts, LLM off"
    assert trail["run_id"] == result["run_id"]
    json.dumps(result)


def test_missing_field_shows_in_collector_summary():
    trail = run("nebula_launchworks", WEAK)["audit_trail"]
    assert trail["entries"][1]["summary"].startswith("28/29 fields found (0 not applicable)")


def test_agents_can_run_one_by_one():
    log = RunLog(config_version())
    evidence = CollectorAgent(use_llm=False).run(folder("orbital_relay"), STRONG.name, log)
    analysis = AnalystAgent().run(evidence, log)
    written = UnderwriterAgent(writer="template").run(evidence, analysis, log)
    assert analysis["score"]["decision"] == "Approve"
    assert written["credit_file"]["audit_trail"]["run_id"] == log.run_id


# ---------- Manual edits ----------

def test_manual_edits_are_logged_and_change_run_id():
    base = run("groundlink_stations", MIDDLE)
    edited = run("groundlink_stations", MIDDLE, manual_edits={"debt_maturing_24m": "10", "cash": "30.0"})
    assert edited["run_id"] != base["run_id"]
    assert edited["audit_trail"]["manual_edits"] == {"debt_maturing_24m": "10"}   # unchanged cash ignored
    assert ("Human reviewer", "manual edits") in [(e["agent"], e["step"]) for e in edited["audit_trail"]["entries"]]
    assert edited["analysis"]["score"]["decision"] == "Approve"
    assert edited["evidence"]["fields"]["debt_maturing_24m"]["method"] == "manual"


def test_unchanged_edits_keep_the_same_run_id():
    base = run("groundlink_stations", MIDDLE)
    assert run("groundlink_stations", MIDDLE, manual_edits={"cash": "30.0"})["run_id"] == base["run_id"]


def test_bad_manual_edit_raises_friendly_error():
    with pytest.raises(ValueError, match="cash"):
        run("groundlink_stations", MIDDLE, manual_edits={"cash": "lots"})


# ---------- LLM answers are cached, so re-runs never re-ask the model ----------

class CountingClient:
    """Fake Anthropic client that returns a fixed reply and counts calls."""

    def __init__(self, reply):
        self.calls = 0
        self.reply = reply
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.calls += 1
        assert "temperature" not in kwargs   # claude-opus-5-5 rejects it
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=self.reply)])


def test_llm_extraction_is_cached_on_disk():
    reply = json.dumps({"tenor_years": {"value": 6, "quote": "Tenor: 6 years", "document": "term_sheet.txt"}})
    client = CountingClient(reply)
    first = run("groundlink_stations", MIDDLE, use_llm=True, client=client)
    second = run("groundlink_stations", MIDDLE, use_llm=True, client=client)
    assert client.calls == 1
    assert first["evidence"]["llm_cached"] is False and second["evidence"]["llm_cached"] is True
    assert "cached answer reused" in second["audit_trail"]["entries"][1]["summary"]
    assert without_timestamps(first["analysis"]) == without_timestamps(second["analysis"])


def test_failed_llm_call_is_not_cached():
    class Broken(CountingClient):
        def create(self, **kwargs):
            self.calls += 1
            raise ConnectionError("no network")
    client = Broken("")
    run("groundlink_stations", MIDDLE, use_llm=True, client=client)
    run("groundlink_stations", MIDDLE, use_llm=True, client=client)
    assert client.calls == 2


def test_llm_memo_is_cached_on_disk():
    b, evidence = extract_borrower(folder("groundlink_stations"), MIDDLE.name, use_llm=False)
    client = CountingClient(write_template_memo(build_credit_file(b, evidence)))
    first = run("groundlink_stations", MIDDLE, writer="llm", client=client)
    second = run("groundlink_stations", MIDDLE, writer="llm", client=client)
    assert client.calls == 1
    assert first["memo_writer"] == second["memo_writer"] == "llm"
    assert first["memo"] == second["memo"]


def test_prompt_version_change_asks_again(monkeypatch):
    from src import extract
    reply = json.dumps({"tenor_years": {"value": 6, "quote": "Tenor: 6 years", "document": "term_sheet.txt"}})
    client = CountingClient(reply)
    run("groundlink_stations", MIDDLE, use_llm=True, client=client)
    run("groundlink_stations", MIDDLE, use_llm=True, client=client)
    assert client.calls == 1                       # same version: cached
    monkeypatch.setitem(extract.CONFIG, "prompt_version", extract.CONFIG["prompt_version"] + "-changed")
    run("groundlink_stations", MIDDLE, use_llm=True, client=client)
    assert client.calls == 2                       # new version: asked again
