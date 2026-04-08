"""StableGuard MCP Server — the AgentX layer.

Packages compliance capabilities as MCP tools callable by AI agents
(Claude Desktop, etc.). This mirrors MetaComp's AgentX architecture:
the MCP server is the integration layer that exposes VisionX-style
compliance intelligence to any MCP-compatible client.

Transport: stdio (required for Claude Desktop integration)
Framework: FastMCP 3.x
"""

from __future__ import annotations

import json

from dotenv import load_dotenv
from fastmcp import FastMCP

from stableguard import coingecko, etherscan, risk_engine, sanctions
from stableguard.models import (
    RiskAssessment,
    SanctionsResult,
    SARNarrative,
    StablecoinExposure,
    WalletBehavior,
)

# Load .env before any module tries to read API keys
load_dotenv()

mcp = FastMCP("StableGuard")


# ---------------------------------------------------------------------------
# Output formatters — structured text for clean Claude Desktop rendering
# ---------------------------------------------------------------------------

def _format_sanctions_result(r: SanctionsResult) -> str:
    status = "MATCH — BLOCKED ENTITY" if r.match else "NO MATCH"
    lines = [
        "# OFAC SDN Sanctions Screening",
        f"**Address:** `{r.address}`",
        f"**Result:** {status}",
    ]
    if r.match:
        lines.append(f"**Matched Entity:** {r.matched_entity}")
        lines.append(f"**Sanctions Program:** {r.sanctions_program}")
    lines.append(f"\n**Confidence Note:** {r.confidence_note}")
    return "\n".join(lines)


def _format_wallet_behavior(w: WalletBehavior) -> str:
    lines = [
        "# Wallet Behavioral Analysis",
        f"**Address:** `{w.address}`",
        "",
        "## On-Chain Profile",
        f"- **ETH Balance:** {w.eth_balance:.6f} ETH",
        f"- **Total Transactions:** {w.total_transactions}",
        f"- **First Seen:** {w.first_seen or 'N/A'}",
        f"- **Last Seen:** {w.last_seen or 'N/A'}",
        f"- **Wallet Age:** {w.wallet_age_days or 'N/A'} days",
        f"- **Avg Tx Value:** {w.avg_tx_value_eth or 'N/A'} ETH",
        f"- **Max Tx Value:** {w.max_tx_value_eth or 'N/A'} ETH",
        f"- **Tx Velocity:** {w.tx_velocity_per_day or 'N/A'} txns/day",
        "",
        "## Token Activity",
        f"- **Token Diversity:** {w.token_diversity} unique ERC-20 tokens",
        f"- **Tokens Seen:** {', '.join(w.token_activity) if w.token_activity else 'None'}",
    ]

    if w.stablecoin_volume_usd:
        lines.append(f"- **Gross Stablecoin Volume:** ${w.stablecoin_volume_usd:,.2f}")
    if w.stablecoin_breakdown:
        for symbol, vol in sorted(w.stablecoin_breakdown.items(), key=lambda x: -x[1]):
            lines.append(f"  - {symbol}: ${vol:,.2f}")

    if w.top_counterparties:
        lines.append("")
        lines.append("## Top Counterparties")
        for cp in w.top_counterparties:
            label = f" ({cp.label})" if cp.label else ""
            lines.append(f"- `{cp.address}`{label}: {cp.transaction_count} transactions")

    return "\n".join(lines)


def _format_risk_assessment(r: RiskAssessment) -> str:
    lines = [
        "# KYT Risk Assessment",
        f"**Address:** `{r.address}`",
        f"**Risk Score:** {r.risk_score}/100",
        f"**Risk Level:** {r.risk_level.value}",
        f"**Sanctions Match:** {'YES — BLOCKED' if r.sanctions_match else 'None'}",
        f"**Confidence:** {r.confidence.value}",
        f"**Data Sources:** {', '.join(r.data_sources)}",
    ]

    if r.identity_signals:
        lines.append("")
        lines.append("## Identity Layer Signals")
        for s in r.identity_signals:
            lines.append(f"- [{s.severity.value}] {s.signal}")

    if r.behavioral_signals:
        lines.append("")
        lines.append("## Behavioral Layer Signals")
        for s in r.behavioral_signals:
            lines.append(f"- [{s.severity.value}] {s.signal}")

    if r.network_signals:
        lines.append("")
        lines.append("## Network Layer Signals")
        for s in r.network_signals:
            lines.append(f"- [{s.severity.value}] {s.signal}")

    lines.append("")
    lines.append("## Narrative")
    lines.append(r.narrative)

    if r.recommended_actions:
        lines.append("")
        lines.append("## Recommended Actions")
        for action in r.recommended_actions:
            lines.append(f"- {action}")

    return "\n".join(lines)


def _format_sar_narrative(r: SARNarrative) -> str:
    lines = [
        "# Suspicious Transaction Report (STR)",
        f"**Subject Address:** `{r.address}`",
        f"**Filing Recommended:** {'Yes' if r.recommended_filing else 'No'}",
    ]

    lines.append("")
    lines.append("## Filing Narrative")
    lines.append(r.filing_narrative)

    if r.risk_indicators:
        lines.append("")
        lines.append("## Risk Indicators")
        for indicator in r.risk_indicators:
            lines.append(f"- {indicator}")

    if r.regulatory_references:
        lines.append("")
        lines.append("## Regulatory References")
        for ref in r.regulatory_references:
            lines.append(f"- {ref}")

    return "\n".join(lines)


def _format_stablecoin_exposure(r: StablecoinExposure) -> str:
    lines = [
        "# Stablecoin Exposure Analysis",
        f"**Address:** `{r.address}`",
        f"**Total Stablecoin Volume (Gross):** ${r.total_stablecoin_volume_usd:,.2f}",
    ]

    if r.breakdown:
        lines.append("")
        lines.append("## Volume Breakdown")
        for symbol, vol in sorted(r.breakdown.items(), key=lambda x: -x[1]):
            lines.append(f"- **{symbol}:** ${vol:,.2f}")

    if r.stablecoin_market_context:
        lines.append("")
        lines.append("## Market Context")
        for info in r.stablecoin_market_context:
            cap = f", MCap: ${info.market_cap_usd:,.0f}" if info.market_cap_usd else ""
            lines.append(
                f"- **{info.symbol}:** ${info.price_usd:.4f} "
                f"(peg deviation: {info.peg_deviation_bps:+.1f} bps{cap})"
            )

    if r.risk_notes:
        lines.append("")
        lines.append("## Risk Notes")
        for note in r.risk_notes:
            lines.append(f"- {note}")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Tool 1: Sanctions screening (fast, no LLM)
# ---------------------------------------------------------------------------

@mcp.tool
async def screen_address(address: str) -> str:
    """Screen an Ethereum address against the OFAC SDN sanctions list.

    Performs an instant lookup against sanctioned addresses designated by
    the U.S. Treasury's Office of Foreign Assets Control. No LLM involved —
    returns immediately with a match/no-match result.

    Use this for quick pre-transaction sanctions checks as required under
    MAS Notice PSN02 §7. A match means the address belongs to a sanctioned
    entity and all transactions must be blocked immediately.

    Args:
        address: Ethereum wallet address (0x-prefixed, 42 characters).
    """
    result: SanctionsResult = await sanctions.screen_address(address)
    return _format_sanctions_result(result)


# ---------------------------------------------------------------------------
# Tool 2: Wallet behavioral analysis (Etherscan data, no LLM)
# ---------------------------------------------------------------------------

@mcp.tool
async def analyze_wallet_behavior(address: str) -> str:
    """Analyze on-chain transaction patterns for an Ethereum address.

    Fetches real-time data from Etherscan to build a behavioral profile:
    transaction history, counterparty analysis, token diversity, transaction
    velocity, and stablecoin exposure breakdown.

    Use this to understand what a wallet has been doing on-chain before
    making a compliance determination. This is the Behavioral layer of
    the KYT assessment — patterns like high velocity, counterparty
    concentration, or large stablecoin flows may indicate risk.

    Args:
        address: Ethereum wallet address (0x-prefixed, 42 characters).
    """
    result: WalletBehavior = await etherscan.get_address_summary(address)
    return _format_wallet_behavior(result)


# ---------------------------------------------------------------------------
# Tool 3: Full risk assessment (all layers + LLM synthesis)
# ---------------------------------------------------------------------------

@mcp.tool
async def assess_risk(address: str) -> str:
    """Perform a comprehensive Know Your Transaction (KYT) risk assessment
    on an Ethereum wallet address.

    Runs a multi-signal analysis across three layers mirroring VisionX:
    1. Identity: OFAC SDN sanctions screening
    2. Behavioral: On-chain transaction pattern analysis via Etherscan
    3. Network: Counterparty and stablecoin exposure analysis via CoinGecko

    An LLM compliance analyst synthesizes all signals into a risk score
    (0-100), risk level (LOW/MEDIUM/HIGH/CRITICAL), per-layer findings,
    a narrative summary, and recommended compliance actions.

    Use this for thorough due diligence — CDD for onboarding, EDD for
    flagged accounts, or transaction monitoring alerts. This is the most
    comprehensive tool and takes 10-15 seconds to complete.

    Args:
        address: Ethereum wallet address (0x-prefixed, 42 characters).
    """
    result: RiskAssessment = await risk_engine.assess_risk(address)
    return _format_risk_assessment(result)


# ---------------------------------------------------------------------------
# Tool 4: SAR/STR narrative generation
# ---------------------------------------------------------------------------

@mcp.tool
async def generate_sar_narrative(address: str, reason: str) -> str:
    """Generate a Suspicious Activity Report (SAR) narrative for an
    Ethereum address.

    Produces a compliance-grade narrative suitable for filing a Suspicious
    Transaction Report (STR) with the Suspicious Transaction Reporting
    Office (STRO) under MAS Notice PSN02 §9. The narrative follows
    FinCEN/MAS standards and references applicable regulations.

    Collects fresh compliance signals and synthesizes them into a formal
    report with risk indicators, regulatory references, and a filing
    recommendation.

    Use this when a risk assessment returns HIGH or CRITICAL and the
    compliance team needs to prepare a regulatory filing.

    Args:
        address: Ethereum wallet address that was flagged.
        reason: Why this address was flagged (e.g. "sanctions match",
                "unusual transaction velocity", "high-value mixer interaction").
    """
    result: SARNarrative = await risk_engine.generate_sar_narrative(address, reason)
    return _format_sar_narrative(result)


# ---------------------------------------------------------------------------
# Tool 5: Stablecoin exposure analysis
# ---------------------------------------------------------------------------

@mcp.tool
async def get_stablecoin_exposure(address: str) -> str:
    """Analyze stablecoin holdings and transfer patterns for an Ethereum address.

    Fetches ERC-20 token transfers from Etherscan, identifies stablecoin
    activity (USDT, USDC, DAI, BUSD, TUSD, FRAX, LUSD, PYUSD, FDUSD, RLUSD),
    and enriches with live market data from CoinGecko including peg deviation
    and 24h volume.

    Flags depeg risk (>50bps deviation from $1.00) and high-volume activity
    that may warrant Enhanced Due Diligence under MAS Notice PSN02.

    Use this for stablecoin-specific intelligence — particularly relevant
    for cross-border payment flows and MetaComp's StableX operations.

    Args:
        address: Ethereum wallet address (0x-prefixed, 42 characters).
    """
    token_transfers = await etherscan.get_erc20_transfers(address)
    result: StablecoinExposure = await coingecko.identify_stablecoin_transfers(
        token_transfers, address=address,
    )
    return _format_stablecoin_exposure(result)


# ---------------------------------------------------------------------------
# Resource: Server status
# ---------------------------------------------------------------------------

@mcp.resource("stableguard://status")
def server_status() -> str:
    """Returns StableGuard server health, configuration, and data freshness."""
    sanctions_stats = sanctions.get_sanctions_db_stats()
    llm_usage = None
    try:
        from stableguard import llm
        llm_usage = llm.get_usage_stats()
    except Exception:
        pass

    status = {
        "server": "StableGuard",
        "version": "1.0.0",
        "status": "operational",
        "capabilities": [
            "screen_address",
            "analyze_wallet_behavior",
            "assess_risk",
            "generate_sar_narrative",
            "get_stablecoin_exposure",
        ],
        "sanctions_db": sanctions_stats,
        "llm_session_usage": llm_usage,
        "architecture": {
            "identity_layer": "OFAC SDN list (pre-parsed, 93 addresses)",
            "behavioral_layer": "Etherscan API (mainnet)",
            "network_layer": "CoinGecko API (stablecoin market data)",
            "synthesis": "OpenRouter LLM (compliance analyst)",
        },
    }
    return json.dumps(status, indent=2)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    mcp.run()
