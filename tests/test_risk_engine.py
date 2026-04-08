"""Tests for the risk engine — signal collection, LLM prompt formatting, and assessment."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest

from stableguard.models import (
    Confidence,
    CounterpartyInfo,
    RiskAssessment,
    RiskLevel,
    SanctionsResult,
    SARNarrative,
    StablecoinExposure,
    StablecoinInfo,
    WalletBehavior,
)
from stableguard.risk_engine import (
    _collect_signals,
    _format_signals_for_llm,
    assess_risk,
    generate_sar_narrative,
)


# ---------------------------------------------------------------------------
# Fixtures — reusable mock signal data
# ---------------------------------------------------------------------------

CLEAN_ADDRESS = "0x28C6c06298d514Db089934071355E5743bf21d60"
SANCTIONED_ADDRESS = "0x8589427373D6D84E98730D7795D8f6f8731FDA16"


def _mock_sanctions_clean() -> SanctionsResult:
    return SanctionsResult(
        address=CLEAN_ADDRESS,
        match=False,
        matched_entity=None,
        sanctions_program=None,
        confidence_note="No match found against 93 OFAC-sanctioned ETH addresses.",
    )


def _mock_sanctions_hit() -> SanctionsResult:
    return SanctionsResult(
        address=SANCTIONED_ADDRESS,
        match=True,
        matched_entity="Tornado Cash",
        sanctions_program="CYBER2",
        confidence_note="Direct match against OFAC SDN list.",
    )


def _mock_wallet(address: str = CLEAN_ADDRESS) -> WalletBehavior:
    return WalletBehavior(
        address=address,
        eth_balance=1.234567,
        total_transactions=42,
        first_seen="2023-01-15T10:00:00+00:00",
        last_seen="2024-03-20T15:30:00+00:00",
        wallet_age_days=430,
        top_counterparties=[
            CounterpartyInfo(address="0xabc123", transaction_count=10, label=None),
            CounterpartyInfo(address="0xdef456", transaction_count=5, label="Uniswap"),
        ],
        token_diversity=8,
        avg_tx_value_eth=0.5,
        max_tx_value_eth=10.0,
        tx_velocity_per_day=0.1,
        stablecoin_volume_usd=50000.0,
        stablecoin_breakdown={"USDT": 30000.0, "USDC": 20000.0},
    )


def _mock_stablecoin_exposure(address: str = CLEAN_ADDRESS) -> StablecoinExposure:
    return StablecoinExposure(
        address=address,
        total_stablecoin_volume_usd=50000.0,
        breakdown={"USDT": 30000.0, "USDC": 20000.0},
        stablecoin_market_context=[
            StablecoinInfo(
                symbol="USDT", name="Tether", price_usd=1.0001,
                peg_deviation_bps=1.0, market_cap_usd=110e9, volume_24h_usd=50e9,
            ),
            StablecoinInfo(
                symbol="USDC", name="USD Coin", price_usd=0.9998,
                peg_deviation_bps=-2.0, market_cap_usd=30e9, volume_24h_usd=8e9,
            ),
        ],
        risk_notes=[],
    )


def _mock_llm_risk_response() -> dict:
    return {
        "risk_score": 25,
        "risk_level": "LOW",
        "identity_signals": [
            {"signal": "No sanctions match on OFAC SDN list", "severity": "LOW"},
        ],
        "behavioral_signals": [
            {"signal": "Normal transaction velocity of 0.1 txns/day", "severity": "LOW"},
            {"signal": "Moderate stablecoin volume ($50K)", "severity": "LOW"},
        ],
        "network_signals": [
            {"signal": "Interacts with known DEX (Uniswap)", "severity": "LOW"},
        ],
        "narrative": "This address shows normal activity patterns consistent with a retail DeFi user. No sanctions concerns identified.",
        "recommended_actions": ["Standard CDD monitoring", "Periodic re-screening"],
        "confidence": "HIGH",
    }


def _mock_llm_critical_response() -> dict:
    return {
        "risk_score": 95,
        "risk_level": "CRITICAL",
        "identity_signals": [
            {"signal": "Direct OFAC SDN match — Tornado Cash (CYBER2)", "severity": "CRITICAL"},
        ],
        "behavioral_signals": [
            {"signal": "Contract address, no normal transaction patterns", "severity": "HIGH"},
        ],
        "network_signals": [
            {"signal": "Known mixer protocol — high risk for ML/TF", "severity": "CRITICAL"},
        ],
        "narrative": "CRITICAL: This address is a sanctioned Tornado Cash contract. Immediate transaction blocking required under MAS Notice PSN02.",
        "recommended_actions": [
            "Block all transactions immediately",
            "File STR with STRO",
            "Escalate to MLRO",
        ],
        "confidence": "HIGH",
    }


def _mock_llm_sar_response() -> dict:
    return {
        "filing_narrative": "On 2024-03-20, the compliance monitoring system flagged address 0x858... as a sanctioned entity. Investigation confirmed a direct match against the OFAC SDN list under the CYBER2 program (Tornado Cash). Recommend immediate filing with STRO.",
        "risk_indicators": [
            "OFAC SDN sanctions match",
            "Tornado Cash mixer contract",
            "CYBER2 designated entity",
        ],
        "recommended_filing": True,
        "regulatory_references": [
            "MAS Notice PSN02 §7 — Sanctions screening obligation",
            "MAS Notice PSN02 §9 — STR filing requirements",
            "Payment Services Act 2019 §§35-40",
        ],
    }


# ---------------------------------------------------------------------------
# Signal collection tests
# ---------------------------------------------------------------------------

class TestCollectSignals:
    @patch("stableguard.risk_engine.coingecko.identify_stablecoin_transfers")
    @patch("stableguard.risk_engine.etherscan.get_erc20_transfers")
    @patch("stableguard.risk_engine.etherscan.get_address_summary")
    @patch("stableguard.risk_engine.sanctions.screen_address")
    async def test_collects_all_three_layers(
        self, mock_sanctions, mock_summary, mock_erc20, mock_stable,
    ):
        mock_sanctions.return_value = _mock_sanctions_clean()
        mock_summary.return_value = _mock_wallet()
        mock_erc20.return_value = []
        mock_stable.return_value = _mock_stablecoin_exposure()

        result = await _collect_signals(CLEAN_ADDRESS)

        assert "sanctions" in result
        assert "wallet" in result
        assert "stablecoin_exposure" in result
        mock_sanctions.assert_awaited_once_with(CLEAN_ADDRESS)
        mock_summary.assert_awaited_once_with(CLEAN_ADDRESS)
        mock_erc20.assert_awaited_once_with(CLEAN_ADDRESS)

    @patch("stableguard.risk_engine.coingecko.identify_stablecoin_transfers")
    @patch("stableguard.risk_engine.etherscan.get_erc20_transfers")
    @patch("stableguard.risk_engine.etherscan.get_address_summary")
    @patch("stableguard.risk_engine.sanctions.screen_address")
    async def test_sanctions_hit_still_collects_all_data(
        self, mock_sanctions, mock_summary, mock_erc20, mock_stable,
    ):
        """Even on a sanctions hit, we collect all data for the narrative."""
        mock_sanctions.return_value = _mock_sanctions_hit()
        mock_summary.return_value = _mock_wallet(SANCTIONED_ADDRESS)
        mock_erc20.return_value = []
        mock_stable.return_value = _mock_stablecoin_exposure(SANCTIONED_ADDRESS)

        result = await _collect_signals(SANCTIONED_ADDRESS)

        assert result["sanctions"].match is True
        assert result["wallet"].address == SANCTIONED_ADDRESS


# ---------------------------------------------------------------------------
# Prompt formatting tests
# ---------------------------------------------------------------------------

class TestFormatSignals:
    def test_clean_address_formatting(self):
        signals = {
            "sanctions": _mock_sanctions_clean(),
            "wallet": _mock_wallet(),
            "stablecoin_exposure": _mock_stablecoin_exposure(),
        }
        text = _format_signals_for_llm(signals)

        assert "Compliance Signal Report" in text
        assert "LAYER 1: IDENTITY" in text
        assert "LAYER 2: BEHAVIORAL" in text
        assert "LAYER 3: NETWORK" in text
        assert "No match" in text
        assert "1.234567 ETH" in text
        assert "USDT" in text
        assert "USDC" in text
        assert "42" in text  # total transactions

    def test_sanctioned_address_formatting(self):
        signals = {
            "sanctions": _mock_sanctions_hit(),
            "wallet": _mock_wallet(SANCTIONED_ADDRESS),
            "stablecoin_exposure": _mock_stablecoin_exposure(SANCTIONED_ADDRESS),
        }
        text = _format_signals_for_llm(signals)

        assert "YES — BLOCKED ENTITY" in text
        assert "Tornado Cash" in text
        assert "CYBER2" in text

    def test_counterparties_included(self):
        signals = {
            "sanctions": _mock_sanctions_clean(),
            "wallet": _mock_wallet(),
            "stablecoin_exposure": _mock_stablecoin_exposure(),
        }
        text = _format_signals_for_llm(signals)

        assert "0xabc123" in text
        assert "10 transactions" in text
        assert "Uniswap" in text

    def test_risk_notes_included(self):
        exposure = _mock_stablecoin_exposure()
        exposure.risk_notes = ["High stablecoin volume ($50,000) — may warrant EDD"]

        signals = {
            "sanctions": _mock_sanctions_clean(),
            "wallet": _mock_wallet(),
            "stablecoin_exposure": exposure,
        }
        text = _format_signals_for_llm(signals)

        assert "may warrant EDD" in text

    def test_empty_wallet_formatting(self):
        """Handles wallet with no transactions gracefully."""
        wallet = WalletBehavior(
            address=CLEAN_ADDRESS,
            eth_balance=0.0,
            total_transactions=0,
        )
        exposure = StablecoinExposure(
            address=CLEAN_ADDRESS,
            total_stablecoin_volume_usd=0.0,
            breakdown={},
        )
        signals = {
            "sanctions": _mock_sanctions_clean(),
            "wallet": wallet,
            "stablecoin_exposure": exposure,
        }
        text = _format_signals_for_llm(signals)

        assert "0.000000 ETH" in text
        assert "$0.00" in text


# ---------------------------------------------------------------------------
# Risk assessment tests (LLM mocked)
# ---------------------------------------------------------------------------

class TestAssessRisk:
    @patch("stableguard.risk_engine.llm.analyze_structured")
    @patch("stableguard.risk_engine._collect_signals")
    async def test_clean_address_low_risk(self, mock_collect, mock_llm):
        mock_collect.return_value = {
            "sanctions": _mock_sanctions_clean(),
            "wallet": _mock_wallet(),
            "stablecoin_exposure": _mock_stablecoin_exposure(),
        }
        mock_llm.return_value = _mock_llm_risk_response()

        result = await assess_risk(CLEAN_ADDRESS)

        assert isinstance(result, RiskAssessment)
        assert result.risk_score == 25
        assert result.risk_level == RiskLevel.LOW
        assert result.sanctions_match is False
        assert result.confidence == Confidence.HIGH
        assert len(result.identity_signals) == 1
        assert len(result.behavioral_signals) == 2
        assert len(result.network_signals) == 1
        assert "OFAC SDN List" in result.data_sources[0]
        assert "Etherscan" in result.data_sources[1]

    @patch("stableguard.risk_engine.llm.analyze_structured")
    @patch("stableguard.risk_engine._collect_signals")
    async def test_sanctioned_address_critical(self, mock_collect, mock_llm):
        mock_collect.return_value = {
            "sanctions": _mock_sanctions_hit(),
            "wallet": _mock_wallet(SANCTIONED_ADDRESS),
            "stablecoin_exposure": _mock_stablecoin_exposure(SANCTIONED_ADDRESS),
        }
        mock_llm.return_value = _mock_llm_critical_response()

        result = await assess_risk(SANCTIONED_ADDRESS)

        assert result.risk_score == 95
        assert result.risk_level == RiskLevel.CRITICAL
        assert result.sanctions_match is True
        assert "Block all transactions" in result.recommended_actions[0]

    @patch("stableguard.risk_engine.llm.analyze_structured")
    @patch("stableguard.risk_engine._collect_signals")
    async def test_coingecko_in_data_sources_when_present(self, mock_collect, mock_llm):
        mock_collect.return_value = {
            "sanctions": _mock_sanctions_clean(),
            "wallet": _mock_wallet(),
            "stablecoin_exposure": _mock_stablecoin_exposure(),
        }
        mock_llm.return_value = _mock_llm_risk_response()

        result = await assess_risk(CLEAN_ADDRESS)

        assert any("CoinGecko" in src for src in result.data_sources)

    @patch("stableguard.risk_engine.llm.analyze_structured")
    @patch("stableguard.risk_engine._collect_signals")
    async def test_no_coingecko_when_no_stablecoin_context(self, mock_collect, mock_llm):
        exposure = StablecoinExposure(
            address=CLEAN_ADDRESS,
            total_stablecoin_volume_usd=0.0,
            breakdown={},
            stablecoin_market_context=[],
        )
        mock_collect.return_value = {
            "sanctions": _mock_sanctions_clean(),
            "wallet": _mock_wallet(),
            "stablecoin_exposure": exposure,
        }
        mock_llm.return_value = _mock_llm_risk_response()

        result = await assess_risk(CLEAN_ADDRESS)

        assert not any("CoinGecko" in src for src in result.data_sources)

    @patch("stableguard.risk_engine.llm.analyze_structured")
    @patch("stableguard.risk_engine._collect_signals")
    async def test_llm_receives_formatted_prompt(self, mock_collect, mock_llm):
        """Verify the LLM is called with properly formatted signal data."""
        mock_collect.return_value = {
            "sanctions": _mock_sanctions_clean(),
            "wallet": _mock_wallet(),
            "stablecoin_exposure": _mock_stablecoin_exposure(),
        }
        mock_llm.return_value = _mock_llm_risk_response()

        await assess_risk(CLEAN_ADDRESS)

        call_kwargs = mock_llm.call_args
        assert "Compliance Signal Report" in call_kwargs.kwargs.get("user_prompt", call_kwargs.args[1] if len(call_kwargs.args) > 1 else "")


# ---------------------------------------------------------------------------
# SAR narrative tests
# ---------------------------------------------------------------------------

class TestGenerateSarNarrative:
    @patch("stableguard.risk_engine.llm.analyze_structured")
    @patch("stableguard.risk_engine._collect_signals")
    async def test_sar_generation(self, mock_collect, mock_llm):
        mock_collect.return_value = {
            "sanctions": _mock_sanctions_hit(),
            "wallet": _mock_wallet(SANCTIONED_ADDRESS),
            "stablecoin_exposure": _mock_stablecoin_exposure(SANCTIONED_ADDRESS),
        }
        mock_llm.return_value = _mock_llm_sar_response()

        result = await generate_sar_narrative(
            SANCTIONED_ADDRESS,
            reason="OFAC sanctions match — Tornado Cash designated entity",
        )

        assert isinstance(result, SARNarrative)
        assert result.address == SANCTIONED_ADDRESS
        assert result.recommended_filing is True
        assert len(result.risk_indicators) > 0
        assert any("MAS" in ref for ref in result.regulatory_references)

    @patch("stableguard.risk_engine.llm.analyze_structured")
    @patch("stableguard.risk_engine._collect_signals")
    async def test_sar_prompt_includes_reason(self, mock_collect, mock_llm):
        mock_collect.return_value = {
            "sanctions": _mock_sanctions_hit(),
            "wallet": _mock_wallet(SANCTIONED_ADDRESS),
            "stablecoin_exposure": _mock_stablecoin_exposure(SANCTIONED_ADDRESS),
        }
        mock_llm.return_value = _mock_llm_sar_response()

        await generate_sar_narrative(
            SANCTIONED_ADDRESS,
            reason="High-value mixer interaction",
        )

        call_kwargs = mock_llm.call_args
        user_prompt = call_kwargs.kwargs.get("user_prompt", call_kwargs.args[1] if len(call_kwargs.args) > 1 else "")
        assert "High-value mixer interaction" in user_prompt
        assert "SAR/STR Narrative Request" in user_prompt


# ---------------------------------------------------------------------------
# System prompt content tests
# ---------------------------------------------------------------------------

class TestSystemPrompts:
    def test_risk_prompt_has_compliance_terminology(self):
        from stableguard.risk_engine import _RISK_ASSESSMENT_PROMPT

        assert "MAS Notice PSN02" in _RISK_ASSESSMENT_PROMPT
        assert "KYT" in _RISK_ASSESSMENT_PROMPT
        assert "CDD" in _RISK_ASSESSMENT_PROMPT
        assert "EDD" in _RISK_ASSESSMENT_PROMPT
        assert "STR" in _RISK_ASSESSMENT_PROMPT
        assert "FATF" in _RISK_ASSESSMENT_PROMPT
        assert "Identity Layer" in _RISK_ASSESSMENT_PROMPT
        assert "Behavioral Layer" in _RISK_ASSESSMENT_PROMPT
        assert "Network Layer" in _RISK_ASSESSMENT_PROMPT

    def test_sar_prompt_has_regulatory_references(self):
        from stableguard.risk_engine import _SAR_NARRATIVE_PROMPT

        assert "MAS Notice PSN02" in _SAR_NARRATIVE_PROMPT
        assert "Payment Services Act 2019" in _SAR_NARRATIVE_PROMPT
        assert "STRO" in _SAR_NARRATIVE_PROMPT
        assert "CDSA" in _SAR_NARRATIVE_PROMPT
