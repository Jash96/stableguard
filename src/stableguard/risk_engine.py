"""Multi-signal risk assessment engine — the VisionX layer.

Aggregates compliance signals across three layers and uses LLM synthesis
to produce structured risk assessments. This mirrors VisionX's multi-vendor
approach: rather than relying on a single data source, we triangulate
across Identity (sanctions), Behavioral (on-chain patterns), and Network
(counterparty/protocol interactions) to reduce false-negative rates.

In production at a MAS-licensed institution, each layer would pull from
multiple commercial vendors (Chainalysis, Elliptic, TRM Labs). This
implementation uses public data sources as a proof-of-concept.
"""

from __future__ import annotations

import json

from stableguard import coingecko, etherscan, llm, sanctions
from stableguard.etherscan import KNOWN_ENTITIES
from stableguard.models import (
    Confidence,
    RiskAssessment,
    RiskLevel,
    RiskSignal,
    SARNarrative,
)

# ---------------------------------------------------------------------------
# System prompts — compliance analyst persona
# ---------------------------------------------------------------------------

_RISK_ASSESSMENT_PROMPT = """\
You are a senior compliance analyst at a MAS-licensed Major Payment Institution \
specializing in stablecoin cross-border flows. You perform Know Your Transaction \
(KYT) assessments under MAS Notice PSN02, the Payment Services Act 2019, and \
FATF Recommendation 16 (travel rule).

Your task is to analyze aggregated compliance signals across three layers and \
produce a structured risk assessment:

**Identity Layer** — OFAC SDN sanctions screening results. A sanctions match \
is an automatic CRITICAL finding requiring immediate escalation and transaction \
blocking per MAS Notice PSN02 §7.

**Behavioral Layer** — On-chain transaction patterns including velocity, value \
distribution, counterparty concentration, and wallet age. Flag patterns \
consistent with layering (rapid in/out flows), structuring (values just below \
reporting thresholds), or smurfing (many small transactions to avoid detection).

IMPORTANT calibration for exchange hot wallets: Major exchange hot wallets \
(Binance, Coinbase, Kraken, OKX, Bybit, Bitfinex) exhibit high velocity, \
massive balances, and large token diversity by design — this is NORMAL \
institutional custodial activity. When counterparties or the subject itself \
is labeled as a known exchange, heavily discount velocity and balance signals. \
Score these wallets LOW (0-25) absent any sanctions match or mixer interaction.

**Network Layer** — Counterparty and protocol interaction analysis. Flag \
interactions with known mixers (Tornado Cash, Railgun), cross-chain bridges \
to privacy chains, and high-risk DeFi protocols. Assess stablecoin exposure \
patterns — large USDT/USDC flows through non-exchange addresses are higher risk. \
Flows through labeled exchange addresses (e.g. "Binance Hot Wallet") are \
expected and should NOT raise the risk score.

Risk scoring guidance:
- 0-25 LOW: Normal retail/institutional activity, no red flags. Includes \
  known exchange hot wallets with high volume and velocity.
- 26-50 MEDIUM: Some unusual patterns warranting monitoring (CDD sufficient)
- 51-75 HIGH: Multiple red flags, Enhanced Due Diligence (EDD) required
- 76-100 CRITICAL: Sanctions match, confirmed illicit activity, or pattern \
  strongly indicative of money laundering — block transaction, file STR

Confidence levels:
- HIGH: Rich transaction history (50+ txns), no data gaps
- MEDIUM: Some data available but limited history or missing layers
- LOW: Minimal on-chain footprint or data source failures

Respond with valid JSON matching the provided schema. Be specific in your \
signal descriptions — cite actual values, addresses, and patterns from the data. \
Do not hedge excessively; give a clear risk opinion grounded in the evidence."""

_SAR_NARRATIVE_PROMPT = """\
You are a compliance officer at a MAS-licensed Major Payment Institution \
drafting a Suspicious Transaction Report (STR) under MAS Notice PSN02 §9 \
and the Corruption, Drug Trafficking and Other Serious Crimes (Confiscation \
of Benefits) Act (CDSA).

Generate a formal SAR/STR narrative that:
1. Identifies the subject (wallet address) and the reporting entity
2. Describes the suspicious activity in factual, chronological terms
3. References specific transaction patterns, amounts, and counterparties
4. Explains why the activity is inconsistent with known legitimate use
5. Cites applicable regulatory obligations (MAS Notice PSN02, FATF Rec 16, \
   Payment Services Act 2019 §§35-40)
6. Recommends immediate actions (transaction blocking, enhanced monitoring, \
   law enforcement referral)

Use formal compliance language. Avoid speculation — state findings as \
observations. Reference specific data points from the analysis provided. \
The narrative should be suitable for filing with the Suspicious Transaction \
Reporting Office (STRO) under MAS."""


# ---------------------------------------------------------------------------
# Risk assessment schema for structured LLM output
# ---------------------------------------------------------------------------

_RISK_SCHEMA = {
    "type": "object",
    "properties": {
        "risk_score": {
            "type": "integer",
            "minimum": 0,
            "maximum": 100,
            "description": "Composite risk score 0-100",
        },
        "risk_level": {
            "type": "string",
            "enum": ["LOW", "MEDIUM", "HIGH", "CRITICAL"],
        },
        "identity_signals": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "signal": {"type": "string"},
                    "severity": {"type": "string", "enum": ["LOW", "MEDIUM", "HIGH", "CRITICAL"]},
                },
                "required": ["signal", "severity"],
            },
        },
        "behavioral_signals": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "signal": {"type": "string"},
                    "severity": {"type": "string", "enum": ["LOW", "MEDIUM", "HIGH", "CRITICAL"]},
                },
                "required": ["signal", "severity"],
            },
        },
        "network_signals": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "signal": {"type": "string"},
                    "severity": {"type": "string", "enum": ["LOW", "MEDIUM", "HIGH", "CRITICAL"]},
                },
                "required": ["signal", "severity"],
            },
        },
        "narrative": {
            "type": "string",
            "description": "2-3 paragraph natural language risk summary",
        },
        "recommended_actions": {
            "type": "array",
            "items": {"type": "string"},
        },
        "confidence": {
            "type": "string",
            "enum": ["LOW", "MEDIUM", "HIGH"],
        },
    },
    "required": [
        "risk_score",
        "risk_level",
        "identity_signals",
        "behavioral_signals",
        "network_signals",
        "narrative",
        "recommended_actions",
        "confidence",
    ],
}

_SAR_SCHEMA = {
    "type": "object",
    "properties": {
        "filing_narrative": {
            "type": "string",
            "description": "Formal SAR/STR narrative text",
        },
        "risk_indicators": {
            "type": "array",
            "items": {"type": "string"},
        },
        "recommended_filing": {
            "type": "boolean",
            "description": "Whether the evidence warrants filing an STR/SAR",
        },
        "regulatory_references": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
    "required": [
        "filing_narrative",
        "risk_indicators",
        "recommended_filing",
        "regulatory_references",
    ],
}


# ---------------------------------------------------------------------------
# Data collection helpers
# ---------------------------------------------------------------------------

async def _collect_signals(address: str) -> dict:
    """Gather all compliance signals for an address across three layers.

    Runs sanctions screening, on-chain behavioral analysis, and stablecoin
    exposure concurrently where possible. Returns a dict of raw signal data
    for LLM synthesis.
    """
    import asyncio

    # Layer 1 (Identity) and Layer 2 (Behavioral) can run in parallel.
    # Layer 3 (Network/stablecoin) depends on the token transfers from Layer 2.
    sanctions_result, wallet = await asyncio.gather(
        sanctions.screen_address(address),
        etherscan.get_address_summary(address),
    )

    # Layer 3: stablecoin exposure needs raw token transfers
    token_transfers = await etherscan.get_erc20_transfers(address)
    stablecoin_exposure = await coingecko.identify_stablecoin_transfers(
        token_transfers, address=address,
    )

    return {
        "sanctions": sanctions_result,
        "wallet": wallet,
        "stablecoin_exposure": stablecoin_exposure,
    }


def _format_signals_for_llm(signals: dict) -> str:
    """Format collected signals into a structured prompt for the LLM.

    Presents data layer-by-layer so the LLM can reason systematically.
    """
    s = signals["sanctions"]
    w = signals["wallet"]
    sc = signals["stablecoin_exposure"]

    entity_label = KNOWN_ENTITIES.get(w.address.lower())
    subject_line = f"## Subject Address: {w.address}"
    if entity_label:
        subject_line += f" [KNOWN ENTITY: {entity_label}]"

    parts = [
        "# Compliance Signal Report",
        subject_line,
        "",
        "## LAYER 1: IDENTITY (OFAC SDN Screening)",
        f"- Sanctions match: {'YES — BLOCKED ENTITY' if s.match else 'No match'}",
    ]

    if s.match:
        parts.append(f"- Matched entity: {s.matched_entity}")
        parts.append(f"- Sanctions program: {s.sanctions_program}")
    parts.append(f"- Screening note: {s.confidence_note}")

    parts.extend([
        "",
        "## LAYER 2: BEHAVIORAL (On-Chain Transaction Analysis)",
        f"- ETH balance: {w.eth_balance:.6f} ETH",
        f"- Total transactions analyzed: {w.total_transactions}",
        f"- First seen: {w.first_seen or 'N/A'}",
        f"- Last seen: {w.last_seen or 'N/A'}",
        f"- Wallet age: {w.wallet_age_days or 'N/A'} days",
        f"- Avg transaction value: {w.avg_tx_value_eth or 'N/A'} ETH",
        f"- Max transaction value: {w.max_tx_value_eth or 'N/A'} ETH",
        f"- Transaction velocity: {w.tx_velocity_per_day or 'N/A'} txns/day",
        f"- Token diversity: {w.token_diversity} unique ERC-20 tokens",
        f"- Tokens seen: {', '.join(w.token_activity) if w.token_activity else 'None'}",
    ])

    if w.top_counterparties:
        parts.append("- Top counterparties:")
        for cp in w.top_counterparties:
            label = f" ({cp.label})" if cp.label else ""
            parts.append(f"  - {cp.address}{label}: {cp.transaction_count} transactions")

    parts.extend([
        "",
        "## LAYER 3: NETWORK (Stablecoin & Protocol Exposure)",
        f"- Gross stablecoin volume (IN + OUT, not net): ${sc.total_stablecoin_volume_usd:,.2f}",
    ])

    if sc.breakdown:
        parts.append("- Stablecoin breakdown:")
        for symbol, volume in sorted(sc.breakdown.items(), key=lambda x: -x[1]):
            parts.append(f"  - {symbol}: ${volume:,.2f}")

    if sc.stablecoin_market_context:
        parts.append("- Stablecoin market context:")
        for info in sc.stablecoin_market_context:
            parts.append(
                f"  - {info.symbol}: ${info.price_usd:.4f} "
                f"(peg deviation: {info.peg_deviation_bps:+.1f} bps)"
            )

    if sc.risk_notes:
        parts.append("- Risk notes:")
        for note in sc.risk_notes:
            parts.append(f"  - {note}")

    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def assess_risk(address: str) -> RiskAssessment:
    """Perform a comprehensive KYT risk assessment on an Ethereum address.

    Runs the full three-layer analysis pipeline:
    1. Identity — OFAC SDN sanctions screening
    2. Behavioral — On-chain transaction pattern analysis
    3. Network — Counterparty and stablecoin exposure analysis

    All signals are then synthesized by an LLM acting as a senior compliance
    analyst to produce a structured risk assessment with score, signals,
    narrative, and recommended actions.

    Args:
        address: Ethereum address (0x-prefixed, any case).

    Returns:
        RiskAssessment with score, level, per-layer signals, and narrative.
    """
    # Collect all signals
    signals = await _collect_signals(address)

    # Format for LLM consumption
    prompt_data = _format_signals_for_llm(signals)

    # Send to LLM for structured analysis
    result = await llm.analyze_structured(
        system_prompt=_RISK_ASSESSMENT_PROMPT,
        user_prompt=prompt_data,
        response_schema=_RISK_SCHEMA,
    )

    # Build typed model from LLM output
    data_sources = ["OFAC SDN List (pre-parsed)", "Etherscan API (mainnet)"]
    if signals["stablecoin_exposure"].stablecoin_market_context:
        data_sources.append("CoinGecko API (stablecoin market data)")

    return RiskAssessment(
        address=address,
        risk_score=result["risk_score"],
        risk_level=RiskLevel(result["risk_level"]),
        sanctions_match=signals["sanctions"].match,
        identity_signals=[
            RiskSignal(signal=s["signal"], severity=RiskLevel(s["severity"]))
            for s in result.get("identity_signals", [])
        ],
        behavioral_signals=[
            RiskSignal(signal=s["signal"], severity=RiskLevel(s["severity"]))
            for s in result.get("behavioral_signals", [])
        ],
        network_signals=[
            RiskSignal(signal=s["signal"], severity=RiskLevel(s["severity"]))
            for s in result.get("network_signals", [])
        ],
        narrative=result["narrative"],
        recommended_actions=result.get("recommended_actions", []),
        confidence=Confidence(result["confidence"]),
        data_sources=data_sources,
    )


async def generate_sar_narrative(
    address: str,
    reason: str,
) -> SARNarrative:
    """Generate a compliance-grade SAR/STR narrative for an Ethereum address.

    Collects all available compliance signals and asks the LLM to draft a
    formal Suspicious Transaction Report narrative suitable for filing with
    the Suspicious Transaction Reporting Office (STRO) under MAS.

    Args:
        address: Ethereum address that was flagged.
        reason: Why this address was flagged (e.g. "sanctions match",
                "unusual transaction velocity", "high-value mixer interaction").

    Returns:
        SARNarrative with filing text, risk indicators, and regulatory references.
    """
    # Collect fresh signals for the narrative
    signals = await _collect_signals(address)
    prompt_data = _format_signals_for_llm(signals)

    user_prompt = (
        f"# SAR/STR Narrative Request\n\n"
        f"## Reason for Filing\n{reason}\n\n"
        f"## Compliance Signal Data\n{prompt_data}"
    )

    result = await llm.analyze_structured(
        system_prompt=_SAR_NARRATIVE_PROMPT,
        user_prompt=user_prompt,
        response_schema=_SAR_SCHEMA,
    )

    return SARNarrative(
        address=address,
        filing_narrative=result["filing_narrative"],
        risk_indicators=result.get("risk_indicators", []),
        recommended_filing=result["recommended_filing"],
        regulatory_references=result.get("regulatory_references", []),
    )
