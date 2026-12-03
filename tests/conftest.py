"""Shared test setup."""

import pytest

from src import llm_cache


@pytest.fixture(autouse=True)
def isolated_llm_cache(tmp_path, monkeypatch):
    """Give every test its own empty LLM cache, so tests never see each other's answers."""
    monkeypatch.setitem(llm_cache.CONFIG, "cache_dir", str(tmp_path / "llm_cache"))


@pytest.fixture(autouse=True)
def no_sec_network(tmp_path, monkeypatch):
    """Tests never touch sec.gov: an empty SEC cache per test, and downloads fail loudly."""
    from src import sec

    def refuse(url):
        raise AssertionError("A test tried to download {}".format(url))

    monkeypatch.setitem(sec.CONFIG, "cache_dir", str(tmp_path / "sec_cache"))
    monkeypatch.setattr(sec, "_download", refuse)
