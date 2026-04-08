"""CoinGecko client for stablecoin market context.

Provides stablecoin-specific intelligence — peg stability, market cap,
volume — relevant to MetaComp's cross-border stablecoin operations via
StableX. Enriches wallet analysis with market context across 10+ stablecoins.

Rate limit: 10 calls/min on the free tier (no API key required).
"""

from __future__ import annotations

import asyncio
import time

import httpx

from stableguard.etherscan import STABLECOIN_CONTRACTS
from stableguard.models import StablecoinExposure, StablecoinInfo

_BASE_URL = "https://api.coingecko.com/api/v3"

# CoinGecko IDs → stablecoin symbols (covers the 10 MetaComp-relevant coins)
COINGECKO_IDS: dict[str, str] = {
    "tether": "USDT",
    "usd-coin": "USDC",
    "dai": "DAI",
    "binance-usd": "BUSD",
    "true-usd": "TUSD",
    "frax": "FRAX",
    "liquity-usd": "LUSD",
    "paypal-usd": "PYUSD",
    "first-digital-usd": "FDUSD",
    "ripple-usd": "RLUSD",
}

# Reverse mapping for lookups
_SYMBOL_TO_NAME: dict[str, str] = {
    "USDT": "Tether",
    "USDC": "USD Coin",
    "DAI": "Dai",
    "BUSD": "Binance USD",
    "TUSD": "TrueUSD",
    "FRAX": "Frax",
    "LUSD": "Liquity USD",
    "PYUSD": "PayPal USD",
    "FDUSD": "First Digital USD",
    "RLUSD": "Ripple USD",
}

# Rate limiter — 10 calls/min = 1 call per 6 seconds
_last_request_time: float = 0.0
_MIN_INTERVAL = 6.0

# Simple TTL cache for stablecoin data (avoid hammering CoinGecko)
_stablecoin_cache: list[StablecoinInfo] | None = None
_cache_timestamp: float = 0.0
_CACHE_TTL = 300.0  # 5 minutes


async def _rate_limit() -> None:
    """Enforce CoinGecko free-tier rate limit (10 calls/min)."""
    global _last_request_time
    now = time.monotonic()
    elapsed = now - _last_request_time
    if elapsed < _MIN_INTERVAL:
        await asyncio.sleep(_MIN_INTERVAL - elapsed)
    _last_request_time = time.monotonic()


async def _call_coingecko(path: str, params: dict | None = None) -> dict | list:
    """Make a rate-limited request to the CoinGecko API.

    Returns parsed JSON response. Raises RuntimeError on HTTP errors.
    """
    await _rate_limit()
    url = f"{_BASE_URL}{path}"

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(url, params=params or {})
        resp.raise_for_status()
        return resp.json()


async def get_stablecoin_data() -> list[StablecoinInfo]:
    """Fetch current market data for major stablecoins.

    Returns price (with peg deviation in basis points), 24h volume,
    and market cap for each of the 10 tracked stablecoins. Results
    are cached for 5 minutes to stay within rate limits.
    """
    global _stablecoin_cache, _cache_timestamp

    # Return cached data if fresh
    if _stablecoin_cache and (time.monotonic() - _cache_timestamp) < _CACHE_TTL:
        return _stablecoin_cache

    coin_ids = ",".join(COINGECKO_IDS.keys())

    try:
        data = await _call_coingecko("/simple/price", {
            "ids": coin_ids,
            "vs_currencies": "usd",
            "include_market_cap": "true",
            "include_24hr_vol": "true",
            "include_24hr_change": "true",
        })
    except (httpx.HTTPError, RuntimeError):
        # Graceful degradation — return defaults if CoinGecko is down
        return _default_stablecoin_data()

    results: list[StablecoinInfo] = []
    for cg_id, symbol in COINGECKO_IDS.items():
        coin_data = data.get(cg_id, {})
        price = coin_data.get("usd", 1.0)
        peg_deviation_bps = round((price - 1.0) * 10000, 2)

        results.append(StablecoinInfo(
            symbol=symbol,
            name=_SYMBOL_TO_NAME.get(symbol, symbol),
            price_usd=price,
            peg_deviation_bps=peg_deviation_bps,
            market_cap_usd=coin_data.get("usd_market_cap"),
            volume_24h_usd=coin_data.get("usd_24h_vol"),
        ))

    _stablecoin_cache = results
    _cache_timestamp = time.monotonic()
    return results


def _default_stablecoin_data() -> list[StablecoinInfo]:
    """Fallback stablecoin data when CoinGecko is unavailable."""
    return [
        StablecoinInfo(
            symbol=symbol,
            name=_SYMBOL_TO_NAME.get(symbol, symbol),
            price_usd=1.0,
            peg_deviation_bps=0.0,
        )
        for symbol in COINGECKO_IDS.values()
    ]


async def get_token_info(contract_address: str) -> dict:
    """Look up token details by Ethereum contract address.

    Returns token name, symbol, current price, and whether it's a
    known stablecoin tracked by StableGuard.
    """
    addr = contract_address.lower()
    known_stablecoins = set(COINGECKO_IDS.values())

    try:
        data = await _call_coingecko(f"/coins/ethereum/contract/{addr}")
    except (httpx.HTTPError, RuntimeError):
        # If lookup fails, check if it's a known stablecoin from our list
        stable_symbol = STABLECOIN_CONTRACTS.get(addr)
        if stable_symbol:
            return {
                "name": _SYMBOL_TO_NAME.get(stable_symbol, stable_symbol),
                "symbol": stable_symbol,
                "price_usd": None,
                "is_stablecoin": True,
            }
        return {
            "name": "Unknown",
            "symbol": "UNKNOWN",
            "price_usd": None,
            "is_stablecoin": False,
        }

    symbol = data.get("symbol", "").upper()
    market = data.get("market_data", {})
    price = market.get("current_price", {}).get("usd")

    return {
        "name": data.get("name", "Unknown"),
        "symbol": symbol,
        "price_usd": price,
        "is_stablecoin": symbol in known_stablecoins,
    }


async def identify_stablecoin_transfers(
    token_transfers: list[dict],
    address: str = "",
) -> StablecoinExposure:
    """Analyze ERC-20 transfers for stablecoin activity.

    Takes raw token transfer data from Etherscan's tokentx endpoint and
    identifies stablecoin transfers, computes volume breakdown, and adds
    market context with risk notes for depegged coins.

    Args:
        token_transfers: Raw ERC-20 transfer list from etherscan.get_erc20_transfers()
        address: The wallet address being analyzed (for the output model)
    """
    volume_by_symbol: dict[str, float] = {}

    for tx in token_transfers:
        contract = tx.get("contractAddress", "").lower()
        if contract not in STABLECOIN_CONTRACTS:
            continue

        symbol = STABLECOIN_CONTRACTS[contract]
        decimals = int(tx.get("tokenDecimal", "18"))
        raw_value = int(tx.get("value", "0"))
        value = raw_value / (10 ** decimals)
        volume_by_symbol[symbol] = volume_by_symbol.get(symbol, 0.0) + value

    total_volume = sum(volume_by_symbol.values())

    # Enrich with market context and flag depegged coins
    market_data = await get_stablecoin_data()
    risk_notes: list[str] = []

    for info in market_data:
        if info.symbol in volume_by_symbol:
            if abs(info.peg_deviation_bps) > 50:  # >0.5% deviation
                risk_notes.append(
                    f"{info.symbol} shows peg deviation of {info.peg_deviation_bps:.1f} bps "
                    f"(${info.price_usd:.4f}) — monitor for depeg risk"
                )

    if total_volume > 1_000_000:
        risk_notes.append(
            f"High stablecoin volume (${total_volume:,.0f}) — "
            "may warrant Enhanced Due Diligence under MAS Notice PSN02"
        )

    return StablecoinExposure(
        address=address,
        total_stablecoin_volume_usd=round(total_volume, 2),
        breakdown={k: round(v, 2) for k, v in volume_by_symbol.items()},
        stablecoin_market_context=[
            info for info in market_data if info.symbol in volume_by_symbol
        ],
        risk_notes=risk_notes,
    )
