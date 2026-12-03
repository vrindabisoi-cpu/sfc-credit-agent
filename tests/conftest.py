"""Shared test setup."""

import pytest

from src import llm_cache


@pytest.fixture(autouse=True)
def isolated_llm_cache(tmp_path, monkeypatch):
    """Give every test its own empty LLM cache, so tests never see each other's answers."""
    monkeypatch.setitem(llm_cache.CONFIG, "cache_dir", str(tmp_path / "llm_cache"))
