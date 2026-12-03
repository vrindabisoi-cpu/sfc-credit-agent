"""Click through the Streamlit app headlessly with Streamlit's AppTest."""

import os

import pytest
from streamlit.testing.v1 import AppTest

from src.samples import STRONG, WEAK, MIDDLE

APP = os.path.join(os.path.dirname(os.path.dirname(__file__)), "app.py")


def run_sample(name):
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    at.sidebar.selectbox(key="sample").select(name).run()
    at.sidebar.button[0].click().run()
    return at


def metric(at, label):
    return next(m.value for m in at.metric if m.label == label)


def test_start_page_has_no_errors():
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception
    assert "Run analysis" in at.info[0].value


@pytest.mark.parametrize("sample, total, decision", [
    (STRONG, "5.3", "Approve"),
    (WEAK, "82.7", "Refer / decline"),
    (MIDDLE, "32.6", "Approve with conditions"),
])
def test_each_sample_runs_without_errors(sample, total, decision):
    at = run_sample(sample.name)
    assert not at.exception
    assert not at.error
    assert metric(at, "Risk score") == total
    assert metric(at, "Decision") == decision
    assert [t.label for t in at.tabs] == ["Overview", "Evidence", "Asset valuation", "Stress test", "Pricing", "Credit memo",
                                          "Audit trail"]
    assert any("Run ID" in c.value for c in at.caption)


def test_weights_and_base_rate_change_results():
    at = run_sample(MIDDLE.name)
    at.sidebar.slider(key="w_financial").set_value(50).run()
    at.sidebar.number_input(key="base_rate").set_value(5.0).run()
    assert not at.exception
    assert metric(at, "Risk score") != "32.6"
    assert metric(at, "All-in rate") != "8.73%"   # Groundlink at the default 4.30% base rate


def test_custom_scenario_slider_updates():
    at = run_sample(STRONG.name)
    before = metric(at, "DSCR")
    at.slider(key="c_drop").set_value(60).run()
    assert not at.exception
    assert metric(at, "DSCR") != before


def test_all_zero_weights_show_friendly_error():
    at = run_sample(MIDDLE.name)
    for key in ["w_financial", "w_contracts", "w_collateral", "w_technical", "w_legal"]:
        at.sidebar.slider(key=key).set_value(0)
    at.run()
    assert not at.exception
    assert "weight" in at.error[0].value


def test_real_company_option_shows_sec_sources(monkeypatch):
    """Real-company mode with fixture SEC data (no network): XBRL tag, filing date and link shown."""
    from src import real, sec
    from tests.test_sec import fake_sec_evidence
    monkeypatch.setattr(sec, "sec_evidence", fake_sec_evidence)
    monkeypatch.setattr(real, "company_name", lambda ticker: "Test Satellite Co ({})".format(ticker))

    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    at.sidebar.radio(key="source").set_value("Public company").run()
    at.sidebar.selectbox(key="ticker").select("IRDM").run()
    at.sidebar.button[0].click().run()
    assert not at.exception
    assert not at.error
    assert at.title[0].value == "Test Satellite Co (IRDM)"
    assert any("synthetic" in m.value and "10-K FY2025" in m.value for m in at.markdown)
    # The evidence editor is listed with the dataframes; find it by its columns.
    df = next(d.value for d in at.dataframe if "xbrl_tag" in d.value.columns)
    cash = df[df["field"] == "cash"].iloc[0]
    assert cash["xbrl_tag"] == "CashAndCashEquivalentsAtCarryingValue"
    assert cash["filed"] == "2026-02-19"
    assert cash["link"] == "https://www.sec.gov/Archives/edgar/data/1234567/000123456726000002/"
    assert cash["source"] == "SEC filing"
    loan = df[df["field"] == "loan"].iloc[0]
    assert loan["xbrl_tag"] == "" and loan["source"] == "Document"
    assert any("Real-company loan terms are synthetic" in c.value for c in at.caption)


def test_rounded_display_is_not_a_manual_edit(monkeypatch):
    """SEC values like 165.521 are shown as 165.5; that alone must not count as an override."""
    from src import real, sec
    from tests.test_sec import fake_sec_evidence

    def precise(ticker):
        ev = fake_sec_evidence(ticker)
        ev["fields"]["cash"] = dict(ev["fields"]["cash"], value=125.456)
        return ev

    monkeypatch.setattr(sec, "sec_evidence", precise)
    monkeypatch.setattr(real, "company_name", lambda ticker: "Test Satellite Co ({})".format(ticker))
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    at.sidebar.radio(key="source").set_value("Public company").run()
    at.sidebar.button[0].click().run()
    df = next(d.value for d in at.dataframe if "xbrl_tag" in d.value.columns)
    assert df[df["field"] == "cash"].iloc[0]["value"] == "125.5"
    assert not any("Manual overrides" in c.value for c in at.caption)
    log = next(d.value for d in at.dataframe if "Agent" in d.value.columns)
    assert "Human reviewer" not in list(log["Agent"])


def test_editing_a_value_updates_the_result():
    at = run_sample(MIDDLE.name)
    key = next(k for k in at.session_state.filtered_state if str(k).startswith("editor_"))
    df = next(d.value for d in at.dataframe if "variable" in d.value.columns)
    row = list(df["field"]).index("cash")
    at.session_state[key] = {"edited_rows": {row: {"value": "60"}}, "added_rows": [], "deleted_rows": []}
    at.run()
    assert not at.exception
    assert metric(at, "Decision") == "Approve"   # debt due in 24 months no longer exceeds cash
    assert any("Manual overrides: Cash on hand" in c.value for c in at.caption)


def test_asset_valuation_tab_and_sliders():
    at = run_sample(MIDDLE.name)
    assert metric(at, "Operating value") == "$44.7M"
    assert metric(at, "Recovery value") == "$22.8M"
    assert metric(at, "Loss given default") == "43.1%"
    assert metric(at, "LTV on recovery value") == "175.7%"
    key = next(k for k in at.session_state.filtered_state if str(k).startswith("v_cost_"))
    at.slider(key=key).set_value(40.0).run()
    assert not at.exception
    assert metric(at, "Recovery value") == "$16.1M"                  # 30 x 0.6 / 1.12
    assert any("What-if values" in c.value for c in at.caption)
    assert metric(at, "Risk score") == "32.6"                        # the logged run is unchanged


def test_valuation_tab_with_missing_inputs():
    """Nebula recovers nothing: LTV on recovery is n/a with a reason, and nothing crashes."""
    at = run_sample(WEAK.name)
    assert metric(at, "Recovery value") == "$0.0M"
    assert metric(at, "LTV on recovery value") == "n/a"
    assert any("LTV on recovery value not available: no recovery value, so the loan is fully exposed" in m.value
               for m in at.markdown)
