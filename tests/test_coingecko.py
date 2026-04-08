"""Tests for CoinGecko client — caching, fallbacks, stablecoin identification."""

from __future__ import annotations

import httpx
import pytest
import respx

import stableguard.coingecko as coingecko_mod
from stableguard.coingecko import (
    COINGECKO_IDS,
    get_stablecoin_data,
    get_token_info,
    identify_stablecoin_transfers,
)

_BASE = "https://api.coingecko.com/api/v3"


# ---------------------------------------------------------------------------
# get_stablecoin_data
# ---------------------------------------------------------------------------

class TestGetStablecoinData:
    @respx.mock
    async def test_fetches_all_stablecoins(self):
        mock_response = {
            "tether": {"usd": 0.9998, "usd_market_cap": 1e11, "usd_24h_vol": 5e10, "usd_24h_change": -0.01},
            "usd-coin": {"usd": 1.0001, "usd_market_cap": 3e10, "usd_24h_vol": 1e10, "usd_24h_change": 0.005},
            "dai": {"usd": 1.0, "usd_market_cap": 5e9, "usd_24h_vol": 1e9, "usd_24h_change": 0.0},
        }
        respx.get(f"{_BASE}/simple/price").mock(return_value=httpx.Response(200, json=mock_response))

        data = await get_stablecoin_data()
        assert len(data) == len(COINGECKO_IDS)

        # Check USDT
        usdt = next(d for d in data if d.symbol == "USDT")
        assert usdt.price_usd == 0.9998
        assert usdt.peg_deviation_bps == pytest.approx(-2.0, abs=0.1)
        assert usdt.market_cap_usd == 1e11

        # Check USDC — slight positive deviation
        usdc = next(d for d in data if d.symbol == "USDC")
        assert usdc.peg_deviation_bps == pytest.approx(1.0, abs=0.1)

    @respx.mock
    async def test_cache_works(self):
        """Second call should use cache, not hit API again."""
        respx.get(f"{_BASE}/simple/price").mock(return_value=httpx.Response(200, json={
            "tether": {"usd": 1.0},
        }))

        data1 = await get_stablecoin_data()
        data2 = await get_stablecoin_data()

        assert data1 == data2
        assert respx.calls.call_count == 1  # only one HTTP call

    @respx.mock
    async def test_fallback_on_api_error(self):
        """Should return default $1.00 prices if CoinGecko is down."""
        respx.get(f"{_BASE}/simple/price").mock(return_value=httpx.Response(500))

        data = await get_stablecoin_data()
        assert len(data) == len(COINGECKO_IDS)
        for coin in data:
            assert coin.price_usd == 1.0
            assert coin.peg_deviation_bps == 0.0

    @respx.mock
    async def test_fallback_on_network_error(self):
        """Should handle connection errors gracefully."""
        respx.get(f"{_BASE}/simple/price").mock(side_effect=httpx.ConnectError("connection refused"))

        data = await get_stablecoin_data()
        assert len(data) == len(COINGECKO_IDS)
        assert all(c.price_usd == 1.0 for c in data)

    @respx.mock
    async def test_missing_coin_in_response(self):
        """Coins not in API response should get default $1.00."""
        respx.get(f"{_BASE}/simple/price").mock(return_value=httpx.Response(200, json={
            "tether": {"usd": 0.999},
            # all others missing
        }))

        data = await get_stablecoin_data()
        usdt = next(d for d in data if d.symbol == "USDT")
        assert usdt.price_usd == 0.999

        # Others should default to 1.0 (missing from response)
        dai = next(d for d in data if d.symbol == "DAI")
        assert dai.price_usd == 1.0


# ---------------------------------------------------------------------------
# get_token_info
# ---------------------------------------------------------------------------

class TestGetTokenInfo:
    @respx.mock
    async def test_known_token(self):
        respx.get(f"{_BASE}/coins/ethereum/contract/0xdac17f958d2ee523a2206206994597c13d831ec7").mock(
            return_value=httpx.Response(200, json={
                "name": "Tether",
                "symbol": "usdt",
                "market_data": {"current_price": {"usd": 0.9999}},
            })
        )

        info = await get_token_info("0xdAC17F958D2ee523a2206206994597C13D831ec7")
        assert info["name"] == "Tether"
        assert info["symbol"] == "USDT"
        assert info["is_stablecoin"] is True
        assert info["price_usd"] == 0.9999

    @respx.mock
    async def test_unknown_token(self):
        respx.get(f"{_BASE}/coins/ethereum/contract/0x1234").mock(
            return_value=httpx.Response(200, json={
                "name": "SomeToken",
                "symbol": "stk",
                "market_data": {"current_price": {"usd": 5.50}},
            })
        )

        info = await get_token_info("0x1234")
        assert info["is_stablecoin"] is False
        assert info["price_usd"] == 5.50

    @respx.mock
    async def test_api_error_known_stablecoin_fallback(self):
        """If API fails but address is a known stablecoin, return fallback."""
        respx.get(f"{_BASE}/coins/ethereum/contract/0xdac17f958d2ee523a2206206994597c13d831ec7").mock(
            return_value=httpx.Response(500)
        )

        info = await get_token_info("0xdac17f958d2ee523a2206206994597c13d831ec7")
        assert info["symbol"] == "USDT"
        assert info["is_stablecoin"] is True
        assert info["price_usd"] is None

    @respx.mock
    async def test_api_error_unknown_token_fallback(self):
        respx.get(f"{_BASE}/coins/ethereum/contract/0x9999").mock(
            return_value=httpx.Response(500)
        )

        info = await get_token_info("0x9999")
        assert info["symbol"] == "UNKNOWN"
        assert info["is_stablecoin"] is False


# ---------------------------------------------------------------------------
# identify_stablecoin_transfers
# ---------------------------------------------------------------------------

class TestIdentifyStablecoinTransfers:
    @respx.mock
    async def test_identifies_stablecoins(self):
        """Should correctly aggregate stablecoin volumes."""
        # Mock get_stablecoin_data for market context
        respx.get(f"{_BASE}/simple/price").mock(return_value=httpx.Response(200, json={
            "tether": {"usd": 1.0},
            "usd-coin": {"usd": 1.0},
        }))

        transfers = [
            {
                "contractAddress": "0xdac17f958d2ee523a2206206994597c13d831ec7",
                "tokenSymbol": "USDT",
                "tokenDecimal": "6",
                "value": "50000000000",  # 50,000 USDT
            },
            {
                "contractAddress": "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",
                "tokenSymbol": "USDC",
                "tokenDecimal": "6",
                "value": "30000000000",  # 30,000 USDC
            },
            {
                "contractAddress": "0x1234567890abcdef1234567890abcdef12345678",
                "tokenSymbol": "RANDOM",
                "tokenDecimal": "18",
                "value": "1000000000000000000",
            },
        ]

        result = await identify_stablecoin_transfers(transfers, address="0xtest")

        assert result.total_stablecoin_volume_usd == 80000.0
        assert result.breakdown["USDT"] == 50000.0
        assert result.breakdown["USDC"] == 30000.0
        assert "RANDOM" not in result.breakdown
        assert result.address == "0xtest"

    @respx.mock
    async def test_empty_transfers(self):
        respx.get(f"{_BASE}/simple/price").mock(return_value=httpx.Response(200, json={}))

        result = await identify_stablecoin_transfers([])
        assert result.total_stablecoin_volume_usd == 0.0
        assert result.breakdown == {}

    @respx.mock
    async def test_depeg_risk_note(self):
        """Should flag stablecoins with >50bps peg deviation."""
        respx.get(f"{_BASE}/simple/price").mock(return_value=httpx.Response(200, json={
            "frax": {"usd": 0.990},  # -100bps — should trigger warning
        }))

        transfers = [
            {
                "contractAddress": "0x853d955acef822db058eb8505911ed77f175b99e",
                "tokenSymbol": "FRAX",
                "tokenDecimal": "18",
                "value": "1000000000000000000000",  # 1000 FRAX
            },
        ]

        result = await identify_stablecoin_transfers(transfers)
        assert any("FRAX" in note and "peg deviation" in note for note in result.risk_notes)

    @respx.mock
    async def test_high_volume_edd_note(self):
        """Should flag volumes over $1M for EDD."""
        respx.get(f"{_BASE}/simple/price").mock(return_value=httpx.Response(200, json={
            "tether": {"usd": 1.0},
        }))

        transfers = [
            {
                "contractAddress": "0xdac17f958d2ee523a2206206994597c13d831ec7",
                "tokenSymbol": "USDT",
                "tokenDecimal": "6",
                "value": "2000000000000",  # 2,000,000 USDT
            },
        ]

        result = await identify_stablecoin_transfers(transfers)
        assert any("Enhanced Due Diligence" in note for note in result.risk_notes)
