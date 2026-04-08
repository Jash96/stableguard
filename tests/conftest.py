"""Shared fixtures for StableGuard tests."""

from __future__ import annotations

import stableguard.sanctions as sanctions_mod
import stableguard.coingecko as coingecko_mod
import stableguard.etherscan as etherscan_mod
import stableguard.llm as llm_mod
import pytest


@pytest.fixture(autouse=True)
def _reset_module_state():
    """Reset all module-level caches and state between tests."""
    # Sanctions cache
    sanctions_mod._sanctions_db = None

    # CoinGecko cache
    coingecko_mod._stablecoin_cache = None
    coingecko_mod._cache_timestamp = 0.0
    coingecko_mod._last_request_time = 0.0

    # Etherscan rate limiter
    etherscan_mod._last_request_time = 0.0

    # LLM usage counters
    llm_mod._total_prompt_tokens = 0
    llm_mod._total_completion_tokens = 0

    yield


@pytest.fixture()
def mock_env(monkeypatch):
    """Set dummy API keys so modules don't raise on missing env vars."""
    monkeypatch.setenv("ETHERSCAN_API_KEY", "test-etherscan-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key")
