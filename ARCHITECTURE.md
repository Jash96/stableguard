# How StableGuard Works — Analysis Flow

The OFAC list and MAS compliance are two separate things that work together:

1. **OFAC SDN list** (the 93 addresses in `data/ofac_sdn_eth.json`) is a **U.S. Treasury dataset** — it's a list of sanctioned wallet addresses (mostly Tornado Cash contracts designated under the CYBER2 program). This is our **data source** for the Identity layer. The screening itself is a simple lookup: is this address in the list? Yes/no.

2. **MAS Notice PSN02** is a **Singaporean regulatory framework** — it's the set of rules that tell a MAS-licensed payment institution (like MetaComp) *what they must do* when they find something suspicious. It's the **compliance obligation**, not a data source.

## Analysis Flow

```
User asks: "Assess risk for 0xABC..."
                    │
    ┌───────────────┼───────────────┐
    ▼               ▼               ▼
Layer 1:        Layer 2:        Layer 3:
Identity        Behavioral      Network
(sanctions.py)  (etherscan.py)  (coingecko.py)
    │               │               │
Lookup 0xABC    Fetch txns,     Fetch token
in OFAC list    compute         transfers,
(local JSON)    velocity,       stablecoin
                counterparties  volume, peg
                (Etherscan API) (CoinGecko API)
    │               │               │
    └───────────────┼───────────────┘
                    ▼
            risk_engine.py
            _format_signals_for_llm()
            │
            Bundles all raw data into a
            structured prompt
            │
            ▼
            LLM (via OpenRouter)
            │
            System prompt says:
            "You are a senior compliance
            analyst at a MAS-licensed
            institution..."
            │
            LLM reads the data and decides:
            - Risk score (0-100)
            - Which signals matter
            - What actions to recommend
            │
            ▼
            Structured JSON output
            parsed into RiskAssessment
```

## The Key Insight

The three layers just collect raw facts — "this address is sanctioned," "this wallet has 50 txns/day," "this wallet moved $1M USDT." None of that is analysis yet.

The **LLM is the analyst**. Its system prompt (in `src/stableguard/risk_engine.py`, lines 31-68) tells it to interpret those facts through the lens of MAS regulations. For example:
- OFAC match → "automatic CRITICAL, block transaction per MAS Notice PSN02 §7"
- High velocity + stablecoin concentration → "pattern consistent with layering, recommend EDD"
- No red flags → "LOW risk, standard CDD sufficient"

The LLM doesn't have access to MAS regulations as a data source — the compliance logic is **baked into the system prompt**. We wrote the prompt to reason like a compliance officer at a MAS-licensed institution would. That's what makes this more than just a data aggregator — it's applying regulatory judgment to raw signals.

**In short:** OFAC = one input signal. MAS = the regulatory lens through which the LLM interprets *all* signals.
