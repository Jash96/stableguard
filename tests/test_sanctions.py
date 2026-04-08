"""Tests for OFAC SDN sanctions screening module."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import stableguard.sanctions as sanctions_mod
from stableguard.sanctions import get_sanctions_db_stats, screen_address


# Minimal test sanctions DB
_TEST_DB = {
    "sanctioned_addresses": {
        "0x8589427373d6d84e98730d7795d8f6f8731fda16": {
            "entity": "Tornado Cash",
            "program": "CYBER2",
            "designation_date": "2022-08-08",
        },
        "0x722122df12d4e14e13ac3b6895a86e84145b6967": {
            "entity": "Tornado Cash (Router)",
            "program": "CYBER2",
            "designation_date": "2022-08-08",
        },
    }
}


@pytest.fixture()
def test_sanctions_db(tmp_path, monkeypatch):
    """Write a minimal sanctions DB and point the module at it."""
    db_file = tmp_path / "ofac_sdn_eth.json"
    db_file.write_text(json.dumps(_TEST_DB))
    monkeypatch.setattr(sanctions_mod, "_DATA_PATH", db_file)


# ---------------------------------------------------------------------------
# screen_address
# ---------------------------------------------------------------------------

class TestScreenAddress:
    async def test_sanctioned_address_exact_match(self, test_sanctions_db):
        result = await screen_address("0x8589427373D6D84E98730D7795D8f6f8731FDA16")
        assert result.match is True
        assert result.matched_entity == "Tornado Cash"
        assert result.sanctions_program == "CYBER2"

    async def test_sanctioned_address_case_insensitive(self, test_sanctions_db):
        result = await screen_address("0x8589427373d6d84e98730d7795d8f6f8731fda16")
        assert result.match is True

    async def test_clean_address(self, test_sanctions_db):
        result = await screen_address("0x28C6c06298d514Db089934071355E5743bf21d60")
        assert result.match is False
        assert result.matched_entity is None
        assert "No match found" in result.confidence_note

    async def test_invalid_address_no_prefix(self, test_sanctions_db):
        result = await screen_address("8589427373D6D84E98730D7795D8f6f8731FDA16")
        assert result.match is False
        assert "Invalid Ethereum address" in result.confidence_note

    async def test_invalid_address_too_short(self, test_sanctions_db):
        result = await screen_address("0x1234")
        assert result.match is False
        assert "Invalid Ethereum address" in result.confidence_note

    async def test_empty_string(self, test_sanctions_db):
        result = await screen_address("")
        assert result.match is False

    async def test_whitespace_trimming(self, test_sanctions_db):
        result = await screen_address("  0x8589427373D6D84E98730D7795D8f6f8731FDA16  ")
        assert result.match is True

    async def test_confidence_note_mentions_db_size(self, test_sanctions_db):
        result = await screen_address("0x28C6c06298d514Db089934071355E5743bf21d60")
        assert "2" in result.confidence_note  # 2 addresses in test DB


# ---------------------------------------------------------------------------
# get_sanctions_db_stats
# ---------------------------------------------------------------------------

class TestSanctionsDbStats:
    def test_stats_with_data(self, test_sanctions_db):
        stats = get_sanctions_db_stats()
        assert stats["total_addresses"] == 2
        assert stats["unique_entities"] == 2
        assert "CYBER2" in stats["programs"]
        assert stats["data_file_exists"] is True

    def test_stats_missing_file(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sanctions_mod, "_DATA_PATH", tmp_path / "missing.json")
        stats = get_sanctions_db_stats()
        assert stats["total_addresses"] == 0
        assert stats["data_file_exists"] is False


# ---------------------------------------------------------------------------
# Security: input fuzzing
# ---------------------------------------------------------------------------

class TestSanctionsInputSecurity:
    """Ensure malicious/malformed inputs don't cause crashes or injections."""

    @pytest.mark.parametrize("bad_input", [
        "0x" + "a" * 40 + "'; DROP TABLE--",  # SQL injection attempt
        "0x" + "\x00" * 40,                     # null bytes
        "0x" + "a" * 10000,                      # oversized
        "../../../etc/passwd",                    # path traversal
        "<script>alert(1)</script>",              # XSS attempt
        "0x" + "Z" * 40,                          # non-hex chars
    ])
    async def test_malicious_inputs_handled(self, test_sanctions_db, bad_input):
        """Malformed inputs should return a clean no-match, never raise."""
        result = await screen_address(bad_input)
        assert result.match is False
