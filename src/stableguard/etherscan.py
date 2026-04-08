"""Etherscan API client for on-chain behavioral analysis.

Provides the Behavioral layer data for VisionX-style risk assessment.
Fetches transaction history, token transfers, and balance data from
Ethereum mainnet via the free Etherscan API.

Rate limit: 5 calls/sec on the free tier (100K calls/day).
"""

from __future__ import annotations

import asyncio
import os
import time
from collections import Counter
from datetime import datetime, timezone

import httpx

from stableguard.models import CounterpartyInfo, WalletBehavior

_BASE_URL = "https://api.etherscan.io/v2/api"

# Known entity labels — major exchanges, custodians, and DeFi protocols.
# Used to contextualise counterparties during risk assessment so the LLM
# doesn't misread high-volume exchange hot wallets as suspicious.
KNOWN_ENTITIES: dict[str, str] = {
    # Binance
    "0x28c6c06298d514db089934071355e5743bf21d60": "Binance Hot Wallet",
    "0xdfd5293d8e347dfe59e90efd55b2956a1343963d": "Binance Hot Wallet 2",
    "0x56eddb7aa87536c09ccc2793473599fd21a8b17f": "Binance Hot Wallet 3",
    "0x21a31ee1afc51d94c2efccaa2092ad1028285549": "Binance Hot Wallet 4",
    "0xbe0eb53f46cd790cd13851d5eff43d12404d33e8": "Binance Cold Wallet",
    # Coinbase
    "0x71660c4005ba85c37ccec55d0c4493e66fe775d3": "Coinbase Hot Wallet",
    "0xa9d1e08c7793af67e9d92fe308d5697fb81d3e43": "Coinbase Hot Wallet 2",
    "0x503828976d22510aad0201ac7ec88293211d23da": "Coinbase Hot Wallet 3",
    # Kraken
    "0x2910543af39aba0cd09dbb2d50200b3e800a63d2": "Kraken Hot Wallet",
    "0x0a869d79a7052c7f1b55a8ebabbea3420f0d1e13": "Kraken Hot Wallet 2",
    # OKX
    "0x6cc5f688a315f3dc28a7781717a9a798a59fda7b": "OKX Hot Wallet",
    # Bitfinex
    "0x1151314c646ce4e0efd76d1af4760ae66a9fe30f": "Bitfinex Hot Wallet",
    # Bybit
    "0xf89d7b9c864f589bbf53a82105107622b35eaa40": "Bybit Hot Wallet",
    # Known DeFi protocols (not suspicious)
    "0x7a250d5630b4cf539739df2c5dacb4c659f2488d": "Uniswap V2 Router",
    "0xe592427a0aece92de3edee1f18e0157c05861564": "Uniswap V3 Router",
    "0x68b3465833fb72a70ecdf485e0e4c7bd8665fc45": "Uniswap Universal Router",
    "0xbebc44782c7db0a1a60cb6fe97d0b483032ff1c7": "Curve 3Pool",
    "0x87870bca3f3fd6335c3f4ce8392d69350b4fa4e2": "Aave V3 Pool",
    "0xdef1c0ded9bec7f1a1670819833240f027b25eff": "0x Exchange Proxy",
}

# Known stablecoin contract addresses (Ethereum mainnet) — used to identify
# stablecoin transfers for MetaComp-relevant analysis
STABLECOIN_CONTRACTS: dict[str, str] = {
    "0xdac17f958d2ee523a2206206994597c13d831ec7": "USDT",
    "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48": "USDC",
    "0x6b175474e89094c44da98b954eedeac495271d0f": "DAI",
    "0x4fabb145d64652a948d72533023f6e7a623c7c53": "BUSD",
    "0x0000000000085d4780b73119b644ae5ecd22b376": "TUSD",
    "0x853d955acef822db058eb8505911ed77f175b99e": "FRAX",
    "0x5f98805a4e8be255a32880fdec7f6728c6568ba0": "LUSD",
    "0x6c3ea9036406852006290770bedfcaba0e23a0e8": "PYUSD",
    "0xc5f0f7b66764f6ec8c8dff7ba683102295e16409": "FDUSD",
    "0x8292bb45bf1ee4d140127049757c0caca4e6e132": "RLUSD",
}

# Simple rate limiter — tracks last request time
_last_request_time: float = 0.0
_MIN_INTERVAL = 0.21  # ~5 req/sec with margin


async def _rate_limit() -> None:
    """Enforce Etherscan free-tier rate limit (5 calls/sec)."""
    global _last_request_time
    now = time.monotonic()
    elapsed = now - _last_request_time
    if elapsed < _MIN_INTERVAL:
        await asyncio.sleep(_MIN_INTERVAL - elapsed)
    _last_request_time = time.monotonic()


def _get_api_key() -> str:
    key = os.environ.get("ETHERSCAN_API_KEY", "")
    if not key:
        raise RuntimeError(
            "ETHERSCAN_API_KEY not set. Get a free key at https://etherscan.io/myapikey "
            "and add it to your .env file."
        )
    return key


async def _call_etherscan(params: dict) -> dict:
    """Make a rate-limited request to the Etherscan API.

    Raises RuntimeError on API errors or missing key.
    """
    await _rate_limit()
    params["chainid"] = 1
    params["apikey"] = _get_api_key()

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(_BASE_URL, params=params)
        resp.raise_for_status()
        data = resp.json()

    # Etherscan returns status "0" for errors AND for "no results"
    if data.get("status") == "0" and data.get("message") != "No transactions found":
        msg = data.get("result", data.get("message", "Unknown error"))
        # "No records found" is not an error — just empty data
        if "No records found" not in str(msg):
            raise RuntimeError(f"Etherscan API error: {msg}")

    return data


async def get_eth_balance(address: str) -> float:
    """Fetch ETH balance for an address (in ETH, not wei)."""
    data = await _call_etherscan({
        "module": "account",
        "action": "balance",
        "address": address,
        "tag": "latest",
    })
    wei = int(data.get("result", "0"))
    return wei / 1e18


async def get_normal_transactions(address: str, limit: int = 50) -> list[dict]:
    """Fetch recent normal (ETH) transactions for an address.

    Returns up to `limit` most recent transactions, sorted newest-first.
    """
    data = await _call_etherscan({
        "module": "account",
        "action": "txlist",
        "address": address,
        "startblock": 0,
        "endblock": 99999999,
        "page": 1,
        "offset": limit,
        "sort": "desc",
    })
    result = data.get("result", [])
    return result if isinstance(result, list) else []


async def get_erc20_transfers(address: str, limit: int = 50) -> list[dict]:
    """Fetch recent ERC-20 token transfers for an address.

    Returns up to `limit` most recent transfers, sorted newest-first.
    """
    data = await _call_etherscan({
        "module": "account",
        "action": "tokentx",
        "address": address,
        "startblock": 0,
        "endblock": 99999999,
        "page": 1,
        "offset": limit,
        "sort": "desc",
    })
    result = data.get("result", [])
    return result if isinstance(result, list) else []


def _parse_timestamp(ts: str) -> datetime:
    """Parse a Unix timestamp string into a timezone-aware datetime."""
    return datetime.fromtimestamp(int(ts), tz=timezone.utc)


def _wei_to_eth(wei_str: str) -> float:
    """Convert wei string to ETH float."""
    return int(wei_str) / 1e18


def _token_value(raw_value: str, decimals: str) -> float:
    """Convert raw token value to human-readable float."""
    dec = int(decimals) if decimals else 18
    return int(raw_value) / (10 ** dec)


async def get_address_summary(address: str) -> WalletBehavior:
    """Build a comprehensive behavioral summary of an Ethereum address.

    Aggregates balance, transaction patterns, counterparty analysis, and
    stablecoin exposure into a single structured result. This is the primary
    data source for the Behavioral layer of the risk engine.
    """
    # Fetch all data concurrently (3 API calls)
    balance, txns, token_txns = await asyncio.gather(
        get_eth_balance(address),
        get_normal_transactions(address),
        get_erc20_transfers(address),
    )

    # --- Transaction pattern analysis ---
    tx_values = []
    counterparties: Counter[str] = Counter()
    timestamps: list[datetime] = []

    for tx in txns:
        val = _wei_to_eth(tx.get("value", "0"))
        tx_values.append(val)
        ts = _parse_timestamp(tx["timeStamp"])
        timestamps.append(ts)

        # Track counterparties (the "other" address)
        addr_lower = address.lower()
        from_addr = tx.get("from", "").lower()
        to_addr = tx.get("to", "").lower()
        counterparty = to_addr if from_addr == addr_lower else from_addr
        if counterparty:
            counterparties[counterparty] += 1

    # --- Timing analysis ---
    first_seen = None
    last_seen = None
    wallet_age_days = None
    tx_velocity = None

    if timestamps:
        first_seen = min(timestamps).isoformat()
        last_seen = max(timestamps).isoformat()
        age = (max(timestamps) - min(timestamps)).days
        wallet_age_days = max(age, 1)  # avoid division by zero
        tx_velocity = round(len(txns) / wallet_age_days, 2) if wallet_age_days else None

    # --- Value analysis ---
    avg_val = round(sum(tx_values) / len(tx_values), 6) if tx_values else None
    max_val = round(max(tx_values), 6) if tx_values else None

    # --- Top counterparties ---
    top_counterparties = [
        CounterpartyInfo(
            address=addr,
            transaction_count=count,
            label=KNOWN_ENTITIES.get(addr),
        )
        for addr, count in counterparties.most_common(5)
    ]

    # --- Token / stablecoin analysis ---
    unique_tokens: set[str] = set()
    stablecoin_volume: dict[str, float] = {}

    for ttx in token_txns:
        symbol = ttx.get("tokenSymbol", "UNKNOWN")
        unique_tokens.add(symbol)

        contract = ttx.get("contractAddress", "").lower()
        if contract in STABLECOIN_CONTRACTS:
            stable_symbol = STABLECOIN_CONTRACTS[contract]
            val = _token_value(ttx.get("value", "0"), ttx.get("tokenDecimal", "18"))
            stablecoin_volume[stable_symbol] = stablecoin_volume.get(stable_symbol, 0.0) + val

    total_stablecoin = sum(stablecoin_volume.values())

    return WalletBehavior(
        address=address,
        eth_balance=round(balance, 6),
        total_transactions=len(txns),
        first_seen=first_seen,
        last_seen=last_seen,
        wallet_age_days=wallet_age_days,
        top_counterparties=top_counterparties,
        token_diversity=len(unique_tokens),
        token_activity=sorted(unique_tokens),
        avg_tx_value_eth=avg_val,
        max_tx_value_eth=max_val,
        tx_velocity_per_day=tx_velocity,
        stablecoin_volume_usd=round(total_stablecoin, 2) if total_stablecoin else None,
        stablecoin_breakdown={k: round(v, 2) for k, v in stablecoin_volume.items()},
    )
