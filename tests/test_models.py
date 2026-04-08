"""Tests for Pydantic models — validation, defaults, and edge cases."""

import pytest
from pydantic import ValidationError

from stableguard.models import (
    Confidence,
    CounterpartyInfo,
    RiskAssessment,
    RiskLevel,
    RiskSignal,
    SanctionsResult,
    SARNarrative,
    StablecoinExposure,
    StablecoinInfo,
    WalletBehavior,
)


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class TestRiskLevel:
    def test_values(self):
        assert set(RiskLevel) == {
            RiskLevel.LOW, RiskLevel.MEDIUM, RiskLevel.HIGH, RiskLevel.CRITICAL,
        }

    def test_string_coercion(self):
        assert RiskLevel("HIGH") == RiskLevel.HIGH
        assert RiskLevel.LOW.value == "LOW"


class TestConfidence:
    def test_values(self):
        assert set(Confidence) == {Confidence.LOW, Confidence.MEDIUM, Confidence.HIGH}


# ---------------------------------------------------------------------------
# SanctionsResult
# ---------------------------------------------------------------------------

class TestSanctionsResult:
    def test_clean_result(self):
        r = SanctionsResult(
            address="0xabc",
            match=False,
            confidence_note="No match found",
        )
        assert r.match is False
        assert r.matched_entity is None
        assert r.sanctions_program is None

    def test_match_result(self):
        r = SanctionsResult(
            address="0xabc",
            match=True,
            matched_entity="Tornado Cash",
            sanctions_program="CYBER2",
            confidence_note="Direct match",
        )
        assert r.match is True
        assert r.matched_entity == "Tornado Cash"

    def test_missing_required_fields(self):
        with pytest.raises(ValidationError):
            SanctionsResult()  # type: ignore[call-arg]


# ---------------------------------------------------------------------------
# WalletBehavior
# ---------------------------------------------------------------------------

class TestWalletBehavior:
    def test_minimal(self):
        w = WalletBehavior(address="0xabc", eth_balance=1.5, total_transactions=10)
        assert w.eth_balance == 1.5
        assert w.stablecoin_breakdown == {}
        assert w.top_counterparties == []

    def test_full(self):
        w = WalletBehavior(
            address="0xabc",
            eth_balance=100.0,
            total_transactions=500,
            first_seen="2020-01-01T00:00:00+00:00",
            last_seen="2024-01-01T00:00:00+00:00",
            wallet_age_days=1461,
            top_counterparties=[
                CounterpartyInfo(address="0x123", transaction_count=50),
            ],
            token_diversity=15,
            avg_tx_value_eth=0.5,
            max_tx_value_eth=50.0,
            tx_velocity_per_day=0.34,
            stablecoin_volume_usd=100000.0,
            stablecoin_breakdown={"USDT": 60000.0, "USDC": 40000.0},
        )
        assert len(w.top_counterparties) == 1
        assert w.stablecoin_breakdown["USDT"] == 60000.0


# ---------------------------------------------------------------------------
# RiskAssessment
# ---------------------------------------------------------------------------

class TestRiskAssessment:
    def test_score_bounds(self):
        with pytest.raises(ValidationError):
            RiskAssessment(
                address="0x1",
                risk_score=101,  # out of range
                risk_level=RiskLevel.HIGH,
                sanctions_match=False,
                narrative="test",
                confidence=Confidence.LOW,
            )

    def test_valid_assessment(self):
        r = RiskAssessment(
            address="0xabc",
            risk_score=75,
            risk_level=RiskLevel.HIGH,
            sanctions_match=True,
            identity_signals=[
                RiskSignal(signal="OFAC match", severity=RiskLevel.CRITICAL),
            ],
            narrative="High risk wallet",
            confidence=Confidence.HIGH,
            data_sources=["OFAC SDN", "Etherscan"],
        )
        assert r.risk_score == 75
        assert len(r.identity_signals) == 1
        assert r.data_sources == ["OFAC SDN", "Etherscan"]

    def test_negative_score_rejected(self):
        with pytest.raises(ValidationError):
            RiskAssessment(
                address="0x1",
                risk_score=-1,
                risk_level=RiskLevel.LOW,
                sanctions_match=False,
                narrative="test",
                confidence=Confidence.LOW,
            )


# ---------------------------------------------------------------------------
# StablecoinInfo & StablecoinExposure
# ---------------------------------------------------------------------------

class TestStablecoinInfo:
    def test_peg_deviation(self):
        s = StablecoinInfo(
            symbol="USDT",
            name="Tether",
            price_usd=0.998,
            peg_deviation_bps=-20.0,
        )
        assert s.peg_deviation_bps == -20.0
        assert s.market_cap_usd is None  # optional


class TestStablecoinExposure:
    def test_defaults(self):
        e = StablecoinExposure(
            address="0xabc",
            total_stablecoin_volume_usd=0.0,
            breakdown={},
        )
        assert e.risk_notes == []
        assert e.stablecoin_market_context == []


# ---------------------------------------------------------------------------
# SARNarrative
# ---------------------------------------------------------------------------

class TestSARNarrative:
    def test_valid(self):
        s = SARNarrative(
            address="0xabc",
            filing_narrative="This address was flagged for...",
            risk_indicators=["Sanctions match", "High velocity"],
            recommended_filing=True,
            regulatory_references=["MAS Notice PSN02"],
        )
        assert s.recommended_filing is True
        assert "MAS Notice PSN02" in s.regulatory_references
