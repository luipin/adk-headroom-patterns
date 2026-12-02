# Glossary: Headroom, Context Optimization & GCP Agent Architecture

A practical, plain-English reference of every key term across **Headroom (`headroom-ai==0.44.0`)**, LLM context engineering, and its integration with Google ADK / GCP.

---

## 1. Core Headroom Architecture

* **Headroom (`headroom-ai`)**: An open-source (Apache-2.0) context-optimization and token-compression engine (originally created by Tejas Chopra) that shrinks bloated LLM payloads—JSON arrays, logs, HTML, code, and chat history—before they hit the model. Runs as an in-process Python library (with a Rust core), an HTTP proxy, or MCP servers.
* **`headroom.compress()` & `CompressConfig`**: Headroom's high-level one-line Python API. Accepts OpenAI-style `messages` (`system`, `user`, `assistant`, `tool`) and routes them through the compression pipeline. `CompressConfig` controls behaviors like `compress_user_messages`, `protect_recent`, `frozen_message_count`, `kompress_model`, `target_ratio`, and `diagnostics`.
* **ContentRouter**: Headroom's type-aware dispatcher. It inspects incoming message blocks automatically (no manual annotations required) and routes JSON arrays to `SmartCrusher`, logs to `LogCompressor`, code to `CodeAwareCompressor`, HTML to `HTMLExtractor`, and prose to `Kompress`.
* **Fail-Open Design**: A reliability guarantee where any transform error, timeout, or missing optional dependency (e.g., missing `tree-sitter`) safely returns the raw, uncompressed content unchanged so an LLM request is never blocked or corrupted.
* **`densify()` / `mode="agent"` (`verify_lossless`)**: A strict lossless regime in `CompressConfig` that disables CCR row removal and ML text compression, round-trip verifying every compressed message and reverting to raw text if exact round-tripping cannot be proven.

---

## 2. Headroom Compressors & Transforms

* **SmartCrusher (`SmartCrusherConfig`)**: Headroom's signature compressor for JSON arrays and structured API/database responses. Operates in two gears controlled by `SmartCrusherConfig`:
  * **Lossless Tabular Compaction (Gear 1 — Default)**: Triggered whenever tabular formatting saves ≥ `lossless_min_savings_ratio` (default `0.15`). Hoists repeated JSON keys into a single CSV-like header (`[250]{col1:type,...}`) while keeping **all rows**. Saves ~50% in BPE tokenizers, with zero dropped rows.
  * **Lossy Statistical Crushing (Gear 2 — Tuned)**: Triggered by raising `lossless_min_savings_ratio` (e.g., `0.99`) and setting `max_items_after_crush` + `factor_out_constants=True`. Drops routine middle rows while keeping head/tail items and **statistical outliers** (errors, latency spikes, rare field values), achieving **82%–97% token reduction**.
* **Kompress (`KompressCompressor` / `kompress-v2-base`)**: Headroom's optional local ML text compressor (ModernBERT-based, auto-downloaded from HuggingFace `chopratejas/kompress-v2-base`). Targets unstructured prose and documentation without calling an external LLM API. Requires `pip install headroom-ai[ml]` and is disabled when `kompress_model="disabled"` or `HEADROOM_OFFLINE=1`.
* **LogCompressor (Rust Core)**: A Rust-backed (`crates/headroom-core`) compressor for CI/CD, build, and application logs. Uses a stack-trace state machine to omit repetitive `INFO`/`DEBUG` lines while preserving surrounding context lines and full **chained exceptions** (often achieving >90% reduction with ~98% root-cause diagnosis quality).
* **CodeAwareCompressor (`CodeCompressor`)**: An AST-based (Abstract Syntax Tree) compressor using `tree-sitter` (Python, JS, TS, Go, Rust, Java, C++) that trims boilerplate/function bodies while guaranteeing valid syntax and preserving imports, signatures, and error handlers. Requires `pip install headroom-ai[code]`; fails open (0% change) if `tree-sitter` is missing or code is too dense (**Pass-Through Safety Gate**).
* **HTMLExtractor**: Strips `<script>`, `<style>`, navigation bars, and footer chrome from raw HTML pages (e.g., scraped web pages or legacy portals) into clean markdown/text. Requires the `trafilatura` package.
* **CrossTurnDedup (`dedup_blocks`)**: Whole-conversation deduplication for multi-turn agents that repeatedly read the same files (`cat`, `grep`, `git diff`). Replaces verbatim repeated spans in *later* turns with compact backward pointers (e.g., `[↑80L same as msg 0: ...]`) while leaving *earlier* turns untouched.
* **Other Built-In Transforms (`0.44.0`)**: Headroom also includes `DiffCompressor` (git diffs), `ThinkingCompactor` (reasoning traces), `ConfigCompressor`, `SpreadsheetIngest`, and `ImageCompressor` (`headroom/image/`).

---

## 3. Reversible Compression (CCR) & Memory

* **CCR (Cache-Compress-Retrieve)**: Headroom's pattern for making lossy compression reversible. Before sending compressed data to the LLM, Headroom **Caches** the raw original, **Compresses** what enters the prompt, and lets the model **Retrieve** exact raw slices on demand if it needs an omitted detail.
* **CompressionStore / `CCRStore`**: The storage layer holding raw uncompressed payloads keyed by content hash. Defaults to local in-memory/disk storage; for multi-replica production deployments, Headroom ships native Redis support via **`HEADROOM_CCR_BACKEND=redis`** (use TLS `rediss://`, keyed by `HEADROOM_REDIS_KEY_PREFIX`, with a 5-second fail-open backoff).
* **Breadcrumb Hash (`_ccr_hash` / CCR Marker)**: A short deterministic hash (e.g., `072406210e7c`) injected alongside compressed output so the LLM knows an uncompressed original exists and can request it.
* **`headroom_retrieve()`**: The fallback tool exposed to the LLM to fetch exact raw slices (or keyword-filtered matches) from the CCR store using the breadcrumb hash.
* **Headroom CCR MCP Server (`headroom/ccr/mcp_server.py`)**: Started via `headroom mcp serve` (stdio or Streamable HTTP `:8788/mcp`). Exposes `headroom_compress`, `headroom_retrieve`, and `headroom_stats`—primarily used alongside `headroom proxy` or for on-demand compression.
* **Headroom Memory MCP Server (`headroom/memory/mcp_server.py`)**: A **separate** MCP server backed by SQLite or Qdrant that exposes `memory_search` and `memory_save` for persistent cross-agent/cross-session knowledge sharing.

---

## 4. Prompt Caching, Tokenization & Benchmarking

* **Context Snowball (ReAct Loop Amplification)**: Because LLMs are stateless, every turn re-sends the entire prior history. A 20K-token tool output in Turn 1 gets re-billed on Turns 2, 3, 4, and 5—multiplying single-turn bloat by 5×–15× across a session.
* **Prefix / KV-Cache (Implicit & Explicit Context Caching)**: LLM provider optimization (e.g., **90% discount** on Vertex AI Gemini implicit caching; 75–90% on Anthropic/OpenAI) that reuses precomputed attention state whenever the leading prefix of a prompt is **byte-identical** to a prior turn.
* **CacheAligner**: A **detector-only** Headroom transform (never mutates prompts) that scans system prompts for volatile values—UUIDs, ISO-8601 timestamps, JWTs, hex hashes—that silently bust provider prefix caches and emits warnings so engineers can move them out of the prefix.
* **Prefix-Monotonicity (`is_prefix_monotonic`, `frozen_message_count`)**: The invariant that compressing Turn $k+1$ must **never rewrite** Turns $0 \dots k$. Compressing tool outputs once at tool-return time (append-only) preserves prefix-monotonicity and keeps the 90% KV-cache discount intact.
* **Tokenizer — BPE (`tiktoken`) vs. SentencePiece (Gemini)**: The algorithm that splits text into integer token IDs. `tiktoken` (BPE) merges multi-digit numbers and penalizes repeated JSON keys (making lossless CSV look ~50% smaller); Gemini's **SentencePiece** splits numbers into **single digits** (`1 token per digit`), so timestamps and IPs remain expensive in lossless CSV unless routine rows are actually dropped.
* **Needle-in-a-Haystack Eval (Outlier vs. Routine Needle)**: An accuracy benchmark hiding specific facts inside large noisy payloads:
  * **Outlier Needle**: An anomalous record (e.g., `ERROR` / `503` / `5012ms`) that `SmartCrusher` keeps automatically (`CCR = 0`).
  * **Routine Needle**: A fact inside a statistically normal record (e.g., `INFO` / `200 OK` at index 175) that lossy `SmartCrusher` drops—testing whether the agent successfully self-heals via `headroom_retrieve()` (`CCR = 1`).

---

## 5. Security, Governance & Deployment Modes

* **`HEADROOM_BEACON` (`BEACON_DEFAULT_ON = True`)**: Headroom's anonymous, content-free session summary upload to Headroom Labs, which is **enabled by default (opt-out)** in `headroom-ai==0.44.0`. Disable with `HEADROOM_BEACON=off` or `HEADROOM_OFFLINE=1`.
* **`HEADROOM_OFFLINE=1`**: Headroom's master air-gap / no-egress switch (`headroom/offline.py`). Blocks the telemetry beacon, update checks, HuggingFace model downloads, and LiteLLM pricing refreshes while permitting operator-configured LLM traffic and loopback calls. Mandatory for regulated / VPC-SC enterprise deployments.
* **Headroom Proxy (`headroom proxy`)**: A FastAPI HTTP sidecar (`:8787`) that intercepts LLM API traffic in-flight with zero application code changes. In `0.44.0`, natively supports OpenAI, Anthropic, **Google AI Studio** (`/v1beta/models/...`), **native Vertex AI Gemini** (`/{api_version}/projects/.../publishers/google/models/...:generateContent`), and **Claude on Vertex AI (`rawPredict`)**. Runs as a sidecar on GKE or Cloud Run multi-container services (not on Vertex AI Agent Engine).
* **`HeadroomCallback` (`headroom.integrations.litellm_callback`)**: Headroom's official one-line LiteLLM integration (`litellm.callbacks = [HeadroomCallback()]`) for compressing multi-model traffic (e.g., ADK `LiteLlm`) without writing custom plugin glue.
* **Headroom-Wrapped MCP Gateway**: An architectural pattern where Headroom runs *inside* a custom MCP server wrapping an unchangeable legacy backend, enforcing tenant-scoped CCR (`tenant_id + hash`)—the primary way to use Headroom with GCP Managed Agents.

---

## 6. Related Google ADK & GCP Terms

* **ADK (Agent Development Kit) — `Agent`, `App`, `Runner`**: Google's open-source framework for building multi-turn agents. `Agent` defines model/instructions/tools; `App` bundles the agent with plugins or compaction; `Runner` executes turns and manages sessions/artifacts.
* **`BasePlugin` & `after_tool_callback` / `before_model_callback`**: ADK lifecycle hooks. Compressing inside `after_tool_callback` (once when a tool returns) is append-only and KV-cache safe, unlike mutating history in `before_model_callback`.
* **`EventsCompactionConfig`**: ADK's built-in periodic LLM summarizer (`compaction_interval`, `overlap_size`). Can lose exact IDs (forcing re-queries) and invalidate Gemini's 90% implicit prefix cache by rewriting earlier turns.
* **`ArtifactService` & `load_artifacts`**: ADK's native, zero-third-party-dependency mechanism for offloading large raw blobs out of conversation history and reloading them on demand.
* **Vertex AI Agent Engine (`AdkApp`)**: Google Cloud's fully managed runtime for deploying ADK agents (single-bundle Python runtime with `VertexAiSessionService`; no Kubernetes sidecar pods).
* **Managed Agents API & `gVisor` Sandbox (`env_id`)**: Config-driven managed agents where the **Antigravity planner harness** calls Gemini in Google's managed plane *outside* the isolated Linux (`gVisor`) sandbox (`bash`/Python/GCS/Skills, 7-day TTL).
* **Agent Registry, Agent Gateway, Agent Identity (SPIFFE), & Model Armor**: The Gemini Enterprise Agent Platform governance plane—**Agent Registry** catalogs approved agents/MCP servers, **Agent Identity** provides cryptographic mTLS/DPoP identity, **Agent Gateway** enforces default-deny IAM & token policies, and **Model Armor** scans raw prompts/tool outputs for prompt injection and DLP.
