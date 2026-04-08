# StableGuard

**Agentic KYT compliance server for Ethereum wallets — built on MCP.**

StableGuard gives Claude real-time compliance intelligence on any Ethereum address. Ask in natural language — "Screen this address for sanctions" or "Run a full KYT assessment" — and Claude calls the right tools, collects multi-signal data, and synthesises a structured risk assessment using an LLM compliance analyst.

Built as a proof-of-concept that mirrors MetaComp's **AgentX + VisionX** architecture: the MCP server is the AgentX integration layer, the risk engine is the VisionX multi-signal aggregation layer.

---

## Architecture

```
┌─────────────────────────────────────────────┐
│              Claude Desktop                  │
│        (User types natural language)         │
└──────────────┬──────────────────────────────┘
               │ MCP Protocol (stdio)
┌──────────────▼──────────────────────────────┐
│    StableGuard MCP Server  (AgentX layer)    │
│                                              │
│  screen_address      analyze_wallet_behavior │
│  assess_risk         generate_sar_narrative  │
│  get_stablecoin_exposure                     │
└──────┬──────────────┬───────────────┬────────┘
       │              │               │
┌──────▼──────┐ ┌─────▼──────┐ ┌─────▼──────┐
│ Layer 1     │ │ Layer 2    │ │ Layer 3    │
│ Identity    │ │ Behavioral │ │ Network    │
│             │ │            │ │            │
│ OFAC SDN    │ │ Etherscan  │ │ CoinGecko  │
│ (local JSON)│ │ API        │ │ API        │
└──────┬──────┘ └─────┬──────┘ └─────┬──────┘
       └──────────────┼───────────────┘
                      │
             ┌────────▼────────┐
             │  Risk Engine    │  (VisionX layer)
             │  (risk_engine)  │
             └────────┬────────┘
                      │
             ┌────────▼────────┐
             │ OpenRouter LLM  │
             │ (compliance     │
             │  analyst)       │
             └─────────────────┘
```

---

## Tools

| Tool | Description | Speed |
|---|---|---|
| `screen_address` | OFAC SDN sanctions check — instant local lookup, no LLM | <1s |
| `analyze_wallet_behavior` | On-chain profile: tx history, velocity, counterparties, stablecoin flows | ~3s |
| `assess_risk` | Full KYT assessment across 3 layers with LLM synthesis | ~10–15s |
| `generate_sar_narrative` | Compliance-grade SAR/STR narrative for regulatory filing | ~10–15s |
| `get_stablecoin_exposure` | Stablecoin breakdown (USDT/USDC/DAI etc.) with peg context | ~3s |

---

## Three-Layer Risk Model

Every risk assessment runs three layers — mirroring VisionX's multi-vendor approach:

**Layer 1 — Identity**
OFAC SDN sanctions screening against 93 pre-parsed Ethereum addresses (Tornado Cash / CYBER2 program). A match is an automatic CRITICAL finding. No network call — instant local lookup.

**Layer 2 — Behavioral**
On-chain transaction patterns via Etherscan: velocity, average and peak transaction values, wallet age, counterparty concentration, token diversity, and stablecoin volume. Known exchange addresses (Binance, Coinbase, Kraken, OKX, Bybit) are labelled so the LLM can contextualise high-volume custodial flows correctly.

**Layer 3 — Network**
Stablecoin exposure analysis via CoinGecko: gross USDT/USDC/DAI volume, peg deviation in basis points, 24h market volume, and EDD flags for flows that exceed MAS PSN02 reporting thresholds (~$15K USD / SGD 20,000).

All three layers feed into a single structured prompt. The LLM is the analyst — it reads the raw signals through a MAS-licensed compliance officer system prompt and decides what they mean.

---

## Data Sources

| Source | What it provides | API key required |
|---|---|---|
| OFAC SDN list | 93 sanctioned ETH addresses (pre-parsed from 0xB10C/ofac-sanctioned-digital-currency-addresses) | No |
| Etherscan API | On-chain tx history, ERC-20 transfers, ETH balance | Yes (free) |
| CoinGecko API | Stablecoin prices, peg deviation, market cap | No (free tier) |
| OpenRouter | LLM synthesis (default: `anthropic/claude-sonnet-4`) | Yes |

---

## Setup

### 1. Prerequisites

- Python 3.10+
- [`uv`](https://docs.astral.sh/uv/getting-started/installation/) — fast Python package manager
- [Claude Desktop](https://claude.ai/download) — to use the MCP tools interactively
- API keys for Etherscan (free) and OpenRouter

### 2. Clone and install

```bash
git clone https://github.com/your-username/stableguard
cd stableguard
uv sync
```

### 3. Configure API keys

```bash
cp .env.example .env
```

Edit `.env` and fill in your keys:

```env
ETHERSCAN_API_KEY=your_key_here   # free at https://etherscan.io/myapikey
OPENROUTER_API_KEY=your_key_here  # https://openrouter.ai/keys
```

CoinGecko requires no key for the free tier.

### 4. Connect to Claude Desktop (MCP)

StableGuard runs as a local MCP server over stdio — it exposes the 5 compliance tools above so Claude Desktop can call them automatically in response to natural language queries. Register it by editing your Claude Desktop config:

| Platform | Config file path |
|---|---|
| macOS | `~/Library/Application Support/Claude/claude_desktop_config.json` |
| Windows | `%APPDATA%\Claude\claude_desktop_config.json` |

```json
{
  "mcpServers": {
    "stableguard": {
      "command": "uv",
      "args": [
        "--directory",
        "/absolute/path/to/stableguard",
        "run",
        "python",
        "-m",
        "stableguard.server"
      ],
      "env": {
        "ETHERSCAN_API_KEY": "your_key_here",
        "OPENROUTER_API_KEY": "your_key_here"
      },
      "timeout": 300000
    }
  }
}
```

Replace `/absolute/path/to/stableguard` with the actual path on your machine. Restart Claude Desktop — the StableGuard tools will appear in the tool list (hammer icon).

> **Tip:** If the tools don't appear, run `uv run python -m stableguard.server` directly in your terminal to surface any startup errors.

---

## Demo Scenarios

### Scenario A — Quick sanctions check

> "Screen the Ethereum address 0x8589427373D6D84E98730D7795D8f6f8731FDA16 for sanctions"

Triggers `screen_address`. This is a Tornado Cash contract address designated by OFAC under the CYBER2 sanctions program in August 2022. The tool performs an instant local lookup with no LLM involved — the match is confirmed in under a second, along with the sanctions program name, designation date, and recommended actions.

![Sanctions hit — OFAC match confirmed](assets/scenario-a-sanctions1.png)

*OFAC match confirmed — Tornado Cash Router, CYBER2 program. All transactions with this address must be blocked under MAS Notice PSN02 §7.*

![Sanctions result detail and recommended actions](assets/scenario-a-sanctions2.png)

*Recommended next steps: block all pending transactions, file an STR with STRO, and run a full KYT assessment on any counterparties.*

---

### Scenario B — Clean address

> "Assess the risk of this Binance hot wallet: 0x28C6c06298d514Db089934071355E5743bf21d60"

Triggers `assess_risk`. Despite the massive ETH balance (~119K ETH) and high transaction velocity (50 txns/day), the system correctly scores this LOW. The address is labelled as a known Binance hot wallet, so the LLM contextualises the volume as normal custodial activity rather than a suspicious pattern — exchange hot wallets are expected to look exactly like this.

![Binance hot wallet — LOW risk, correctly scored](assets/scenario-b-clean.png)

*Risk score 15/100 — LOW. All three layers return clean: no sanctions match, behavioral signals consistent with exchange operations, no high-risk protocol interactions.*

---

### Scenario C — Full compliance workflow

> "I need a complete KYT assessment on address 0x722122dF12D4e14e13Ac3b6895a86e84145b6967. This address was flagged in a transaction monitoring alert. Please assess the risk and if warranted, generate a SAR narrative."

Claude chains tools autonomously — no manual prompting required. It runs `assess_risk`, gets a CRITICAL result (this is a sanctioned Tornado Cash router), then automatically calls `generate_sar_narrative` with the full context. This is the agentic workflow in action.

![Full KYT assessment — CRITICAL, Tornado Cash router](assets/scenario-c-sar1.png)

*Risk score 100/100 — CRITICAL. Sanctions match confirmed. Behavioral layer flags 1,204 ETH in mixer deposits. Network layer identifies interactions with 80+ flagged counterparty addresses.*

![SAR narrative — draft STR for regulatory filing](assets/scenario-c-sar2.png)

*Auto-generated SAR narrative referencing MAS Notice PSN02 §9, FATF Recommendation 16, and the Payment Services Act 2019 §§35–40. Ready for filing with the Suspicious Transaction Reporting Office (STRO).*

---

### Scenario D — Stablecoin intelligence

> "What's the stablecoin exposure of this wallet? 0xDa9CE944a37d218c3302F6B82a094844C6ECEb17"

Triggers `get_stablecoin_exposure`. This is Wintermute's trading wallet — a well-known crypto market maker. The system surfaces $2.5M gross USDC volume with 100% single-asset concentration and a perfect peg (+0.0 bps deviation).

![Stablecoin exposure — Wintermute wallet, EDD triggered](assets/scenario-d-stablecoin.png)

*$2.5M USDC gross volume triggers an EDD flag under MAS PSN02 — volume alone clears the reporting threshold regardless of peg health. The 100% single-asset USDC concentration points to deliberate programmatic use: likely institutional settlement, treasury operations, or OTC flow.*

**What this shows:** EDD triggered does not mean illicit. It means the volume requires source-of-funds documentation before further processing. A compliance officer would request Wintermute's business registration, confirm their market-maker status, and clear them. The system is distinguishing between *needs more information* (EDD) and *block and file immediately* (CRITICAL) — exactly the nuance a real compliance workflow requires.

---

## Risk Scoring

| Score | Level | Meaning | Action |
|---|---|---|---|
| 0–25 | LOW | Normal activity, no red flags | Standard CDD sufficient |
| 26–50 | MEDIUM | Some unusual patterns | Enhanced monitoring, CDD review |
| 51–75 | HIGH | Multiple red flags | EDD required, senior sign-off |
| 76–100 | CRITICAL | Sanctions match or confirmed illicit pattern | Block transaction, file STR with STRO |

---

## Design Decisions

**Why MCP?**
StableGuard exposes its compliance capabilities as MCP tools, which means any MCP-compatible client (Claude Desktop, Claude API, or any future AI agent) can call them with zero additional integration work. The same architecture powers MetaComp's AgentX product, which packages financial capabilities as MCP Skills for institutional AI agents.

**Why multi-signal?**
Single-vendor screening has a known false-clean rate of ~24.5% — meaning roughly 1 in 4 illicit wallets pass a single-source check. Multi-signal aggregation across Identity, Behavioral, and Network layers reduces this dramatically. In production, each layer would pull from commercial vendors (Chainalysis for Identity, Elliptic for Behavioral, TRM Labs for Network) — swapping them in is a configuration change, not an architectural one.

**Why stablecoin focus?**
Stablecoin-specific signals (USDT/USDC concentration, peg deviation, cross-chain flows) are the most compliance-relevant signals for institutions processing stablecoin payments. StableGuard surfaces these explicitly in both the behavioral analysis and the dedicated stablecoin exposure tool.

**Why pre-parsed OFAC data?**
The OFAC SDN XML is ~80MB. Parsing it at startup would add 10+ seconds to every server launch. The pre-parsed JSON (`data/ofac_sdn_eth.json`, 93 addresses) makes the Identity layer instant — no network call, no startup delay.

**Why OpenRouter over direct Anthropic API?**
Model flexibility — the same client code works with Claude, GPT-4o, or Gemini by changing one config value. Single API key for all models. The compliance analyst persona is model-agnostic; what matters is the system prompt quality, not the specific model.

---

## Future Extensions

With access to commercial APIs, the architecture extends cleanly:

- **Chainalysis KYT** → replaces the OFAC-only Identity layer with attribution labels, cluster analysis, and exposure to illicit categories
- **Elliptic Lens** → adds behavioral scoring from a dedicated AML model trained on illicit patterns
- **TRM Labs** → adds cross-chain tracing and bridge exposure analysis
- **FATF Travel Rule** → `generate_sar_narrative` extended to produce Travel Rule messages (IVMS101 format) for cross-border transfers
- **Real-time alerts** → MCP server extended with a streaming webhook that pushes alerts to a compliance dashboard when new transactions hit a monitored address

---

## Running Tests

```bash
uv run pytest
# 102 tests — models, sanctions, etherscan, coingecko, llm, risk engine, server
```
