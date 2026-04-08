# StableGuard — Working Reference

## Purpose

Interview demo for MetaComp AI Engineer role. Demonstrates ability to build production-quality AI tooling aligned with MetaComp's actual product architecture.

See `PLAN.md` for the step-by-step build guide.

## Tech Stack

- **Python 3.10+** with `uv` for package management
- **FastMCP** — MCP server framework (mirrors MetaComp's AgentX layer)
- **httpx** — async HTTP for all external API calls
- **pydantic** — structured data models for all inputs/outputs
- **python-dotenv** — env var management for API keys

## Architecture Principles

### Mirror AgentX + VisionX
- The MCP server (`server.py`) is the AgentX layer — packages compliance capabilities as tools callable by AI agents
- The risk engine (`risk_engine.py`) is the VisionX layer — multi-signal aggregation across Identity, Behavioral, and Network layers
- Make these parallels visible in docstrings and comments

### Three-Layer Risk Model
Every risk assessment runs three layers (mirrors VisionX's multi-vendor approach):
1. **Identity** — OFAC SDN sanctions screening
2. **Behavioral** — On-chain transaction patterns via Etherscan
3. **Network** — Counterparty and protocol interaction risk

### Compliance-Aware Naming
Use real AML/CFT terminology throughout: CDD, EDD, STR, KYT, KYA, MAS Notice PSN02. System prompts should read like they were written by someone at a MAS-licensed institution, not a generic AI engineer.

### Stablecoin Focus
Highlight stablecoin-specific signals (USDT/USDC exposure, peg deviations, cross-chain flows) — this is MetaComp's core business via StableX.

## File Map

```
src/stableguard/
├── server.py        # MCP tools (AgentX layer)
├── risk_engine.py   # Multi-signal aggregation (VisionX layer)
├── sanctions.py     # OFAC SDN screening
├── etherscan.py     # On-chain behavioral data
├── coingecko.py     # Stablecoin market context
├── llm.py           # OpenRouter LLM client
└── models.py        # Pydantic data models
data/
└── ofac_sdn_eth.json  # Pre-parsed sanctioned ETH addresses
```

## Key Design Decisions

- **stdio transport** — required for Claude Desktop integration
- **FastMCP** over raw MCP SDK — faster to build, same wire protocol
- **OpenRouter** over direct Anthropic API — model flexibility, single key
- **Pre-parsed OFAC data** — avoid 80MB XML download on every startup
- **Structured outputs** — all tool responses are Pydantic models serialized to JSON, not freeform strings

## Environment Variables

```
ETHERSCAN_API_KEY=
OPENROUTER_API_KEY=
```

Never commit `.env`. Use `.env.example` as the template.
