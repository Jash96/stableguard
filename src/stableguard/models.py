"""Pydantic models for structured compliance data.

All tool outputs are serialized from these models — ensures consistent,
machine-readable responses that Claude can reason over.
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class RiskLevel(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class Confidence(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


# ---------------------------------------------------------------------------
# Sanctions screening
# ---------------------------------------------------------------------------

class SanctionsResult(BaseModel):
    """Result of screening an address against the OFAC SDN list."""

    address: str = Field(description="Ethereum address that was screened")
    match: bool = Field(description="Whether the address appears on the OFAC SDN list")
    matched_entity: str | None = Field(
        default=None,
        description="Name of the sanctioned entity, if matched",
    )
    sanctions_program: str | None = Field(
        default=None,
        description="OFAC sanctions program (e.g. CYBER2, SDGT)",
    )
    confidence_note: str = Field(
        description="Explanation of match confidence and methodology",
    )


# ---------------------------------------------------------------------------
# Wallet behavior
# ---------------------------------------------------------------------------

class CounterpartyInfo(BaseModel):
    address: str
    transaction_count: int
    label: str | None = None


class WalletBehavior(BaseModel):
    """On-chain behavioral summary for an Ethereum address."""

    address: str
    eth_balance: float = Field(description="Current ETH balance")
    total_transactions: int = Field(description="Total normal transactions fetched")
    first_seen: str | None = Field(default=None, description="Timestamp of earliest transaction")
    last_seen: str | None = Field(default=None, description="Timestamp of most recent transaction")
    wallet_age_days: int | None = Field(default=None, description="Days between first and last tx")
    top_counterparties: list[CounterpartyInfo] = Field(default_factory=list)
    token_diversity: int = Field(default=0, description="Number of unique ERC-20 tokens transferred")
    token_activity: list[str] = Field(
        default_factory=list,
        description="All ERC-20 tokens seen in transfers (e.g. ['USDT', 'ONDO', 'NOODLE'])",
    )
    avg_tx_value_eth: float | None = Field(default=None, description="Average transaction value in ETH")
    max_tx_value_eth: float | None = Field(default=None, description="Largest single transaction in ETH")
    tx_velocity_per_day: float | None = Field(default=None, description="Average transactions per day")
    stablecoin_volume_usd: float | None = Field(
        default=None,
        description="Gross stablecoin transfer volume in USD (sum of all IN + OUT transfers, not net)",
    )
    stablecoin_breakdown: dict[str, float] = Field(
        default_factory=dict,
        description="Gross volume per stablecoin symbol (e.g. {'USDT': 50000, 'USDC': 30000})",
    )


# ---------------------------------------------------------------------------
# Risk assessment
# ---------------------------------------------------------------------------

class RiskSignal(BaseModel):
    signal: str = Field(description="Description of the risk signal")
    severity: RiskLevel = Field(description="Severity of this individual signal")


class RiskAssessment(BaseModel):
    """Full multi-signal KYT risk assessment — mirrors VisionX three-layer model."""

    address: str
    risk_score: int = Field(ge=0, le=100, description="Composite risk score 0-100")
    risk_level: RiskLevel
    sanctions_match: bool
    identity_signals: list[RiskSignal] = Field(
        default_factory=list,
        description="Findings from the Identity layer (OFAC, labels, entity matching)",
    )
    behavioral_signals: list[RiskSignal] = Field(
        default_factory=list,
        description="Findings from the Behavioral layer (tx patterns, velocity, amounts)",
    )
    network_signals: list[RiskSignal] = Field(
        default_factory=list,
        description="Findings from the Network layer (counterparties, protocol interactions)",
    )
    narrative: str = Field(description="2-3 paragraph natural language risk summary")
    recommended_actions: list[str] = Field(default_factory=list)
    confidence: Confidence
    data_sources: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# SAR narrative
# ---------------------------------------------------------------------------

class SARNarrative(BaseModel):
    """Suspicious Activity Report narrative following MAS/FinCEN standards."""

    address: str
    filing_narrative: str = Field(description="Formatted SAR narrative text")
    risk_indicators: list[str] = Field(default_factory=list)
    recommended_filing: bool = Field(
        description="Whether the evidence warrants filing an STR/SAR",
    )
    regulatory_references: list[str] = Field(
        default_factory=list,
        description="Applicable regulatory notices (e.g. MAS Notice PSN02)",
    )


# ---------------------------------------------------------------------------
# Stablecoin exposure
# ---------------------------------------------------------------------------

class StablecoinInfo(BaseModel):
    symbol: str
    name: str
    price_usd: float
    peg_deviation_bps: float = Field(description="Deviation from $1.00 in basis points")
    market_cap_usd: float | None = None
    volume_24h_usd: float | None = None


class StablecoinExposure(BaseModel):
    """Stablecoin-specific intelligence for an address."""

    address: str
    total_stablecoin_volume_usd: float
    breakdown: dict[str, float] = Field(
        description="Transfer volume by stablecoin symbol",
    )
    stablecoin_market_context: list[StablecoinInfo] = Field(default_factory=list)
    risk_notes: list[str] = Field(
        default_factory=list,
        description="Stablecoin-specific risk observations (peg deviations, depegged tokens, etc.)",
    )
