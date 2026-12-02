# POC 01: Mode 1A — ADK `BasePlugin` + SmartCrusher + Sliced CCR

> **Recommended Production Pattern for Native Google ADK + Vertex AI Gemini.**

This POC demonstrates how to integrate **Headroom** directly into Google ADK's tool execution boundary using an ADK `BasePlugin` (`after_tool_callback`). It runs **in-process** with zero proxy hops, zero LiteLLM overhead, and works natively with **Vertex AI Gemini** (`GOOGLE_GENAI_USE_VERTEXAI=TRUE`) and **Gemini Developer API** (`GEMINI_API_KEY`).

---

## Architecture & Request Flow

```mermaid
sequenceDiagram
    autonumber
    participant U as User
    participant R as ADK Runner
    participant P as HeadroomToolPlugin<br/>(after_tool_callback)
    participant T as GKE Tool<br/>(180 Pods JSON)
    participant S as CompressionStore<br/>(CCR Hash Map)
    participant M as Gemini LLM

    U->>R: "Diagnose failing pods in prod-checkout"
    R->>M: Turn 1 (System Prompt + Tools + User Query)
    M-->>R: functionCall: get_gke_pod_metrics("prod-checkout")
    R->>T: Execute tool
    T-->>R: 180-pod JSON (~17,012 tokens; pod #097 OOMKilled)
    R->>P: after_tool_callback(tool_response)
    P->>P: SmartCrusher Gear 2<br/>(Anomalies + Constants + Sampling)
    P->>S: store(original_json) -> hash
    P-->>R: Compressed JSON (~694 tokens, 95.9% saved!) + _ccr_hash
    R->>M: Turn 2 (Compressed tool response — OOMKilled preserved!)
    M-->>R: Diagnosis: pod #097 is OOMKilled!
    U->>R: "What image_sha is routine pod checkout-worker-042 running?"
    R->>M: Turn 3 (Follow-up question on omitted routine pod)
    M-->>R: functionCall: headroom_retrieve(hash, search_term="checkout-worker-042")
    R->>S: Sliced CCR lookup (paginated / filtered)
    S-->>R: Exact single row for checkout-worker-042 (sha-routine-042)
    R->>M: Turn 4 (Exact slice — no full blob re-injection!)
    M-->>U: "checkout-worker-042 is running sha-routine-042."
```

---

## Why This Pattern Works So Well

1. **Tool-Edge Interception (`BasePlugin.after_tool_callback`)**: Instead of letting a 17k-token tool output enter the ADK `Session` and snowball across every future turn, the plugin intercepts it *once* when the tool returns. Every subsequent turn in the session automatically stays small and **prefix-monotonic** (zero KV-cache invalidation!).
2. **Gear 1 vs. Gear 2 SmartCrusher**:
   - **Gear 1 (Lossless CSV, Default)**: Flattens JSON keys into tabular CSV (~50% savings). Good when every single row must remain visible.
   - **Gear 2 (Lossy + Constant Factoring + CCR)**: Opt-in by setting `lossless_min_savings_ratio=0.99`, `max_items_after_crush=10`, and `factor_out_constants=True`. Preserves statistical outliers (`OOMKilled`, `CrashLoopBackOff`, high restart counts) via Headroom's K-Means / anomaly scorer while storing the full raw JSON in `CompressionStore`.
3. **Sliced CCR (`headroom_retrieve`)**: Never dump the entire raw blob back into the LLM context! The `headroom_retrieve` tool supports `search_term`, `start_index`, and `limit` (capped at 50 rows) so the model fetches only the exact needle it needs.
4. **Loop Prevention**: `HeadroomToolPlugin` explicitly skips re-compressing `headroom_retrieve` via `excluded_tools={"headroom_retrieve"}`.

---

## File Walkthrough

| File | Role |
|---|---|
| [`app/headroom_plugin.py`](app/headroom_plugin.py) | Reusable ADK `BasePlugin` implementing `after_tool_callback` with `SmartCrusher` + `CompressionStore` + telemetry (`stats`). |
| [`app/tools.py`](app/tools.py) | `get_gke_pod_metrics` (deterministic 180-pod telemetry) and `headroom_retrieve` (sliced/paginated CCR retrieval tool). |
| [`app/agent.py`](app/agent.py) | Defines `root_agent` (for `adk web`) and `build_runner(...)` wiring `HeadroomToolPlugin` into ADK `Runner`. |
| [`demo.py`](demo.py) | 1-command offline 3-way benchmark comparing **Raw Baseline** vs. **Gear 1 Lossless CSV** vs. **Gear 2 Lossy + CCR** using a deterministic mock `BaseLlm`. |
| [`tests/test_poc01.py`](tests/test_poc01.py) | Automated offline `pytest` suite verifying >85% token reduction, outlier preservation, and CCR recovery. |

---

## Verified Offline Benchmark Results

Output from `uv run python pocs/poc01-adk-plugin-smartcrusher-ccr/demo.py` (`headroom-ai==0.45.0`, `google-adk==2.15.1`):

| Strategy | Tool Tokens (Turn 1) | Savings vs. Raw | Buried `OOMKilled` Kept (Turn 1) | Routine Pod `#042` Recovered (CCR) |
|---|---:|---:|:---:|:---:|
| **1. Raw Baseline (No Headroom)** | `17,012` | `0.0%` | Yes | N/A |
| **2. Gear 1 (Lossless CSV Default)** | `8,492` | `50.1%` | Yes | N/A |
| **3. Gear 2 (Lossy + Constants + CCR)** | **`694`** | **`95.9%`** | **Yes** | **Yes** (`sha-routine-042`) |

---

## How to Run

### 1. Offline 3-Way Benchmark (Zero API Keys Required)

From the repository root:

```bash
uv run python pocs/poc01-adk-plugin-smartcrusher-ccr/demo.py
```

### 2. Run Automated Tests

```bash
uv run pytest pocs/poc01-adk-plugin-smartcrusher-ccr/tests/test_poc01.py -v
```

### 3. Interactive Live Run with `adk web` (Vertex AI or Gemini API)

Configure `.env` (see [`.env.example`](../../.env.example)), then run:

```bash
export HEADROOM_OFFLINE=1
cd pocs/poc01-adk-plugin-smartcrusher-ccr
uv run adk web .
```

Try asking:
1. *"Check pod health in `prod-checkout` and identify any crashing pods."*
2. *"What `image_sha` is `checkout-worker-042` running?"* (triggers `headroom_retrieve` automatically!)

---

## Production Checklist

- **Always set `HEADROOM_OFFLINE=1` & `HEADROOM_BEACON=off`** in regulated/enterprise environments to disable Headroom's outbound telemetry beacon and remote downloads.
- **Scale `CompressionStore` out-of-process**: The default `CompressionStore()` is in-memory per container. For multi-replica Cloud Run or GKE deployments, back CCR with Redis / Memorystore / GCS Artifacts keyed by `(tenant_id, session_id, content_hash)` (see [POC 04](../poc04-adk-mcp-gateway/README.md)).
- **Further Reading**: [`docs/03-headroom-in-adk-patterns.md`](../../docs/03-headroom-in-adk-patterns.md) and [`docs/04-adk-plugins-and-callbacks.md`](../../docs/04-adk-plugins-and-callbacks.md).
