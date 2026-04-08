"""Tests for Etherscan API client — mocked HTTP, parsing, edge cases."""

from __future__ import annotations

import httpx
import pytest
import respx

from stableguard.etherscan import (
    STABLECOIN_CONTRACTS,
    _token_value,
    _wei_to_eth,
    get_address_summary,
    get_erc20_transfers,
    get_eth_balance,
    get_normal_transactions,
)

_BASE = "https://api.etherscan.io/v2/api"


# ---------------------------------------------------------------------------
# Helper unit tests
# ---------------------------------------------------------------------------

class TestHelpers:
    def test_wei_to_eth(self):
        assert _wei_to_eth("1000000000000000000") == 1.0
        assert _wei_to_eth("0") == 0.0
        assert _wei_to_eth("500000000000000000") == 0.5

    def test_token_value(self):
        # USDT has 6 decimals
        assert _token_value("1000000", "6") == 1.0
        # Default 18 decimals
        assert _token_value("1000000000000000000", "18") == 1.0
        # Empty decimals defaults to 18
        assert _token_value("1000000000000000000", "") == 1.0


class TestStablecoinContracts:
    def test_all_addresses_lowercase(self):
        for addr in STABLECOIN_CONTRACTS:
            assert addr == addr.lower(), f"Contract address not lowercase: {addr}"

    def test_expected_stablecoins_present(self):
        symbols = set(STABLECOIN_CONTRACTS.values())
        for expected in ["USDT", "USDC", "DAI"]:
            assert expected in symbols


# ---------------------------------------------------------------------------
# API key validation
# ---------------------------------------------------------------------------

class TestApiKeyValidation:
    async def test_missing_api_key_raises(self, monkeypatch):
        monkeypatch.delenv("ETHERSCAN_API_KEY", raising=False)
        with pytest.raises(RuntimeError, match="ETHERSCAN_API_KEY not set"):
            await get_eth_balance("0x" + "a" * 40)


# ---------------------------------------------------------------------------
# get_eth_balance
# ---------------------------------------------------------------------------

class TestGetEthBalance:
    @respx.mock
    async def test_normal_balance(self, mock_env):
        respx.get(_BASE).mock(return_value=httpx.Response(200, json={
            "status": "1",
            "result": "2500000000000000000",  # 2.5 ETH
        }))
        balance = await get_eth_balance("0x" + "a" * 40)
        assert balance == 2.5

    @respx.mock
    async def test_zero_balance(self, mock_env):
        respx.get(_BASE).mock(return_value=httpx.Response(200, json={
            "status": "1",
            "result": "0",
        }))
        balance = await get_eth_balance("0x" + "a" * 40)
        assert balance == 0.0

    @respx.mock
    async def test_api_error_raises(self, mock_env):
        respx.get(_BASE).mock(return_value=httpx.Response(200, json={
            "status": "0",
            "message": "Error",
            "result": "Invalid API Key",
        }))
        with pytest.raises(RuntimeError, match="Invalid API Key"):
            await get_eth_balance("0x" + "a" * 40)


# ---------------------------------------------------------------------------
# get_normal_transactions
# ---------------------------------------------------------------------------

class TestGetNormalTransactions:
    @respx.mock
    async def test_returns_transactions(self, mock_env):
        txns = [
            {"hash": "0xabc", "from": "0x1", "to": "0x2", "value": "1000000000000000000", "timeStamp": "1700000000"},
            {"hash": "0xdef", "from": "0x2", "to": "0x1", "value": "500000000000000000", "timeStamp": "1700001000"},
        ]
        respx.get(_BASE).mock(return_value=httpx.Response(200, json={
            "status": "1",
            "result": txns,
        }))
        result = await get_normal_transactions("0x" + "a" * 40)
        assert len(result) == 2
        assert result[0]["hash"] == "0xabc"

    @respx.mock
    async def test_no_transactions(self, mock_env):
        respx.get(_BASE).mock(return_value=httpx.Response(200, json={
            "status": "0",
            "message": "No transactions found",
            "result": [],
        }))
        result = await get_normal_transactions("0x" + "a" * 40)
        assert result == []

    @respx.mock
    async def test_no_records_found(self, mock_env):
        respx.get(_BASE).mock(return_value=httpx.Response(200, json={
            "status": "0",
            "message": "No records found",
            "result": "No records found",
        }))
        result = await get_normal_transactions("0x" + "a" * 40)
        assert result == []


# ---------------------------------------------------------------------------
# get_erc20_transfers
# ---------------------------------------------------------------------------

class TestGetErc20Transfers:
    @respx.mock
    async def test_returns_transfers(self, mock_env):
        transfers = [
            {
                "contractAddress": "0xdac17f958d2ee523a2206206994597c13d831ec7",
                "tokenSymbol": "USDT",
                "tokenDecimal": "6",
                "value": "1000000",
                "from": "0x1",
                "to": "0x2",
                "timeStamp": "1700000000",
            },
        ]
        respx.get(_BASE).mock(return_value=httpx.Response(200, json={
            "status": "1",
            "result": transfers,
        }))
        result = await get_erc20_transfers("0x" + "a" * 40)
        assert len(result) == 1
        assert result[0]["tokenSymbol"] == "USDT"


# ---------------------------------------------------------------------------
# get_address_summary
# ---------------------------------------------------------------------------

class TestGetAddressSummary:
    @respx.mock
    async def test_full_summary(self, mock_env):
        """Test that get_address_summary aggregates all data correctly.

        Note: get_address_summary fires 3 concurrent requests via asyncio.gather
        to the same base URL. Since request ordering is non-deterministic with
        concurrency, we route by the 'action' query parameter.
        """
        addr = "0x" + "a" * 40

        respx.get(_BASE, params__contains={"action": "balance"}).mock(
            return_value=httpx.Response(200, json={"status": "1", "result": "5000000000000000000"}),
        )
        respx.get(_BASE, params__contains={"action": "txlist"}).mock(
            return_value=httpx.Response(200, json={
                "status": "1",
                "result": [
                    {"hash": "0x1", "from": addr.lower(), "to": "0x" + "b" * 40, "value": "1000000000000000000", "timeStamp": "1700000000"},
                    {"hash": "0x2", "from": "0x" + "b" * 40, "to": addr.lower(), "value": "2000000000000000000", "timeStamp": "1700100000"},
                ],
            }),
        )
        respx.get(_BASE, params__contains={"action": "tokentx"}).mock(
            return_value=httpx.Response(200, json={
                "status": "1",
                "result": [
                    {
                        "contractAddress": "0xdac17f958d2ee523a2206206994597c13d831ec7",
                        "tokenSymbol": "USDT",
                        "tokenDecimal": "6",
                        "value": "50000000000",  # 50,000 USDT
                        "from": addr.lower(),
                        "to": "0x" + "c" * 40,
                        "timeStamp": "1700050000",
                    },
                ],
            }),
        )

        summary = await get_address_summary(addr)

        assert summary.address == addr
        assert summary.eth_balance == 5.0
        assert summary.total_transactions == 2
        assert summary.first_seen is not None
        assert summary.last_seen is not None
        assert summary.wallet_age_days is not None
        assert summary.wallet_age_days >= 1
        assert len(summary.top_counterparties) >= 1
        assert summary.token_diversity == 1
        assert summary.stablecoin_volume_usd == 50000.0
        assert summary.stablecoin_breakdown["USDT"] == 50000.0

    @respx.mock
    async def test_empty_wallet(self, mock_env):
        """Wallet with no transactions should still return valid model."""
        respx.get(_BASE, params__contains={"action": "balance"}).mock(
            return_value=httpx.Response(200, json={"status": "1", "result": "0"}),
        )
        respx.get(_BASE, params__contains={"action": "txlist"}).mock(
            return_value=httpx.Response(200, json={"status": "0", "message": "No transactions found", "result": []}),
        )
        respx.get(_BASE, params__contains={"action": "tokentx"}).mock(
            return_value=httpx.Response(200, json={"status": "0", "message": "No transactions found", "result": []}),
        )

        summary = await get_address_summary("0x" + "d" * 40)

        assert summary.eth_balance == 0.0
        assert summary.total_transactions == 0
        assert summary.first_seen is None
        assert summary.stablecoin_breakdown == {}


# ---------------------------------------------------------------------------
# Security: HTTP response handling
# ---------------------------------------------------------------------------

class TestEtherscanSecurity:
    @respx.mock
    async def test_http_500_raises(self, mock_env):
        respx.get(_BASE).mock(return_value=httpx.Response(500))
        with pytest.raises(httpx.HTTPStatusError):
            await get_eth_balance("0x" + "a" * 40)

    @respx.mock
    async def test_malformed_json_raises(self, mock_env):
        respx.get(_BASE).mock(return_value=httpx.Response(
            200, content=b"not json", headers={"content-type": "application/json"},
        ))
        with pytest.raises(Exception):
            await get_eth_balance("0x" + "a" * 40)
