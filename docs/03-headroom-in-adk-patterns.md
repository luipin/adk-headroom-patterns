# Using Headroom in Google ADK Agents: Integration Patterns, `LiteLlm` Deep Dive & Selection Criteria

Building on **Section 9 of [Headroom Fundamentals](02-headroom-fundamentals.md)** (Headroom's 3 deployment modes: **Python Library**, **HTTP Proxy**, and **MCP Servers**), this guide explores how each mode maps into **Google's Agent Development Kit (ADK `2.15.0`)**, what actually works on **Vertex AI vs. AI Studio vs. Multi-Model**, and how **`LiteLlm` + `HeadroomCallback`** fits in.

> [!IMPORTANT]
> **Mandatory Enterprise Safety Setting:** In every pattern below, always set **`HEADROOM_OFFLINE=1`** (or `HEADROOM_BEACON=off`) in your environment to disable `headroom-ai==0.44.0`'s default-on opt-out telemetry beacon (`BEACON_DEFAULT_ON = True`).

---

## 1. Mapping Headroom's 3 Modes onto Google ADK

All three Headroom modes can be implemented in ADK, **but they do not behave identically across models and GCP runtimes**:

```mermaid
flowchart TD
    M["Headroom's 3 Modes\n(from Fundamentals Section 9)"]

    M --> M1["Mode 1: Python Library\n(In-Process)"]
    M --> M2["Mode 2: HTTP Proxy\n(headroom proxy :8787)"]
    M --> M3["Mode 3: MCP Servers\n(McpToolset)"]

    M1 --> P1A["Pattern 1A: BasePlugin\nafter_tool_callback\n(Best for Vertex AI Gemini)"]
    M1 --> P1B["Pattern 1B: BasePlugin\nbefore_model_callback\n(CrossTurnDedup / CacheAligner)"]
    M1 --> P1C["Pattern 1C: ADK LiteLlm\n+ Official HeadroomCallback\n(Easiest for Multi-Model)"]

    M2 --> P2A["Pattern 2A: Gemini(base_url=...)\nWorks for Native Vertex AI Gemini\nAND Google AI Studio (GKE / Cloud Run)"]
    M2 --> P2B["Pattern 2B: LiteLlm(api_base=...)\nWorks for OpenAI / Anthropic /\nLiteLLM Sidecars on GKE/Cloud Run"]

    M3 --> P3A["Pattern 3A: Built-In CCR MCP\n(:8788/mcp) + McpToolset"]
    M3 --> P3B["Pattern 3B: Custom Headroom\nMCP Gateway (Legacy Backends /\nManaged Agents)"]
    M3 --> P3C["Pattern 3C: Memory MCP\n(Cross-Agent Shared Memory)"]
```

---

## 2. Mode 1 in ADK: Python Library (In-Process `BasePlugin`)

Because ADK is a Python framework with first-class lifecycle hooks (`BasePlugin`), **Mode 1 is the cleanest and most controllable way to run Headroom with native Vertex AI Gemini**, and the **only in-process pattern that deploys cleanly to Vertex AI Agent Engine (`AdkApp`)**.

### Pattern 1A: `BasePlugin.after_tool_callback` (Recommended for Native Vertex AI Gemini)

Compressing inside `after_tool_callback` runs **once** right when a tool returns. Earlier conversation turns are **never mutated**, which keeps Vertex AI's **90% implicit prefix cache** warm across multi-turn ReAct loops.

```mermaid
sequenceDiagram
    participant R as ADK Runner (App)
    participant T as Noisy Enterprise Tool
    participant P as HeadroomPlugin (after_tool_callback)
    participant CCR as CCRStore (Session / Redis)
    participant G as Vertex AI Gemini (Native)

    R->>T: 1. Invoke tool (e.g., query_logs)
    T-->>R: 2. Raw 76KB JSON dict (250 rows)
    R->>P: 3. after_tool_callback(tool, tool_args, tool_context, result)
    P->>CCR: 4. Cache raw dict under (session_id, hash)
    P->>P: 5. Lossy SmartCrusher (ratio=0.99, constants=True) -> ~3KB
    P-->>R: 6. Return compressed dict + _ccr_hash (append-only!)
    R->>G: 7. Send native Vertex AI Gemini request (90% prefix cache intact)
    opt If Gemini needs a dropped routine row
        G-->>R: 8. function_call: headroom_retrieve(hash, start_index, limit)
        R->>CCR: 9. Return exact raw slice (never re-queries upstream tool)
    end
```

#### Complete ADK Code Example (Pattern 1A)

```python
import json, os
os.environ.setdefault("HEADROOM_OFFLINE", "1")
os.environ.setdefault("HEADROOM_BEACON", "off")

from typing import Any, Optional
from google.adk.agents import Agent
from google.adk.apps.app import App
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from headroom import SmartCrusher, SmartCrusherConfig
from headroom.cache.compression_store import CompressionStore
from headroom.tokenizers import get_tokenizer


class HeadroomToolPlugin(BasePlugin):
    """Append-only tool-output compressor using tuned lossy SmartCrusher + CCR."""

    def __init__(self, store: CompressionStore, model: str = "gemini-2.5-flash") -> None:
        super().__init__(name="headroom_tool_plugin")
        self.store = store
        self._tokenizer = get_tokenizer(model)
        self._crusher = SmartCrusher(
            SmartCrusherConfig(
                lossless_min_savings_ratio=0.99,  # Force row-dropping instead of 50% CSV
                max_items_after_crush=10,
                factor_out_constants=True,
                min_tokens_to_crush=200,
            )
        )

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        result: dict[str, Any],
    ) -> Optional[dict[str, Any]]:
        if tool.name == "headroom_retrieve":
            return None  # Recursion guard

        raw_json = json.dumps(result, default=str)
        if len(raw_json) < 1200:
            return None

        try:
            # Pass arguments="{}" to avoid the SmartCrusher constant-filter keyword trap!
            msgs = [
                {"role": "user", "content": f"Analyze {tool.name} output for anomalies"},
                {"role": "assistant", "content": None, "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": tool.name, "arguments": "{}"}}
                ]},
                {"role": "tool", "tool_call_id": "c1", "content": raw_json},
            ]
            res = self._crusher.apply(msgs, self._tokenizer)
            if res.tokens_before - res.tokens_after <= 0:
                return None

            compressed_str = res.messages[-1]["content"]
            content_hash = self.store.store(
                original=raw_json,
                compressed=compressed_str,
                tool_name=tool.name,
            )
            return {
                "_headroom_compressed": True,
                "_ccr_hash": content_hash,
                "_note": f"Compressed {res.tokens_before}->{res.tokens_after} tokens. "
                         f"Call headroom_retrieve(content_hash='{content_hash}') for omitted rows.",
                "data": compressed_str,
            }
        except Exception:
            return None  # Fail-open guarantee


# Wire into ADK App (works with `adk web`, `Runner`, and Vertex AI Agent Engine AdkApp!)
ccr_store = CompressionStore()

def headroom_retrieve(content_hash: str, start_index: int = 0, limit: int = 20) -> dict[str, Any]:
    """Retrieve exact omitted rows from the Headroom CCR store by _ccr_hash."""
    entry = ccr_store.retrieve(content_hash)
    if entry is None:
        return {"found": False, "error": f"Unknown hash: {content_hash}"}
    raw = json.loads(entry.original_content)
    # Slice primary list if present to avoid re-injecting 60KB at once
    for v in (raw.values() if isinstance(raw, dict) else []):
        if isinstance(v, list):
            return {"found": True, "total": len(v), "data": v[start_index : start_index + limit]}
    return {"found": True, "data": raw}

plugin = HeadroomToolPlugin(store=ccr_store)
root_agent = Agent(
    name="sre_agent",
    model="gemini-2.5-flash",
    instruction="Investigate logs. Use headroom_retrieve(_ccr_hash) if routine rows were omitted.",
    tools=[headroom_retrieve],  # + your noisy enterprise tools
)
app = App(name="sre_app", root_agent=root_agent, plugins=[plugin])
```

> [!TIP]
> **Critical ADK Wiring Detail:** Always export `app = App(..., plugins=[plugin])` for `adk web` / `adk run`—if you only export `root_agent`, the `BasePlugin` won't be registered and `headroom_retrieve` will query an empty store!

### Pattern 1B: `BasePlugin.before_model_callback` (Whole-History `CacheAligner` & `CrossTurnDedup`)

Use `before_model_callback` when you need **conversation-wide visibility**—for example, auditing the system prompt for volatile UUIDs/timestamps with `CacheAligner`, or folding repeated file reads across turns with **prefix-monotonic** `CrossTurnDedup`:

```python
from google.adk.agents.callback_context import CallbackContext
from google.adk.models import LlmRequest, LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from headroom import CacheAligner
from headroom.tokenizers import get_tokenizer
from headroom.transforms.cross_turn_dedup import DedupBlock, dedup_blocks


class PrefixSafeDedupPlugin(BasePlugin):
    """Audits system prompt stability and deduplicates ONLY the newest turn's repeated reads."""

    def __init__(self) -> None:
        super().__init__(name="prefix_safe_dedup_plugin")
        self._aligner = CacheAligner()
        self._tok = get_tokenizer("gemini-2.5-flash")

    async def before_model_callback(
        self, *, callback_context: CallbackContext, llm_request: LlmRequest
    ) -> Optional[LlmResponse]:
        # 1. Detector-only audit on system instruction (never mutates prefix!)
        if llm_request.config and llm_request.config.system_instruction:
            self._aligner.apply(
                [{"role": "system", "content": str(llm_request.config.system_instruction)}],
                self._tok,
            )

        # 2. Prefix-monotonic dedup across text parts (earlier turns stay byte-identical!)
        if llm_request.contents and len(llm_request.contents) >= 2:
            blocks = [
                DedupBlock(text=c.parts[0].text or "", turn=i)
                for i, c in enumerate(llm_request.contents)
                if c.parts and getattr(c.parts[0], "text", None)
            ]
            if len(blocks) >= 2:
                deduped, _ = dedup_blocks(blocks)
                # Only update the newest turn to guarantee prefix-cache stability
                last_idx = deduped[-1].turn
                llm_request.contents[last_idx].parts[0].text = deduped[-1].text
        return None
```

---

## 3. Mode 2 in ADK: HTTP Proxy Sidecar (`headroom proxy :8787`)

Can ADK use Headroom's transparent HTTP proxy without LiteLLM? **Yes—for BOTH Native Vertex AI Gemini AND Google AI Studio**, verified directly against the live FastAPI routes in `headroom-ai==0.44.0` and `google-adk==2.15.0`:

* **`headroom proxy` (`0.44.0`) natively exposes:**
  * **Vertex AI Gemini:** `POST /{api_version}/projects/{project}/locations/{location}/publishers/google/models/{model}:generateContent` (and `:streamGenerateContent` / `:countTokens`), routing into `proxy.handle_gemini_generate_content(...)` with full compression, CCR, and compressed-prefix replay (`#3394`).
  * **Google AI Studio:** `POST /v1beta/models/{model}:generateContent` (and `:streamGenerateContent` / `:countTokens`).
  * **Multi-Model:** OpenAI (`/v1/chat/completions`), Anthropic (`/v1/messages`), and Claude on Vertex (`:rawPredict`).

```mermaid
flowchart LR
    subgraph ADK["ADK Container (GKE Pod / Cloud Run Multi-Container)"]
        G_VTX["Path 2A (Vertex AI): Gemini(...,\nbase_url='http://127.0.0.1:8787')\n(GOOGLE_GENAI_USE_VERTEXAI=TRUE + ADC)"]
        G_AI["Path 2A (AI Studio): Gemini(...,\nbase_url='http://127.0.0.1:8787')\n(GEMINI_API_KEY)"]
        G_LL["Path 2B (Multi-Model): LiteLlm(...,\napi_base='http://127.0.0.1:8787/v1')\n(OpenAI / Anthropic / Claude-on-Vertex)"]
    end

    subgraph SIDE["Headroom Sidecar (:8787)"]
        PX["headroom proxy\n(HEADROOM_OFFLINE=1\nHEADROOM_CCR_BACKEND=redis)"]
    end

    G_VTX -->|"Supported\n/v1beta1/projects/.../publishers/google/models/..."| PX
    G_AI -->|"Supported\n/v1beta/models/..."| PX
    G_LL -->|"Supported\n/v1/chat/completions or /v1/messages"| PX

    PX --> UP["Vertex AI Gemini (Regional) / AI Studio /\nOpenAI / Anthropic / Claude-on-Vertex"]
```

### Code Example: Wiring ADK to a Local / Sidecar `headroom proxy`

**Step 1 — Start the Headroom sidecar (with air-gap safety & Redis CCR for multi-replica pods):**
```bash
HEADROOM_OFFLINE=1 \
HEADROOM_CCR_BACKEND=redis \
HEADROOM_REDIS_URL="rediss://:password@redis.internal:6379/0" \
headroom proxy --host 127.0.0.1 --port 8787
# Optional for Private Service Connect / custom endpoints: --vertex-api-url https://...
```

**Step 2A — Point ADK's native `Gemini` model (Vertex AI OR AI Studio, zero LiteLLM!) at the sidecar:**
```python
from google.adk.agents import Agent
from google.adk.models.google_llm import Gemini

# Works identically for BOTH:
# - Native Vertex AI (GOOGLE_GENAI_USE_VERTEXAI=TRUE + Workload Identity / ADC -> v1beta1)
# - Google AI Studio (GOOGLE_GENAI_USE_VERTEXAI=FALSE + GEMINI_API_KEY -> v1beta)
proxied_gemini = Gemini(
    model="gemini-2.5-flash",
    base_url="http://127.0.0.1:8787",
)

agent = Agent(
    name="proxied_gemini_agent",
    model=proxied_gemini,
    instruction="You are a helpful assistant.",
    tools=[...],
)
```

**Step 2B — Point ADK's `LiteLlm` model at the sidecar (OpenAI / Anthropic / multi-model):**
```python
from google.adk.agents import Agent
from google.adk.models.lite_llm import LiteLlm

agent = Agent(
    name="proxied_multimodel_agent",
    model=LiteLlm(
        model="openai/gpt-4o",
        api_base="http://127.0.0.1:8787/v1",
    ),
    instruction="You are a helpful assistant.",
    tools=[...],
)
```

* **GCP Runtime Restriction:** Pattern 2 works natively on **GKE** (best fit) and **Cloud Run** (multi-container sidecar + Redis CCR), but **cannot** run on **Vertex AI Agent Engine** (single-bundle Python runtime; no sidecar containers).
* **Empirical Finding (`headroom-ai==0.45.0`):** While Pattern 2A (`Gemini(base_url=...)`) routes Vertex AI (`v1beta1`) and AI Studio (`v1beta`) requests cleanly with `200 OK` and compresses text-only turns, `headroom/proxy/handlers/gemini.py` currently preserves non-text Gemini parts — including native `functionResponse` tool payloads — verbatim (`preserved_indices`). For native Gemini tool-calling agents, prefer **Pattern 1A (`BasePlugin.after_tool_callback`, see [POC 01](../pocs/poc01-adk-plugin-smartcrusher-ccr/README.md))** (verified **95.9%** reduction) or Pattern 2B (`/v1/chat/completions`, verified **55.4%** wire reduction in [POC 03](../pocs/poc03-adk-proxy-sidecar/README.md)).

---

## 4. Mode 3 in ADK: MCP Servers (`McpToolset`)

ADK connects natively to MCP servers via `McpToolset` (`StreamableHTTPConnectionParams` for remote HTTP servers or `StdioConnectionParams` for local subprocesses). There are **three distinct MCP topologies** with Headroom:

```mermaid
flowchart LR
    ADK["ADK Agent\n(McpToolset)"]

    ADK -->|"3A: Streamable HTTP\n(:8788/mcp)"| CCR_MCP["Built-In Headroom CCR MCP\n(headroom mcp serve)\n• headroom_compress\n• headroom_retrieve\n• headroom_stats"]
    ADK -->|"3B: Streamable HTTP\n(Cloud Run / GKE behind\nAgent Gateway)"| GW_MCP["Custom Headroom-Wrapped\nMCP Gateway\n• Compresses noisy legacy API\n• Tenant-scoped CCR (tenant_id+hash)"]
    ADK -->|"3C: stdio or HTTP"| MEM_MCP["Built-In Headroom Memory MCP\n(headroom.memory.mcp_server)\n• memory_search\n• memory_save (SQLite/Qdrant)"]

    GW_MCP --> LEG["Noisy Legacy Backend\n(BigQuery / Jira / ServiceNow)"]
```

### Code Example: Connecting ADK to Remote MCP (`3A`/`3B`) & Local Memory MCP (`3C`)

```python
from google.adk.agents import Agent
from google.adk.tools.mcp_tool import (
    McpToolset,
    StdioConnectionParams,
    StreamableHTTPConnectionParams,
)
from mcp import StdioServerParameters

# Pattern 3B: Remote Headroom-Wrapped MCP Gateway (Cloud Run / GKE / Agent Gateway)
gateway_toolset = McpToolset(
    connection_params=StreamableHTTPConnectionParams(
        url="https://headroom-mcp-gateway.internal/mcp",
        headers={"Authorization": "Bearer <oidc-token>"},
    )
)

# Pattern 3C: Local Headroom Memory MCP (shared with Claude Code / Codex / Gemini CLI)
memory_toolset = McpToolset(
    connection_params=StdioConnectionParams(
        server_params=StdioServerParameters(
            command="python",
            args=["-m", "headroom.memory.mcp_server", "--user", "sre-team"],
            env={"HEADROOM_OFFLINE": "1"},
        )
    )
)

agent = Agent(
    name="mcp_consumer_agent",
    model="gemini-2.5-flash",
    instruction=(
        "Query enterprise datasets via the MCP gateway. Call headroom_retrieve "
        "when omitted rows are needed, and save postmortem findings to memory."
    ),
    tools=[gateway_toolset, memory_toolset],
)
```

> [!NOTE]
> **Agent-Side vs. MCP-Side Trade-Off:** Remember that `McpToolset` (Mode 3) only compresses responses from *that* MCP server—it cannot run whole-conversation `CrossTurnDedup` or `CacheAligner`. Use Pattern 3B primarily when you want **one compressing gateway serving both ADK agents AND GCP Managed Agents** (Agent Designer / Managed Agents API) simultaneously.

---

## 5. Special Deep Dive: Understanding `LiteLlm` in ADK — Is It an Easy Headroom Integration Path?

Many engineers ask: *"Since Headroom has an official one-line LiteLLM callback (`HeadroomCallback`), should we just use `LiteLlm` in ADK instead of writing a custom `BasePlugin`?"*

To answer that accurately, let's look at **what `LiteLlm` actually does inside ADK (`google/adk/models/lite_llm.py`)**:

```mermaid
sequenceDiagram
    participant ADK as ADK Agent / Runner
    participant LL as ADK LiteLlm Wrapper (lite_llm.py)
    participant CB as HeadroomCallback (async_pre_call_hook)
    participant LTM as litellm.acompletion()
    participant API as Provider API (Claude / OpenAI / Vertex / vLLM)

    ADK->>LL: 1. ADK LlmRequest (Gemini-shaped Content/Parts)
    LL->>LL: 2. Translate LlmRequest -> OpenAI Chat Completions messages[]
    LL->>LTM: 3. Call litellm.acompletion(model, messages, tools)
    LTM->>CB: 4. Trigger HeadroomCallback.async_pre_call_hook()
    CB->>CB: 5. Run headroom.compress(messages) in-process!
    CB-->>LTM: 6. Return compressed messages[]
    LTM->>API: 7. Send provider-formatted HTTP request
    API-->>LTM: 8. Provider response + usage (cached_tokens normalized)
    LTM-->>LL: 9. LiteLLM ModelResponse
    LL-->>ADK: 10. Translate back -> ADK LlmResponse (cached_content_token_count)
```

### How Easy Is the Code? (Literally 3 Lines of Headroom Wiring)

```python
import os
os.environ.setdefault("HEADROOM_OFFLINE", "1")
os.environ.setdefault("HEADROOM_BEACON", "off")

import litellm
from google.adk.agents import Agent
from google.adk.models.lite_llm import LiteLlm
from headroom.integrations.litellm_callback import HeadroomCallback

# 1. Register Headroom's official callback once (zero custom ADK plugin glue!)
litellm.callbacks = [HeadroomCallback(min_tokens=200)]

# 2. Point ADK at ANY non-Gemini or multi-model provider via LiteLlm
claude_agent = Agent(
    name="claude_triage_agent",
    model=LiteLlm(model="vertex_ai/claude-sonnet-4-5"),  # or "openai/gpt-4o", "bedrock/..."
    instruction="Triage enterprise cloud inventory anomalies.",
    tools=[...],
)
```

*(What ADK's `LiteLlm` handles nicely for you: it automatically translates tools/messages, normalizes `cached_prompt_tokens` / `cache_creation_tokens` across OpenAI and Anthropic, and even injects Anthropic `cache_control_injection_points` when `ContextCacheConfig` is configured!)*

### When `LiteLlm` + `HeadroomCallback` IS a Great Shortcut vs. When to Avoid It

| Situation | Use `LiteLlm` + `HeadroomCallback`? | Why |
| :--- | :--- | :--- |
| **Multi-model ADK fleet** (Claude on Vertex, Anthropic, OpenAI, Bedrock, self-hosted vLLM) | **YES — Easiest Path!** | Zero custom plugin code; one callback covers every model provider; official Headroom support (including local or Headroom Cloud mode). |
| **Rapid prototyping / PoC** across providers | **YES** | 3 lines of setup; avoids writing a custom `BasePlugin` + `CCRStore` before validating savings. |
| **Pure-Gemini ADK Agent on Vertex AI** | **NO — Use Native `Gemini` + `BasePlugin` (Pattern 1A)** | See the 3 technical reasons below! |

#### Why You Should NOT Switch a Pure-Gemini ADK Agent to `LiteLlm` Just to Get `HeadroomCallback`
1. **ADK Explicitly Warns Against It:** In `google-adk==2.15.0`, instantiating `LiteLlm(model="vertex_ai/gemini-...")` emits a runtime warning:
   > `[GEMINI_VIA_LITELLM] You are using Gemini via LiteLLM. For better performance, reliability, and access to latest features, consider using Gemini directly through ADK's native Gemini integration.`
2. **Loss of Gemini-Native Capabilities:** Going through `LiteLlm` forces an extra ADK → OpenAI → Gemini schema translation on every turn and drops or lags behind native Gemini features (**Live API / bidirectional audio**, **native Google Search Grounding**, **Interactions API**, **native Code Execution**, and direct `google-genai` streaming).
3. **Locked to `headroom.compress()` Defaults:** `HeadroomCallback` calls `headroom.compress()` under the hood—which defaults to `SmartCrusherConfig(lossless_min_savings_ratio=0.15)` (full-row CSV, ~50% BPE savings, often **<10% real savings** on Gemini's SentencePiece tokenizer) and runs on every pre-call rather than strictly append-only in `after_tool_callback`. In Pattern 1A (`BasePlugin`), you control `SmartCrusherConfig(lossless_min_savings_ratio=0.99)` directly and get **~85% real dollar savings** on Vertex AI Gemini.

---

## 6. Native ADK Alternatives: `ArtifactService` & Session State vs. Headroom (With Honest Pushback)

Before adding a third-party dependency like `headroom-ai`, every ADK architect should ask: *"Can ADK's built-in **`ArtifactService`** and **Session State (`session.state`)** already keep context small and save tokens?"*

**The short answer:** **Yes—for specific workloads, native ADK beats Headroom outright (0 tokens, zero 3P dependencies). For other workloads, native ADK falls flat—and abusing `session.state` as a blob store is a major production anti-pattern.**

---

### 6.1 How ADK `ArtifactService` + `LoadArtifactsTool` Actually Save Tokens

ADK's `ArtifactService` (`InMemoryArtifactService`, `GcsArtifactService` for Cloud Run/GKE/Agent Engine, or `FileArtifactService`) stores versioned `types.Part` blobs **outside** conversation history, scoped either to a session (`filename`) or across sessions for a user (`user:filename`).

The secret weapon is how **`LoadArtifactsTool` (`load_artifacts`)** injects artifacts at runtime (verified directly in `google/adk/tools/load_artifacts_tool.py`):
1. When a tool saves a 76KB JSON payload via `await tool_context.save_artifact("logs.json", part)`, **0 bytes** of the payload enter conversation history—only a tiny preview + filename is returned.
2. If Gemini later calls `load_artifacts(artifact_names=["logs.json"])`, ADK records only the tiny `{"artifact_names": ["logs.json"]}` stub in persistent session history.
3. `LoadArtifactsTool.process_llm_request()` appends the artifact's actual bytes **only to `llm_request.contents` for that single LLM call—NOT to the session**. On the **very next turn**, those 76KB are automatically gone, breaking the Context Snowball!

```mermaid
sequenceDiagram
    participant R as ADK Runner
    participant T as Noisy Tool / Offload Plugin
    participant ART as GcsArtifactService (GCS)
    participant LA as LoadArtifactsTool
    participant G as Gemini

    R->>T: Turn 1: query_logs() -> 76KB JSON
    T->>ART: save_artifact("logs_a1b2.json", 76KB)
    T-->>R: Return 500-byte preview + filename (0 raw bytes in session!)
    R->>G: Turn 1 LLM call (tiny prompt)
    Note over G: Turn 2: User asks for detail missing from preview
    G-->>R: function_call: load_artifacts(["logs_a1b2.json"])
    R->>LA: run_async() -> records tiny stub in session history
    LA->>ART: process_llm_request() loads 76KB from GCS
    LA->>G: Injects 76KB into THIS single LLM request ONLY
    G-->>R: Grounded Turn 2 answer
    Note over R,G: Turn 3: 76KB is NOT in session history -> prompt drops back to tiny!
```

#### Minimal Python Example (`GcsArtifactService` + `load_artifacts`)

```python
import json
from google.adk.agents import Agent
from google.adk.artifacts import GcsArtifactService  # or InMemoryArtifactService for local dev
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.tools import load_artifacts
from google.adk.tools.tool_context import ToolContext
from google.genai import types


async def query_logs_offloaded(service: str, tool_context: ToolContext) -> dict:
    """Fetches logs, saves raw JSON to ArtifactService, returns a tiny metadata stub."""
    raw_entries = [...]  # Imagine 250 log entries (~76KB)
    raw_bytes = json.dumps(raw_entries).encode("utf-8")
    filename = f"{service}_logs.json"

    await tool_context.save_artifact(
        filename=filename,
        artifact=types.Part.from_bytes(data=raw_bytes, mime_type="application/json"),
    )
    return {
        "saved_artifact": filename,
        "total_entries": len(raw_entries),
        "hint": f"Call load_artifacts(artifact_names=['{filename}']) to inspect full logs.",
    }


agent = Agent(
    name="native_artifact_agent",
    model="gemini-2.5-flash",
    instruction="Use query_logs_offloaded, then load_artifacts if you need raw details.",
    tools=[query_logs_offloaded, load_artifacts],
)

runner = Runner(
    agent=agent,
    app_name="native_app",
    session_service=InMemorySessionService(),
    artifact_service=GcsArtifactService(bucket_name="my-agent-artifacts-bucket"),
)
```

---

### 6.2 How ADK Session State (`session.state`) Saves Tokens: Pass-by-Reference

ADK's `session.state` (accessed via `tool_context.state` or `callback_context.state`) supports four scopes:
* `temp:<key>` — **Current invocation only** (discarded when the turn ends; never persisted).
* `<key>` (no prefix) — **Session-scoped** (persists across turns in the same session).
* `user:<key>` — **User-scoped** across sessions.
* `app:<key>` — **App-wide** across all users.

**Crucial property:** Values stored in `session.state` consume **0 LLM tokens** unless you explicitly interpolate `{key}` into an agent's `instruction` or return them from a tool. This enables a **Pass-by-Reference** pattern between tools:

```python
def fetch_and_stage(service: str, tool_context: ToolContext) -> dict:
    """Tool A: Stages raw records in invocation-only state; returns only a tiny count."""
    records = [...]  # 250 records
    tool_context.state["temp:staged_records"] = records  # 0 LLM tokens!
    return {"status": "staged", "count": len(records), "next_step": "Call filter_staged_records"}

def filter_staged_records(severity: str, tool_context: ToolContext) -> dict:
    """Tool B: Filters staged records in Python; only matching rows ever touch Gemini."""
    records = tool_context.state.get("temp:staged_records", [])
    matches = [r for r in records if r.get("severity") == severity]
    return {"matches": matches[:20], "total_matches": len(matches)}
```

---

### 6.3 Honest Pushback: Where Native ADK Fails (and Where It Beats Headroom)

Let's be brutally honest about **what makes sense and what does NOT**:

#### Pushback #1 — `ArtifactService` Is Blind Offloading, NOT Intelligent Compression
* If you offload a 250-row JSON log to `ArtifactService` and return a naive `first 3 + last 2` preview, **Gemini is completely blind to the `ERR_POOL_EXHAUSTED` anomaly buried at row #142** (in our POC 1 benchmark, `artifact_offload` scored **`Outlier = False`** unless Gemini triggered `load_artifacts`).
* Worse, when Gemini *does* call `load_artifacts`, ADK injects the **entire raw 76KB JSON** into that turn's prompt—paying full uncached tokens for 249 useless rows *plus* an extra LLM round-trip!
* **Headroom's advantage:** `SmartCrusher` and Rust `LogCompressor` perform **statistical anomaly & chained-exception detection locally in ~10ms**, surfacing row #142 (`ERR_POOL_EXHAUSTED`) and full stack traces **immediately in Turn 1** at 94%–96% fewer tokens with **zero extra round-trip**.

#### Pushback #2 — Do NOT Abuse `session.state` as a Raw Payload / Blob Store!
* **Pushback:** Storing 50KB–5MB raw JSON tool outputs in persistent `session.state` (without `temp:`) is an **enterprise anti-pattern**. Every turn serializes and persists session state to `VertexAiSessionService`, Cloud SQL, or Spanner—bloating session storage, slowing every read/write, and risking RPC payload limits.
* **Rule:** Use `temp:` state only for transient same-turn tool-to-tool handoffs, keep persistent `session.state` strictly for **small metadata/pointers (< a few KB)**, and put large blobs in `GcsArtifactService`.

#### Pushback #3 — Watch Prefix-Cache Impact of `LoadArtifactsTool` Dynamic Instructions
* Inspecting `load_artifacts_tool.py` shows `LoadArtifactsTool.process_llm_request()` calls `llm_request._append_dynamic_instructions(...)` listing available artifact names. Adding new artifacts mid-session changes that dynamic instruction text—benchmark your `cached_content_token_count` to verify you aren't inadvertently invalidating Gemini's 90% implicit cache!

#### Pushback #4 — Where Native ADK *Genuinely Beats* Headroom
* **Multimodal & Binary Files (PDFs, Images, Audio, Video, `.docx`, `.xlsx`):** `ArtifactService` + `LoadArtifactsTool` natively converts/attaches these formats (`as_safe_part_for_llm`) and ephemerally drops them after 1 turn—Headroom is built primarily for text/JSON/log/HTML payloads.
* **Tool-to-Tool Pipelines (`temp:` state / `ArtifactService`):** If Tool A's output is only meant to be processed by Tool B (e.g., BigQuery → Python chart/aggregator), passing by reference uses **0 LLM tokens**—Headroom cannot beat 0 tokens.
* **Strict Zero-3P-Dependency Environments:** When procurement/security bans pre-1.0 open-source libraries, `GcsArtifactService` + custom `search_artifact(filename, query)` tools give you 100% Google-managed, CMEK/VPC-SC-compliant offloading.

---

### 6.4 Best of Both Worlds: The Hybrid Pattern (`Headroom SmartCrusher` + `GcsArtifactService` as CCR!)

You don't have to choose between them! On **Vertex AI Agent Engine** or **Cloud Run**, the cleanest production architecture combines both:
* Use **Headroom (`SmartCrusher` / `LogCompressor`)** for **intelligent, outlier-preserving compression** in `after_tool_callback`.
* Use **ADK's `GcsArtifactService`** as the **durable CCR backing store** (instead of deploying and securing a separate Memorystore Redis cluster!), paired with a sliced `search_artifact(filename, start_index, limit, search_term)` tool!

```mermaid
flowchart LR
    TOOL["Noisy Tool\n(76KB JSON / Logs)"] --> PLUG["ADK BasePlugin\n(after_tool_callback)"]
    PLUG -->|"1. Save raw blob\n(CMEK / VPC-SC, no Redis!)"| GCS["ADK GcsArtifactService\n(Cloud Storage)"]
    PLUG -->|"2. SmartCrusher / LogCompressor\n(keeps outliers & tracebacks!)"| HIST["Session History\n(~3KB compressed + filename)"]
    HIST --> GEM["Vertex AI Gemini\n(90% Implicit Cache Intact)"]
    GEM -.->|"3. Rare: search_artifact(filename, query)"| GCS
```

### Side-by-Side Comparison: Native ADK vs. Headroom vs. Hybrid

| Dimension | ADK `ArtifactService` (`load_artifacts`) | ADK `session.state` (`temp:` / session) | Headroom (`BasePlugin` + Redis CCR) | Hybrid (`Headroom` + `GcsArtifactService`) |
| :--- | :--- | :--- | :--- | :--- |
| **Zero 3P Dependencies** | **Yes (100% ADK native)** | **Yes (100% ADK native)** | No (`headroom-ai`, pre-1.0) | No (`headroom-ai`), but **zero Redis infra** |
| **Preserves Buried Outliers in Turn 1?** | **No** (blind preview; requires extra `load_artifacts` turn) | Only if you write custom Python filters | **Yes** (`SmartCrusher` + Rust `LogCompressor`) | **Yes** |
| **Multimodal (PDF, Image, DOCX)** | **Native** | No (JSON-serializable only) | Text/JSON/Logs/HTML focus | **Both** |
| **Token Cost When Reloaded** | Loads **full raw blob** for 1 turn, then auto-drops | **0 tokens** if filtered in Python tool | **Sliced/searched** small chunk via `headroom_retrieve` | **Sliced/searched** from GCS |
| **Multi-Replica Persistence** | **Built-in (`GcsArtifactService`)** | Built-in (`VertexAiSessionService` — **keep small!**) | Requires external Redis (`rediss://`) | **Built-in (`GcsArtifactService`)** |

---

## 7. Master Selection Criteria & Architecture Decision Matrix

### Quick Decision Flowchart

```mermaid
flowchart TD
    Q1{"Step 1: Can you fix the tool/API\n(filter, paginate, project fields)?"}
    Q1 -->|"YES"| FIX["Fix the tool first!\n(Skip Headroom)"]
    Q1 -->|"NO (3P/legacy/noisy logs)"| Q2{"Step 2: Do you control\nthe ADK agent runtime?"}
    Q2 -->|"NO (Managed Agents /\nAgent Designer)"| P3B["Use Pattern 3B:\nCustom Headroom MCP Gateway\n(Cloud Run/GKE + Tenant CCR)"]
    Q2 -->|"YES (Custom ADK)"| Q3{"Step 3: Which LLM provider?"}
    Q3 -->|"Vertex AI Gemini\n(Native)"| P1A["Pattern 1A: BasePlugin (Agent Engine / full Gear 2 control)\nOR Pattern 2A: Proxy Sidecar :8787 (zero-code on GKE/Cloud Run)"]
    Q3 -->|"Claude / OpenAI / vLLM\n(Multi-Model via LiteLlm)"| Q4{"Zero-code K8s sidecar\nor Python callback?"}
    Q4 -->|"Python in-process"| P1C["Use Pattern 1C:\nLiteLlm + HeadroomCallback"]
    Q4 -->|"Polyglot K8s sidecar"| P2B["Use Pattern 2B:\nheadroom proxy (:8787)\n+ Redis CCR"]
```

### Complete Architecture Comparison Table

| Criteria | Pattern 1A: `BasePlugin` (`after_tool_callback`) | Pattern 1C: `LiteLlm` + `HeadroomCallback` | Pattern 2: HTTP Proxy Sidecar (`:8787`) | Pattern 3B: Headroom MCP Gateway (`McpToolset`) |
| :--- | :--- | :--- | :--- | :--- |
| **Vertex AI Gemini Support** | **Native (Best for Agent Engine & fine tuning)** | Via LiteLLM translation *(ADK warns against)* | **Native on GKE / Cloud Run** *(Vertex AI Gemini, AI Studio & Claude `rawPredict`)* | **Yes** (model-agnostic tool edge) |
| **Multi-Model (Claude / OpenAI / vLLM)** | Works (model-agnostic tool hook) | **Native (Best)** | **Native (Best for polyglot)** | **Yes** |
| **Vertex AI Agent Engine (`AdkApp`)** | **Yes** *(use external Redis/Firestore CCR)* | **Yes** | **No** (no sidecar pods) | **Yes** (remote Streamable HTTP) |
| **Cloud Run / GKE** | **Yes** | **Yes** | **Yes** (GKE best; Cloud Run multi-container) | **Yes** |
| **GCP Managed Agents** | No | No | No | **Yes (Only option)** |
| **Lossy `SmartCrusher` (85%+ Gemini Savings)** | **Full control** (`ratio=0.99`) | Default `compress()` *(lossless CSV unless hooked)* | Proxy config | **Full control** (`ratio=0.99`) |
| **90% Prefix / KV-Cache Safety** | **Guaranteed** (append-only) | Requires `protect_recent` / prefix care | Managed by proxy (`frozen_message_count`) | **Guaranteed** (compresses before history) |
| **Whole-History Features (`CrossTurnDedup`, `CacheAligner`)** | Add Pattern 1B (`before_model_callback`) | **Built-in** | **Built-in** | **No** (single tool call only) |
| **Engineering Effort** | Medium (~80 lines Python) | **Lowest (3 lines)** | Low (infra/sidecar config) | Medium (MCP server + tenant CCR) |

### Final Checklist Before Productionizing Any ADK Pattern
1. **Set `HEADROOM_OFFLINE=1`** in every container/runtime environment (disables default-on telemetry beacon).
2. **Benchmark in Dollars, Not Just BPE Tokens:** Always include Vertex AI's **90% implicit cache discount** in your eval—never trade a 90% cache hit for a 20% lossy rewrite!
3. **Externalize CCR State on Stateless Runtimes:** On Agent Engine and Cloud Run, back CCR with **ADK's `GcsArtifactService`** (Hybrid pattern — zero extra Redis infra, CMEK/VPC-SC native) or Memorystore Redis (`HEADROOM_CCR_BACKEND=redis` with `rediss://` TLS) keyed by `session_id` (and `tenant_id` in MCP Gateway mode).
4. **Use Native ADK First Where It Wins:** Use `ArtifactService` (`load_artifacts`) for multimodal/binary files (PDFs, images, DOCX), and `temp:` `session.state` for same-turn tool-to-tool pass-by-reference pipelines (0 LLM tokens)—never stuff large blobs into persistent `session.state`.
