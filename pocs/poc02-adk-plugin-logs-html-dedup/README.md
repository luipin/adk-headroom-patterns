# POC 02: Mode 1A + 1B — Multi-Modal Plugins (`LogCompressor`, `HTMLExtractor`, `CacheAligner`, Cross-Turn Dedup)

Real-world agents don't only consume structured JSON arrays — they ingest **CI/CD build logs**, **HTML runbooks/portals**, **dynamic system prompts**, and **repeated file reads across turns**.

This POC demonstrates how to stack **three focused ADK `BasePlugin`s** without breaking the LLM provider's prompt KV-cache prefix.

---

## Architecture & Hook Placement

```mermaid
flowchart LR
    subgraph ToolEdge["Mode 1A: after_tool_callback (Tool Edge)"]
        T1["fetch_ci_build_log<br/>(18.8 KB log)"] --> LC["Rust LogCompressor<br/>(93.6% saved)"]
        T2["fetch_legacy_portal_html<br/>(9.9 KB HTML)"] --> HE["HTMLExtractor<br/>(trafilatura, 97.0% saved)"]
        T3["read_service_file<br/>(5.0 KB Python, Turn 2)"] --> DD["Prefix-Monotonic<br/>CrossTurnDedup<br/>(98.5% saved, Turn 0 untouched!)"]
    end

    subgraph ModelEdge["Mode 1B: before_model_callback (Model Edge)"]
        SYS["System Instruction<br/>(contains ISO-8601 + UUID)"] --> CA["CacheAlignerAuditPlugin<br/>(Read-only lint warning)"]
    end

    ToolEdge --> SES["ADK Session<br/>(Prefix-Monotonic History)"]
    ModelEdge --> LLM["Gemini LLM<br/>(Max KV Cache Hit Rate)"]
    SES --> LLM
```

---

## The 4 Techniques Demonstrated

### 1. Rust `LogCompressor` (`UnstructuredToolPlugin`)
- Uses `headroom_core.compress_log` (compiled Rust engine, sub-millisecond).
- Collapses repetitive `INFO` / `DEBUG` / download-progress lines while **preserving both sides of chained Python tracebacks** (`TimeoutError: pg-primary-01` **and** `ERR_UPSTREAM_504_GATEWAY`).

### 2. `HTMLExtractor` (`UnstructuredToolPlugin`)
- Wraps `headroom.transforms.html_extractor.HTMLExtractor` (backed by `trafilatura`).
- Strips `<nav>`, `<script>`, `<style>`, sidebars, and cookie banners while retaining the exact incident postmortem content (`INC-2026-409`, `OPS-8841`).

### 3. `CacheAlignerAuditPlugin` (`before_model_callback`)
- Wraps `headroom.transforms.cache_aligner.CacheAligner` in **read-only lint mode**.
- Scans `llm_request.config.system_instruction` for volatile prefix-busting tokens (ISO-8601 timestamps, UUIDs) that destroy Vertex AI Implicit Context Caching, emitting actionable diagnostics without mutating your prompt unexpectedly.

### 4. Prefix-Monotonic `CrossTurnDedupPlugin` (`after_tool_callback`)
- **The KV-Cache Golden Rule**: *Never mutate earlier turns already sent to the LLM!*
- Tracks SHA-256 hashes of tool outputs per `session.id`. When the agent re-reads the exact same 5 KB `checkout_service.py` file on Turn 2, Turn 0 stays **byte-for-byte identical** (preserving cached prefix tokens!), while only the **new** Turn 2 tool response is replaced with a 75-char back-reference pointer.

---

## File Walkthrough

| File | Role |
|---|---|
| [`app/plugins.py`](app/plugins.py) | `UnstructuredToolPlugin` (Rust `LogCompressor` + `HTMLExtractor`), `CacheAlignerAuditPlugin` (`before_model_callback`), and `CrossTurnDedupPlugin` (prefix-monotonic SHA-256 dedup). |
| [`app/tools.py`](app/tools.py) | `fetch_ci_build_log`, `fetch_legacy_portal_html`, and `read_service_file` backed by deterministic shared fixtures. |
| [`app/agent.py`](app/agent.py) | Wires all 3 plugins into ADK `Runner` with an intentionally volatile system prompt so `CacheAlignerAuditPlugin` fires in the demo. |
| [`demo.py`](demo.py) | Offline 4-tool scripted runner printing exact char savings, traceback checks, cache lint warnings, and Turn 0 byte-identity verification. |
| [`tests/test_poc02.py`](tests/test_poc02.py) | Automated offline `pytest` suite asserting all 4 transforms & prefix monotonicity. |

---

## Verified Offline Benchmark Results

Output from `uv run python pocs/poc02-adk-plugin-logs-html-dedup/demo.py` (`headroom-ai==0.45.0`, `google-adk==2.15.1`):

| Transform | Payload Type | Before (chars) | After (chars) | Savings | Fidelity / Safety Check |
|---|---|---:|---:|---:|---|
| **Rust `LogCompressor`** | CI/CD build log | `18,840` | `1,197` | **`93.6%`** | Both sides of chained traceback preserved |
| **`HTMLExtractor`** | Legacy HTML portal | `9,905` | `299` | **`97.0%`** | `INC-2026-409` & `OPS-8841` preserved |
| **`CacheAligner`** | System instruction | Audit only | Audit only | N/A | Flagged `iso8601=1`, `uuid=1` |
| **`CrossTurnDedup`** | Repeated file read (Turn 2) | `5,014` | `75` | **`98.5%`** | Turn 0 byte-identical = **`True`** |

---

## How to Run

### 1. Offline Demo (Zero API Keys Required)

```bash
uv run python pocs/poc02-adk-plugin-logs-html-dedup/demo.py
```

### 2. Automated Tests

```bash
uv run pytest pocs/poc02-adk-plugin-logs-html-dedup/tests/test_poc02.py -v
```

### 3. Live Run with `adk web`

```bash
export HEADROOM_OFFLINE=1
cd pocs/poc02-adk-plugin-logs-html-dedup
uv run adk web .
```
