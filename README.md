# ADK + Headroom Integration Patterns

[![Live Interactive Explainer](https://img.shields.io/badge/Interactive_Demo-Context_Snowball_Lab-4f46e5?style=for-the-badge)](https://luipin.github.io/adk-headroom-patterns/01-context-snowball.html)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12+-0d9488?style=for-the-badge&logo=python&logoColor=white)](pyproject.toml)
[![Offline Verified](https://img.shields.io/badge/Tests-100%25_Offline_Verified-10b981?style=for-the-badge)](#quickstart-2-minutes-zero-api-keys)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-334155?style=for-the-badge)](LICENSE)

**Reference architectures, slide decks, interactive visuals, and 5 runnable Python POCs for taming the LLM Context Snowball in [Google ADK](https://github.com/google/adk-python) using [Headroom](https://github.com/chopratejas/headroom).**

> Every POC runs **100% offline with zero API keys required** (`uv run pytest -v` or `uv run python pocs/.../demo.py`) using deterministic enterprise fixtures and mock LLMs/upstreams — and switches cleanly to **Vertex AI Gemini**, **Gemini Developer API**, or **OpenAI/Anthropic** when you add credentials.

---

## Why This Repo Exists

**LLMs are stateless.** On every turn of a multi-turn tool-calling agent, your app re-ships the *entire* conversation history — including every raw 180-pod JSON blob, build log, HTML page, and repeated file read from earlier turns. One noisy tool call doesn't cost you once; it gets **re-billed on every subsequent turn** ($O(N^2)$ quadratic growth), quietly turning ~57k tokens of unique data into **~288k billed tokens** across an 8-call agent loop.

![Taming the Agent Context Snowball in Google ADK — Problem vs. Verified Headroom + ADK Results](docs/assets/context-snowball-hero.png)

### Watch the Context Snowball Happen Live

Click the animation below to launch the **[Interactive Context Snowball Lab](https://luipin.github.io/adk-headroom-patterns/01-context-snowball.html)** in your browser — step through API calls, inspect raw JSON wire payloads, and test quadratic cost math with your own turn counts and pricing:

<p align="center">
  <a href="https://luipin.github.io/adk-headroom-patterns/01-context-snowball.html">
    <img src="docs/assets/context-snowball-demo.gif" alt="Interactive Context Snowball Lab Preview — Click to launch live demo" width="880" />
  </a>
  <br />
  <em><sub>Preview of <a href="https://luipin.github.io/adk-headroom-patterns/01-context-snowball.html">The Context Snowball Lab</a> — click to interact live on GitHub Pages.</sub></em>
</p>

This repository gives AI architects and engineers the full end-to-end toolkit:
1. **Architecture Slide Decks (`docs/slides/`)** — two concise, GitHub-viewable PDF presentations covering Headroom fundamentals and ADK integration patterns.
2. **Foundational Learning Guides (`docs/`)** — from the [live interactive Context Snowball visual](https://luipin.github.io/adk-headroom-patterns/01-context-snowball.html) to Headroom's internals, ADK Plugin hooks, and ADK's native Artifacts system.
3. **5 Production-Shaped Python POCs (`pocs/`)** — side-by-side implementations of every viable integration pattern between Google ADK and Headroom, complete with verified token-savings benchmarks, security guardrails, GKE/Cloud Run sidecar manifests, and automated tests.

---

## Quickstart (2 Minutes, Zero API Keys)

Requires Python `3.12+` and [`uv`](https://docs.astral.sh/uv/).

```bash
# 1. Install all dependencies into a local virtualenv
uv sync

# 2. Run the full offline test suite across all 5 POCs
uv run pytest -v

# 3. Run any individual POC demo offline (zero API keys needed!)
uv run python pocs/poc01-adk-plugin-smartcrusher-ccr/demo.py
uv run python pocs/poc02-adk-plugin-logs-html-dedup/demo.py
uv run python pocs/poc03-adk-proxy-sidecar/demo.py
uv run python pocs/poc04-adk-mcp-gateway/demo.py
uv run python pocs/poc05-adk-litellm-callback/demo.py
```

---

## Architecture Decision Matrix (Which POC Should I Use?)

| POC | Pattern | Where Headroom Runs | Native Vertex AI Gemini? | Verified Savings | Best Used When... |
|---|---|---|---|---:|---|
| **[POC 01](pocs/poc01-adk-plugin-smartcrusher-ccr/README.md)** | **Mode 1A**: ADK `BasePlugin` + SmartCrusher + Sliced CCR | In-process (`after_tool_callback`) | **Yes (Full Native)** | **95.9%** (Gear 2) / **50.1%** (Gear 1) | **Default production choice** for native ADK + Vertex AI Gemini tool-calling agents. |
| **[POC 02](pocs/poc02-adk-plugin-logs-html-dedup/README.md)** | **Mode 1A + 1B**: Logs, HTML, CacheAligner & Prefix-Monotonic Dedup | In-process (`after_tool` + `before_model`) | **Yes (Full Native)** | **93.6%** logs / **97.0%** HTML / **98.5%** dedup | Agents ingesting CI/CD logs, HTML pages, or repeatedly reading files across turns without busting KV caches. |
| **[POC 03](pocs/poc03-adk-proxy-sidecar/README.md)** | **Mode 2A & 2B**: HTTP Proxy Sidecar (`:8787`) | Out-of-process Sidecar (GKE / Cloud Run / Docker) | **Mode 2A: Text turns only\***; Mode 2B: via `LiteLlm` | **55.4%** wire bytes (Mode 2B `/v1/chat/completions`) | Platform teams deploying centralized/sidecar compression across polyglot or multi-model (`LiteLlm`) workloads. |
| **[POC 04](pocs/poc04-adk-mcp-gateway/README.md)** | **Mode 3B**: Headroom-Wrapped MCP Gateway + Tenant-Scoped CCR | Tool-edge Streamable HTTP MCP Server | **Yes (Zero Headroom in ADK!)** | **94.5%** + strict tenant isolation | Shared legacy backends (ERP/CMDB/inventory) consumed by ADK + other MCP clients. |
| **[POC 05](pocs/poc05-adk-litellm-callback/README.md)** | **Mode 1C**: ADK `LiteLlm` + Official 3-Line `HeadroomCallback` | In-process (`LiteLLM` pre-call hook) | No (uses `LiteLlm` wrapper) | **48.2%** (Gear 1 default) | Existing ADK agents already using `LiteLlm` for OpenAI, Claude, or Bedrock. |

> **\*Empirical Finding (`headroom-ai==0.45.0`):** In [POC 03](pocs/poc03-adk-proxy-sidecar/README.md), we verified against a live `headroom proxy` that native ADK `Gemini(base_url="http://127.0.0.1:8787")` works cleanly on Vertex AI (`v1beta1`) and AI Studio (`v1beta`) with zero LiteLLM — **however**, `headroom/proxy/handlers/gemini.py` currently places non-text Gemini parts (including `functionResponse`) into `preserved_indices` verbatim. For native Gemini tool-calling agents, prefer **[POC 01](pocs/poc01-adk-plugin-smartcrusher-ccr/README.md)** (`BasePlugin.after_tool_callback`).

---

## Slide Decks (`docs/slides/`)

View directly inside GitHub's built-in PDF viewer (no downloads needed):

1. **[01 — Headroom Fundamentals: Taming the Context Snowball (PDF, 14 slides)](docs/slides/01-headroom-fundamentals.pdf)**
   Visual introduction to the Context Snowball problem, SmartCrusher Gear 1 & 2, statistical outlier preservation, CCR, multi-modal transforms, and glossary appendix.
2. **[02 — Headroom in Google ADK: Integration Patterns for AI Architects (PDF, 13 slides)](docs/slides/02-headroom-in-adk-patterns.pdf)**
   Sequence diagrams, minimal code snippets, Mode 1/2/3 comparison, GCP runtime guidance (Agent Engine, Cloud Run, GKE), and teaser on native ADK context management alternatives.

---

## Learning Guides (`docs/`)

Read in order for a complete end-to-end curriculum:

1. **[01 — The Context Snowball (Live Interactive Explainer)](https://luipin.github.io/adk-headroom-patterns/01-context-snowball.html)** ([source](docs/01-context-snowball.html))
   Interactive animated walkthrough of stateless LLM API calls, turn-by-turn context anatomy, and $O(N^2)$ quadratic cost growth.
2. **[02 — Headroom Fundamentals](docs/02-headroom-fundamentals.md)**
   How Headroom works under the hood: SmartCrusher Gear 1 (lossless CSV) vs. Gear 2 (statistical outlier preservation + constant factoring), Rust `LogCompressor`, `HTMLExtractor`, `CacheAligner`, CCR, and enterprise air-gap controls.
3. **[03 — Headroom in Google ADK: Integration Patterns](docs/03-headroom-in-adk-patterns.md)**
   Deep architectural comparison of Mode 1 (In-Process SDK/Plugin), Mode 2 (HTTP Proxy Sidecar on GKE/Cloud Run), and Mode 3 (MCP Tool-Edge Gateway), with sequence diagrams and KV-cache prefix rules.
4. **[04 — ADK Plugins & Callbacks Reference](docs/04-adk-plugins-and-callbacks.md)**
   Hands-on reference for ADK's `BasePlugin` vs. Agent-level callbacks, hook execution order (`before_tool` -> `after_tool` -> `before_model` -> `after_model`), and short-circuiting semantics.
5. **[05 — Native ADK Artifacts Learning Guide](docs/05-adk-artifacts-guide.md)**
   How ADK's built-in `ArtifactService` (`save_artifact`, `load_artifact`, `GcsArtifactService`) provides an alternative, framework-native way to keep heavy payloads out of LLM context.
6. **[06 — Technical Glossary](docs/06-glossary.md)**
   Quick reference for Context Snowball, SmartCrusher, CCR, Prefix Monotonicity, Implicit Context Caching, `BasePlugin`, and Streamable HTTP MCP.

---

## Verified Benchmark Summary

All numbers below were measured locally with `google-adk==2.15.1`, `headroom-ai==0.45.0`, `litellm==1.111.0`, and `mcp==2.3.0`:

| POC | Workload | Before | After | Reduction | Fidelity Verification |
|---|---|---:|---:|---:|---|
| **POC 01** | 180 GKE Pods JSON (Gear 1 CSV) | `17,012` tok | `8,492` tok | `50.1%` | All 180 pods lossless |
| **POC 01** | 180 GKE Pods JSON (Gear 2 + CCR) | `17,012` tok | **`694` tok** | **`95.9%`** | `OOMKilled` kept Turn 1; routine `#042` recovered via CCR |
| **POC 02** | CI/CD Build Log (Rust `LogCompressor`) | `18,840` chars | `1,197` chars | **`93.6%`** | Both sides of chained traceback preserved |
| **POC 02** | Legacy HTML Portal (`HTMLExtractor`) | `9,905` chars | `299` chars | **`97.0%`** | `INC-2026-409` & `OPS-8841` preserved |
| **POC 02** | Repeated File Read (Turn 2 Dedup) | `5,014` chars | `75` chars | **`98.5%`** | Turn 0 byte-identical (`True` — KV cache intact) |
| **POC 03** | Live Sidecar Proxy (`/v1/chat/completions`) | `76,328` B | `34,053` B | **`55.4%`** | `24,587 -> 12,749` tok; `OOMKilled` preserved |
| **POC 04** | MCP Gateway (150 Inventory Rows) | `7,163` tok | **`394` tok** | **`94.5%`** | `DISK_QUOTA_EXCEEDED` kept; cross-tenant blocked (`PERMISSION_DENIED`) |
| **POC 05** | `LiteLlm` + `HeadroomCallback` | `24,539` tok | `12,701` tok | **`48.2%`** | `OOMKilled` preserved via 3-line setup |

---

## Enterprise Security & Air-Gap Defaults

All demos, tests, deploy manifests, and [`.env.example`](.env.example) default to:

```bash
HEADROOM_OFFLINE=1
HEADROOM_BEACON=off
```

This disables Headroom's outbound telemetry beacons, update checks, and remote model/tokenizer downloads so payloads stay strictly inside your VPC / runtime boundary.

---

## Repository Structure

```text
adk-headroom-patterns/
├── README.md                                  # You are here
├── LICENSE                                    # Apache-2.0
├── pyproject.toml                             # uv-managed Python 3.12+ dependencies & pytest config
├── .env.example                               # Safe template (HEADROOM_OFFLINE=1 + Vertex/AI Studio/OpenAI vars)
├── docs/
│   ├── assets/
│   │   ├── context-snowball-hero.png          # Landing hero visual (Problem vs. Verified Results)
│   │   └── context-snowball-demo.gif          # Looping preview of the Context Snowball Lab
│   ├── slides/
│   │   ├── 01-headroom-fundamentals.pdf       # Slide deck: Context Snowball & Headroom fundamentals (14 slides)
│   │   └── 02-headroom-in-adk-patterns.pdf    # Slide deck: ADK + Headroom integration patterns (13 slides)
│   ├── 01-context-snowball.html               # Interactive visual explainer
│   ├── 02-headroom-fundamentals.md
│   ├── 03-headroom-in-adk-patterns.md
│   ├── 04-adk-plugins-and-callbacks.md
│   ├── 05-adk-artifacts-guide.md
│   └── 06-glossary.md
├── shared/
│   ├── mock_data/enterprise_fixtures.py       # Deterministic pods, logs, HTML, code, & tenant inventory fixtures
│   └── poc_loader.py                          # Isolated module loader for cross-POC pytest runs
└── pocs/
    ├── poc01-adk-plugin-smartcrusher-ccr/     # Mode 1A: BasePlugin + Gear 1/2 + Sliced CCR
    ├── poc02-adk-plugin-logs-html-dedup/      # Mode 1A+1B: Logs, HTML, CacheAligner, Prefix-Monotonic Dedup
    ├── poc03-adk-proxy-sidecar/               # Mode 2A/2B: HTTP Proxy Sidecar + Docker/GKE/Cloud Run YAML
    ├── poc04-adk-mcp-gateway/                 # Mode 3B: Streamable HTTP MCP Server + Tenant-Scoped CCR
    └── poc05-adk-litellm-callback/            # Mode 1C: ADK LiteLlm + Official 3-Line HeadroomCallback
```

---

## License

Apache License 2.0 — see [`LICENSE`](LICENSE).
