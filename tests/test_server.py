"""Tests for the MCP server — tool registration, invocation, and resource."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest

from stableguard.server import mcp
from stableguard.models import (
    RiskAssessment,
    RiskLevel,
    Confidence,
    RiskSignal,
    SanctionsResult,
    SARNarrative,
    StablecoinExposure,
    StablecoinInfo,
    WalletBehavior,
)


CLEAN_ADDRESS = "0x28C6c06298d514Db089934071355E5743bf21d60"


# ---------------------------------------------------------------------------
# Tool registration
# ---------------------------------------------------------------------------

class TestToolRegistration:
    async def test_five_tools_registered(self):
        tools = await mcp.list_tools()
        assert len(tools) == 5

    async def test_tool_names(self):
        tools = await mcp.list_tools()
        names = {t.name for t in tools}
        assert names == {
            "screen_address",
            "analyze_wallet_behavior",
            "assess_risk",
            "generate_sar_narrative",
            "get_stablecoin_exposure",
        }

    async def test_all_tools_have_descriptions(self):
        tools = await mcp.list_tools()
        for tool in tools:
            assert tool.description, f"Tool {tool.name} has no description"
            assert len(tool.description) > 20, f"Tool {tool.name} description too short"


# ---------------------------------------------------------------------------
# Resource registration
# ---------------------------------------------------------------------------

class TestResourceRegistration:
    async def test_status_resource_registered(self):
        resources = await mcp.list_resources()
        uris = {str(r.uri) for r in resources}
        assert "stableguard://status" in uris

    async def test_status_resource_content(self):
        result = await mcp.read_resource("stableguard://status")
        data = json.loads(result.contents[0].content)
        assert data["server"] == "StableGuard"
        assert data["status"] == "operational"
        assert "screen_address" in data["capabilities"]
        assert "sanctions_db" in data
        assert "architecture" in data


# ---------------------------------------------------------------------------
# Tool invocation — screen_address
# ---------------------------------------------------------------------------

class TestScreenAddressTool:
    @patch("stableguard.server.sanctions.screen_address")
    async def test_returns_formatted_output(self, mock_screen):
        mock_screen.return_value = SanctionsResult(
            address=CLEAN_ADDRESS,
            match=False,
            matched_entity=None,
            sanctions_program=None,
            confidence_note="No match found.",
        )

        result = await mcp.call_tool("screen_address", {"address": CLEAN_ADDRESS})
        text = result.content[0].text

        assert CLEAN_ADDRESS in text
        assert "NO MATCH" in text
        assert "OFAC SDN" in text
        mock_screen.assert_awaited_once_with(CLEAN_ADDRESS)


# ---------------------------------------------------------------------------
# Tool invocation — analyze_wallet_behavior
# ---------------------------------------------------------------------------

class TestAnalyzeWalletBehaviorTool:
    @patch("stableguard.server.etherscan.get_address_summary")
    async def test_returns_formatted_output(self, mock_summary):
        mock_summary.return_value = WalletBehavior(
            address=CLEAN_ADDRESS,
            eth_balance=1.5,
            total_transactions=10,
        )

        result = await mcp.call_tool("analyze_wallet_behavior", {"address": CLEAN_ADDRESS})
        text = result.content[0].text

        assert CLEAN_ADDRESS in text
        assert "1.500000" in text
        assert "Wallet Behavioral Analysis" in text


# ---------------------------------------------------------------------------
# Tool invocation — assess_risk
# ---------------------------------------------------------------------------

class TestAssessRiskTool:
    @patch("stableguard.server.risk_engine.assess_risk")
    async def test_returns_formatted_output(self, mock_assess):
        mock_assess.return_value = RiskAssessment(
            address=CLEAN_ADDRESS,
            risk_score=20,
            risk_level=RiskLevel.LOW,
            sanctions_match=False,
            narrative="Low risk address.",
            confidence=Confidence.HIGH,
            data_sources=["OFAC SDN", "Etherscan"],
        )

        result = await mcp.call_tool("assess_risk", {"address": CLEAN_ADDRESS})
        text = result.content[0].text

        assert "20/100" in text
        assert "LOW" in text
        assert "KYT Risk Assessment" in text


# ---------------------------------------------------------------------------
# Tool invocation — generate_sar_narrative
# ---------------------------------------------------------------------------

class TestGenerateSarNarrativeTool:
    @patch("stableguard.server.risk_engine.generate_sar_narrative")
    async def test_returns_formatted_output(self, mock_sar):
        mock_sar.return_value = SARNarrative(
            address=CLEAN_ADDRESS,
            filing_narrative="Formal SAR narrative text.",
            risk_indicators=["Sanctions match"],
            recommended_filing=True,
            regulatory_references=["MAS Notice PSN02"],
        )

        result = await mcp.call_tool(
            "generate_sar_narrative",
            {"address": CLEAN_ADDRESS, "reason": "Sanctions match"},
        )
        text = result.content[0].text

        assert "Suspicious Transaction Report" in text
        assert "Filing Recommended:** Yes" in text
        assert "MAS Notice PSN02" in text
        assert "Formal SAR narrative text." in text


# ---------------------------------------------------------------------------
# Tool invocation — get_stablecoin_exposure
# ---------------------------------------------------------------------------

class TestGetStablecoinExposureTool:
    @patch("stableguard.server.coingecko.identify_stablecoin_transfers")
    @patch("stableguard.server.etherscan.get_erc20_transfers")
    async def test_returns_formatted_output(self, mock_erc20, mock_stable):
        mock_erc20.return_value = []
        mock_stable.return_value = StablecoinExposure(
            address=CLEAN_ADDRESS,
            total_stablecoin_volume_usd=75000.0,
            breakdown={"USDT": 50000.0, "USDC": 25000.0},
        )

        result = await mcp.call_tool("get_stablecoin_exposure", {"address": CLEAN_ADDRESS})
        text = result.content[0].text

        assert "Stablecoin Exposure Analysis" in text
        assert "$75,000.00" in text
        assert "USDT" in text
        assert "USDC" in text


# ---------------------------------------------------------------------------
# Tool docstrings — compliance terminology
# ---------------------------------------------------------------------------

class TestToolDocstrings:
    async def test_tools_mention_compliance_terms(self):
        """Tools should use real AML/CFT terminology in descriptions."""
        tools = await mcp.list_tools()
        all_descriptions = " ".join(t.description for t in tools)

        assert "KYT" in all_descriptions
        assert "OFAC" in all_descriptions
        assert "MAS Notice PSN02" in all_descriptions
        assert "sanctions" in all_descriptions.lower()
        assert "EDD" in all_descriptions or "Enhanced Due Diligence" in all_descriptions
