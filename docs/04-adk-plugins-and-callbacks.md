# Quick Reference: Google ADK Plugins & Callbacks (v1 vs. v2)

> [!NOTE]
> Verified directly against **`google-adk==2.15.0`** source (`google.adk.plugins.base_plugin.BasePlugin`, `PluginManager`, `Agent`, `App`, and the ADK v2 `Workflow` API).

---

## 1. How Plugins and Callbacks Are Related

Both **Callbacks** and **Plugins** intercept the exact same agent lifecycle checkpoints—the difference is **scope** and **reusability**:

* **Callbacks** = **Local (per-agent)** functions attached directly to a single `Agent(...)`. Best for behavior tightly coupled to one agent (e.g., initializing that agent's state or tweaking its prompt).
* **Plugins** = **Global (app-wide)** subclasses of `BasePlugin` registered once on `App(plugins=[...])` (or `Runner`). They automatically intercept **every agent, sub-agent, LLM call, and tool call** across the entire execution tree—plus runner-level lifecycle events (`before_run`, `on_user_message`, `on_event`, `after_run`) that agent callbacks cannot see.

```mermaid
flowchart TD
    APP["ADK App / Runner\n(Global Plugins: Security, Logging, Headroom, Analytics)"]
    APP -->|"Applies to ALL nodes"| ROOT["Root Agent\n(Local Callbacks: Root-only state)"]
    ROOT --> SUB1["Sub-Agent A\n(Local Callbacks: A-only logic)"]
    ROOT --> SUB2["Sub-Agent B\n(Local Callbacks: B-only logic)"]
    SUB1 --> T1["Tools (Intercepted by Global Plugins + A's Tool Callbacks)"]
    SUB2 --> T2["Tools (Intercepted by Global Plugins + B's Tool Callbacks)"]
```

### Execution Order & Short-Circuiting Rule

At every shared hook point, **Plugins run BEFORE Agent Callbacks**, and **the first hook that returns a non-`None` value short-circuits**:

```mermaid
sequenceDiagram
    participant R as ADK Runner
    participant PM as PluginManager (Plugins in order)
    participant AC as Agent Callback(s)
    participant TARGET as Model / Tool Execution

    R->>PM: 1. plugin.before_*_callback(...)
    alt Plugin returns non-None (e.g., guardrail block or cache hit)
        PM-->>R: Short-circuit! Skip Agent callback & execution
    else Plugin returns None (pass-through)
        R->>AC: 2. agent.before_*_callback(...)
        alt Agent callback returns non-None
            AC-->>R: Short-circuit! Skip execution
        else Agent callback returns None
            R->>TARGET: 3. Execute Model / Tool
            TARGET-->>R: Raw result / response
            R->>PM: 4. plugin.after_*_callback(...)
            R->>AC: 5. agent.after_*_callback(...)
        end
    end
```

* **Return `None`** → Pass through (even if you mutated `llm_request` or `callback_context.state` in place!).
* **Return a value** (e.g., `LlmResponse`, `dict`, `types.Content`) → **Override / short-circuit** the step (e.g., block a prompt in `before_model_callback`, return a cached response, or replace a bloated tool dict in `after_tool_callback`).

---

## 2. Complete Lifecycle Hook Cheat Sheet (`google-adk 2.15.0`)

| Lifecycle Checkpoint | `BasePlugin` Hook (Global) | `Agent` Callback (Local) | Non-`None` Return Effect |
| :--- | :--- | :--- | :--- |
| **User input arrives** | `on_user_message_callback(*, invocation_context, user_message)` | *Plugin only* | Replaces `user_message` |
| **Runner starts / ends** | `before_run_callback` / `after_run_callback` / `on_run_error_callback` | *Plugin only* | `before_run` short-circuits run |
| **Every yielded event** | `on_event_callback(*, invocation_context, event)` | *Plugin only* | Replaces emitted `Event` |
| **Agent starts / ends** | `before_agent_callback` / `after_agent_callback` / `on_agent_error_callback` | `before_agent_callback` / `after_agent_callback` | Short-circuits / replaces `Content` |
| **Before / After LLM** | `before_model_callback` / `after_model_callback` | `before_model_callback` / `after_model_callback` | Replaces `LlmResponse` (skips LLM on `before`) |
| **LLM error** | `on_model_error_callback(*, callback_context, llm_request, error)` | `on_model_error_callback` | Recovers with fallback `LlmResponse` |
| **Before / After Tool** | `before_tool_callback` / `after_tool_callback` | `before_tool_callback` / `after_tool_callback` | Replaces tool `dict` (skips tool on `before`) |
| **Tool error** | `on_tool_error_callback(*, tool, tool_args, tool_context, error)` | `on_tool_error_callback` | Recovers with fallback `dict` |
| **Shutdown cleanup** | `close(self)` | *Plugin only* | Releases connections/clients |

> [!WARNING]
> **Classic Signature Trap (Keyword Argument Names Differ!):**
> Callbacks are invoked by **keyword argument name**—they must match exactly:
> * **`Agent` callbacks** use `args` and `tool_response`:
>   `async def after_tool(tool: BaseTool, args: dict, tool_context: ToolContext, tool_response: dict) -> dict | None`
> * **`BasePlugin` methods** use `tool_args` and `result` (keyword-only `*`):
>   `async def after_tool_callback(self, *, tool: BaseTool, tool_args: dict, tool_context: ToolContext, result: dict) -> dict | None`

---

## 3. ADK v1 vs. ADK v2: What Changed?

| Dimension | ADK v1 (`1.x`) | ADK v2 (`>= 2.0.0`, e.g., `2.15.0`) |
| :--- | :--- | :--- |
| **App Blueprint vs. Runtime** | Passed `root_agent` and `plugins` directly to `Runner(agent=..., plugins=[...])`. `adk web` often ran `root_agent` without plugins. | Introduces **`App(name=..., root_agent=..., plugins=[...], events_compaction_config=...)`** as the canonical blueprint, passed to `Runner(app=app, ...)`. `adk web` & `adk run` auto-discover `app` with all plugins attached. |
| **Orchestration Model** | Agent-tree only (`SequentialAgent`, `ParallelAgent`, `LoopAgent`, sub-agents). | Adds the **Graph Workflow API (`Workflow(edges=...)`)** mixing deterministic `FunctionNode`s, `_ToolNode`s, and `LlmAgent`s. |
| **How Hooks Fire in Workflows** | Every node was a `BaseAgent`, so callbacks/plugins fired uniformly. | **Plugins** fire globally across graph tool/agent nodes (e.g., `_ToolNode` invokes `plugin_manager.run_after_tool_callback`). **Agent callbacks** only fire on `LlmAgent`/`BaseAgent` nodes—NOT on plain Python `FunctionNode`s. |
| **Error Boundaries & Cleanup** | Limited error interception in early v1; custom try/except inside tools. | First-class error hooks (`on_model_error_callback`, `on_tool_error_callback` on both `Agent` & `BasePlugin`, plus `on_agent_error_callback`, `on_run_error_callback`, and `BasePlugin.close()`). |
| **Built-In Plugin Ecosystem** | Minimal built-in plugins; mostly custom callbacks. | Rich first-party plugin library (`ContextFilterPlugin`, `ReflectAndRetryToolPlugin`, `BigQueryAgentAnalyticsPlugin`, `SaveFilesAsArtifactsPlugin`, etc.). |

### Code Comparison: ADK v1 Style vs. ADK v2 Style

```python
# --- ADK v1 style (callbacks scattered on agents, plugins on Runner) ---
agent = Agent(name="bot", model="gemini-2.5-flash", before_model_callback=guardrail_fn)
runner = Runner(agent=agent, app_name="my_app", session_service=session_svc, plugins=[LoggingPlugin()])

# --- ADK v2 style (centralized App blueprint + Runner executes App) ---
from google.adk.apps.app import App
from google.adk.runners import Runner

app = App(
    name="my_app",
    root_agent=root_agent,  # Can be an Agent OR a v2 Workflow(edges=...)
    plugins=[SecurityGuardrailPlugin(), HeadroomPlugin(), LoggingPlugin()],
)
runner = Runner(app=app, session_service=session_svc)
```

---

## 4. Built-In Plugins Already Shipped in ADK (`google.adk.plugins`)

Before writing a custom plugin, check whether ADK already ships one:

| Built-In Plugin | What It Does |
| :--- | :--- |
| `ReflectAndRetryToolPlugin` | Catches tool errors and prompts the model to reflect and retry automatically. |
| `ContextFilterPlugin` | Filters/trims conversation context before model calls to reduce token usage. |
| `BigQueryAgentAnalyticsPlugin` | Streams agent telemetry, events, and analytics directly into BigQuery. |
| `GlobalInstructionPlugin` | Injects shared enterprise instructions across every sub-agent automatically. |
| `SaveFilesAsArtifactsPlugin` | Automatically saves user-uploaded files into `ArtifactService` instead of bloating context. |
| `LoggingPlugin` / `DebugLoggingPlugin` | Structured lifecycle logging for local debugging and production troubleshooting. |
| `AutoTracingPlugin` | OpenTelemetry instrumentation across agent/tool/model spans. |
| `MultimodalToolResultsPlugin` | Handles rich multimodal payloads returned from tools. |

---

## 5. Top 6 Real-World Use Cases

1. **Global Security Guardrails & PII Redaction (`BasePlugin` → `before_model_callback` / `after_model_callback`)**
   * Scan user input for prompt injection or redact PII before sending to the LLM; return a canned `LlmResponse` to short-circuit blocked requests (Google explicitly recommends **Plugins** over per-agent callbacks so no sub-agent can accidentally bypass policy).
2. **Context Compression & Blob Offloading (`BasePlugin` → `after_tool_callback`)**
   * Intercept large JSON/log tool outputs (e.g., Headroom `SmartCrusher` + CCR, or ADK `ArtifactService`) **once** at tool-return time so earlier turns stay byte-identical for Gemini's 90% implicit prefix cache.
3. **Tool Authorization & Policy Enforcement (`BasePlugin` → `before_tool_callback`)**
   * Inspect `tool.name` and `tool_args` (e.g., block `DELETE` SQL queries or check RBAC permissions on `tool_context.state["user_role"]`) and return `{"error": "Permission denied"}` to skip executing the tool.
4. **Graceful Error Recovery & Fallbacks (`BasePlugin` → `on_tool_error_callback` / `on_model_error_callback`)**
   * Convert transient 503/timeout exceptions into structured JSON error dicts the LLM can reason about—or fall back to a secondary model/cached response without crashing the session.
5. **Memory & State Lifecycle (`Agent` → `before_agent_callback` / `after_agent_callback`)**
   * Initialize default keys in `callback_context.state` on first turn, or persist completed sessions to Memory Bank via `await callback_context.add_session_to_memory()`.
6. **Observability, Token Accounting & Cost Tracking (`BasePlugin` → `after_model_callback` / `on_event_callback`)**
   * Aggregate `llm_response.usage_metadata` (`prompt_token_count`, `cached_content_token_count`, `candidates_token_count`) and latency per tenant/session across all sub-agents.

---

## 6. Best Practices & Pitfalls to Avoid

1. **Plugins for Cross-Cutting, Callbacks for Agent-Specific:** Never copy-paste security, logging, or compression callbacks onto 5 different sub-agents—use a single `BasePlugin` on `App`.
2. **Always Export `app` in ADK v2:** If you only export `root_agent`, running `adk web` or `adk run` skips your `App`-level plugins.
3. **Protect the 90% Implicit Prefix Cache:** Prefer **`after_tool_callback`** (append-only) over rewriting historical turns in `before_model_callback`. Mutating earlier messages invalidates provider KV caches and can increase dollar cost.
4. **Fail-Closed for Security, Fail-Open for Optimizations:** Guardrail/auth plugins should block (`return LlmResponse(...)` or `{"error": ...}`) if validation fails; compression, logging, and telemetry plugins should catch exceptions and `return None` so they never break agent execution.
5. **Guard Against Tool Recursion:** If a plugin injects or pairs with a helper tool (like `headroom_retrieve` or `load_artifacts`), skip that tool name at the top of `after_tool_callback`.
6. **Keep Callbacks Async & Lightweight:** Hooks sit directly on the critical path of every turn—avoid blocking I/O (use `async` clients for Redis/HTTP/DB calls) and implement `BasePlugin.close()` to cleanly shut down connection pools.
7. **Remember Plugin Ordering Matters:** Register plugins on `App(plugins=[...])` intentionally—for example, put **Security/Model Armor** *before* **Compression** so safety filters inspect raw data rather than compressed payloads!
